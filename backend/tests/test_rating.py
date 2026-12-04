"""End-of-night rating (proposal: "80% satisfaction"): one tap per guest, 1 to 5, changeable.

The host sees how many rated and the share satisfied (4 or 5); nobody sees who gave which rating.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from app.persistence import RoomStore
from tests.conftest import host_headers


def _join(client: TestClient, code: str, name: str, genre: str = "jazz") -> dict:
    resp = client.post(f"/party/{code}/join", json={"display_name": name, "genre": genre})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _rate(client: TestClient, code: str, key: str | None, value):
    headers = {"X-User-Key": key} if key else {}
    return client.post(f"/party/{code}/rate", json={"value": value}, headers=headers)


def _counts(client: TestClient, code: str) -> dict:
    resp = client.get(f"/party/{code}/ratings", headers=host_headers(code))
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_host_sees_the_count_and_the_share_satisfied(client: TestClient, party_code: str):
    assert _counts(client, party_code) == {"rated": 0, "satisfied": 0, "share_satisfied": None, "guests": 0}
    guests = [_join(client, party_code, f"Guest {i}") for i in range(6)]
    for g, value in zip(guests, [5, 4, 3, 1, 4], strict=False):  # the sixth guest does not rate
        resp = _rate(client, party_code, g["user_key"], value)
        assert resp.status_code == 200 and resp.json() == {"rating": value}
    # 4 and 5 are satisfied: 3 of 5
    assert _counts(client, party_code) == {"rated": 5, "satisfied": 3, "share_satisfied": 0.6, "guests": 6}


def test_one_rating_per_guest_which_can_be_changed(client: TestClient, party_code: str):
    zoe = _join(client, party_code, "Zoe")
    assert _rate(client, party_code, zoe["user_key"], 2).status_code == 200
    assert _rate(client, party_code, zoe["user_key"], 5).status_code == 200
    assert _counts(client, party_code)["rated"] == 1
    assert _counts(client, party_code)["satisfied"] == 1
    mine = client.get(f"/party/{party_code}/my-rating", headers={"X-User-Key": zoe["user_key"]})
    assert mine.status_code == 200 and mine.json() == {"rating": 5}


def test_the_same_rating_again_is_refused_and_writes_nothing(client: TestClient, party_code: str, room_file):
    zoe = _join(client, party_code, "Zoe")
    assert _rate(client, party_code, zoe["user_key"], 4).status_code == 200
    saved = (room_file.parent / "rooms.d" / f"{party_code}.json").stat().st_mtime_ns
    again = _rate(client, party_code, zoe["user_key"], 4)
    assert again.status_code == 400 and again.json()["detail"] == "You already gave that rating"
    assert (room_file.parent / "rooms.d" / f"{party_code}.json").stat().st_mtime_ns == saved


def test_changes_are_capped_per_guest(client: TestClient, party_code: str):
    zoe = _join(client, party_code, "Zoe")
    bo = _join(client, party_code, "Bo")
    assert _rate(client, party_code, zoe["user_key"], 1).status_code == 200
    for i in range(main.RATING_CHANGES_MAX):
        assert _rate(client, party_code, zoe["user_key"], 2 + i % 2).status_code == 200
    capped = _rate(client, party_code, zoe["user_key"], 5)
    assert capped.status_code == 429
    assert client.get(f"/party/{party_code}/my-rating", headers={"X-User-Key": zoe["user_key"]}).json()["rating"] in (2, 3)
    # the cap is per guest: Bo still rates and changes freely
    assert _rate(client, party_code, bo["user_key"], 3).status_code == 200
    assert _rate(client, party_code, bo["user_key"], 4).status_code == 200


@pytest.mark.parametrize("value", [0, 6, -1, 4.5, 5.0, "5", None, True, [5]])
def test_only_1_to_5(client: TestClient, party_code: str, value):
    zoe = _join(client, party_code, "Zoe")
    assert _rate(client, party_code, zoe["user_key"], value).status_code == 422
    assert _counts(client, party_code)["rated"] == 0


def test_only_a_seated_guest_can_rate(client: TestClient, party_code: str):
    zoe = _join(client, party_code, "Zoe")
    host_key = host_headers(party_code)["X-Host-Key"]
    for key in (None, "forged-key", host_key):
        assert _rate(client, party_code, key, 5).status_code == 401
    host_as_guest = client.post(f"/party/{party_code}/rate", json={"value": 5}, headers=host_headers(party_code))
    assert host_as_guest.status_code == 401
    assert _rate(client, "NOPE00", zoe["user_key"], 5).status_code == 404
    assert _counts(client, party_code)["rated"] == 0


def test_a_guest_who_left_cannot_rate_but_an_earlier_rating_still_counts(client: TestClient, party_code: str):
    zoe = _join(client, party_code, "Zoe")
    bo = _join(client, party_code, "Bo")
    assert _rate(client, party_code, zoe["user_key"], 5).status_code == 200
    for g in (zoe, bo):
        assert client.post(f"/party/{party_code}/leave", headers={"X-User-Key": g["user_key"]}).status_code == 200
    assert _rate(client, party_code, zoe["user_key"], 1).status_code == 401
    assert _rate(client, party_code, bo["user_key"], 4).status_code == 401
    assert client.get(f"/party/{party_code}/my-rating", headers={"X-User-Key": bo["user_key"]}).status_code == 401
    assert _counts(client, party_code) == {"rated": 1, "satisfied": 1, "share_satisfied": 1.0, "guests": 0}


def test_guests_never_see_ratings(client: TestClient, party_code: str):
    zoe = _join(client, party_code, "Zoe")
    bo = _join(client, party_code, "Bo")
    assert _rate(client, party_code, zoe["user_key"], 2).status_code == 200
    # the counts are host only
    for headers in ({}, {"X-User-Key": bo["user_key"]}, {"X-Host-Key": bo["user_key"]}):
        assert client.get(f"/party/{party_code}/ratings", headers=headers).status_code == 403
    # a guest sees only their own rating
    assert client.get(f"/party/{party_code}/my-rating", headers={"X-User-Key": bo["user_key"]}).json() == {"rating": None}
    # the public views carry no rating at all
    for path in (f"/party/{party_code}", f"/party/{party_code}/poll"):
        body = client.get(path).json()
        assert "ratings" not in body and "rating_changes" not in body
    me = client.get(f"/party/{party_code}/me", headers={"X-User-Key": zoe["user_key"]}).json()
    assert "rating" not in me


def test_ratings_are_saved_with_the_party(client: TestClient, party_code: str, room_file):
    zoe = _join(client, party_code, "Zoe")
    assert _rate(client, party_code, zoe["user_key"], 1).status_code == 200
    assert _rate(client, party_code, zoe["user_key"], 4).status_code == 200
    restored = RoomStore(room_file, main.settings.room_idle_ttl_seconds).load()[party_code]
    assert restored.ratings == {zoe["user_id"]: 4} and restored.rating_changes == {zoe["user_id"]: 1}


def test_a_party_saved_before_ratings_loads_with_none(client: TestClient, party_code: str, room_file):
    path = room_file.parent / "rooms.d" / f"{party_code}.json"
    _join(client, party_code, "Zoe")
    data = json.loads(path.read_text())
    data.pop("ratings", None)
    data.pop("rating_changes", None)
    path.write_text(json.dumps(data))
    restored = RoomStore(room_file, main.settings.room_idle_ttl_seconds).load()[party_code]
    assert restored.ratings == {} and restored.rating_changes == {}
