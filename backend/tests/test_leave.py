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
    assert p.votes[tid] == 1 and p.vote_choices[f"{ann['user_id']}|{tid}"] == 1
    assert client.post(f"/party/{party_code}/generate-queue", headers=hdr).status_code == 200
    queue = {q.track.id: q for q in PARTIES[party_code].queue}
    assert "added by Ann" in queue[mine["id"]].reasons and queue[mine["id"]].added_by == ann["user_id"]
    assert queue[tid].votes == 1  # Ann's vote still counts
    assert [m.id for m in PARTIES[party_code].members] == [bo["user_id"]]


def test_the_party_history_records_who_left_and_the_host_sees_it(client: TestClient, party_code: str, room_file):
    zoe = _join(client, party_code, "Zoe Hart")
    assert _leave(client, party_code, zoe["user_key"]).status_code == 200
    entry = PARTIES[party_code].audit_log[-1]
    assert (entry.action, entry.name, entry.by, entry.track_id) == ("leave", "Zoe Hart", zoe["user_id"], "")
    # the host page reads it from the party view, which never carries a key
    view = client.get(f"/party/{party_code}")
    left = [e for e in view.json()["audit_log"] if e["action"] == "leave"]
    assert [(x["by"], x["name"]) for x in left] == [(zoe["user_id"], "Zoe Hart")]
    assert zoe["user_key"] not in view.text
    # saved with the party, so a restart keeps it
    restored = RoomStore(room_file, main.settings.room_idle_ttl_seconds).load()[party_code]
    assert restored.audit_log[-1].action == "leave" and not restored.members
    assert zoe["user_key"] not in restored.member_keys
