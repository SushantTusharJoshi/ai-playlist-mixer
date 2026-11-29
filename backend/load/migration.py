"""Time the one-time migration from the old single room file to one file per party.

Run from backend/ after a load step has left party files behind (they hold the queue, votes and adds
of real harness traffic):

    python -m load.migration --source /tmp/load/pm-load-ramp200-xxxx/rooms.d --parties 100,300

For each size it copies the source parties (new codes when it needs more than the source has) into an
old-format file (version 1, every party in one JSON object), then:
- times RoomStore.load() in this process, which splits the file, fsyncs each party file and renames
  the old file to .bak (fresh copy of the old file for every repeat);
- times a second load of the migrated state, for comparison;
- starts the app the way production does (load.run_local.Server, one gunicorn worker) on a fresh old
  file and on already-migrated files, and records the time to a healthy /health.
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import tempfile
import time
from pathlib import Path

from app.config import settings
from app.persistence import RoomStore

from .run_local import Server


def _old_file_text(source: Path, n: int) -> str:
    parties = [json.loads(f.read_text())["party"] for f in sorted(source.glob("*.json"))]
    if not parties:
        raise SystemExit(f"no party files in {source}")
    now = time.time()
    rooms = {}
    for i in range(n):
        p = dict(parties[i % len(parties)])
        p["code"] = f"M{i:05d}"
        p["last_active_at"] = now  # live, so none is dropped as idle
        rooms[p["code"]] = p
    return json.dumps({"version": 1, "saved_at": now, "parties": rooms})


def _time_load(state: Path) -> float:
    t = time.perf_counter()
    RoomStore(state, settings.room_idle_ttl_seconds).load()
    return time.perf_counter() - t


def measure(source: Path, n: int, repeat: int, tmp_root: str | None) -> dict:
    text = _old_file_text(source, n)
    migrate, reload = [], []
    for _ in range(repeat):
        d = Path(tempfile.mkdtemp(dir=tmp_root, prefix=f"pm-migrate-{n}-"))
        state = d / "rooms.json"
        state.write_text(text)
        migrate.append(_time_load(state))
        files = list(state.with_suffix(".d").glob("*.json"))
        assert len(files) == n and state.with_suffix(".json.bak").exists() and not state.exists()
        reload.append(_time_load(state))
        shutil.rmtree(d)

    d = Path(tempfile.mkdtemp(dir=tmp_root, prefix=f"pm-migrate-app-{n}-"))
    (d / "rooms.json").write_text(text)
    app_start = {}
    for label in ("old single file", "party files"):
        server = Server(d)
        app_start[label] = round(server.start(), 2)
        restored = server.stats()["parties"]
        server.stop()
        assert restored == n, (label, restored)
    shutil.rmtree(d)
    return {"parties": n, "old_file_bytes": len(text.encode()), "repeat": repeat,
            "migrate_s": {"median": round(statistics.median(migrate), 3), "max": round(max(migrate), 3)},
            "load_migrated_s": {"median": round(statistics.median(reload), 3), "max": round(max(reload), 3)},
            "app_start_to_healthy_s": app_start}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, help="a rooms.d directory a load step left behind")
    ap.add_argument("--parties", default="100,300")
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--tmp-root", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    results = [measure(Path(args.source), int(n), args.repeat, args.tmp_root) for n in args.parties.split(",")]
    for r in results:
        print(json.dumps(r), flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
