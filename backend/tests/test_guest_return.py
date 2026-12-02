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
    assert resp.json() == {"user_id": zoe["user_id"], "display_name": "Zoe Hart", "genre": "jazz"}
    # no seat was added, and the reply carries no key or other secret
    assert len(client.get(f"/party/{party_code}/poll").json()["members"]) == 1
    assert "user_key" not in resp.json()


def test_a_returning_key_gets_back_into_a_full_party(client: TestClient, party_code: str):
    guests = [_join(client, party_code, f"Guest {i}") for i in range(main.MAX_DEVICES)]
    # a new device is still refused
    full = client.post(f"/party/{party_code}/join", json={"display_name": "Guest 3", "genre": "jazz"})
    assert full.status_code == 400 and "full" in full.json()["detail"]
    # the guest who reloads keeps their seat, and it is the same device, not an eighth one
    back = client.get(f"/party/{party_code}/me", headers={"X-User-Key": guests[3]["user_key"]})
    assert back.status_code == 200 and back.json()["user_id"] == guests[3]["user_id"]
    assert len(client.get(f"/party/{party_code}/poll").json()["members"]) == main.MAX_DEVICES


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
