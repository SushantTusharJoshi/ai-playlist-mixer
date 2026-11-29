# Load test: one state file per party, 2026-11-28

Before and after numbers for PR #33, which replaces the single room file with one file per party and a write lock per party. Same harness, traffic model and step rules as the [first load and stress test](load-stress-2026-11-28.md), which found the single state writer to be the bottleneck.

## Summary

- Breaking point: on `main`, 75 parties was the last clean step and 90 was degraded; at 100 the app collapsed (poll p95 at the 10 s client timeout, 9,260 errors in 60 s). With one file per party it stays healthy through 200 parties and breaks between 200 and 300.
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

## Open

- What breaks between 200 and 300 parties is not yet known. The traffic generator's own send lag rose at 400 parties, so above that the client also saturates and a finer step needs more client capacity.
- Migration time on a real 100-party `rooms.json` was not measured.
- A poll is not saved on its own. After a crash, a party that only polled since its last change is judged for expiry by the time of that change (before, any party's save also stored every party's poll time). A clean shutdown saves every party.
