# Card: atomic save

Code: `RoomStore.save` in `backend/app/persistence.py`

## The question

"What happens if the server dies halfway through writing the file?"

## How to catch it

Never write over the only good copy. Write the new version next to it, flush it to disk, then swap it in with one rename. On POSIX, `os.replace` within one directory is atomic: a reader sees the whole old file or the whole new one. Keep each party in its own file (`rooms.d/<CODE>.json` next to `ROOM_STATE_PATH`), so a change rewrites only its own party and saves for different parties do not wait for each other.

## Flowchart

```mermaid
flowchart TD
    A["STEP: drop parties idle past the TTL"] --> B{"DECISION: take this party's write lock (one writer per party)"}
    B --> C["STEP: snapshot this party under the state lock, tokens left out"]
    C --> D["STEP: write a temp file in the same directory and fsync it"]
    D --> E["STEP: atomic swap: os.replace temp over rooms.d/CODE.json"]
    E --> G["STEP: delete the files of parties that expired"]
    G --> F["RETURN: true; on OSError log and return false, app keeps running"]
```

## Slips (what changed)

- First build: every restart or redeploy wiped every party. Persistence added; `Procfile` went from 2 workers to 1, since state lives in one process.
- Per-party files (PR #33): the first build kept every party in one `rooms.json` behind one write lock, so each change rewrote every party. At 100 parties a save took 4,177 ms at p95, the writer was busy 99% of the time, saves took the threadpool that polls need, and the app collapsed. With one file and one lock per party, save p95 is 11 ms and the writer is busy 4.5% at 100 parties ([report](../load/load-per-party-files-2026-11-28.md)).
- Activity stamps moved inside the state lock: `play`, `next` and `prev` stamp `last_active_at` at the first lookup (before the source search) and again with the track change, so an expiry run by another party's save cannot drop the party mid-request. Tests: `test_expiry_right_after_a_track_change_keeps_the_change`, `test_expiry_during_the_source_search_keeps_the_party`.

## Interviewer questions

- "Why the same directory?" A rename across file systems is a copy, not atomic. Railway's volume is one file system.
- "Why hold the party's write lock across the snapshot?" Otherwise save A could snapshot, save B snapshot later and write first, then A overwrite B with older data.
- "Why one lock per party and not one for the store?" A change in party X never touches party Y's file, so there is nothing to order between them. One global lock made 100 parties queue behind each other.
- "Why not save tokens?" A file on disk is a second place to leak them; the host reconnects Spotify after a restart instead.
- "How do you know it works?" Tests make `os.replace` and `fsync` fail mid-save and check the old file is intact with no temp files left; 16 parallel saves of one party never overlap and the newest lands last; saves of two parties run at the same time (fails with a global lock); a save writes only its own party.

## Twists

- Debounce: mark dirty and save at most once a second.
- Write-ahead log of changes instead of whole snapshots.
- Move to SQLite (one file, real transactions, row per party) if parties grow past what one directory of files handles.
