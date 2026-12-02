"""Capped load test against the production backend. The caps are code, not flags.

    cd backend
    python -m load.prod --out /tmp/load/prod.json            # defaults: 2 parties, 300 s

- At most 2 parties of 10 devices (host + 9 guests), each polling every 1.5 s, for at most 5 minutes.
- Parties are named "LOAD TEST ..." so they are easy to tell apart from real ones.
- Generate is never sent (it is the only route that can call the LLM), nor /next, /play or /search.
- Each party gets 2 test tracks (so there is something to vote on) and at most 5 votes.
- Stops early when more than 5% of requests fail or the p95 of the last 30 s passes 5 s.
- There is no delete route: the parties stop polling at the end and expire after the server's idle
  TTL (ROOM_IDLE_TTL_SECONDS, 6 hours by default). Their codes are written to the output file.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter
from pathlib import Path

import httpx

from .sim import GUESTS, Party, Rates, Simulation, percentile, summarize

PRODUCTION = "https://ai-playlist-mixer-production.up.railway.app"
MAX_PARTIES = 2
MAX_DURATION_S = 300
MAX_ERROR_RATE = 0.05
MAX_P95_MS = 5000
TRACKS_PER_PARTY = 2
VOTES_PER_PARTY = 5


def _guard(stop_reason: dict):
    async def guard(sim: Simulation, t0: float):
        while not sim.stop.is_set() and time.monotonic() < sim.t_end:
            await asyncio.sleep(min(5.0, max(0.0, sim.t_end - time.monotonic())))
            rows = sim.rec.samples
            if len(rows) < 20:
                continue
            errors = sum(1 for r in rows if r[3] != "ok")
            if errors / len(rows) > MAX_ERROR_RATE:
                stop_reason["reason"] = f"error rate {errors}/{len(rows)} > {MAX_ERROR_RATE:.0%}"
                sim.stop.set()
                break
            recent = [r[2] for r in rows if r[1] >= time.monotonic() - 30]
            p95 = percentile(recent, 95)
            if p95 is not None and len(recent) >= 20 and p95 > MAX_P95_MS:
                stop_reason["reason"] = f"p95 of the last 30 s {p95} ms > {MAX_P95_MS} ms"
                sim.stop.set()
                break
    return guard


async def run(base_url: str, parties: int, duration_s: float) -> dict:
    parties = min(parties, MAX_PARTIES)
    duration_s = min(duration_s, MAX_DURATION_S)
    rates = Rates(poll_interval=1.5, vote_every=120.0, add_every=None, generate_every=None, next_every=None,
                  max_votes_per_party=VOTES_PER_PARTY, youtube_ids=False)
    day = time.strftime("%Y-%m-%d")
    sim = Simulation(base_url, [Party(label=f"{day} owner-approved, party {i + 1} of {parties}")
                                for i in range(parties)],
                     rates, seed=11, timeout_s=15.0, client_per_device=True, allow_generate=False,
                     theme_prefix="LOAD TEST")
    health = []
    async with httpx.AsyncClient(timeout=15) as c:
        for _ in range(5):
            t = time.monotonic()
            r = await c.get(f"{base_url}/health")
            health.append({"status": r.status_code, "ms": round((time.monotonic() - t) * 1000, 1)})
        health_body = r.json() if r.status_code == 200 else None
    started_wall, started = time.time(), time.monotonic()
    created = await sim.setup(concurrency=1)
    for p in sim.parties:
        client = sim.client()
        for i in range(TRACKS_PER_PARTY):
            await sim.add_track(client, p, p.guests[i][1])
    stop_reason = {"reason": None}
    # The 5-minute cap covers setup too.
    t0 = await sim.run(max(0.0, duration_s - (time.monotonic() - started)), guard=_guard(stop_reason))
    ran_s = time.monotonic() - t0
    verify = await sim.verify()
    await sim.close()
    samples = sim.rec.samples
    minutes = []
    for m in range(int(ran_s // 60) + 1):
        w = summarize(samples, t0 + 60 * m, t0 + min(60 * (m + 1), ran_s))
        if w["requests"]:
            minutes.append({"minute": m + 1, "requests": w["requests"], "errors": w["errors"],
                            "poll_p50_ms": w["routes"].get("poll", {}).get("p50_ms"),
                            "poll_p95_ms": w["routes"].get("poll", {}).get("p95_ms")})
    return {
        "target": base_url, "started_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started_wall)),
        "parties_created": created, "party_codes": [p.code for p in sim.parties], "devices_per_party": GUESTS + 1,
        "duration_cap_s": duration_s, "ran_s": round(ran_s, 1), "auto_stop": stop_reason["reason"],
        "health_before": health, "health_body": health_body,
        "setup": summarize(samples, -1e18, t0), "traffic": summarize(samples, t0, t0 + ran_s + 60),
        "per_minute": minutes, "all_requests": dict(Counter(f"{r} {o}" for r, _, _, o in samples)),
        "requests_total": len(samples) + len(health), "statuses": dict(sim.rec.statuses),
        "votes_acked": sum(p.votes_acked for p in sim.parties), "adds_acked": sum(len(p.adds_acked) for p in sim.parties),
        "verify": verify,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=PRODUCTION)
    ap.add_argument("--parties", type=int, default=MAX_PARTIES)
    ap.add_argument("--duration", type=float, default=MAX_DURATION_S)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    result = asyncio.run(run(args.url, args.parties, args.duration))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=1))
    t = result["traffic"]
    print(json.dumps({k: result[k] for k in ("parties_created", "party_codes", "ran_s", "auto_stop",
                                              "requests_total", "votes_acked", "adds_acked", "verify")}, indent=1))
    for route, v in t["routes"].items():
        print(f"{route:>10}: n={v['n']} p50={v['p50_ms']} p95={v['p95_ms']} p99={v['p99_ms']} max={v['max_ms']} "
              f"errors={v['errors']}")


if __name__ == "__main__":
    main()
