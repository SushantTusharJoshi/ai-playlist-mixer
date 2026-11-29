# Load and stress test, 2026-11-28

How many parties one backend instance carries before the 3-second update loop degrades, what breaks first, whether it recovers, and a small capped check against production.

## Summary

- Breaking point: about 100 live parties (800 devices, 282 requests/s) on one worker. 75 parties is the last fully clean step. At 90 to 100 parties polls stay fast (p95 63 to 78 ms) but the state writer is 73 to 86% busy and votes wait up to 1.1 s; at 110 parties the app collapses (poll p95 at the 10 s client timeout, 6,891 errors in 60 s).
- Bottleneck: persistence. Every vote, add or track change rewrites the whole room file (all parties) with fsync, one writer at a time. Save demand grows with parties and each save grows with parties, so the writer saturates at P near 110. Waiting saves each hold a threadpool thread; once all 40 are waiting, the poll route (also a threadpool route) cannot run and every device times out.
- Data held under all of it: 6,768 acknowledged votes and 1,420 adds across 19 runs, 0 lost (checked live and in the saved file), 1,133 reads of the state file during load with 0 torn reads, and a SIGKILL under 100-party load restored all 100 parties with every acknowledged vote.
- One real defect, fixed in this PR: a SIGKILL during a save leaves its temp file (`.rooms.json.<random>.tmp`, 4 MB at 100 parties) next to the state file, and nothing ever removed it. `RoomStore.load` now deletes the store's own temp files at startup; two regression tests.
- LLM cost bound held everywhere: 2,269 mock calls, the shortest gap between two calls for one party was 30.6 s (so at most 120 per hour), 0 calls for an unchanged room. A host pressing Generate every 3 s in 25 parties for 137 s made 1,150 presses and 120 calls.
- Production, capped (2 parties x 8 devices, 5 minutes, no Generate): 1,622 requests, 0 errors, poll p50 94 ms, p95 114 ms, p99 202 ms from the test machine (network round trip about 120 ms), never near the auto-stop limits.

## Method

Harness in `backend/load/` (not imported by the app, not run in CI; `pytest` only collects `backend/tests`).

| File | What it does |
|---|---|
| `load/server.py` | The real app with four additions: a counting mock LLM provider (all provider keys, Spotify and YouTube settings blanked), a `RoomStore` subclass that times each save (lock wait, snapshot, total, bytes), a wrapper that logs every summary decision per party with its prompt key (so a call for an unchanged room shows up as a cache bypass), and `GET /__load/stats`. A sampler records event loop lag and busy threadpool threads every 100 ms. |
| `load/sim.py` | Traffic model shared by both runs (below). Tallies every acknowledged vote and add on the client and checks them against the server afterwards. |
| `load/run_local.py` | Local runs: `ramp`, `recovery`, `crash`, `bound`. Starts the server, drives traffic from separate processes, samples worker CPU and memory, re-reads the state file every second, and checks the saved file after shutdown. |
| `load/prod.py` | The capped production run. The caps are constants, not flags. |

Traffic per party, modelled on the pages:

- 8 devices (host plus 7 guests, the `MAX_DEVICES` cap) each poll `GET /party/{code}/poll` every 3 s on a timer, starting at a random offset, without waiting for the previous reply (the pages use `setInterval`), so a slow server shows up as latency instead of fewer requests.
- Each guest votes on a track in the top 10 it last saw, on average once a minute (Poisson), one request at a time, never repeating its own choice; adds a track about every 5 minutes.
- Host (local only): Generate about every 2 minutes (mock LLM, 0.4 s latency like a real call) and a track change about every 3 minutes (`/next`, then a `/playback` report, as the player does).
- Resulting load per party: 2.7 polls/s and about 0.15 state changes/s (saves).

A step runs 15 s of warmup and 60 s of measurement after all parties are set up; only requests sent in the measurement window count. A step is degraded when the poll p95 passes 1 s, any request fails, or the save p95 (lock wait included) passes 1 s. The client timeout is 10 s.

Commands (from `backend/`, with `pip install -r requirements.txt -r load/requirements.txt`):

```bash
python -m load.run_local ramp --parties 1,5,10,25,50,75,100,150,200 --beyond 2 --out /tmp/load/ramp.json
python -m load.run_local ramp --parties 90,100,110 --beyond 3 --out /tmp/load/refine.json
python -m load.run_local bound --parties 25 --generate-every 3 --measure 120 --out /tmp/load/bound.json
python -m load.run_local crash --parties 100 --out /tmp/load/crash.json
python -m load.run_local recovery --high 150 --low 25 --ttl 300 --out /tmp/load/recovery.json
python -m load.prod --out /tmp/load/prod.json
```

The JSON outputs went to `/tmp/load/` and are not committed, so the numbers below are the record of those runs; re-run the commands to check them.

## Environments and their limits

| | Local | Production |
|---|---|---|
| Host | Apple silicon laptop, 14 cores, 24 GB, macOS, local SSD | Railway container, CPU and memory limits not visible from outside, state file on a Railway volume |
| Server | `gunicorn load.server:app -w 1 -k uvicorn.workers.UvicornWorker` (the Procfile command, with the instrumented module), bound to 127.0.0.1, `ROOM_STATE_PATH` in a fresh temp directory per run | `backend/Procfile` |
| LLM | counting mock, no network | never called: Generate was not sent (`/health` reports `ai: true`, but that only means the summary agent loaded; it is true with no provider keys too) |
| Client | 4 traffic processes on the same machine, one shared connection pool each | 16 separate HTTP clients (one per device), over the internet |

Limits to keep in mind:

- The local numbers are for a fast core and a local SSD. On a slower vCPU or a network volume where fsync costs more, each save is slower and the knee moves down. With the cost model below, a save that is twice as slow puts the knee near 77 parties instead of 109. Production was not pushed to find its own knee (owner cap).
- The traffic generator was never the bottleneck: its own send lag stayed at p95 1.1 to 1.5 ms in every step, and each traffic process used under 10% of a core.
- Past the knee, most failures are `connect_error`: the listen queue was full. Sampling `netstat -Lan` during a 150-party run showed it pinned at 128/128, the macOS cap (`kern.ipc.somaxconn`), with 1,880 connections open. On Linux gunicorn's backlog is 2048, so the same overload there shows up as timeouts rather than refused connections. Either way the cause is the stalled worker, not the network.
- `read_error` at 90 to 100 parties is a keep-alive race: gunicorn closes idle connections after 2 s (its default `--keep-alive`), shorter than the 3 s poll, so a poll sometimes goes out on a connection the server is closing. With `--keep-alive 5` the 100-party run had 0 such errors (default: 4 and 1 in two runs). Browsers retry that case for a GET; a strict client like this one does not.
- CPU above 100% is real: the worker runs on one event loop, but fsync, file writes and scikit-learn's clustering inside Generate (which uses every core) run outside the GIL.

## Results: local ramp

60-second windows, fresh server per step. Latencies in ms. "Writer busy" is the share of wall time the single state writer spent saving.

| Parties | Devices | Req/s | Poll p50 | Poll p95 | Poll p99 | Vote p95 | Errors | Saves/s | Save p95 (lock wait p95) | Snapshot p95 | Writer busy | Threads busy (max of 40) | Loop lag p95 | CPU mean | RSS max | State file |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 8 | 2.9 | 2.9 | 7.8 | 8.4 | 11.1 | 0 | 0.2 | 3.8 (0.0) | 1.4 | 0.1% | 1 | 1.4 | 5% | 171 MB | 0.04 MB |
| 5 | 40 | 14.1 | 4.4 | 8.1 | 9.2 | 16.9 | 0 | 0.7 | 7.9 (0.0) | 5.4 | 0.5% | 1 | 1.7 | 14% | 173 MB | 0.22 MB |
| 10 | 80 | 28.0 | 3.6 | 7.7 | 9.5 | 22.1 | 0 | 1.4 | 11.8 (0.0) | 9.3 | 1% | 1 | 1.7 | 26% | 174 MB | 0.43 MB |
| 25 | 200 | 70.1 | 2.7 | 7.6 | 18.3 | 43.2 | 0 | 3.5 | 35.6 (0.9) | 30.4 | 6% | 3 | 2.0 | 56% | 177 MB | 1.0 MB |
| 50 | 400 | 140.5 | 2.1 | 18.6 | 35.5 | 67.1 | 0 | 7.1 | 48.0 (4.5) | 40.4 | 19% | 8 | 12.1 | 119% | 194 MB | 2.0 MB |
| 75 | 600 | 211.7 | 2.9 | 39.1 | 51.5 | 131.4 | 0 | 11.7 | 94.0 (57.9) | 49.3 | 45% | 14 | 25.5 | 193% | 343 MB | 3.0 MB |
| 90 | 720 | 254.4 | 20.1 | 62.8 | 112.8 | 384.5 | 2 read_error | 14.3 | 330.1 (269.1) | 58.5 | 73% | 30 | 42.8 | 230% | 384 MB | 3.6 MB |
| 100 | 800 | 281.7 | 30.5 | 76.7 | 107.1 | 931.8 | 4 read_error | 15.1 | 882.4 (816.0) | 61.2 | 85% | 34 | 38.8 | 252% | 337 MB | 4.0 MB |
| 100 (repeat) | 800 | 281.7 | 32.0 | 78.2 | 122.6 | 1,120.7 | 1 read_error | 14.9 | 1,046.0 (990.4) | 63.7 | 86% | 39 | 42.9 | 255% | 333 MB | 4.0 MB |
| 100 (keep-alive 5 s) | 800 | 281.9 | 57.6 | 903.7 | 1,145.5 | 3,079.7 | 0 | 14.6 | 2,219.8 (2,136.3) | 76.4 | 94% | 40 (21% of the time) | 57.0 | 245% | 339 MB | 4.0 MB |
| 110 | 880 | 310.0 | 3,648 | 10,002 | 10,003 | 10,003 | 6,891 (timeout 3,003, connect 3,861, read 25, 400: 2) | 11.9 | 3,077 (2,971) | 134.2 | 98% | 40 (100%) | 109.6 | 233% | 359 MB | 4.4 MB |
| 150 | 1,200 | 422.6 | 1.0 | 10,002 | 10,003 | 10,003 | 21,230 (connect 15,977, timeout 5,183, read 69, 400: 1) | 8.7 | 4,121 (4,017) | 144.7 | 99% | 40 (100%) | 122.1 | 188% | 626 MB | 6.0 MB |
| 200 | 1,600 | 563.4 | 0.8 | 10,002 | 10,002 | 10,002 | 31,005 (connect 25,996, timeout 4,767, read 242) | 6.8 | 5,140 (4,984) | 165.5 | 99% | 40 (100%) | 125.3 | 169% | 751 MB | 7.9 MB |

Other routes at 100 parties (p95): add-track 802 ms, next 1,050 ms, playback 979 ms, Generate 1,191 ms. All of them are state changes and wait for the writer. Setup (create, 7 joins and one Generate per party) took 14 s for 100 parties.

The two `http_400` votes past the knee are the client's own doing: a vote timed out on the client but was applied later on the server, so the guest's next identical choice was a real duplicate. The harness marks such tracks as uncertain and leaves them out of the lost-vote check.

## Breaking point and bottleneck

Breaking point: about 100 parties per instance on this machine. Below it the loop is healthy; between 90 and 100 it works but sits on a knife edge (the keep-alive repeat at 100 drifted to a poll p95 of 904 ms with the same load); at 110 it falls over completely and does not come back while the load lasts.

What saturates is the state writer, and why it takes polls down with it:

1. Every mutating route runs `RoomStore.save(PARTIES)` before it replies. A save snapshots every party under `STATE_LOCK` (`model_dump` of about 40 KB per party), serializes the whole file, writes it and fsyncs it, under a write lock that allows one save at a time.
2. Measured cost: about 0.56 ms of writer time per party per save (56 ms per save at 100 parties). Demand: about 0.15 saves per party per second. Writer utilisation is therefore about 0.15 x P x 0.56 ms x P, which reaches 1 at P near 109. Measured: 45% at 75, 73% at 90, 85% at 100, 98% at 110.
3. Saves that wait for the write lock sit in FastAPI's threadpool (40 threads, anyio's default), because the mutating routes are sync functions. Near saturation the queue of waiting saves fills the threadpool.
4. `GET /poll` is also a sync route and needs a threadpool thread. When all 40 are waiting on the write lock, polls queue behind them, devices time out, and the listen backlog fills. The poll route itself is cheap (p50 2 to 3 ms until 75 parties).
5. Snapshots also hold `STATE_LOCK`, which every poll takes: 35 to 60 ms per save at 90 to 100 parties, about 15 times a second, which is where the poll p50 of 20 to 30 ms at that load comes from.

Not the bottleneck: the event loop (lag p95 under 45 ms before the knee), memory, the mock LLM, the client.

## Recovery

Load recovery, same server, 25 active parties then 150 (overload) then 25 again, with a 300 s idle TTL so the last phase could also be measured after expiry:

| Phase | Active parties | Parties in memory | Poll p50 / p95 | Vote p95 | Errors | Save p95 | Snapshot p95 | Writer busy | State file | RSS |
|---|---|---|---|---|---|---|---|---|---|---|
| Before | 25 | 25 | 1.9 / 3.1 | 32 | 0 | 29 | 27 | 4% | 1.0 MB | 180 MB |
| Overload | 150 | 175 | 0.9 / 10,002 | 10,003 | 22,680 | 4,728 | 156 | 99% | 7.0 MB | 686 MB |
| Right after | 25 | 200 | 5.4 / 134.6 | 627 | 4 read_error | 533 | 179 | 46% | 8.0 MB | 749 MB |
| After the idle TTL | 25 | 25 | 3.1 / 9.1 | 46 | 0 | 34 | 32 | 6% | 1.0 MB | 499 MB |

- The app recovers by itself once the load drops: no restart, no stuck threads, no worker timeout (0 gunicorn worker timeouts in every run), and every vote acknowledged during the overload was kept.
- It does not recover fully until the idle parties expire. The 175 parties that stopped polling still live in memory and in every save until `ROOM_IDLE_TTL_SECONDS` (6 hours by default), so 25 active parties paid for 200 on each save (save p95 533 ms instead of 29). After the TTL the first save dropped them and latency returned to the baseline.
- Memory is not handed back to the OS: RSS stayed at 499 MB after expiry (180 MB before). Normal for CPython; it is reused, not leaked, but it sets the container's memory floor after a busy night.

Crash recovery: 100 parties under load, both gunicorn processes SIGKILLed at 52 s (no shutdown hook, no final save), then a fresh server on the same file:

- Restart to healthy: 1.8 s, with 100 of 100 parties restored from a 4.0 MB file.
- 580 acknowledged votes and 118 acknowledged adds, all present in the restored file (441 tracks checked, 0 mismatches). A vote is only acknowledged after its save returns, so this is expected, and it held.
- Found: one orphan temp file `.rooms.json.18vokwnx.tmp` (4 MB), the save the kill interrupted. The state file was intact (the swap had not run), but nothing would ever delete the orphan, so each crash mid-write leaked one on the volume. Fixed: `RoomStore.load` deletes the store's own `.<name>.*.tmp` files at startup (safe: single instance, and nothing has saved yet). Tests: `test_load_removes_temp_files_left_by_a_killed_writer`, `test_load_cleans_temp_files_even_before_the_first_save` (both fail without the fix).

## Correctness under load

| Check | Result |
|---|---|
| Lost votes (client tally vs server, live) | 5,380 track counts checked across 19 runs, 0 mismatches |
| Lost votes and adds (client tally vs saved file after shutdown) | 4,824 track counts and every acknowledged add checked, 0 mismatches, 0 missing parties |
| Torn or corrupt state file | 1,133 full reads of the file while it was being rewritten under load, 0 parse failures |
| Clean shutdown | exit 0 in every run with a fresh server; the shutdown save completed |

## Summary cache and the 120-calls-per-hour bound

Counted at the provider (mock calls) and at the decision (`called`, `cached`, `cooldown`, `in_flight`), per party:

- Ramp steps (Generate about every 2 minutes per party): 1 to 2 calls per party per step, every gap between two calls for one party at least 30.6 s, mock calls equal to the agent's own call counter, and 0 cache bypasses (a `called` decision whose prompt key equalled the stored key).
- Busy host (`bound`): 25 parties, the host pressing Generate every 3 s for 137 s while guests voted and added: 1,150 presses gave 120 calls, 340 cache hits and 690 cooldown skips. Most calls for one party: 5 (bound for 137 s: 6). Shortest gap: 30.84 s, so no party can exceed 3600 / 30 = 120 calls an hour. Generate p95 was 421 ms with the 0.4 s mock.
- Under overload (110 to 200 parties) the bound still held: the cooldown is checked under the lock, and slow requests only make calls rarer.

## Production run (capped, owner approved)

Target `https://ai-playlist-mixer-production.up.railway.app`, started 2026-11-28 22:17:57 UTC.

- 2 parties, named `LOAD TEST 2026-11-28 owner-approved, party 1 of 2` and `... party 2 of 2` (codes `GXPI4W`, `SIQ829`), each with the host and 7 guests ("Load tester 1" to "Load tester 7") polling every 3 s.
- Each party got 2 test tracks ("Load test track 0" and "1", artist "Load Test") so there was something to vote on, and 5 votes.
- Never sent: Generate (the only route that can call the LLM), `/next`, `/play`, `/search`, Spotify routes.
- Auto-stop rules (more than 5% errors, or the p95 of the last 30 s over 5 s): not triggered. Hard cap 300 s including setup: reached.

| Route | Requests | Errors | p50 | p95 | p99 | Max |
|---|---|---|---|---|---|---|
| `GET /health` (before) | 5 | 0 | 122 | | | 325 |
| `POST /party/create` | 2 | 0 | 148 | | | 174 |
| `POST /party/{code}/join` | 14 | 0 | 122 | 243 | | 243 |
| `POST /party/{code}/add-track` | 4 | 0 | 100 | | | 189 |
| `GET /party/{code}/poll` | 1,585 | 0 | 93.6 | 113.9 | 201.9 | 1,152 |
| `POST /party/{code}/vote` | 10 | 0 | 161 | 1,150 | | 1,150 |
| `GET /party/{code}/poll` (final check) | 2 | 0 | 98 | | | 270 |
| Total | 1,622 | 0 | | | | |

Per minute, poll p95 was 138, 103, 108, 116 and 104 ms, with no drift. The round trip to `/health` from the test machine was about 120 ms, so the server's own share of a poll is small. The one slow vote (1.15 s, of 10) was a single sample. All 10 votes and 4 adds were on the server at the end (0 mismatches).

Clean-up: there is no delete route. The two parties stopped polling at 22:23 UTC and are dropped by the first save after the idle TTL (`ROOM_IDLE_TTL_SECONDS`, 6 hours by default), so from about 04:23 UTC on 2026-11-29. Until then they sit in the state file and count toward `MAX_PARTIES`.

## Recommendations

In order of effect. None of these is a correctness bug, so this PR only documents them.

1. Group commit for saves. Let one writer save for every change waiting at that moment, and have each waiting request return when the first save that started after its change completes. Acknowledged still means saved, but saves per second stop growing with parties, which removes the P-squared term. This alone moves the knee from about 100 parties to wherever one snapshot takes longer than the poll interval.
2. Keep waiting saves off the request threadpool. A save that is queued should not hold one of the 40 threads polls need: run saves on a dedicated single-thread executor, or make `poll` an async route that takes the lock briefly. Then an overloaded writer slows changes down but polls keep working. Raising the anyio thread limit only delays the same collapse.
3. Smaller snapshots. Cache each party's serialized JSON and re-dump only parties that changed (or move to one file or SQLite row per party), so a save no longer holds `STATE_LOCK` for 35 to 60 ms at 100 parties.
4. Admission control that matches the measured capacity. `MAX_PARTIES` is 500, five times what one instance carries. Until 1 to 3 land, set it near 75 (lower if Railway's CPU is slower than this machine) so party 76 gets a clean 503 instead of every party timing out.
5. Shorter idle TTL. Parties that stopped polling slow every save for 6 hours. One hour without a poll or change is plenty for a party app.
6. `--keep-alive 5` in the Procfile. Longer than the 3 s poll interval, so a poll does not race the server closing an idle connection (4 and 1 errors at 100 parties went to 0). In production Railway's proxy sits in front, so this affects the proxy-to-app hop.
7. Watch memory. RSS reached 751 MB at 200 parties and stayed near 500 MB after they expired; check the Railway memory limit against that.
8. Re-run `python -m load.run_local ramp` after changing persistence or adding a mutating route; the knee moves with save cost.
