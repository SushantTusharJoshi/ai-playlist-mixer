"""Local stress run: ramp parties against the instrumented app until the 1.5-second loop degrades.

Run from backend/ with the backend requirements plus psutil:

    python -m load.run_local ramp --parties 1,5,10,25,50,100 --out /tmp/load/ramp.json
    python -m load.run_local recovery --high 150 --low 25 --out /tmp/load/recovery.json
    python -m load.run_local crash --parties 50 --out /tmp/load/crash.json
    python -m load.run_local bound --parties 25 --generate-every 3 --measure 120 --out /tmp/load/bound.json

Each server is started like production (Procfile: gunicorn, one uvicorn worker) on 127.0.0.1 with
ROOM_STATE_PATH in a fresh temp directory and the counting mock LLM from load/server.py, so no key is
read and nothing leaves the machine. Traffic comes from --client-procs separate processes so the
generator is not the bottleneck; their own send lag is recorded to prove it.

A step is degraded when any of: poll p95 > 1 s, any request error, or save p95 (lock wait included) > 1 s.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import multiprocessing as mp
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

import httpx
import psutil

from app.persistence import RoomStore

from .sim import GUESTS, Party, Rates, Simulation, percentile, summarize

BACKEND = Path(__file__).resolve().parents[1]
POLL_P95_LIMIT_MS = 1000
SAVE_P95_LIMIT_MS = 1000
GENERATOR_LAG_LIMIT_MS = 250
COOLDOWN_S = 30
TMP_ROOT: str | None = None  # --tmp-root; None is the system temp directory


# ── server ────────────────────────────────────────────
def _party_files(state_path: Path) -> list[Path]:
    """The per-party state files the app writes for this ROOM_STATE_PATH."""
    d = RoomStore(state_path, 0).dir
    return sorted(d.glob("*.json")) if d.is_dir() else []


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """gunicorn app:app -w 1 -k uvicorn.workers.UvicornWorker, as in backend/Procfile."""

    def __init__(self, state_dir: Path, *, ttl_s: int | None = None, mock_latency_s: float = 0.4):
        self.state_dir = state_dir
        self.state_path = state_dir / "rooms.json"
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.ttl_s = ttl_s
        self.mock_latency_s = mock_latency_s
        self.proc: subprocess.Popen | None = None
        self.worker: psutil.Process | None = None
        self.log_path = state_dir / "server.log"
        self.startup_s = 0.0

    def start(self, timeout_s: float = 60) -> float:
        env = {k: v for k, v in os.environ.items()
               if not k.endswith(("_API_KEY", "_SECRET")) and k not in ("BEDROCK_MODEL_ID", "LLM_PROVIDER")}
        env.update(ROOM_STATE_PATH=str(self.state_path), LOAD_MOCK_LLM_LATENCY_S=str(self.mock_latency_s),
                   GROQ_API_KEY="", OPENAI_API_KEY="", BEDROCK_MODEL_ID="", YOUTUBE_API_KEY="",
                   SPOTIFY_CLIENT_ID="", SPOTIFY_CLIENT_SECRET="", PYTHONUNBUFFERED="1")
        if self.ttl_s is not None:
            env["ROOM_IDLE_TTL_SECONDS"] = str(self.ttl_s)
        log = open(self.log_path, "a")  # noqa: SIM115 - closed with the process
        t = time.monotonic()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "gunicorn", "load.server:app", "-w", "1", "-k", "uvicorn.workers.UvicornWorker",
             "--bind", f"127.0.0.1:{self.port}"],
            cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT)
        while time.monotonic() - t < timeout_s:
            try:
                if httpx.get(f"{self.url}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.05)
        else:
            raise RuntimeError(f"server did not start, see {self.log_path}")
        self.startup_s = time.monotonic() - t
        kids = psutil.Process(self.proc.pid).children()
        self.worker = kids[0] if kids else psutil.Process(self.proc.pid)
        self.worker.cpu_percent(None)
        return self.startup_s

    def stats(self, drain: bool = False) -> dict:
        # An overloaded server can refuse new connections (full listen backlog): retry, do not give up the step.
        for attempt in range(30):
            try:
                return httpx.get(f"{self.url}/__load/stats", params={"drain": int(drain)}, timeout=60).json()
            except httpx.HTTPError:
                if attempt == 29:
                    raise
                time.sleep(1)
        raise AssertionError("unreachable")

    def stop(self, timeout_s: float = 60) -> int | None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout_s)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        return self.proc.returncode if self.proc else None

    def kill(self):
        """SIGKILL the worker and the master: no shutdown hook, no final save."""
        for p in (self.worker, psutil.Process(self.proc.pid)):
            with contextlib.suppress(psutil.NoSuchProcess):
                p.kill()
        self.proc.wait()

    def worker_restarts(self) -> int:
        return self.log_path.read_text().count("WORKER TIMEOUT") if self.log_path.exists() else 0


# ── traffic shards (separate processes) ───────────────
def _shard_entry(cfg: dict, barrier, out_path: str):
    asyncio.run(_shard(cfg, barrier, out_path))


async def _shard(cfg: dict, barrier, out_path: str):
    rates = Rates(**cfg["rates"])
    parties = [Party(label=f"local {cfg['tag']} #{i}") for i in cfg["indices"]]
    sim = Simulation(cfg["url"], parties, rates, seed=cfg["seed"], allow_generate=True,
                     timeout_s=cfg["timeout_s"], theme_prefix="LOAD TEST")
    proc = psutil.Process()
    proc.cpu_percent(None)
    t_setup = time.monotonic()
    ok = await sim.setup()
    setup_s = time.monotonic() - t_setup
    await asyncio.to_thread(barrier.wait)
    t0 = await sim.run(cfg["duration_s"])
    cpu = proc.cpu_percent(None)
    verify = await sim.verify() if cfg.get("verify", True) else {}
    await sim.close()
    Path(out_path).write_text(json.dumps({
        "parties_ok": ok, "setup_s": setup_s, "cpu_percent": cpu,
        "samples": [(r, t - t0, lat, o) for r, t, lat, o in sim.rec.samples],
        "poll_lag": [(t - t0, lag) for t, lag in sim.rec.poll_lag_ms],
        "verify": verify, "expect": sim.expectations(), "statuses": dict(sim.rec.statuses),
    }))


def _launch_shards(url: str, n_parties: int, procs: int, rates: Rates, duration_s: float, tag: str,
                   tmp: Path, timeout_s: float, seed: int, verify: bool = True):
    ctx = mp.get_context("spawn")
    procs = max(1, min(procs, n_parties))
    barrier = ctx.Barrier(procs + 1)
    workers, outs = [], []
    for k in range(procs):
        out = tmp / f"shard-{tag}-{k}.json"
        cfg = {"url": url, "indices": list(range(k, n_parties, procs)), "rates": rates.__dict__,
               "duration_s": duration_s, "tag": tag, "seed": seed * 100 + k, "timeout_s": timeout_s,
               "verify": verify}
        w = ctx.Process(target=_shard_entry, args=(cfg, barrier, str(out)), daemon=True)
        w.start()
        workers.append(w)
        outs.append(out)
    return workers, outs, barrier


def _collect(workers, outs) -> list[dict]:
    for w in workers:
        w.join()
    return [json.loads(o.read_text()) for o in outs if o.exists()]


# ── watchers ─────────────────────────────────────────
class Watcher(threading.Thread):
    """Samples worker CPU and RSS every second and re-reads every party file to catch a torn write."""

    def __init__(self, server: Server):
        super().__init__(daemon=True)
        self.server = server
        self.cpu: list[float] = []
        self.rss_mb: list[float] = []
        self.file_reads = 0
        self.file_errors: list[str] = []
        self._halt = threading.Event()

    def run(self):
        while not self._halt.wait(1.0):
            try:
                self.cpu.append(self.server.worker.cpu_percent(None))
                self.rss_mb.append(self.server.worker.memory_info().rss / 2**20)
            except psutil.NoSuchProcess:
                break
            for f in _party_files(self.server.state_path):
                try:
                    json.loads(f.read_text())
                    self.file_reads += 1
                except FileNotFoundError:
                    pass  # expired between the listing and the read
                except (OSError, ValueError) as e:
                    self.file_errors.append(f"{f.name}: {type(e).__name__}: {e}"[:200])

    def stop(self) -> dict:
        self._halt.set()
        self.join(5)
        return {"cpu_mean": round(sum(self.cpu) / len(self.cpu), 1) if self.cpu else None,
                "cpu_max": round(max(self.cpu), 1) if self.cpu else None,
                "rss_max_mb": round(max(self.rss_mb), 1) if self.rss_mb else None,
                "rss_last_mb": round(self.rss_mb[-1], 1) if self.rss_mb else None,
                "state_file_reads": self.file_reads, "state_file_parse_errors": self.file_errors}


# ── analysis ─────────────────────────────────────────
def _server_window(stats: dict, since_wall: float) -> dict:
    saves = [s for s in stats["save_samples"] if s[0] >= since_wall]
    loop = [s for s in stats["loop_samples"] if s[0] >= since_wall]
    total = [s[1] for s in saves]
    limit = stats["threadpool_limit"]
    busy = [s[2] for s in loop]
    return {
        "saves": len(saves),
        "save_total_ms": {"p50": percentile(total, 50), "p95": percentile(total, 95),
                          "max": round(max(total), 1) if total else None},
        "save_lock_wait_ms": {"p95": percentile([s[2] for s in saves], 95),
                              "max": round(max(s[2] for s in saves), 1) if saves else None},
        "save_snapshot_ms": {"p50": percentile([s[3] for s in saves], 50),
                             "p95": percentile([s[3] for s in saves], 95)},
        "save_busy_fraction": round(sum(s[1] - s[2] for s in saves) / 1000 / max(1e-9, (
            saves[-1][0] - saves[0][0])) if len(saves) > 1 else 0, 3),
        "state_bytes_max": max((s[4] for s in saves), default=stats["max_state_bytes"]),
        "loop_lag_ms": {"p95": percentile([s[1] for s in loop], 95),
                        "max": round(max((s[1] for s in loop), default=0), 1)},
        "threadpool_busy": {"mean": round(sum(busy) / len(busy), 1) if busy else None,
                            "max": max(busy, default=0), "limit": limit,
                            "at_limit_fraction": round(sum(b >= limit for b in busy) / len(busy), 3) if busy else 0},
        "save_failures": stats["save_failures"],
    }


def _llm_check(stats: dict, elapsed_s: float) -> dict:
    calls = stats["summary_calls"]
    per_party = [len(v) for v in calls.values()]
    gaps = []
    for times in calls.values():
        s = sorted(times)
        gaps += [b - a for a, b in zip(s, s[1:], strict=False)]
    bound = math.ceil(elapsed_s / COOLDOWN_S) + 1
    worst = max(per_party, default=0)
    return {
        "mock_calls": stats["llm_mock_calls"], "outcomes": stats["summary_outcomes"],
        "parties_with_calls": len(calls), "max_calls_one_party": worst,
        "bound_for_elapsed": bound, "elapsed_s": round(elapsed_s, 1),
        "min_gap_between_calls_s": round(min(gaps), 2) if gaps else None,
        # One call per party per >= 30 s gap caps any hour at 3600 / 30 = 120 calls per party.
        "implied_max_calls_per_hour": round(3600 / min(gaps), 1) if gaps else None,
        "cache_bypasses": len(stats["summary_bypasses"]),
        "bound_holds": worst <= bound and (not gaps or min(gaps) >= COOLDOWN_S)
                       and not stats["summary_bypasses"] and stats["llm_mock_calls"] == stats["llm_agent_calls"],
    }


def _verify_file(path: Path, expect: list[dict]) -> dict:
    files = _party_files(path)
    parties = {f.stem: json.loads(f.read_text())["party"] for f in files}
    missing, vote_mismatch, lost_adds, checked = 0, 0, 0, 0
    for e in expect:
        p = parties.get(e["code"])
        if p is None:
            missing += 1
            continue
        for track, want in e["votes"].items():
            checked += 1
            if p["votes"].get(track, 0) != want:
                vote_mismatch += 1
        queue = {q["track"]["id"] for q in p["queue"]}
        lost_adds += sum(1 for t in e["adds"] if t not in queue)
    return {"parties_in_file": len(parties), "parties_missing": missing, "tracks_checked": checked,
            "vote_mismatches": vote_mismatch, "lost_adds": lost_adds, "bytes": sum(f.stat().st_size for f in files)}


def _merge_shards(shards: list[dict], since: float, until: float) -> dict:
    samples = [tuple(s) for sh in shards for s in sh["samples"]]
    lag = [lag for sh in shards for t, lag in sh["poll_lag"] if since <= t < until]
    verify = Counter()
    details = []
    for sh in shards:
        v = sh["verify"]
        for k in ("tracks_checked", "vote_mismatches", "lost_adds"):
            verify[k] += v.get(k, 0)
        details += v.get("details", [])
    setup = summarize(samples, -1e9, 0)
    return {
        "traffic": summarize(samples, since, until),
        "setup": {"s": round(max(sh["setup_s"] for sh in shards), 2), **setup},
        "generator": {"poll_send_lag_p95_ms": percentile(lag, 95), "poll_send_lag_max_ms": round(max(lag), 1)
                      if lag else None, "shard_cpu_percent": [round(sh["cpu_percent"], 1) for sh in shards]},
        "verify_live": {**verify, "details": details[:10]},
        "votes_acked": sum(e["votes_acked"] for sh in shards for e in sh["expect"]),
        "adds_acked": sum(len(e["adds"]) for sh in shards for e in sh["expect"]),
        "expect": [e for sh in shards for e in sh["expect"]],
        "statuses": sum((Counter(sh["statuses"]) for sh in shards), Counter()),
    }


def degraded(step: dict) -> list[str]:
    why = []
    poll = step["traffic"]["routes"].get("poll", {})
    if poll.get("p95_ms") is not None and poll["p95_ms"] > POLL_P95_LIMIT_MS:
        why.append(f"poll p95 {poll['p95_ms']} ms > {POLL_P95_LIMIT_MS}")
    if step["traffic"]["errors"]:
        why.append(f"{step['traffic']['errors']} errors")
    save = step["server"]["save_total_ms"]["p95"]
    if save is not None and save > SAVE_P95_LIMIT_MS:
        why.append(f"save p95 {save} ms > {SAVE_P95_LIMIT_MS}")
    if step.get("worker_timeouts"):
        why.append(f"{step['worker_timeouts']} gunicorn worker timeouts")
    return why


# ── one step ─────────────────────────────────────────
def run_step(n: int, args, rates: Rates, tag: str, server: Server | None = None) -> dict:
    """One load level. Without `server`, starts a fresh one, stops it after, and checks the saved file."""
    if server is not None:
        return _drive(n, args, rates, tag, server)
    server = Server(Path(tempfile.mkdtemp(dir=TMP_ROOT, prefix=f"pm-load-{tag}-")), mock_latency_s=args.mock_latency)
    server.start()
    try:
        step = _drive(n, args, rates, tag, server)
    finally:
        code = server.stop()
    step["shutdown_code"] = code
    step["verify_file"] = _verify_file(server.state_path, step["_expect"])
    step["degraded"] = degraded(step)
    return step


def _drive(n: int, args, rates: Rates, tag: str, server: Server) -> dict:
    tmp = server.state_dir
    duration = args.warmup + args.measure
    t_start = time.monotonic()
    workers, outs, barrier = _launch_shards(server.url, n, args.client_procs, rates, duration, tag, tmp,
                                            args.timeout, args.seed)
    barrier.wait()
    t0 = time.monotonic()
    time.sleep(args.warmup)
    server.stats(drain=True)
    window_wall = time.time()
    watcher = Watcher(server)
    watcher.start()
    time.sleep(max(0.0, t0 + duration - time.monotonic()))
    host = watcher.stop()
    stats = server.stats()
    shards = _collect(workers, outs)
    merged = _merge_shards(shards, args.warmup, args.warmup + args.measure)
    step = {"parties": n, "devices": n * (GUESTS + 1), "offered_poll_rps": round(n * (GUESTS + 1) / rates.poll_interval, 1),
            **{k: v for k, v in merged.items() if k != "expect"},
            "server": _server_window(stats, window_wall), "host": host,
            "llm": _llm_check(stats, time.monotonic() - t_start),
            "worker_timeouts": server.worker_restarts(), "server_parties": stats["parties"]}
    step["statuses"] = dict(step["statuses"])
    step["degraded"] = degraded(step)
    step["_expect"] = merged["expect"]
    return step


def _print_step(s: dict):
    poll = s["traffic"]["routes"].get("poll", {})
    sv = s["server"]
    print(f"P={s['parties']:>4} rps={s['traffic']['rps']:>7} poll p50/p95/p99={poll.get('p50_ms')}/"
          f"{poll.get('p95_ms')}/{poll.get('p99_ms')} ms err={s['traffic']['errors']} "
          f"saves={sv['saves']} save p95={sv['save_total_ms']['p95']} ms snap p95={sv['save_snapshot_ms']['p95']} "
          f"cpu={s['host']['cpu_mean']}% rss={s['host']['rss_max_mb']}MB pool@limit={sv['threadpool_busy']['at_limit_fraction']} "
          f"gen-lag p95={s['generator']['poll_send_lag_p95_ms']} llm calls={s['llm']['mock_calls']} "
          f"-> {'DEGRADED: ' + '; '.join(s['degraded']) if s['degraded'] else 'ok'}", flush=True)


def _rates(args) -> Rates:
    return Rates(poll_interval=1.5, vote_every=args.vote_every, add_every=args.add_every,
                 generate_every=args.generate_every, next_every=args.next_every)


def _dump(path: str, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=1, default=list))


# ── modes ────────────────────────────────────────────
def cmd_ramp(args):
    results = []
    bad_seen = 0
    for n in [int(x) for x in args.parties.split(",")]:
        step = run_step(n, args, _rates(args), f"ramp{n}")
        step.pop("_expect")
        _print_step(step)
        results.append(step)
        _dump(args.out, {"mode": "ramp", "args": vars(args), "steps": results})
        if step["degraded"]:
            bad_seen += 1
            if bad_seen > args.beyond:
                break


def cmd_recovery(args):
    """Overload, then drop to a healthy load on the same server. With --ttl, also wait out expiry."""
    tmp = Path(tempfile.mkdtemp(dir=TMP_ROOT, prefix="pm-load-recovery-"))
    server = Server(tmp, ttl_s=args.ttl, mock_latency_s=args.mock_latency)
    server.start()
    out = {"mode": "recovery", "args": vars(args), "phases": []}
    for label, n in (("baseline", args.low), ("overload", args.high), ("after", args.low)):
        step = run_step(n, args, _rates(args), f"rec-{label}", server=server)
        step.pop("_expect")
        step["phase"] = label
        _print_step(step)
        out["phases"].append(step)
        _dump(args.out, out)
    if args.ttl:
        time.sleep(args.ttl + 5)
        # The first save after the TTL drops the idle parties; any create or change triggers one.
        step = run_step(args.low, args, _rates(args), "rec-expired", server=server)
        step.pop("_expect")
        step["phase"] = f"after idle parties expired (ttl {args.ttl} s)"
        _print_step(step)
        out["phases"].append(step)
    server.stop()
    _dump(args.out, out)


def cmd_crash(args):
    """SIGKILL the server under load, restart on the same file, check acknowledged votes and adds."""
    tmp = Path(tempfile.mkdtemp(dir=TMP_ROOT, prefix="pm-load-crash-"))
    server = Server(tmp, mock_latency_s=args.mock_latency)
    server.start()
    rates = _rates(args)
    duration = args.warmup + args.measure
    workers, outs, barrier = _launch_shards(server.url, args.parties, args.client_procs, rates, duration, "crash",
                                            tmp, args.timeout, args.seed, verify=False)
    barrier.wait()
    time.sleep(duration * 0.7)
    killed_at = time.time()
    server.kill()
    shards = _collect(workers, outs)
    merged = _merge_shards(shards, 0, duration)
    pre_kill_bytes = sum(f.stat().st_size for f in _party_files(server.state_path))
    restarted = Server(tmp, mock_latency_s=args.mock_latency)
    restarted.port, restarted.url = server.port, server.url
    startup = restarted.start()
    restored = restarted.stats()["parties"]
    restarted.stop()
    tmp_files_left = [p.name for d in (tmp, RoomStore(server.state_path, 0).dir) for p in d.iterdir() if p.suffix == ".tmp"]
    result = {"mode": "crash", "args": vars(args), "parties": args.parties, "killed_at": killed_at,
              "votes_acked": merged["votes_acked"], "adds_acked": merged["adds_acked"],
              "traffic_errors": merged["traffic"]["errors"], "error_kinds": {
                  r: v["errors"] for r, v in merged["traffic"]["routes"].items() if v["errors"]},
              "state_bytes": pre_kill_bytes, "restart_to_healthy_s": round(startup, 2),
              "parties_restored": restored, "tmp_files_left": tmp_files_left,
              "verify_file": _verify_file(server.state_path, merged["expect"])}
    print(json.dumps({k: v for k, v in result.items() if k != "args"}, indent=1), flush=True)
    _dump(args.out, result)


def cmd_bound(args):
    step = run_step(args.parties, args, _rates(args), "bound")
    step.pop("_expect")
    _print_step(step)
    print(json.dumps(step["llm"], indent=1))
    _dump(args.out, {"mode": "bound", "args": vars(args), "steps": [step]})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["ramp", "recovery", "crash", "bound"])
    ap.add_argument("--parties", default="1,5,10,25,50,100")
    ap.add_argument("--high", type=int, default=150)
    ap.add_argument("--low", type=int, default=25)
    ap.add_argument("--ttl", type=int, default=0, help="recovery: idle TTL for the server, then wait it out")
    ap.add_argument("--warmup", type=float, default=15)
    ap.add_argument("--measure", type=float, default=60)
    ap.add_argument("--client-procs", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=10)
    ap.add_argument("--vote-every", type=float, default=60)
    ap.add_argument("--add-every", type=float, default=300)
    ap.add_argument("--generate-every", type=float, default=120)
    ap.add_argument("--next-every", type=float, default=180)
    ap.add_argument("--mock-latency", type=float, default=0.4)
    ap.add_argument("--beyond", type=int, default=0, help="ramp: degraded steps to run before stopping")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--tmp-root", default=None, help="where the per-run state directories go")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    global TMP_ROOT
    TMP_ROOT = args.tmp_root
    if args.mode != "ramp":
        args.parties = int(args.parties.split(",")[0])
    {"ramp": cmd_ramp, "recovery": cmd_recovery, "crash": cmd_crash, "bound": cmd_bound}[args.mode](args)


if __name__ == "__main__":
    main()
