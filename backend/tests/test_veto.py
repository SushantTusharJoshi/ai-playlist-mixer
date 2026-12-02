"""Host veto: host only, removes a queued track, the best eligible track takes its place, the vetoed
track never comes back in this party, and the action is kept in the party's history."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import main
from app.agents.ranking_agent import best_replacement
from app.data import AVAILABLE_GENRES, PARTIES
from app.models.schemas import QueueItem, Track
from tests.conftest import host_headers


def _party(client: TestClient, genres=("pop", "rock", "edm")) -> tuple[str, str]:
    """A generated party; returns (code, a guest's user key)."""
    code = client.post("/party/create", json={}).json()["code"]
    keys = [client.post(f"/party/{code}/join", json={"display_name": f"G{i}", "genre": g}).json()["user_key"]
            for i, g in enumerate(genres)]
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    return code, keys[0]


def _ids(code: str) -> list[str]:
    return [q.track.id for q in PARTIES[code].queue]


def _veto(client: TestClient, code: str, track_id: str, headers=None):
    return client.post(f"/party/{code}/veto", json={"track_id": track_id},
                       headers=host_headers(code) if headers is None else headers)


def test_only_the_host_can_veto(client: TestClient):
    code, guest_key = _party(client)
    target = _ids(code)[3]
    assert _veto(client, code, target, headers={"X-User-Key": guest_key}).status_code == 403
    assert _veto(client, code, target, headers={}).status_code == 403
    assert _veto(client, code, target, headers={"X-Host-Key": "not-the-key"}).status_code == 403
    assert target in _ids(code) and PARTIES[code].vetoed == set() and PARTIES[code].audit_log == []


def test_veto_puts_the_best_eligible_track_in_the_same_place(client: TestClient):
    code, _ = _party(client)
    before = _ids(code)
    target = before[3]

    r = _veto(client, code, target)
    assert r.status_code == 200
    body = r.json()
    after = _ids(code)
    new = body["replacement"]["track_id"]

    assert target not in after and len(after) == len(before)
    assert after[3] == new and new not in before
    assert after[:3] + after[4:] == before[:3] + before[4:]  # nothing else moved
    assert "replaces a vetoed track" in PARTIES[code].queue[3].reasons
    assert [q["track_id"] for q in body["queue"]] == after

    # It is the ranking agent's best eligible pick for that slot.
    p = PARTIES[code]
    pool = {t.id for u in p.members for t in u.candidate_tracks}
    padding = [t for tid, t in main.TRACK_CATALOG.items() if tid not in pool]
    ranked = main.ranking_agent.rank(p.members, votes=p.votes, extra=padding, skips=p.skips)
    exclude = set(before) | {target}
    assert best_replacement(ranked, exclude, p.queue[1:3]).track.id == new


def test_a_vetoed_track_never_comes_back(client: TestClient):
    code, guest_key = _party(client, AVAILABLE_GENRES[:7])
    hdr = host_headers(code)
    target = _ids(code)[2]
    t = next(q.track for q in PARTIES[code].queue if q.track.id == target)
    assert _veto(client, code, target).status_code == 200

    for _ in range(3):  # Generate again, with a new guest of the same taste changing the mix
        client.post(f"/party/{code}/generate-queue", headers=hdr)
        assert target not in _ids(code)
    client.post(f"/party/{code}/join", json={"display_name": "Late", "genre": "pop"})
    client.post(f"/party/{code}/generate-queue", headers=hdr)
    assert target not in _ids(code)

    track = {"id": t.id, "name": t.name, "artist": t.artist, "genres": t.genres}
    for path, headers in (("add-track", {"X-User-Key": guest_key}), ("queue-next", {"X-User-Key": guest_key}),
                          ("add-track", hdr), ("queue-next", hdr)):
        r = client.post(f"/party/{code}/{path}", json=track, headers=headers)
        assert r.json() == {"added": False, "reason": "vetoed"}, path
    assert target not in _ids(code)

    for _ in range(5):  # other vetoes never pick it as their replacement
        assert _veto(client, code, _ids(code)[0]).json()["replacement"]["track_id"] != target
    assert target not in _ids(code)


def test_vetoes_are_audited_in_the_party_history_and_survive_a_restart(client: TestClient, room_file):
    code, _ = _party(client)
    target = _ids(code)[4]
    name = PARTIES[code].queue[4].track.name
    new = _veto(client, code, target).json()["replacement"]["track_id"]

    [entry] = PARTIES[code].audit_log
    assert (entry.action, entry.track_id, entry.name, entry.replacement_id, entry.by) == ("veto", target, name, new, "host")
    assert entry.at > 0
    assert client.get(f"/party/{code}").json()["audit_log"][0]["track_id"] == target

    key = PARTIES[code].host_key
    PARTIES.clear()  # simulate the restart inside this process
    with TestClient(main.app) as fresh:
        assert PARTIES[code].vetoed == {target}
        assert PARTIES[code].audit_log[0].replacement_id == new
        fresh.post(f"/party/{code}/generate-queue", headers={"X-Host-Key": key})
        assert target not in _ids(code)


def test_the_playing_track_and_unknown_tracks_cannot_be_vetoed(client: TestClient):
    code, _ = _party(client)
    first = PARTIES[code].queue[0].track
    client.post(f"/party/{code}/now-playing", headers=host_headers(code),
                json={"track_id": first.id, "name": first.name, "artist": first.artist})
    assert _veto(client, code, first.id).status_code == 409
    assert _veto(client, code, "not-queued").status_code == 404
    assert first.id in _ids(code) and PARTIES[code].vetoed == set()


def test_replacement_prefers_a_track_that_keeps_genres_apart():
    def item(tid, score, genre):
        return QueueItem(track=Track(id=tid, name=tid, artist="a", genres=[genre]), score=score)
    ranked = [item("pop1", 0.9, "pop"), item("rock1", 0.8, "rock"), item("pop2", 0.7, "pop")]
    before = [item("x", 0.5, "jazz"), item("y", 0.5, "pop")]
    assert best_replacement(ranked, set(), before).track.id == "rock1"  # best that shares no genre
    assert best_replacement(ranked, {"rock1"}, before).track.id == "pop1"  # none qualifies: best anyway
    assert best_replacement(ranked, {"pop1", "rock1", "pop2"}, before) is None


def test_the_veto_list_is_capped_and_a_veto_past_the_cap_is_refused(client: TestClient):
    code, _ = _party(client)
    assert main.VETO_MAX == 200
    p = PARTIES[code]
    p.vetoed.update(f"old-{i}" for i in range(main.VETO_MAX - 1))  # 199 earlier vetoes
    first, second = _ids(code)[0], _ids(code)[1]

    assert _veto(client, code, first).status_code == 200  # the 200th still works
    assert len(p.vetoed) == main.VETO_MAX
    before, audit = _ids(code), len(p.audit_log)

    r = _veto(client, code, second)
    assert r.status_code == 409
    assert "limit" in r.json()["detail"].lower()
    assert _ids(code) == before and second in before  # nothing removed or replaced
    assert len(p.vetoed) == main.VETO_MAX and second not in p.vetoed
    assert len(p.audit_log) == audit


def test_the_veto_list_is_a_set():
    from app.models.schemas import PartySession
    assert isinstance(PartySession(code="X", host_id="h").vetoed, set)
