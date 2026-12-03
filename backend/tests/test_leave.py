"""A guest can leave a party: the seat is freed, the key stops working, and what the guest did stays
(votes still count, added tracks keep their credit). The party history records who left."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import main
from app.data import PARTIES
from app.persistence import RoomStore
from tests.conftest import host_headers


def _join(client: TestClient, code: str, name: str, genre: str = "jazz") -> dict:
    resp = client.post(f"/party/{code}/join", json={"display_name": name, "genre": genre})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _leave(client: TestClient, code: str, key: str):
    return client.post(f"/party/{code}/leave", headers={"X-User-Key": key})


def test_leaving_frees_the_seat_so_a_tenth_person_can_join(client: TestClient, party_code: str):
    guests = [_join(client, party_code, f"Guest {i}") for i in range(main.MAX_GUESTS)]
    full = client.post(f"/party/{party_code}/join", json={"display_name": "Late", "genre": "pop"})
    assert full.status_code == 400 and "full" in full.json()["detail"]

    resp = _leave(client, party_code, guests[4]["user_key"])
    assert resp.status_code == 200 and resp.json()["left"] is True
    assert guests[4]["user_id"] not in {m["id"] for m in resp.json()["members"]}

    late = client.post(f"/party/{party_code}/join", json={"display_name": "Late", "genre": "pop"})
    assert late.status_code == 200
    members = client.get(f"/party/{party_code}/poll").json()["members"]
    assert len(members) == main.MAX_GUESTS and "Guest 4" not in {m["display_name"] for m in members}


def test_the_key_no_longer_works_after_leaving(client: TestClient, party_code: str):
    zoe = _join(client, party_code, "Zoe")
    assert client.post(f"/party/{party_code}/generate-queue", headers=host_headers(party_code)).status_code == 200
    tid = PARTIES[party_code].queue[0].track.id
    hdr = {"X-User-Key": zoe["user_key"]}
    assert _leave(client, party_code, zoe["user_key"]).status_code == 200

    assert client.get(f"/party/{party_code}/me", headers=hdr).status_code == 401
    assert client.post(f"/party/{party_code}/vote", headers=hdr, json={"track_id": tid, "value": 1}).status_code == 401
    track = {"id": "yt-abcdefghijk", "name": "x", "artist": "y"}
    assert client.post(f"/party/{party_code}/add-track", headers=hdr, json=track).status_code == 401
    assert client.post(f"/party/{party_code}/queue-next", headers=hdr, json=track).status_code == 401
    assert _leave(client, party_code, zoe["user_key"]).status_code == 401  # leaving twice
    assert zoe["user_key"] not in PARTIES[party_code].member_keys


def test_only_a_joined_guest_can_leave(client: TestClient, party_code: str):
    _join(client, party_code, "Zoe")
    assert client.post(f"/party/{party_code}/leave").status_code == 401
    assert _leave(client, party_code, "not-a-key").status_code == 401
    assert client.post(f"/party/{party_code}/leave", headers=host_headers(party_code)).status_code == 401
    assert _leave(client, "NOPE00", "x").status_code == 404
    assert len(PARTIES[party_code].members) == 1


def test_votes_and_added_tracks_stay_credited_after_leaving(client: TestClient, party_code: str):
    ann, bo = _join(client, party_code, "Ann", "pop"), _join(client, party_code, "Bo", "rock")
    hdr = host_headers(party_code)
    assert client.post(f"/party/{party_code}/generate-queue", headers=hdr).status_code == 200
    tid = PARTIES[party_code].members[1].candidate_tracks[0].id  # Bo's: still queued after Ann leaves
    assert client.post(f"/party/{party_code}/vote", headers={"X-User-Key": ann["user_key"]},
                       json={"track_id": tid, "value": 1}).status_code == 200
    mine = {"id": "yt-annannannan", "name": "Ann's pick", "artist": "x"}
    assert client.post(f"/party/{party_code}/add-track", headers={"X-User-Key": ann["user_key"]}, json=mine).json()["added"]

    assert _leave(client, party_code, ann["user_key"]).status_code == 200
    p = PARTIES[party_code]
    assert p.votes[tid] == 1  # the vote still counts
    assert not any(k.startswith(f"{ann['user_id']}|") for k in p.vote_choices)  # nobody can change it any more
    assert client.post(f"/party/{party_code}/generate-queue", headers=hdr).status_code == 200
    queue = {q.track.id: q for q in PARTIES[party_code].queue}
    assert "added by Ann" in queue[mine["id"]].reasons and queue[mine["id"]].added_by == ann["user_id"]
    assert queue[tid].votes == 1  # Ann's vote still counts
    assert [m.id for m in PARTIES[party_code].members] == [bo["user_id"]]


def test_the_party_history_records_who_left_and_the_host_sees_it(client: TestClient, party_code: str, room_file):
    zoe = _join(client, party_code, "Zoe Hart")
    assert _leave(client, party_code, zoe["user_key"]).status_code == 200
    entry = PARTIES[party_code].left_log[-1]
    assert (entry.action, entry.name, entry.by, entry.track_id) == ("leave", "Zoe Hart", zoe["user_id"], "")
    assert PARTIES[party_code].audit_log == []  # host actions only: a leave never takes a veto's place
    # the host page reads it from the party view, which never carries a key
    view = client.get(f"/party/{party_code}")
    left = view.json()["left_log"]
    assert [(x["by"], x["name"]) for x in left] == [(zoe["user_id"], "Zoe Hart")]
    assert zoe["user_key"] not in view.text
    # saved with the party, so a restart keeps it
    restored = RoomStore(room_file, main.settings.room_idle_ttl_seconds).load()[party_code]
    assert restored.left_log[-1].action == "leave" and not restored.members
    assert zoe["user_key"] not in restored.member_keys


def _cycle(client: TestClient, code: str, i: int, tids: list[str]) -> int:
    """One round of the review's attack: join, vote on every track, leave. Returns the join status."""
    resp = client.post(f"/party/{code}/join", json={"display_name": f"Bot {i}", "genre": "pop",
                                                    "utm": {"source": f"s{i}"}})
    if resp.status_code != 200:
        return resp.status_code
    hdr = {"X-User-Key": resp.json()["user_key"]}
    for tid in tids:
        client.post(f"/party/{code}/vote", headers=hdr, json={"track_id": tid, "value": 1})
    assert _leave(client, code, hdr["X-User-Key"]).status_code == 200
    return 200


def test_joins_are_capped_over_the_partys_life_with_a_plain_409(client: TestClient, party_code: str, monkeypatch):
    assert main.settings.max_joins_per_party == 3 * main.MAX_GUESTS
    monkeypatch.setattr(main.settings, "max_joins_per_party", 4)
    for i in range(4):
        assert _leave(client, party_code, _join(client, party_code, f"G{i}")["user_key"]).status_code == 200
    resp = client.post(f"/party/{party_code}/join", json={"display_name": "Late", "genre": "pop"})
    assert resp.status_code == 409
    assert resp.json()["detail"] == "This party cannot take more new guests. Ask the host to start a new party."
    assert PARTIES[party_code].joins == 4 and not PARTIES[party_code].members


def test_an_older_save_without_a_join_count_counts_its_members(client: TestClient, party_code: str, monkeypatch):
    monkeypatch.setattr(main.settings, "max_joins_per_party", 3)
    for i in range(3):
        _join(client, party_code, f"G{i}")
    PARTIES[party_code].joins = 0  # as a party saved before the count existed
    PARTIES[party_code].members.pop()  # one seat free
    assert client.post(f"/party/{party_code}/join", json={"display_name": "X"}).status_code == 200
    assert client.post(f"/party/{party_code}/join", json={"display_name": "Y"}).status_code == 409


def test_300_rounds_of_join_vote_leave_stay_bounded(client: TestClient, party_code: str, room_file):
    """Review of PR #41, blocker: one device joining, voting on every track and leaving 300 times."""
    hdr = host_headers(party_code)
    _join(client, party_code, "Host friend", "rock")
    assert client.post(f"/party/{party_code}/generate-queue", headers=hdr).status_code == 200
    queue = PARTIES[party_code].queue
    vetoed = queue[-1].track.id
    assert client.post(f"/party/{party_code}/veto", headers=hdr, json={"track_id": vetoed}).status_code == 200
    tids = [q.track.id for q in PARTIES[party_code].queue]

    statuses = [_cycle(client, party_code, i, tids) for i in range(300)]
    cap = main.settings.max_joins_per_party
    assert statuses.count(200) == cap - 1 and set(statuses[cap - 1:]) == {409}  # the friend took one join
    p = PARTIES[party_code]
    assert max(p.votes.values()) <= cap  # was +300 on one track
    assert len(p.vote_choices) == 0  # every bot left; only net counts remain
    assert len(p.utm_counts) <= cap and len(p.left_log) <= cap and p.joins == cap
    assert [e.track_id for e in p.audit_log] == [vetoed]  # the veto record is still there
    size = next(room_file.parent.glob("*.d/*.json")).stat().st_size
    assert size < 40_000, size  # was 275 KB after 300 rounds
