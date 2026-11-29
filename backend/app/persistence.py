"""
Room state persistence: one JSON file per party.

- Layout: ROOM_STATE_PATH names the old single file (default data/rooms.json); each
  party lives in <that path without its suffix>.d/<CODE>.json (data/rooms.d/ABC123.json).
  A change rewrites only its own party's file, so a save costs the same at 1 party or 100.
- Atomic: each snapshot is written to a temp file in the same directory, fsynced,
  then moved over the old file with os.replace, so a crash mid-write leaves the
  previous file intact.
- One writer per party: a per-party lock is held across snapshot + write, so an
  older snapshot of a party can never overwrite a newer one. Different parties
  save in parallel.
- Idle expiry: parties with no activity for idle_ttl_seconds are dropped on
  load and on every save, and their files are deleted.
- Migration: on startup an old single file is split into party files and then
  renamed to <name>.bak as a backup. It is not read again.
- Spotify tokens are not written: after a restart the host reconnects Spotify.

Single instance only: two processes would each hold their own PARTIES and
overwrite each other's files. See README, Reliability.
"""
from __future__ import annotations

import contextlib
import functools
import inspect
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from pydantic import ValidationError

from app.models.schemas import PartySession

# Guards PARTIES and everything inside it. Endpoints hold it while they change
# state; save() holds it while it takes the snapshot. Never call save() while
# holding it (save takes a party lock first, then this one).
STATE_LOCK = threading.RLock()

NOT_SAVED = {"spotify_token", "spotify_refresh", "spotify_expires_at"}
FORMAT_VERSION = 2  # 1 was the single file with every party; 2 is one file per party


class RoomStore:
    def __init__(self, path: str | os.PathLike | None, idle_ttl_seconds: float):
        self.path = Path(path) if path else None  # the old single file: migrated on load, then never written
        self.dir = self.path.with_suffix(".d") if self.path else None  # one <CODE>.json per party
        self.idle_ttl = idle_ttl_seconds
        self._locks: dict[str, threading.Lock] = {}  # party code -> its write lock
        self._locks_guard = threading.Lock()
        self._expired: set[str] = set()  # dropped from memory, file not deleted yet (guarded by STATE_LOCK)
        self.saves = 0  # successful save() calls, for tests

    @property
    def enabled(self) -> bool:
        return self.path is not None

    def is_expired(self, party: PartySession, now: float) -> bool:
        return now - party.last_active_at > self.idle_ttl

    def expire_idle(self, parties: dict[str, PartySession], now: float | None = None) -> list[str]:
        """Drop idle parties from memory. Their files are deleted by the next save (callers may hold STATE_LOCK)."""
        now = time.time() if now is None else now
        with STATE_LOCK:
            gone = [code for code, p in parties.items() if self.is_expired(p, now)]
            for code in gone:
                parties.pop(code, None)
            self._expired.update(gone)
        return gone

    def file_for(self, code: str) -> Path:
        return self.dir / f"{code}.json"

    def snapshot(self, parties: dict[str, PartySession], code: str) -> str | None:
        with STATE_LOCK:
            p = parties.get(code)
            if p is None:
                return None
            room = p.model_dump(mode="json", exclude=NOT_SAVED)
        return json.dumps({"version": FORMAT_VERSION, "saved_at": time.time(), "party": room})

    @contextlib.contextmanager
    def _party_lock(self, code: str):
        """Hold the one write lock for this party. Expiry removes a party's lock, so check it is still the current one."""
        while True:
            with self._locks_guard:
                lock = self._locks.setdefault(code, threading.Lock())
            lock.acquire()
            with self._locks_guard:
                if self._locks.get(code) is lock:
                    break
            lock.release()
        try:
            yield
        finally:
            lock.release()

    def _write(self, path: Path, text: str) -> bool:
        try:
            # STEP: write a temp file in the same directory and fsync it
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w") as f:
                    f.write(text)
                    f.flush()
                    os.fsync(f.fileno())
                # STEP: atomic swap: readers see the old file or the new one, never half
                os.replace(tmp, path)
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
        except OSError as e:
            # RETURN: a failed write keeps the app running from memory
            print(f"Room state save failed: {type(e).__name__}: {e}")
            return False
        return True

    def _save_party(self, parties: dict[str, PartySession], code: str) -> bool:
        # DECISION: one writer per party, so an older snapshot of it never lands after a newer one
        with self._party_lock(code):
            # STEP: snapshot this party under the state lock, tokens left out
            text = self.snapshot(parties, code)
            if text is None:
                return True  # not live (expired or never created): nothing to write
            return self._write(self.file_for(code), text)

    def _delete_expired(self, parties: dict[str, PartySession]) -> None:
        with STATE_LOCK:
            codes, self._expired = self._expired, set()
        for code in codes:
            with self._party_lock(code):
                with STATE_LOCK:
                    if code in parties:
                        continue  # a new party took the code; its file is live
                try:
                    self.file_for(code).unlink(missing_ok=True)
                except OSError as e:
                    print(f"Room state delete failed: {type(e).__name__}: {e}")
                with self._locks_guard:
                    self._locks.pop(code, None)

    # What it does: writes one party to its own JSON file so a restart does not lose the room.
    # Catch it: "What happens if the server dies halfway through writing the file?"
    # Card: docs/cards/persistence-save.md
    def save(self, parties: dict[str, PartySession], code: str) -> bool:
        if not self.enabled:
            return False
        # STEP: drop parties idle past the TTL
        self.expire_idle(parties)
        ok = self._save_party(parties, code)
        # STEP: delete the files of parties that expired, here or in an earlier expire_idle call
        self._delete_expired(parties)
        if ok:
            with self._locks_guard:
                self.saves += 1
        return ok

    def save_all(self, parties: dict[str, PartySession]) -> bool:
        """Write every live party (shutdown: keeps the last poll time of each party)."""
        if not self.enabled:
            return False
        self.expire_idle(parties)
        with STATE_LOCK:
            codes = list(parties)
        ok = all([self._save_party(parties, code) for code in codes])
        self._delete_expired(parties)
        if ok:
            with self._locks_guard:
                self.saves += 1
        return ok

    def _tmp_files(self) -> list[Path]:
        """Temp files a save writes before the swap: .<CODE>.json.<random>.tmp in the party
        directory, and .<name>.<random>.tmp next to the old single file."""
        found = list(self.path.parent.glob(f".{self.path.name}.*.tmp"))
        if self.dir.is_dir():
            found += self.dir.glob(".*.json.*.tmp")
        return found

    def _read_party(self, f: Path) -> PartySession | None:
        try:
            return PartySession.model_validate(json.loads(f.read_text())["party"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            # DECISION: an unreadable party file is set aside as .corrupt, not deleted; the other parties still load
            print(f"Room state: skipped unreadable party file {f.name}: {type(e).__name__}")
            with contextlib.suppress(OSError):
                os.replace(f, f.with_name(f.name + ".corrupt"))
            return None

    def _migrate(self, now: float) -> dict[str, PartySession]:
        """Split the old single file into party files, then keep it as <name>.bak."""
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError) as e:
            # DECISION: an unreadable file is set aside as .corrupt, not deleted
            print(f"Room state load failed: {type(e).__name__}: {e}")
            with contextlib.suppress(OSError):
                os.replace(self.path, self.path.with_suffix(self.path.suffix + ".corrupt"))
            return {}
        parties: dict[str, PartySession] = {}
        # LOOP: validate each party on its own, so one bad record does not lose the rest
        for code, data in (raw.get("parties") or {}).items():
            try:
                p = PartySession.model_validate(data)
            except ValidationError:
                print(f"Room state: skipped invalid party {code!r}")
                continue
            if not self.is_expired(p, now):
                parties[code] = p
        # DECISION: keep the old file as the backup only once every party has its own file;
        # if a write fails, the next start migrates again from the same file
        if all([self._write(self.file_for(code), self.snapshot(parties, code)) for code in parties]):
            backup = self.path.with_suffix(self.path.suffix + ".bak")
            os.replace(self.path, backup)
            print(f"Room state: moved {len(parties)} parties from {self.path} to {self.dir}, old file kept as {backup}")
        return parties

    # What it does: reads the party files on startup and rebuilds the live parties.
    # Catch it: "How do you restore state after a restart, and what if a file is bad?"
    # Card: docs/cards/persistence-load.md
    def load(self, now: float | None = None) -> dict[str, PartySession]:
        if not self.enabled:
            return {}
        # STEP: delete temp files a killed process left mid-write (the swap never ran, so they are not the state).
        # Safe at startup: this is the only writer (single instance), and it has not saved yet.
        for tmp in self._tmp_files():
            with contextlib.suppress(OSError):
                tmp.unlink()
        now = time.time() if now is None else now
        parties: dict[str, PartySession] = {}
        # LOOP: one file per party
        for f in sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []:
            p = self._read_party(f)
            if p is None:
                continue
            # DECISION: a party that went idle while the app was down is expired now: delete its file
            if self.is_expired(p, now):
                with contextlib.suppress(OSError):
                    f.unlink()
                continue
            parties[f.stem] = p
        # DECISION: an old single file is still there: split it (it wins over party files, which only
        # an interrupted earlier migration of the same file can have written)
        if self.path.exists():
            parties.update(self._migrate(now))
        # RETURN: live parties, ready to put in PARTIES
        return parties


def mutates(store_getter, parties: dict[str, PartySession]):
    """Decorator for sync endpoints that change one party's state (the `code` path parameter).

    Runs the endpoint under STATE_LOCK, marks the party active, then saves
    that party after the lock is released. The endpoint's signature is kept for FastAPI.
    """
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            code = kwargs.get("code", "")
            with STATE_LOCK:
                result = fn(*args, **kwargs)
                p = parties.get(code)
                if p is not None:
                    p.last_active_at = time.time()
            store_getter().save(parties, code)
            return result
        # FastAPI reads the signature to build the request model. The endpoint's
        # module uses string annotations, so resolve them against its globals here.
        wrapper.__signature__ = inspect.signature(fn, eval_str=True)
        return wrapper
    return deco
