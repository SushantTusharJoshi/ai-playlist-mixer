"""Smoke tests for API endpoints."""
from __future__ import annotations

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app import main
from app.data import PARTIES
from app.persistence import STATE_LOCK
from tests.conftest import host_headers


def test_health(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert "v" in body


def test_genres(client: TestClient):
    resp = client.get("/genres")
    assert resp.status_code == 200
    genres = resp.json()["genres"]
    assert isinstance(genres, list)
    assert len(genres) > 0
    assert "pop" in genres


def test_create_party(client: TestClient):
    resp = client.post("/party/create", json={"host_id": "h1", "theme": "chill"})
    assert resp.status_code == 200
    body = resp.json()
    assert "code" in body
    assert len(body["code"]) == 6


def test_join_party(client: TestClient, party_code: str):
    resp = client.post(
        f"/party/{party_code}/join",
        json={"display_name": "Bob", "genre": "rock"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "user_id" in body
    assert body["user_id"].startswith("user-")
    assert len(body["members"]) == 1


def test_poll_party(client: TestClient, party_with_member: tuple[str, str]):
    code, _ = party_with_member
    resp = client.get(f"/party/{code}/poll")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == code
    assert len(body["members"]) == 1
    assert isinstance(body["queue"], list)


POLL_FIELDS = ["code", "members", "queue", "ai_summary", "cluster_info", "now_playing", "has_spotify",
               "can_resolve", "prev_track_id", "up_next_track_id"]


def test_poll_reply_is_the_same_bytes_as_fastapis_default_encoding(client: TestClient, party_code: str):
    """The poll route renders its own JSONResponse to skip jsonable_encoder on the event loop.

    The body must stay what FastAPI built when the route returned the dict: jsonable_encoder, then
    JSONResponse. A busy room with every field filled: members, generated queue with votes, cluster
    info, an AI summary, a track playing, history and non-ASCII text.
    """
    code = party_code
    for name, genre in [("Zoë", "pop"), ("Kenji 健二", "rock"), ("Ana", "jazz")]:
        assert client.post(f"/party/{code}/join", json={"display_name": name, "genre": genre}).status_code == 200
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    queue = PARTIES[code].queue
    client.post(f"/party/{code}/vote", json={"track_id": queue[3].track.id, "value": 1}, headers=host_headers(code))
    client.post(f"/party/{code}/add-track", headers=host_headers(code),
                json={"id": "yt-dQw4w9WgXcQ", "name": "Café \"live\"", "artist": "Bjørk"})
    assert client.post(f"/party/{code}/play", json={"track_id": "yt-dQw4w9WgXcQ"},
                       headers=host_headers(code)).status_code == 200
    with STATE_LOCK:
        PARTIES[code].ai_summary = "Two crews tonight: pop fans and rockers, ¡vamos!"
        PARTIES[code].history.append(queue[0].track.id)

    resp = client.get(f"/party/{code}/poll")

    with STATE_LOCK:
        default = JSONResponse(jsonable_encoder(main._poll_body(PARTIES[code])))
    assert resp.status_code == 200
    assert resp.content == default.body
    assert resp.headers["content-type"] == default.headers["content-type"] == "application/json"
    body = resp.json()
    assert list(body) == POLL_FIELDS
    assert body["code"] == code and len(body["members"]) == 3 and len(body["queue"]) == len(PARTIES[code].queue)
    assert any(item["votes"] == 1 for item in body["queue"])
    assert body["cluster_info"] is not None and body["ai_summary"].endswith("¡vamos!")
    assert body["now_playing"]["track_id"] == "yt-dQw4w9WgXcQ" and body["prev_track_id"] == queue[0].track.id


def test_vote(client: TestClient, party_with_member: tuple[str, str]):
    code, _ = party_with_member
    # Generate a queue first so there are tracks to vote on
    resp = client.post(f"/party/{code}/generate-queue", headers=host_headers(code))
    assert resp.status_code == 200
    queue = resp.json()["queue"]
    assert len(queue) > 0

    track_id = queue[0]["track_id"]
    resp = client.post(
        f"/party/{code}/vote",
        json={"track_id": track_id, "value": 1},
        headers=host_headers(code),
    )
    assert resp.status_code == 200
    assert "queue" in resp.json()


def test_party_not_found(client: TestClient):
    resp = client.get("/party/INVALID")
    assert resp.status_code == 404


def test_join_rejects_at_capacity(client: TestClient, party_code: str):
    # 9 guests plus the host is 10 people; the 10th guest is refused
    genres = ["pop", "rock", "hip hop", "jazz", "edm", "r&b", "latin", "k-pop", "country"]
    for i, genre in enumerate(genres):
        resp = client.post(
            f"/party/{party_code}/join",
            json={"display_name": f"User{i}", "genre": genre},
        )
        assert resp.status_code == 200

    resp = client.post(
        f"/party/{party_code}/join",
        json={"display_name": "Overflow", "genre": "pop"},
    )
    assert resp.status_code == 400
    assert "full" in resp.json()["detail"].lower()
    assert resp.json()["detail"] == "Party is full (9 guests plus the host, 10 people)"


def test_join_stays_at_limit(client: TestClient, party_code: str):
    genres = ["pop", "rock", "hip hop", "jazz", "edm", "r&b", "latin", "k-pop", "country", "pop"]
    for i, genre in enumerate(genres):  # 10 guests try; the 10th is refused
        client.post(
            f"/party/{party_code}/join",
            json={"display_name": f"User{i}", "genre": genre},
        )

    resp = client.get(f"/party/{party_code}/poll")
    assert len(resp.json()["members"]) == 9


def test_summary_cooldown(client: TestClient, party_with_member: tuple[str, str]):
    code, _ = party_with_member
    resp1 = client.post(f"/party/{code}/generate-queue", headers=host_headers(code))
    assert resp1.status_code == 200
    summary1 = resp1.json()["ai_summary"]

    resp2 = client.post(f"/party/{code}/generate-queue", headers=host_headers(code))
    assert resp2.status_code == 200
    summary2 = resp2.json()["ai_summary"]
    assert summary2 == summary1


def _join_guest(client: TestClient, code: str, name: str = "Bea", genre: str = "rock") -> dict[str, str]:
    resp = client.post(f"/party/{code}/join", json={"display_name": name, "genre": genre})
    assert resp.status_code == 200
    return {"X-User-Key": resp.json()["user_key"]}


def test_generate_keeps_tracks_guests_added(client: TestClient, party_code: str):
    guest = _join_guest(client, party_code)
    added = {"id": "yt-dQw4w9WgXcQ", "name": "Guest pick", "artist": "Someone", "youtube_id": "dQw4w9WgXcQ"}
    assert client.post(f"/party/{party_code}/add-track", json=added, headers=guest).json()["added"] is True

    queue = client.post(f"/party/{party_code}/generate-queue", headers=host_headers(party_code)).json()["queue"]

    kept = [q for q in queue if q["track_id"] == added["id"]]
    assert len(kept) == 1, "Generate dropped a track a guest added"
    assert kept[0]["youtube_id"] == "dQw4w9WgXcQ"  # its playable source survives
    assert "added by Bea" in kept[0]["reasons"]
    assert len(queue) > 1  # the guests' candidate tracks are still ranked in too


def test_generate_keeps_added_track_votes_and_credit_across_presses(client: TestClient, party_code: str):
    guest = _join_guest(client, party_code)
    added = {"id": "sp-guest-1", "name": "Guest pick", "artist": "Someone", "genres": ["rock"]}
    client.post(f"/party/{party_code}/add-track", json=added, headers=guest)
    assert client.post(f"/party/{party_code}/vote", json={"track_id": added["id"], "value": 1},
                       headers=guest).status_code == 200

    for _ in range(2):
        queue = client.post(f"/party/{party_code}/generate-queue", headers=host_headers(party_code)).json()["queue"]
        kept = [q for q in queue if q["track_id"] == added["id"]]
        assert len(kept) == 1
        assert kept[0]["votes"] == 1
        assert kept[0]["reasons"].count("added by Bea") == 1
        assert "boosted by guest votes" in kept[0]["reasons"]

    # The vote limit still holds for the kept track: the same vote again is rejected.
    assert client.post(f"/party/{party_code}/vote", json={"track_id": added["id"], "value": 1},
                       headers=guest).status_code == 400
