# Load test: poll replies without jsonable_encoder, 2026-11-29

Before and after numbers for rendering the poll reply in the route instead of through FastAPI's `jsonable_encoder`. The [per-party files report](load-per-party-files-2026-11-28.md) found one instance healthy through 300 parties and collapsing at 325, with the event loop's time mostly spent encoding poll replies (inferred there, not profiled). This run profiles it first, then changes it.

Update 2026-12-02: parties now hold 10 people and poll every 1.5 s, so these numbers are history. Re-measured in [10 people, 1.5 s polls](load-10-people-1.5s-polls-2026-12-02.md): healthy through 225 parties, collapsed at 250 (and once at 175 on a busy machine), and `MAX_PARTIES` is 140.

## Summary

- Profile (before the change): a poll cost the server process 1.005 ms, of which `jsonable_encoder` took 0.73 ms (72%) and the JSON render 0.11 ms. Under cProfile the encoder was 88% of the process's Python time. So encoding was the main cost, as PR #34 inferred.
- Change: the poll route builds the same plain dict and returns it as a `JSONResponse`, rendered in the threadpool. FastAPI no longer runs `jsonable_encoder` on it on the event loop thread. A poll now costs 0.259 ms (3.9 times less).
- Same body: the SHA-256 of the poll replies of all 300 test parties is identical before and after (`3c1645555271...`), and a new test compares the reply byte for byte with FastAPI's default encoding of the same dict.
- Breaking point: before, healthy at 300 and collapsed at 325 (same as PR #34). After, healthy through 400 parties (poll p95 3.3 ms) and collapsed at 500.
- `MAX_PARTIES` goes from 500 to 400: 80% of 500, the first step that collapsed, and the highest step measured healthy.

## Machine and method

- Apple M4 Pro laptop, 14 cores, 24 GB, macOS, local SSD, Python 3.12.14. Other work was running on it (load average 6 to 10).
- Harness and step rules as in the [first report](load-stress-2026-11-28.md): one gunicorn worker (the Procfile command with `load.server`), mock LLM (0.4 s, no network, no keys), 8 devices per party polling every 3 s, guests voting and adding, the host pressing Generate and changing track; fresh server per step, 15 s warmup, 60 s measured, 4 client processes. A step is degraded when the poll p95 passes 1 s, the save p95 passes 1 s, or a request fails; as in the per-party files report, a single keep-alive `read_error` is listed but not counted.
- The ramp server now lifts `MAX_PARTIES` (`load/server.py`), so a ramp can measure above the production cap.
- No production traffic was sent.

```bash
# from backend/, with pip install -r requirements.txt -r load/requirements.txt
python -m load.run_local ramp --parties 250,300,325 --beyond 1 --out /tmp/load/before.json             # on main
python -m load.profile_poll --source <state dir of the 300-party step>/rooms.d --polls 20000            # on main, then on this branch
python -m load.run_local ramp --parties 250,300,325,350,400,500,600,800,1000 --beyond 1 --out /tmp/load/after.json
```

The JSON outputs are not committed; the tables below are the record of those runs.

## Profile of one poll

`backend/load/profile_poll.py`, on the 300 parties the 300-party step on `main` left behind (median queue 67 tracks, 19.9 KB reply), 20,000 polls. "Server" is a real uvicorn server (httptools, as production) in the profiling process, kept saturated by a client in a separate process, so its wall time per poll is what one poll costs the process.

| | Before (`main`) | After |
|---|---|---|
| Route function (under `STATE_LOCK`), median | 0.036 ms | 0.138 ms (now includes the render) |
| `jsonable_encoder` on the event loop thread, median | 0.728 ms | not run |
| JSON render, median | 0.105 ms | inside the route |
| Full ASGI call, no network, median | 0.978 ms | 0.228 ms |
| Server, polls per second, no profiler | 995 | 3,866 |
| Server, ms per poll | 1.005 | 0.259 |
| Share of Python time under cProfile: `jsonable_encoder` / render / route | 88% / 3% / 2% | 0% / 26% / 45% |
| SHA-256 of all 300 poll replies | `3c1645555271334e...` | `3c1645555271334e...` (same) |

cProfile adds a cost per function call, so it overstates the call-heavy encoder; the timings without it are the ones to use for milliseconds. At 3,866 polls per second the client process may be the limit, so the after figure is a lower bound.

## Ramp, before and after

Latencies in ms, 60-second windows.

| Parties | Build | Req/s | Poll p50 / p95 / p99 | Vote p95 | Errors | Save p95 | Loop lag p95 | Worker CPU mean | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| 250 | `main` | 706 | 3.4 / 10.3 / 36.3 | 21 | 0 | 13.0 | 2.9 | 403% | ok |
| 300 | `main` | 847 | 8.2 / 56.7 / 105.9 | 81 | 2 (`read_error`) | 23.9 | 13.1 | 476% | ok apart from keep-alive |
| 325 | `main` | 913 | 2,604 / 56,355 / 73,385 | 55,507 | 2,390 (mostly `connect_error`) | 25.4 | 17.1 | 304% | collapsed |
| 250 | after | 706 | 1.0 / 1.8 / 3.4 | 4.8 | 0 | 2.2 | 1.0 | 411% | ok |
| 300 | after | 847 | 1.1 / 2.6 / 6.3 | 6.1 | 0 | 2.7 | 1.0 | 441% | ok |
| 325 | after | 918 | 1.1 / 2.5 / 5.7 | 6.1 | 0 | 2.9 | 0.9 | 477% | ok |
| 350 | after | 989 | 1.1 / 2.8 / 6.5 | 6.7 | 0 | 3.1 | 0.9 | 491% | ok |
| 400 | after | 1,131 | 1.2 / 3.3 / 8.4 | 7.3 | 1 (`read_error`) | 3.2 | 0.9 | 547% | ok |
| 500 | after | 1,410 | 1.6 / 6,926 / 18,485 | 6,228 | 1 (`read_error`) | 3.9 | 0.9 | 613% | collapsed |

Every step set up all its parties, lost 0 votes and 0 adds (live and in the saved files), had 0 torn reads of a party file and 0 gunicorn worker timeouts, and the LLM bound held (no party called more than once per 30 s).

## What breaks at 500 (not diagnosed)

Not the same thing as before: the event loop lag p95 stayed at 0.9 ms, the threadpool never reached its 40-thread limit (20 at most), saves stayed fast (p95 3.9 ms) and only 1 request failed. Yet the poll p95 was 6.9 s, and the client's own send lag rose to 56 ms p95 (about 1 ms up to 400). Candidates are the GIL shared with the threadpool (polls now render there, and Generate's scikit-learn work runs there), the macOS listen queue (128) and the client machine itself, which ran all four traffic processes. Steps between 400 and 500 and above 500 were not run (time limit), so the exact knee is somewhere in 400 to 500.

## MAX_PARTIES

`MAX_PARTIES` is now 400 (`backend/app/config.py`), from 500. 400 is 80% of 500, the first step that collapsed, and it is the highest step measured healthy on this laptop. A party over the cap gets the existing 503 `Too many live parties, try again later` (`test_party_count_is_capped` checks the status, the message, and that no party was created). The cap is per instance and was measured on a fast laptop core: Railway's CPU was not measured, so set `MAX_PARTIES` lower there if its CPU is slower.

## Open

- Pin the knee between 400 and 500, and find what breaks at 500 (sample per-thread CPU, run the client from a second machine).
- Measure on Railway's CPU before relying on 400 there.
- The home page shows a generic "Failed" when create fails, so a guest does not see the 503's message (frontend, not changed here).
