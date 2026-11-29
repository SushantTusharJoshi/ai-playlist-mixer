# Card: restore on startup

Code: `RoomStore.load` in `backend/app/persistence.py`, called from `lifespan` in `backend/app/main.py`

## The question

"How do you restore state after a restart, and what if a file is bad?"

## How to catch it

Treat the saved files as untrusted input: read each party file on its own, validate it, and never let one bad file stop the app from starting or lose the other parties. State lives in one file per party, `rooms.d/<CODE>.json` next to `ROOM_STATE_PATH` (default `data/rooms.d/`).

## Flowchart

```mermaid
flowchart TD
    T["STEP: delete temp files a killed save left (both layouts)"] --> L
    L["LOOP: one file per party in rooms.d/"] --> C{"DECISION: unreadable?"}
    C -- yes --> Y["rename to .corrupt, skip it"]
    C -- no --> E{"DECISION: went idle while the app was down?"}
    E -- yes --> X["delete its file"]
    E -- no --> K["keep the party"]
    Y --> L
    X --> L
    K --> L
    L -- done --> O{"DECISION: old single rooms.json still there?"}
    O -- yes --> M["split it into party files, then rename it to rooms.json.bak"]
    O -- no --> R
    M --> R["RETURN: live parties for PARTIES"]
```

## Slips (what changed)

- First build: one `rooms.json` with every party, parsed whole.
- Load test 2026-11-28: a SIGKILL during a save left its half-written temp file (`.rooms.json.<random>.tmp`, 4 MB at 100 parties) next to the state file, and nothing ever removed it, so each crash mid-write leaked one on the volume. `load` now deletes the store's own temp files first. The state file itself was never damaged: the swap had not run. Test: `test_load_removes_temp_files_left_by_a_killed_writer`.
- Per-party files (PR #33): `load` reads `rooms.d/*.json`, and a one-time migration splits an old single file. The old file is renamed to `.bak` only after every party file is written; if one write fails it stays, and the next start migrates again. Measured on the laptop: splitting a 4.0 MB file of 100 parties takes 0.10 s and a 12.1 MB file of 300 parties 0.37 s, see [Migration time](../load/load-per-party-files-2026-11-28.md#migration-time-from-the-old-single-file).

## Interviewer questions

- "How did you test restart recovery?" One app instance builds a party, generates a queue, votes, adds a track and sets now playing; a brand-new Python process pointed at the same state returns the same queue (tracks, order, scores, votes), members and now playing. Another test restores all 30 parties of a busy app as they were.
- "Do keys still work after a restart?" Yes: host and guest keys are saved, and a test votes with a restored guest key.
- "Why rename a corrupt file instead of deleting it?" So the data can still be inspected or recovered by hand. A bad party file costs only that party.
- "Why is deleting temp files at startup safe?" One instance writes the files, and at startup it has not saved yet, so any temp file belongs to a writer that died before its swap. Only names matching the store's own patterns are touched (`.<name>.*.tmp` next to the old file, `.*.json.*.tmp` in `rooms.d/`).
- "What if the upgrade crashes halfway through the migration?" The old file is still there, so the next start migrates again; it wins over the party files, which only that interrupted migration can have written. Test: `test_interrupted_migration_keeps_the_old_file_and_runs_again`.

## Twists

- Schema versioning: `version` is stored in each party file (2; the single file was 1); add a migration step when the model changes.
- Load lazily per party on first request instead of all at startup.
