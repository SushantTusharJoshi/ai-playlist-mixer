# Load test: 10 people per party, polls every 1.5 s, 2026-12-02

The owner's decision of 2026-12-02 is "10 people, 1.5 s polls": a party holds 9 guests plus the host (`MAX_GUESTS = 9`, the host's device is not a member), and the guest and host pages poll every 1.5 s (`POLL_INTERVAL_MS` in `frontend/lib/room.ts`). Each party now sends 10 / 1.5 = 6.7 polls a second instead of 8 / 3 = 2.7, so the [2026-11-29 result](load-poll-encoding-2026-11-29.md) (healthy through 400 parties) no longer holds. This run measures it again the same way.

## Summary

- Healthy through 225 parties (2,250 devices, 1,545 requests/s, poll p95 4.1 ms, vote p95 7.2 ms). That was in run 1, the busy one, after its 175 step had collapsed: 200 and 225 were healthy in the same run as the machine's other load eased. Collapsed at 250 in run 2 (poll p95 311 s, 15,971 errors in 60 s). The knee is between 225 and 250.
- The 175 step of run 1 also collapsed (poll p95 86 s, 3,330 errors) while other jobs loaded the laptop (load average about 21 at the start). It looks like the load client running out of CPU: its own send lag was 1.78 s p95, against about 1 ms in every healthy step. The same 175 step run again 9 minutes later was healthy (poll p95 2.1 ms, 0 errors).
- `MAX_PARTIES` goes from 400 to 140: 80% of 175, the lowest load that collapsed in any run. That is deliberately conservative, since the 175 collapse looks like the client and not the server. In the review of PR #40 a local re-run had 140 and 225 parties healthy (960 and 1,545 requests/s, poll p95 1.8 and 2.0 ms, 0 errors). 140 stays; the owner can raise it after a quiet re-run.
- No acknowledged vote was lost (0 mismatches in the saved files in every step), the LLM bound held (shortest gap between two calls for one party 30.8 s, 0 cache bypasses), and there were 0 torn reads of a party file and 0 gunicorn worker timeouts. One acknowledged add was missing from the queue at the end of one step (see Data checks).

## Machine and method

- Apple M4 Pro laptop, 14 cores, 24 GB, macOS, local SSD, Python 3.12.14, the same machine as the earlier reports. It had restarted 11 minutes before the first run, and other sessions' test jobs (pytest, Postgres) were running: load average 21 at the start of the first run, 14 at its end, 12 at the start of the second.
- Harness and step rules as in the [first report](load-stress-2026-11-28.md) and the [poll encoding report](load-poll-encoding-2026-11-29.md): one gunicorn worker (the Procfile command with `load.server`), mock LLM (0.4 s, no network, no keys), guests voting about once a minute and adding a track about every 5 minutes, the host pressing Generate about every 2 minutes and changing track about every 3 minutes; fresh server per step, 15 s warmup, 60 s measured, 4 client processes. A step is degraded when the poll p95 passes 1 s, the save p95 passes 1 s, or a request fails; as in the earlier reports, a single keep-alive `read_error` is listed but not counted.
- What changed in the harness: 9 guests plus the host per party (`GUESTS = 9` in `load/sim.py`, so 10 devices), every device polling every 1.5 s (`Rates.poll_interval` and `run_local._rates`). The device count in each step's output now follows `GUESTS`.
- No production traffic was sent.

```bash
# from backend/, with pip install -r requirements.txt -r load/requirements.txt
python -m load.run_local ramp --parties 100,150,175,200,225,250,300 --beyond 1 --out /tmp/load/ramp.json
python -m load.run_local ramp --parties 175,250,300,350,400 --beyond 1 --out /tmp/load/ramp2.json
```

The first run stopped after 225 (its second degraded step by the harness rule, though that step had only one keep-alive `read_error`). The second run was stopped by hand during the 300 step: 250 had already collapsed, and the time box for the measurement was used up. Wall time was 8 min 10 s for the first run and 16 min 34 s for the second (a collapsed step takes long to drain). The JSON outputs are not committed; the table below is the record of those runs.

## Ramp

Latencies in ms, 60-second windows. "Send lag" is the client's own delay in sending a poll on time; above a few ms it means the client processes were short of CPU too.

| Parties | Devices | Run | Req/s | Poll p50 / p95 / p99 | Vote p95 | Errors | Save p95 | Loop lag p95 | Worker CPU mean | Send lag p95 | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 100 | 1,000 | 1 | 687 | 1.0 / 1.6 / 2.6 | 3.6 | 0 | 1.7 | 1.0 | 196% | 1.1 | ok |
| 150 | 1,500 | 1 | 1,029 | 1.1 / 2.0 / 4.7 | 4.2 | 0 | 2.0 | 0.8 | 226% | 1.1 | ok |
| 175 | 1,750 | 1 | 1,170 | 5,883 / 85,701 / 106,584 | 81,835 | 3,330 (3,262 poll `connect_error`) | 10.9 | 3.8 | 143% | 1,781 | collapsed |
| 175 | 1,750 | 2 | 1,201 | 1.1 / 2.1 / 4.7 | 4.5 | 0 | 2.2 | 0.8 | 288% | 1.0 | ok |
| 200 | 2,000 | 1 | 1,373 | 1.2 / 2.5 / 6.7 | 5.5 | 0 | 2.4 | 0.7 | 268% | 1.0 | ok |
| 225 | 2,250 | 1 | 1,545 | 1.4 / 4.1 / 37.8 | 7.2 | 1 (`read_error`) | 3.0 | 0.8 | 263% | 1.2 | ok apart from keep-alive |
| 250 | 2,500 | 2 | 1,220 | 67,632 / 310,876 / 353,239 | 311,080 | 15,971 (11,705 poll timeouts, 4,317 poll `connect_error`) | 7.0 | 2.6 | 111% | 3,575 | collapsed |

Every step set up all its parties and kept all of them in the saved files. The threadpool reached its 40-thread limit only in the two collapsed steps (4.4% of the time); saves stayed fast in every step (p95 at most 10.9 ms).

## What breaks (not diagnosed)

Both collapses look alike, and like the one at 500 parties on 2026-11-29: the worker's CPU drops instead of rising (143% and 111%, against 263% to 288% in the healthy steps above 150), saves and the event loop stay fast, and the errors are client `connect_error`s and timeouts. The client's own send lag rises to seconds, so the client processes on the same machine were short of CPU as well. That fits the earlier candidates (the macOS listen queue of 128, the GIL shared with the threadpool, and the client sharing the machine) and adds one: other load on the machine. The 175 collapse in a busy minute and the healthy repeat show the knee moves with what else the CPU is doing.

## MAX_PARTIES

`MAX_PARTIES` is now 140 (`backend/app/config.py`), from 400. How it was chosen: the rule from the earlier reports is 80% of the first load that collapsed. Two loads collapsed here: 175 in run 1 (busy machine, client send lag 1.78 s, so most likely the client ran out of CPU) and 250 in run 2. Run 1 was healthy at 200 and 225 after its 175 collapse, so the knee is between 225 and 250. The cap still uses the lower collapse, on purpose: production shares its CPU too and Railway's CPU was not measured, so 80% of 175 is 140. This is deliberately conservative. In the review of PR #40 a local re-run had 140 and 225 parties healthy (960 and 1,545 requests/s, poll p95 1.8 and 2.0 ms, 0 errors). A party over the cap gets the existing 503 `Too many live parties, try again later` (`test_party_count_is_capped`). At 140 parties one instance carries 1,400 devices and about 960 requests/s, against 1,067 polls/s at the old cap of 400 parties of 8 devices every 3 s.

If the 175 collapse is treated as the client's, the same rule on 250 gives 200, and 200 was measured healthy. The owner can raise `MAX_PARTIES` to that after a quiet re-run confirms it.

## Data checks

- Votes: 0 mismatches between the client's tally and the saved files in every step (13,089 acknowledged votes across the 7 steps). The live check (the client's tally against the queue in a poll reply) reports mismatches in every step, healthy ones included, and all of them have the track missing from the reply. Generate keeps 20 to 30 tracks since #37, so a voted track can leave the queue while its vote count stays on the party; the live check compares only tracks still in the queue, so it counts those. Its numbers are not used here.
- Adds: every acknowledged add was in the saved queue except one in the second 175 step (1 of 392). Generate ranks hand-added tracks against their adder's turns and can leave one out, which would explain it; this was not proven for that track, because the harness keeps only the first 10 mismatch details and those were all votes.
- LLM: no party called the mock more than twice in a step, the shortest gap between two calls for one party was 30.8 s (so at most 120 an hour), and 0 calls were made for an unchanged room.
- 0 parse errors in 73,475 reads of party files during load, 0 save failures, 0 gunicorn worker timeouts, clean shutdown (exit 0) after every step.

## Open

- Re-run 175 to 250 on a quiet machine, and with the client on a second machine, to pin the knee and decide between 140 and 200.
- Measure on Railway's CPU before relying on 140 there.
- The harness's live vote check counts tracks that left the queue; it should check the party's vote counts (as the saved-file check does) or skip tracks that are not in the reply. Not changed here.
