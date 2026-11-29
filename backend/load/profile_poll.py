"""Profile one poll request: where its time goes on the event loop thread.

Run from backend/ after a load step has left party files behind (real queues, votes and adds):

    python -m load.profile_poll --source /tmp/load/pm-load-ramp300-xxxx/rooms.d --polls 20000

Nothing is written to the source folder: the party files are read and validated into memory, and the
app runs with persistence off (ROOM_STATE_PATH empty) and no provider keys, so the LLM is never called.

Two measurements, both in this process:
1. Timing, no profiler. For each poll: the route function itself (in the threadpool in production),
   then, when it returns a plain dict, the two steps FastAPI adds on the event loop thread
   (jsonable_encoder, then JSONResponse rendering the bytes). Also one full ASGI call per poll
   (routing, threadpool hand-off, encoding, response), driven without a network, and a SHA-256 of the
   reply bodies of every party, so two builds can be checked for byte-identical replies.
2. The real server: uvicorn (httptools, as the production worker) in this process, a client in a
   separate process sending the polls over keep-alive connections, fast enough to keep the server
   saturated. First without a profiler (polls per second, so milliseconds of the process per poll),
   then again under cProfile for each step's share of the Python time. cProfile adds a cost per
   function call, so it overstates call-heavy code such as jsonable_encoder: use its shares to rank,
   and the timings without it for milliseconds.
"""
from __future__ import annotations

import argparse
import asyncio
import cProfile
import hashlib
import json
import os
import pstats
import socket
import statistics
import sys
import time
from pathlib import Path

for _k in ("GROQ_API_KEY", "OPENAI_API_KEY", "BEDROCK_MODEL_ID", "YOUTUBE_API_KEY", "SPOTIFY_CLIENT_ID",
           "SPOTIFY_CLIENT_SECRET", "LLM_PROVIDER"):
    os.environ[_k] = ""
os.environ["ROOM_STATE_PATH"] = ""  # persistence off: nothing is read or written by the app

from fastapi.encoders import jsonable_encoder  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from starlette.responses import Response  # noqa: E402

from app import main  # noqa: E402
from app.data import PARTIES  # noqa: E402
from app.models.schemas import PartySession  # noqa: E402

CLIENT = r"""
import sys, threading, httpx
url, codes, n, conc = sys.argv[1], sys.argv[2].split(","), int(sys.argv[3]), int(sys.argv[4])
def run(k):
    with httpx.Client(base_url=url, timeout=30) as c:
        for i in range(k, n, conc):
            r = c.get(f"/party/{codes[i % len(codes)]}/poll")
            assert r.status_code == 200, r.status_code
ts = [threading.Thread(target=run, args=(k,)) for k in range(conc)]
[t.start() for t in ts]; [t.join() for t in ts]
"""


def load_parties(source: Path) -> list[str]:
    for f in sorted(source.glob("*.json")):
        p = PartySession.model_validate(json.loads(f.read_text())["party"])
        PARTIES[p.code] = p
    if not PARTIES:
        raise SystemExit(f"no party files in {source}")
    return list(PARTIES)


def _ms(xs: list[float]) -> dict:
    xs = sorted(xs)
    return {"median": round(statistics.median(xs) * 1000, 3), "p95": round(xs[int(len(xs) * 0.95)] * 1000, 3)}


def time_steps(codes: list[str], n: int) -> dict:
    route, encode, render, sizes = [], [], [], []
    for i in range(n):
        code = codes[i % len(codes)]
        t0 = time.perf_counter()
        out = main.poll(code)
        t1 = time.perf_counter()
        route.append(t1 - t0)
        if isinstance(out, Response):  # the route already built its reply
            sizes.append(len(out.body))
            continue
        enc = jsonable_encoder(out)
        t2 = time.perf_counter()
        body = JSONResponse(enc).body
        t3 = time.perf_counter()
        encode.append(t2 - t1)
        render.append(t3 - t2)
        sizes.append(len(body))
    res = {"route_ms": _ms(route), "reply_kb_median": round(statistics.median(sizes) / 1024, 1)}
    if encode:
        res["jsonable_encoder_ms"] = _ms(encode)
        res["json_render_ms"] = _ms(render)
    return res


async def _asgi_poll(code: str) -> tuple[int, bytes]:
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
             "scheme": "http", "path": f"/party/{code}/poll", "raw_path": f"/party/{code}/poll".encode(),
             "query_string": b"", "root_path": "", "headers": [(b"host", b"127.0.0.1")],
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80)}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    await main.app(scope, receive, send)
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


async def time_asgi(codes: list[str], n: int) -> dict:
    # One poll of every party, in code order: the hash compares reply bodies across builds.
    digest = hashlib.sha256()
    for code in sorted(codes):
        status, body = await _asgi_poll(code)
        assert status == 200
        digest.update(body)
    xs = []
    for i in range(n):
        t = time.perf_counter()
        assert (await _asgi_poll(codes[i % len(codes)]))[0] == 200
        xs.append(time.perf_counter() - t)
    return {**_ms(xs), "bodies_sha256": digest.hexdigest()}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve_polls(codes: list[str], n: int, conc: int, prof: cProfile.Profile | None) -> float:
    """Polls per second from a real uvicorn server in this process, optionally under cProfile."""
    import uvicorn

    port = _free_port()
    config = uvicorn.Config(main.app, host="127.0.0.1", port=port, http="httptools", loop="asyncio",
                            log_level="warning", access_log=False, lifespan="off")
    server = uvicorn.Server(config)

    async def run():
        task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        client = await asyncio.create_subprocess_exec(
            sys.executable, "-c", CLIENT, f"http://127.0.0.1:{port}", ",".join(codes), str(n), str(conc))
        t = time.perf_counter()
        if prof:
            prof.enable()
        await client.wait()
        if prof:
            prof.disable()
        wall = time.perf_counter() - t
        server.should_exit = True
        await task
        if client.returncode:
            raise SystemExit("poll client failed")
        return wall

    return n / asyncio.run(run())


def profile_server(codes: list[str], n: int, conc: int, out: str | None) -> dict:
    plain = serve_polls(codes, n, conc, None)
    prof = cProfile.Profile()
    serve_polls(codes, n, conc, prof)
    if out:
        prof.dump_stats(out)
    st = pstats.Stats(prof)
    # Since Python 3.12 cProfile sees every thread, and the GIL lets one run at a time: total_tt is the
    # process's Python time. Waiting in the selector (kqueue on macOS, epoll on Linux) is idle, not work.
    idle = sum(v[2] for k, v in st.stats.items() if k[0] == "~" and ("kqueue" in k[2] or "epoll" in k[2]))
    busy = st.total_tt - idle

    def cum(name: str, file_part: str) -> float:
        return sum(v[3] for k, v in st.stats.items() if k[2] == name and file_part in k[0])

    shares = {
        # serialize_response wraps the outermost jsonable_encoder call; the encoder recurses, so its own
        # cumulative time would count nested calls more than once
        "jsonable_encoder": cum("serialize_response", "fastapi"),
        "json_render": cum("render", "starlette"),
        "poll_route": cum("poll", "app/main.py"),
    }
    top = sorted(st.stats.items(), key=lambda kv: kv[1][2], reverse=True)[:8]
    return {
        "polls": n, "concurrency": conc,
        # one worker, saturated by the client: wall time per poll is what one poll costs the process
        "polls_per_s_no_profiler": round(plain), "ms_per_poll_no_profiler": round(1000 / plain, 3),
        "share_of_python_time_under_cprofile": {k: round(v / busy, 2) for k, v in shares.items()},
        "top_tottime_under_cprofile": [f"{Path(k[0]).name}:{k[1]} {k[2]} {round(v[2] / n * 1000, 4)} ms/poll"
                                       for k, v in top],
    }


def main_cli():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", required=True, help="a rooms.d folder a load step left behind")
    ap.add_argument("--polls", type=int, default=20000)
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--profile-out", default=None, help="also write the cProfile stats here")
    args = ap.parse_args()
    codes = load_parties(Path(args.source))
    queue = statistics.median(len(PARTIES[c].queue) for c in codes)
    report = {"parties": len(codes), "median_queue": queue,
              "steps": time_steps(codes, args.polls),
              "asgi_ms": asyncio.run(time_asgi(codes, args.polls)),
              "server_profile": profile_server(codes, args.polls, args.concurrency, args.profile_out)}
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main_cli()
