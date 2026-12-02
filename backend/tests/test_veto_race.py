"""A veto that lands while Next, Play or Previous is looking for a playable source must win: the
vetoed track never starts playing. The lookup is slowed so the veto runs in the gap."""
from __future__ import annotations

import asyncio

import httpx
from fastapi.testclient import TestClient

from app import main
from app.data import PARTIES
from tests.conftest import host_headers

TRACKS = [f"yt-{c}0000000000" for c in "abc"]  # real-looking video ids: playable without a search


def _room(client: TestClient) -> str:
    code = client.post("/party/create", json={}).json()["code"]
    for tid in TRACKS:
        assert client.post(f"/party/{code}/add-track", headers=host_headers(code),
                           json={"id": tid, "name": tid, "artist": "x"}).json()["added"]
    return code


def _slow_lookup(monkeypatch):
    real = main._choose

    async def slow(p, candidates, has_spotify):
        await asyncio.sleep(0.3)  # the veto request runs while this waits
        return await real(p, candidates, has_spotify)
    monkeypatch.setattr(main, "_choose", slow)


async def _race(code: str, path: str, body: dict, vetoed: str) -> tuple[httpx.Response, httpx.Response]:
    hdr = host_headers(code)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t") as c:
        async def veto_soon():
            await asyncio.sleep(0.05)
            return await c.post(f"/party/{code}/veto", json={"track_id": vetoed}, headers=hdr)
        return await asyncio.gather(c.post(f"/party/{code}/{path}", json=body, headers=hdr), veto_soon())


def test_next_does_not_start_a_track_vetoed_during_the_lookup(client: TestClient, monkeypatch):
    code = _room(client)
    assert client.post(f"/party/{code}/play", headers=host_headers(code), json={"track_id": TRACKS[0]}).status_code == 200
    seq = PARTIES[code].now_playing.seq
    _slow_lookup(monkeypatch)

    nxt, veto = asyncio.run(_race(code, "next", {"expected_seq": seq}, vetoed=TRACKS[1]))

    assert veto.status_code == 200
    assert nxt.status_code == 200 and nxt.json()["changed"] is False
    assert PARTIES[code].now_playing.track_id == TRACKS[0] and PARTIES[code].now_playing.seq == seq


def test_play_does_not_start_a_track_vetoed_during_the_lookup(client: TestClient, monkeypatch):
    code = _room(client)
    _slow_lookup(monkeypatch)

    play, veto = asyncio.run(_race(code, "play", {"track_id": TRACKS[1]}, vetoed=TRACKS[1]))

    assert veto.status_code == 200
    assert play.status_code == 200 and play.json()["changed"] is False
    assert PARTIES[code].now_playing.track_id != TRACKS[1]


def test_previous_does_not_go_back_to_a_track_vetoed_during_the_lookup(client: TestClient, monkeypatch):
    code = _room(client)
    hdr = host_headers(code)
    for tid in TRACKS[:2]:
        client.post(f"/party/{code}/play", headers=hdr, json={"track_id": tid})
    seq = PARTIES[code].now_playing.seq  # playing TRACKS[1], TRACKS[0] in history
    _slow_lookup(monkeypatch)

    prev, veto = asyncio.run(_race(code, "prev", {"expected_seq": seq}, vetoed=TRACKS[0]))

    assert veto.status_code == 200
    assert prev.status_code == 200 and prev.json()["changed"] is False
    assert PARTIES[code].now_playing.track_id == TRACKS[1]
