# Load test: one state file per party, 2026-11-28

Before and after numbers for PR #33, which replaces the single room file with one file per party and a write lock per party. Same harness, traffic model and step rules as the [first load and stress test](load-stress-2026-11-28.md), which found the single state writer to be the bottleneck.

## Summary

- Breaking point: on `main`, 75 parties was the last clean step and 90 was degraded; at 100 the app collapsed (poll p95 at the 10 s client timeout, 9,260 errors in 60 s). With one file per party it stays healthy through 200 parties and broke at 300 on the busy laptop; a follow-up on a quieter laptop (2026-11-29) was healthy through 300 and collapsed at 325. What breaks there is the single event loop's throughput, mostly spent encoding poll replies, not the state files ([details](#between-200-and-300-parties-what-breaks-first)).
- At 100 parties: poll p95 20 ms and vote p95 30 ms, against timeouts on `main`. Save p95 11 ms (was 4,177 ms); the writer was busy 4.5% of the time (was 99%).
- No lost data: 0 lost votes and 0 lost adds in every recorded step, before and after.
- Restart after SIGKILL under 100-party load: 1.99 s to healthy (`main`: 2.41 s), 100 of 100 parties restored, 0 lost acknowledged votes or adds, no temp files left behind.

## What changed

- `RoomStore.save(parties, code)` writes only the party that changed, to `<ROOM_STATE_PATH without suffix>.d/<CODE>.json`, with the same atomic write as before (temp file in the same folder, fsync, `os.replace`). A save no longer grows with the number of parties.
- One write lock per party instead of one for the whole store: saves for different parties run in parallel, two saves of the same party never overlap.
- Shutdown saves every party (`save_all`). Startup reads every party file and migrates an old single file once.

## Method

- Harness: `backend/load/` as described in the first report. On this branch it reads the per-party files for the torn-read, lost-vote and crash checks, and times the per-party lock wait. The `main` steps ran with the harness on `main`.
- Traffic per party: 8 devices polling every 3 s, guests voting about once a minute and adding a track about every 5 minutes, the host pressing Generate about every 2 minutes (mock LLM, 0.4 s) and changing track about every 3 minutes.
- A step: fresh server, 15 s warmup, 60 s measured. Degraded when the poll p95 passes 1 s, the save p95 (lock wait included) passes 1 s, or a request fails. One exception in the verdicts below: a single keep-alive `read_error` (gunicorn closes idle connections after 2 s, before the next 3 s poll; explained in the first report) is listed but not counted as a failure.
- Server: `gunicorn load.server:app -w 1 -k uvicorn.workers.UvicornWorker`, one worker, mock LLM, local SSD.

To repeat the steps (from `backend/`, with `pip install -r requirements.txt -r load/requirements.txt`), run these once on a `main` checkout and once on this branch:

```bash
python -m load.run_local ramp --parties 75,100 --beyond 2 --out /tmp/load/ramp-75-100.json
python -m load.run_local ramp --parties 110,150,200,300 --beyond 1 --out /tmp/load/ramp-high.json
python -m load.run_local crash --parties 100 --out /tmp/load/crash.json
```

The JSON outputs of the original runs are not committed; the tables below are the record of those runs.

## Environment and its limits

- The laptop (Apple silicon, 14 cores) was shared with other workloads during the runs, at a load average of 9 to 17. To keep the comparison fair, `main` and branch steps were interleaved rather than run as two blocks. Absolute numbers are noisier than in the first report; the 110-party step being slower than 150 and 200 is most likely that noise.
- `main` degraded at 90 parties here, where the first report (on a quiet machine) still had it working at 90 to 100. The figures of the 90-party step on `main` were not kept.

## Results

Latencies in ms, 60-second windows.

| Parties | Build | Poll p95 | Vote p95 | Errors | Lost votes / adds | Verdict |
|---|---|---|---|---|---|---|
| 75 | `main` | 56 | 194 | 4 (keep-alive `read_error`) | 0 / 0 | ok apart from keep-alive |
| 75 | per-party files | 15 | 19 | 0 | 0 / 0 | ok |
| 90 | `main` | | | | | degraded |
| 100 | `main` | 10,005 | 10,008 | 9,260 | 0 / 0 | collapsed |
| 100 | per-party files | 20 | 30 | 1 (keep-alive `read_error`) | 0 / 0 | ok |
| 110 | per-party files | 128 | 172 | 1 (keep-alive `read_error`) | 0 / 0 | ok |
| 150 | per-party files | 57 | 69 | 1 (keep-alive `read_error`) | 0 / 0 | ok |
| 200 | per-party files | 49 | 52 | 1 (keep-alive `read_error`) | 0 / 0 | ok |
| 300 | per-party files | 8,744 | 9,714 | 2,135 | 0 / 0 | collapsed |

State writer at 100 parties:

| | `main` | per-party files |
|---|---|---|
| Save p95 (lock wait included) | 4,177 ms | 11 ms |
| Writer busy (write time, lock wait excluded, summed over saves, as a share of wall time) | 99% | 4.5% |

## Crash recovery

100 parties under load, the server SIGKILLed (no shutdown hook, no final save), then a fresh server on the same state:

| | `main` | per-party files |
|---|---|---|
| Restart to healthy | 2.41 s | 1.99 s |
| Parties restored | not recorded | 100 of 100 |
| Acknowledged votes or adds lost | not recorded | 0 |
| Temp files left | not recorded | 0 |

## Migration time from the old single file

Added 2026-11-29. The first start of this build splits an old `rooms.json` into party files (one atomic write with fsync per party), then renames the old file to `rooms.json.bak`.

Method: `python -m load.migration` (`backend/load/migration.py`). It takes the 180 party files a 200-party ramp step left behind (8 devices each, a generated queue, about 75 s of votes, adds and track changes: 40 KB median per party, the same 4 MB per 100 parties the first report saw in the single file), writes them into an old-format file (version 1) with new codes, and times `RoomStore.load()` on a fresh copy 5 times. It also starts the app like production (one gunicorn worker) on an old file and again on the migrated files, and checks that every party was restored.

```bash
python -m load.migration --source <state dir of a ramp step>/rooms.d --parties 100,300 --repeat 5
```

| Parties | Old file | Migration (`RoomStore.load`), median / max of 5 | Load of the migrated files, median | App start to healthy, old file / party files |
|---|---|---|---|---|
| 100 | 4.0 MB | 0.10 s / 0.11 s | 0.05 s | 0.98 s / 0.90 s |
| 300 | 12.1 MB | 0.37 s / 0.42 s | 0.16 s | 1.44 s / 1.08 s |

- The migration is a one-off cost of well under a second at both sizes, and it grows about linearly (1.0 to 1.2 ms per party). The deploy health check waits up to 10 minutes.
- Limit: macOS `fsync` does not force the drive's write cache (that needs `F_FULLFSYNC`), so on Linux, and more so on a network volume such as Railway's, each of the per-party fsyncs costs more. This was not measured on Railway. If one fsync took 10 ms there, 300 parties would add about 3 s to the first start, still far inside the health check window.

## Between 200 and 300 parties: what breaks first

Added 2026-11-29. Same harness and step rules, one worker, mock LLM, 4 client processes (the default). The laptop was quieter than for the runs above (load average 5 to 8 against 9 to 17).

| Parties | Req/s | Poll p50 / p95 | Vote p95 | Errors | Save p95 | Writer busy | Loop lag p95 | Threads busy, max of 40 | Generator send lag p95 | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| 200 | 564 | 2.4 / 5.9 | 13 | 0 | 8.5 | 10% | 1.4 | 8 | 1.1 | ok |
| 225 | 635 | 2.6 / 6.6 | 17 | 0 | 10.2 | 14% | 1.6 | 6 | 1.1 | ok |
| 250 | 706 | 3.0 / 8.0 | 18 | 0 | 11.6 | 18% | 2.3 | 15 | 1.1 | ok |
| 275 | 776 | 3.7 / 10.3 | 24 | 0 | 14.3 | 25% | 3.1 | 11 | 1.1 | ok |
| 300 | 847 | 7.0 / 25.6 | 45 | 0 | 20.1 | 46% | 6.8 | 28 | 0.9 | ok |
| 325 | 906 | 1,850 / 53,848 | 52,463 | 2,632 (`connect_error` 2,612, `read_error` 20) | 23.5 | 30% | 14.4 | 40 (0.9% of the time) | 801 | collapsed |
| 325, `--keep-alive 5` | 910 | 21,517 / 75,018 | | 1,100 (all `connect_error`) | 34.8 | | 18.1 | 40 (6.9% of the time) | 1,166 | collapsed |

Every step set up all its parties, lost 0 votes and 0 adds (live and in the saved files), had 0 torn reads of a party file and 0 gunicorn worker timeouts. In this run 300 parties was healthy, where the run above on the busier laptop collapsed at 300; the knee sits close to 300 and moves with the CPU left over on the machine.

Note on the client: a first attempt with 8 client processes lost 10% of the parties during setup (`create` got `read_error` and `connect_error`), because 8 x 20 concurrent setups open about 160 connections at once and the macOS listen queue holds 128. Those steps were thrown away; the table uses 4 processes (80 at once), as every earlier report did.

### What breaks first: one event loop's throughput, spent mostly on encoding poll replies

- Not the state files. Save p95 stays at 20 to 35 ms through the collapse, the per-party lock wait is near 0, and the threadpool reaches its 40-thread limit for under 7% of the time. The bottleneck PR #33 removed has not come back.
- Not keep-alive churn. With `--keep-alive 5` (longer than the 3 s poll) 325 parties collapses the same way.
- Throughput. Offered load grows by about 2.8 requests/s per party. Latency stays flat to 275 parties (776 req/s), poll p95 more than doubles at 300 (847 req/s), and at 325 (906 req/s) requests queue faster than they are served: poll p50 goes from 7 ms to 1.9 s, the listen queue fills (`connect_error`), and the clients fall behind too (send lag 801 ms, against about 1 ms up to 300; the harness treats more than 250 ms as a degraded client). So one worker serves somewhere between 850 and 900 requests/s, and 325 parties ask for more.
- Where that time goes. Polls are 94% of the requests. Timing the poll route in-process on the 300 parties the 300-party step left behind (20,000 polls, median queue 67 tracks, 19.7 KB reply): the handler under `STATE_LOCK` takes 0.03 ms, FastAPI's `jsonable_encoder` 0.75 ms and the JSON render 0.11 ms, about 0.9 ms per poll. With no `response_model`, FastAPI 0.115.6 runs `jsonable_encoder` on the event loop thread, the one thread that also accepts connections, parses HTTP and hands requests to the threadpool. At 300 parties (800 polls/s) encoding alone is about 0.72 s of that thread's time per second. Per-thread CPU was not sampled, so the share of the remaining time (HTTP parsing, routing, threadpool hand-off) is inferred, not measured. The worker's total CPU (360 to 525%) is mostly fsync threads and scikit-learn inside Generate, which run outside the GIL.

### Recommendation (not implemented here)

Update 2026-11-29: 1 and 2 are done, measured in [poll encoding](load-poll-encoding-2026-11-29.md). A poll now costs 0.26 ms instead of 1.0 ms, one instance stays healthy through 400 parties and collapsed at 500, and `MAX_PARTIES` is 400.

1. Encode each poll reply once, cheaply. The poll body is already plain JSON types, so returning a `JSONResponse` of it skips `jsonable_encoder`: 0.11 ms instead of about 0.86 ms per poll in the measurement above. Going further, cache the encoded body per party until the party changes: 8 devices poll the same party, so most polls would reuse the bytes. Both are small changes in `poll`; re-run the ramp from 300 upward afterwards to find the new knee.
2. Admission control at the measured capacity. `MAX_PARTIES` is 500; on this laptop one instance carries about 300, and Railway's CPU is likely slower. Until 1 lands and is measured there, a cap near 250 gives party 251 a clean 503 instead of slowing every party.
3. Past one event loop, more workers or instances need state outside the process (the single-instance limit in the README); that is a larger change and only worth it after 1.

## Open

- What breaks between 200 and 300 parties, and the migration time: answered above (2026-11-29).
- The 2026-11-29 knee was found on the laptop only; Railway's CPU and volume were not measured.
- A poll is not saved on its own. After a crash, a party that only polled since its last change is judged for expiry by the time of that change (before, any party's save also stored every party's poll time). A clean shutdown saves every party.
