"""A guest who reloads or comes back keeps their seat (acceptance pass 2026-12-02, Fix 1).

Before: the guest page kept the user key only in memory, so a reload joined again as a second
member with the same name, or got 400 "Party is full". The page now stores the key per party and
checks it with GET /party/{code}/me on load. The key is the only proof: a name never claims a seat.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import main
from tests.conftest import host_headers


def _join(client: TestClient, code: str, name: str, genre: str = "jazz") -> dict:
    resp = client.post(f"/party/{code}/join", json={"display_name": name, "genre": genre})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_a_returning_key_gets_its_own_member_record_back(client: TestClient, party_code: str):
    zoe = _join(client, party_code, "Zoe Hart")
    resp = client.get(f"/party/{party_code}/me", headers={"X-User-Key": zoe["user_key"]})
    assert resp.status_code == 200
    assert resp.json() == {"user_id": zoe["user_id"], "display_name": "Zoe Hart", "genre": "jazz", "votes": {}}
    # no seat was added, and the reply carries no key or other secret
    assert len(client.get(f"/party/{party_code}/poll").json()["members"]) == 1
    assert "user_key" not in resp.json()


def test_a_returning_key_gets_back_into_a_full_party(client: TestClient, party_code: str):
    guests = [_join(client, party_code, f"Guest {i}") for i in range(main.MAX_GUESTS)]
    # a new device is still refused
    full = client.post(f"/party/{party_code}/join", json={"display_name": "Guest 3", "genre": "jazz"})
    assert full.status_code == 400 and "full" in full.json()["detail"]
    # the guest who reloads keeps their seat, and it is the same seat, not a tenth guest
    back = client.get(f"/party/{party_code}/me", headers={"X-User-Key": guests[3]["user_key"]})
    assert back.status_code == 200 and back.json()["user_id"] == guests[3]["user_id"]
    assert len(client.get(f"/party/{party_code}/poll").json()["members"]) == main.MAX_GUESTS


def test_only_the_key_proves_a_seat(client: TestClient, party_code: str):
    zoe = _join(client, party_code, "Zoe Hart")
    for headers in ({}, {"X-User-Key": "not-a-key"}, {"X-User-Key": ""}, host_headers(party_code),
                    {"X-Host-Key": zoe["user_key"]}):
        resp = client.get(f"/party/{party_code}/me", headers=headers)
        assert resp.status_code == 401, headers
        assert resp.json()["detail"] == "Join the party first"
    # the same name with no key is a new device with its own key; it never takes Zoe's seat
    other = _join(client, party_code, "Zoe Hart")
    assert other["user_id"] != zoe["user_id"] and other["user_key"] != zoe["user_key"]
    mine = client.get(f"/party/{party_code}/me", headers={"X-User-Key": zoe["user_key"]}).json()
    assert mine["user_id"] == zoe["user_id"]


def test_an_unknown_party_is_404(client: TestClient):
    assert client.get("/party/NOPE00/me", headers={"X-User-Key": "x"}).status_code == 404


def test_the_key_still_works_after_a_restart(client: TestClient, party_code: str):
    """The key is saved with the party, so a guest who comes back after a redeploy keeps the seat."""
    zoe = _join(client, party_code, "Zoe Hart")
    from app.data import PARTIES
    PARTIES.clear()
    PARTIES.update(main.room_store.load())
    resp = client.get(f"/party/{party_code}/me", headers={"X-User-Key": zoe["user_key"]})
    assert resp.status_code == 200 and resp.json()["user_id"] == zoe["user_id"]


def test_a_returning_key_gets_back_only_its_own_vote_choices(client: TestClient, party_code: str):
    """Review of PR #40, nit 6: after a restore the page did not show the guest's earlier votes, and a
    repeat tap failed silently. /me now returns the caller's own choices, never anyone else's."""
    zoe = _join(client, party_code, "Zoe Hart")
    max_ = _join(client, party_code, "Max", "rock")
    queue = client.post(f"/party/{party_code}/generate-queue", headers=host_headers(party_code)).json()["queue"]
    a, b, c = (q["track_id"] for q in queue[:3])

    def vote(key, track, value):
        r = client.post(f"/party/{party_code}/vote", json={"track_id": track, "value": value}, headers={"X-User-Key": key})
        assert r.status_code == 200, r.text
    vote(zoe["user_key"], a, 1)
    vote(zoe["user_key"], b, 1)
    vote(zoe["user_key"], b, -1)  # a switch: the current choice is what comes back
    vote(max_["user_key"], c, 1)
    vote(max_["user_key"], a, -1)
    client.post(f"/party/{party_code}/vote", json={"track_id": c, "value": 1}, headers=host_headers(party_code))

    me = client.get(f"/party/{party_code}/me", headers={"X-User-Key": zoe["user_key"]}).json()
    assert me["votes"] == {a: 1, b: -1}
    assert client.get(f"/party/{party_code}/me", headers={"X-User-Key": max_["user_key"]}).json()["votes"] == {c: 1, a: -1}
    # the repeat the page now blocks is refused by the server with a sentence the page shows
    again = client.post(f"/party/{party_code}/vote", json={"track_id": a, "value": 1}, headers={"X-User-Key": zoe["user_key"]})
    assert again.status_code == 400 and again.json()["detail"] == "You already voted on this track"
