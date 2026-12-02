"""Room state persistence: one file per party, atomic writes, one writer per party, idle expiry,
migration from the old single file, restart recovery."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main, persistence
from app.data import PARTIES
from app.models.schemas import JoinRequest, PartySession, Track, VoteRequest
from app.persistence import RoomStore
from app.services import resolve
from tests.conftest import host_headers

BACKEND = Path(__file__).resolve().parents[1]


def _room(code: str = "ABC123", **kw) -> PartySession:
    return PartySession(code=code, host_id="h", host_key="k", **kw)


def _party_dir(path: Path) -> Path:
    return path.with_suffix(".d")


def _saved_codes(path: Path) -> set[str]:
    return {f.stem for f in _party_dir(path).glob("*.json")}


def _saved_party(path: Path, code: str) -> dict:
    return json.loads((_party_dir(path) / f"{code}.json").read_text())["party"]


# ── atomic writes ──────────────────────────────────

def test_save_and_load_round_trip(tmp_path):
    store = RoomStore(tmp_path / "rooms.json", idle_ttl_seconds=3600)
    parties = {"ABC123": _room(theme="disco")}
    assert store.save(parties, "ABC123")
    assert store.file_for("ABC123") == tmp_path / "rooms.d" / "ABC123.json"
    loaded = store.load()
    assert loaded["ABC123"].theme == "disco"
    assert loaded["ABC123"].host_key == "k"


def test_failed_replace_keeps_previous_file_and_no_temp_files(tmp_path, monkeypatch):
    path = tmp_path / "rooms.json"
    store = RoomStore(path, idle_ttl_seconds=3600)
    parties = {"OLD111": _room("OLD111", theme="before")}
    store.save(parties, "OLD111")
    before = store.file_for("OLD111").read_text()

    def boom(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(persistence.os, "replace", boom)

    parties["OLD111"].theme = "after"
    assert store.save(parties, "OLD111") is False  # the app keeps running
    assert store.file_for("OLD111").read_text() == before
    assert [p.name for p in store.dir.iterdir()] == ["OLD111.json"]


def test_crash_during_write_leaves_old_file_readable(tmp_path, monkeypatch):
    path = tmp_path / "rooms.json"
    store = RoomStore(path, idle_ttl_seconds=3600)
    parties = {"OLD111": _room("OLD111", theme="before")}
    store.save(parties, "OLD111")

    real_fsync = os.fsync

    def die_after_partial_write(fd):
        real_fsync(fd)
        raise OSError("power cut")
    monkeypatch.setattr(persistence.os, "fsync", die_after_partial_write)

    parties["OLD111"].theme = "after"
    parties["NEW222"] = _room("NEW222")
    store.save(parties, "OLD111")
    store.save(parties, "NEW222")
    loaded = store.load()
    assert set(loaded) == {"OLD111"} and loaded["OLD111"].theme == "before"
    assert not any(p.name.endswith(".tmp") for p in store.dir.iterdir())


def test_load_removes_temp_files_left_by_a_killed_writer(tmp_path):
    """Load test 2026-11-28: SIGKILL during a save left a 4 MB .rooms.json.*.tmp that nothing removed."""
    path = tmp_path / "rooms.json"
    store = RoomStore(path, idle_ttl_seconds=3600)
    store.save({"OLD111": _room("OLD111")}, "OLD111")
    # What os.replace never got to swap in: a half-written temp file in the same directory,
    # from the old single-file layout and from the per-party layout.
    orphan = tmp_path / ".rooms.json.k1ll3d.tmp"
    orphan.write_text('{"version": 1, "parties": {"NEW2')
    party_orphan = store.dir / ".OLD111.json.k1ll3d.tmp"
    party_orphan.write_text('{"version": 2, "party": {"co')
    unrelated = tmp_path / "notes.tmp"
    unrelated.write_text("not ours")

    assert set(RoomStore(path, idle_ttl_seconds=3600).load()) == {"OLD111"}
    assert not orphan.exists()
    assert not party_orphan.exists()
    assert unrelated.exists()  # only the store's own temp files are removed


def test_load_cleans_temp_files_even_before_the_first_save(tmp_path):
    path = tmp_path / "rooms.json"
    orphan = tmp_path / ".rooms.json.abc123.tmp"
    orphan.write_text("{")
    assert RoomStore(path, idle_ttl_seconds=3600).load() == {}
    assert not orphan.exists()


def test_tokens_are_not_written(tmp_path):
    path = tmp_path / "rooms.json"
    store = RoomStore(path, 3600)
    store.save({"ABC123": _room(spotify_token="ACCESS", spotify_refresh="REFRESH")}, "ABC123")
    text = store.file_for("ABC123").read_text()
    assert "ACCESS" not in text and "REFRESH" not in text


def test_corrupt_file_is_set_aside(tmp_path):
    path = tmp_path / "rooms.json"
    path.write_text("{not json")
    assert RoomStore(path, 3600).load() == {}
    assert (tmp_path / "rooms.json.corrupt").exists()


def test_corrupt_party_file_is_set_aside_and_the_rest_load(tmp_path):
    path = tmp_path / "rooms.json"
    store = RoomStore(path, 3600)
    parties = {"GOOD11": _room("GOOD11"), "BAD222": _room("BAD222")}
    store.save(parties, "GOOD11")
    store.save(parties, "BAD222")
    store.file_for("BAD222").write_text('{"version": 2, "party": {"co')  # torn by hand, not by the store
    assert set(RoomStore(path, 3600).load()) == {"GOOD11"}
    assert (store.dir / "BAD222.json.corrupt").exists()


def test_one_bad_party_does_not_lose_the_rest(tmp_path):
    path = tmp_path / "rooms.json"
    good = _room("GOOD11").model_dump(mode="json")
    path.write_text(json.dumps({"version": 1, "parties": {"GOOD11": good, "BAD222": {"code": 5}}}))
    assert set(RoomStore(path, 3600).load()) == {"GOOD11"}


def test_empty_path_disables_persistence(tmp_path):
    store = RoomStore(None, 3600)
    assert store.save({"ABC123": _room()}, "ABC123") is False
    assert store.save_all({"ABC123": _room()}) is False
    assert store.load() == {}


# ── one writer per party ───────────────────────────

def test_writes_for_one_party_never_overlap_and_the_newest_lands_last(tmp_path, monkeypatch):
    """16 threads each change the same party and save it: one write at a time, and the file ends at the latest state."""
    store = RoomStore(tmp_path / "rooms.json", idle_ttl_seconds=3600)
    parties = {"ONE111": _room("ONE111", theme="0")}
    active, peak = 0, 0
    guard = threading.Lock()
    real_replace = os.replace

    def tracking_replace(src, dst):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        time.sleep(0.002)
        real_replace(src, dst)
        with guard:
            active -= 1
    monkeypatch.setattr(persistence.os, "replace", tracking_replace)

    def change_and_save(i):
        with persistence.STATE_LOCK:
            parties["ONE111"].theme = str(i)
        store.save(parties, "ONE111")
    threads = [threading.Thread(target=change_and_save, args=(i,)) for i in range(1, 17)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak == 1
    assert store.saves == 16
    assert _saved_party(tmp_path / "rooms.json", "ONE111")["theme"] == parties["ONE111"].theme
    assert [p.name for p in store.dir.iterdir()] == ["ONE111.json"]


def test_saves_for_different_parties_run_at_the_same_time(tmp_path, monkeypatch):
    """Party A's write waits inside os.replace until party B's write has started: only possible without a global lock."""
    store = RoomStore(tmp_path / "rooms.json", idle_ttl_seconds=3600)
    parties = {"AAA111": _room("AAA111"), "BBB222": _room("BBB222")}
    b_started = threading.Event()
    overlapped = []
    real_replace = os.replace

    def replace(src, dst):
        if Path(dst).name == "AAA111.json":
            overlapped.append(b_started.wait(timeout=5))
        else:
            b_started.set()
        real_replace(src, dst)
    monkeypatch.setattr(persistence.os, "replace", replace)

    a = threading.Thread(target=store.save, args=(parties, "AAA111"))
    a.start()
    time.sleep(0.05)  # A is now inside its write
    assert store.save(parties, "BBB222")
    a.join()
    assert overlapped == [True]
    assert _saved_codes(tmp_path / "rooms.json") == {"AAA111", "BBB222"}


def test_a_save_writes_only_its_own_party(tmp_path, monkeypatch):
    store = RoomStore(tmp_path / "rooms.json", idle_ttl_seconds=3600)
    parties = {f"P{i:05d}": _room(f"P{i:05d}") for i in range(20)}
    store.save_all(parties)
    written = []
    real_replace = os.replace

    def replace(src, dst):
        written.append(Path(dst).name)
        real_replace(src, dst)
    monkeypatch.setattr(persistence.os, "replace", replace)

    parties["P00007"].theme = "changed"
    store.save(parties, "P00007")
    assert written == ["P00007.json"]
    assert _saved_party(tmp_path / "rooms.json", "P00007")["theme"] == "changed"


def test_concurrent_endpoint_calls_keep_counts_and_file_consistent(client: TestClient, room_file):
    """20 joins and 9 x 20 votes from parallel threads: no lost update, cap holds, file matches memory."""
    code = client.post("/party/create", json={}).json()["code"]
    key = PARTIES[code].host_key

    joined, errors = [], []

    def do_join(i):
        try:
            joined.append(main.join(code=code, req=JoinRequest(display_name=f"G{i}", genre="pop")))
        except Exception as e:  # the 10th+ join is rejected with HTTP 400
            errors.append(e)
    threads = [threading.Thread(target=do_join, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(PARTIES[code].members) == main.MAX_GUESTS == 9 == len(joined)

    queue = client.post(f"/party/{code}/generate-queue", headers={"X-Host-Key": key}).json()["queue"]
    tracks = [q["track_id"] for q in queue]

    def guest_votes(user_key):
        for tid in tracks:
            main.vote(code=code, req=VoteRequest(track_id=tid, value=1), x_host_key=None, x_user_key=user_key)
    keys = [j["user_key"] for j in joined]
    threads = [threading.Thread(target=guest_votes, args=(k,)) for k in keys]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert all(PARTIES[code].votes[t] == len(keys) for t in tracks)
    saved = _saved_party(room_file, code)
    assert saved["votes"] == PARTIES[code].votes
    assert [q["track"]["id"] for q in saved["queue"]] == [q.track.id for q in PARTIES[code].queue]


# ── idle expiry ────────────────────────────────────

def test_idle_parties_expire_on_load_and_save(tmp_path):
    path = tmp_path / "rooms.json"
    store = RoomStore(path, idle_ttl_seconds=60)
    now = time.time()
    parties = {"FRESH1": _room("FRESH1", last_active_at=now), "STALE1": _room("STALE1", last_active_at=now - 61)}
    store.save(parties, "FRESH1")
    assert set(parties) == {"FRESH1"}  # dropped from memory too
    assert _saved_codes(path) == {"FRESH1"}
    assert set(store.load(now=now + 120)) == set()  # both idle by then


def test_expiry_deletes_the_party_file(tmp_path):
    """A save drops idle parties and deletes their files (and their write locks), not only the memory copy."""
    path = tmp_path / "rooms.json"
    store = RoomStore(path, idle_ttl_seconds=60)
    parties = {"FRESH1": _room("FRESH1"), "STALE1": _room("STALE1")}
    store.save_all(parties)
    assert _saved_codes(path) == {"FRESH1", "STALE1"}

    parties["STALE1"].last_active_at = time.time() - 61
    store.save(parties, "FRESH1")  # a change in another party is enough
    assert set(parties) == {"FRESH1"}
    assert _saved_codes(path) == {"FRESH1"}
    assert "STALE1" not in store._locks


def test_expiry_from_create_party_deletes_the_file(client: TestClient, room_file):
    """create_party expires idle parties while it holds STATE_LOCK; the save after it deletes their files."""
    old = client.post("/party/create", json={}).json()["code"]
    assert _saved_codes(room_file) == {old}
    PARTIES[old].last_active_at = time.time() - main.settings.room_idle_ttl_seconds - 1
    new = client.post("/party/create", json={}).json()["code"]
    assert set(PARTIES) == {new}
    assert _saved_codes(room_file) == {new}


class _ExpireAfterRelease:
    """Stands in for main.STATE_LOCK. Once `when()` is true, it runs idle expiry right after the
    endpoint lets go of the lock, the way a save on another thread can (it takes the lock next)."""

    def __init__(self, lock, when):
        self._lock, self._when, self._depth, self.fired = lock, when, 0, False

    def __enter__(self):
        self._lock.acquire()
        self._depth += 1

    def __exit__(self, *exc):
        self._depth -= 1
        self._lock.release()
        if self._depth == 0 and not self.fired and self._when():
            self.fired = True
            main.room_store.expire_idle(PARTIES)


def test_expiry_right_after_a_track_change_keeps_the_change(client: TestClient, room_file, monkeypatch):
    """The activity stamp is written in the same critical section as the track change. If it is
    written after the lock is released, an expiry in between drops the party and the host's change."""
    code = client.post("/party/create", json={}).json()["code"]
    headers = host_headers(code)
    track_id = "yt-dQw4w9WgXcQ"
    client.post(f"/party/{code}/add-track", headers=headers, json={"id": track_id, "name": "Video", "artist": "YT"})
    p = PARTIES[code]
    p.last_active_at = time.time() - main.settings.room_idle_ttl_seconds - 60  # idle until this request
    lock = _ExpireAfterRelease(main.STATE_LOCK, lambda: p.now_playing.track_id == track_id)
    monkeypatch.setattr(main, "STATE_LOCK", lock)

    r = client.post(f"/party/{code}/play", headers=headers, json={"track_id": track_id})

    assert r.status_code == 200
    assert lock.fired
    assert code in PARTIES
    assert _saved_party(room_file, code)["now_playing"]["track_id"] == track_id


@pytest.mark.parametrize("action", ["play", "next", "prev"])
def test_expiry_during_the_source_search_keeps_the_party(client: TestClient, room_file, monkeypatch, action):
    """play, next and prev search for a playable source without the lock. A party that was idle past
    the TTL until this request is stamped active at the first lookup, so an expiry during the search
    (another party's save) cannot drop it and lose the host's change."""
    resolve.reset_resolve_cache()
    code = client.post("/party/create", json={}).json()["code"]
    headers = host_headers(code)
    track_id = "cat-expiry-race"  # no uri or YouTube id: playing it needs a source search
    client.post(f"/party/{code}/add-track", headers=headers, json={"id": track_id, "name": "Song", "artist": "Band"})
    p = PARTIES[code]
    if action == "prev":
        p.history = [track_id]
    p.last_active_at = time.time() - main.settings.room_idle_ttl_seconds - 60  # idle until this request
    expired = []

    async def search_while_another_party_saves(tid, name, artist, has_spotify):
        expired.extend(main.room_store.expire_idle(PARTIES))
        return {"youtube_id": "bbbbbbbbbbb"}
    monkeypatch.setattr(main, "resolve_track", search_while_another_party_saves)
    monkeypatch.setattr(main, "can_resolve", lambda has_spotify: True)
    body = {"track_id": track_id} if action == "play" else {"expected_seq": 0}

    r = client.post(f"/party/{code}/{action}", headers=headers, json=body)

    assert r.status_code == 200
    assert expired == []
    assert code in PARTIES
    assert _saved_party(room_file, code)["now_playing"]["track_id"] == track_id
    resolve.reset_resolve_cache()


def test_parties_that_expired_while_down_have_their_files_deleted_on_load(tmp_path):
    path = tmp_path / "rooms.json"
    now = time.time()
    store = RoomStore(path, idle_ttl_seconds=60)
    store.save_all({"FRESH1": _room("FRESH1", last_active_at=now), "STALE1": _room("STALE1", last_active_at=now - 30)})
    assert set(RoomStore(path, 60).load(now=now + 40)) == {"FRESH1"}
    assert _saved_codes(path) == {"FRESH1"}


def test_polling_keeps_a_party_alive(client: TestClient):
    code = client.post("/party/create", json={}).json()["code"]
    PARTIES[code].last_active_at = time.time() - 10_000
    client.get(f"/party/{code}/poll")
    assert time.time() - PARTIES[code].last_active_at < 5


def test_mutations_save_the_file(client: TestClient, room_file):
    code = client.post("/party/create", json={}).json()["code"]
    assert code in _saved_codes(room_file)
    client.post(f"/party/{code}/join", json={"display_name": "Ann", "genre": "jazz"})
    saved = _saved_party(room_file, code)
    assert [m["display_name"] for m in saved["members"]] == ["Ann"]


# ── migration from the old single file ─────────────

def _old_file(path: Path, parties: dict[str, dict]) -> str:
    text = json.dumps({"version": 1, "saved_at": time.time(), "parties": parties})
    path.write_text(text)
    return text


def test_old_single_file_is_split_into_party_files_and_kept_as_backup(tmp_path):
    path = tmp_path / "rooms.json"
    now = time.time()
    live = _room("LIVE11", theme="disco", votes={"t1": 3}).model_dump(mode="json")
    stale = _room("STALE1", last_active_at=now - 7200).model_dump(mode="json")
    old_text = _old_file(path, {"LIVE11": live, "STALE1": stale, "BAD222": {"code": 5}})

    loaded = RoomStore(path, 3600).load(now=now)
    assert set(loaded) == {"LIVE11"}
    assert loaded["LIVE11"].votes == {"t1": 3} and loaded["LIVE11"].host_key == "k"
    assert _saved_codes(path) == {"LIVE11"}  # expired and invalid parties are not carried over
    assert not path.exists()
    assert (tmp_path / "rooms.json.bak").read_text() == old_text  # backup, byte for byte

    # The next start reads the party files only; the backup is not migrated again.
    again = RoomStore(path, 3600).load(now=now)
    assert set(again) == {"LIVE11"} and again["LIVE11"].theme == "disco"


def test_interrupted_migration_keeps_the_old_file_and_runs_again(tmp_path, monkeypatch):
    path = tmp_path / "rooms.json"
    _old_file(path, {c: _room(c).model_dump(mode="json") for c in ("AAA111", "BBB222")})
    real_replace = os.replace

    def fail_bbb(src, dst):
        if Path(dst).name == "BBB222.json":
            raise OSError("disk full")
        real_replace(src, dst)
    monkeypatch.setattr(persistence.os, "replace", fail_bbb)
    assert set(RoomStore(path, 3600).load()) == {"AAA111", "BBB222"}  # still served from memory
    assert path.exists() and not (tmp_path / "rooms.json.bak").exists()

    monkeypatch.setattr(persistence.os, "replace", real_replace)
    assert set(RoomStore(path, 3600).load()) == {"AAA111", "BBB222"}
    assert _saved_codes(path) == {"AAA111", "BBB222"}
    assert not path.exists() and (tmp_path / "rooms.json.bak").exists()


def test_old_file_saved_by_the_previous_build_is_restored_by_the_app(client: TestClient, room_file):
    """Deploy day: the previous build's rooms.json is on the volume; the app starts, keeps every party, keys work."""
    _old_file(room_file, {"OLD123": _room("OLD123").model_dump(mode="json")})
    PARTIES.clear()
    with TestClient(main.app) as fresh:
        assert fresh.get("/party/OLD123/poll").status_code == 200
        assert fresh.post("/party/OLD123/join", json={"display_name": "Ann", "genre": "pop"}).status_code == 200
    assert [m["display_name"] for m in _saved_party(room_file, "OLD123")["members"]] == ["Ann"]


# ── restart recovery (PM-F10) ──────────────────────

FRESH_PROCESS = """
import json
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as c:
    print(json.dumps(c.get("/party/%s/poll").json()))
"""


def test_fresh_process_restores_the_queue(client: TestClient, room_file):
    """State saved by this app instance is restored by a brand-new Python process."""
    code = client.post("/party/create", json={}).json()["code"]
    hdr = host_headers(code)
    guest = client.post(f"/party/{code}/join", json={"display_name": "Ann", "genre": "rock"}).json()
    client.post(f"/party/{code}/join", json={"display_name": "Bo", "genre": "latin"})
    queue = client.post(f"/party/{code}/generate-queue", headers=hdr).json()["queue"]
    client.post(f"/party/{code}/vote", json={"track_id": queue[3]["track_id"], "value": 1},
                headers={"X-User-Key": guest["user_key"]})
    client.post(f"/party/{code}/add-track", json={"id": "yt-abc", "name": "Live set", "artist": "DJ"}, headers=hdr)
    client.post(f"/party/{code}/now-playing", headers=hdr,
                json={"track_id": queue[0]["track_id"], "name": queue[0]["name"], "artist": queue[0]["artist"]})
    before = client.get(f"/party/{code}/poll").json()

    env = {**os.environ, "ROOM_STATE_PATH": str(room_file), "GROQ_API_KEY": ""}
    out = subprocess.run([sys.executable, "-c", FRESH_PROCESS % code], cwd=BACKEND, env=env,
                         capture_output=True, text=True, timeout=60, check=True)
    after = json.loads(out.stdout.strip().splitlines()[-1])

    assert after["queue"] == before["queue"]  # same tracks, order, scores and votes
    assert after["members"] == before["members"]
    assert after["now_playing"]["track_id"] == before["now_playing"]["track_id"]
    assert after["has_spotify"] is False  # tokens are not persisted


def test_restart_restores_every_party(client: TestClient, room_file):
    """30 parties changed through the API, saved from parallel threads; a restart brings all 30 back as they were."""
    codes = [client.post("/party/create", json={}).json()["code"] for _ in range(30)]

    def busy(code):
        guest = main.join(code=code, req=JoinRequest(display_name="Ann", genre="rock"))
        main.add_track(code=code, track=Track(id=f"yt-{code}", name="Live set", artist="DJ"),
                       added_by="", x_host_key=PARTIES[code].host_key, x_user_key=None)
        main.vote(code=code, req=VoteRequest(track_id=f"yt-{code}", value=1), x_host_key=None,
                  x_user_key=guest["user_key"])
    threads = [threading.Thread(target=busy, args=(c,)) for c in codes]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    before = {c: PARTIES[c].model_dump(exclude=persistence.NOT_SAVED) for c in codes}

    PARTIES.clear()  # simulate the restart inside this process
    with TestClient(main.app):
        assert set(PARTIES) == set(codes)
        assert {c: PARTIES[c].model_dump(exclude=persistence.NOT_SAVED) for c in codes} == before


def test_restored_party_still_accepts_its_keys(client: TestClient, room_file):
    code = client.post("/party/create", json={}).json()["code"]
    guest = client.post(f"/party/{code}/join", json={"display_name": "Ann", "genre": "pop"}).json()
    key = PARTIES[code].host_key

    PARTIES.clear()  # simulate the restart inside this process
    with TestClient(main.app) as fresh:
        queue = fresh.post(f"/party/{code}/generate-queue", headers={"X-Host-Key": key}).json()["queue"]
        resp = fresh.post(f"/party/{code}/vote", json={"track_id": queue[0]["track_id"], "value": 1},
                          headers={"X-User-Key": guest["user_key"]})
        assert resp.status_code == 200
