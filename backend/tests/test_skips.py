"""Skips as feedback: recorded per party, a modest ranking penalty for the track and a lighter one
for its genres, saved with the party."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main
from app.agents.voting_agent import SKIP_GENRE_CAP, SKIP_GENRE_WEIGHT, SKIP_TRACK_CAP, SKIP_TRACK_WEIGHT, skip_penalty
from app.data import PARTIES
from app.models.schemas import SkipRecord, Track
from tests.conftest import host_headers

YT = {"id": "yt-dQw4w9WgXcQ", "name": "Video", "artist": "Someone", "genres": ["funk"]}


def _party(client: TestClient, genres: tuple[str, ...] = ("pop", "rock", "edm")) -> str:
    code = client.post("/party/create", json={}).json()["code"]
    for name, genre in zip(["Ann", "Bo", "Cy"][:len(genres)], genres, strict=True):
        assert client.post(f"/party/{code}/join", json={"display_name": name, "genre": genre}).status_code == 200
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    return code


def _skip(client: TestClient, code: str, track_id: str, skipped: bool = True) -> None:
    """Make track_id the current track, then press Next on it."""
    hdr = host_headers(code)
    q = next(q for q in PARTIES[code].queue if q.track.id == track_id)
    assert client.post(f"/party/{code}/now-playing", headers=hdr,
                       json={"track_id": track_id, "name": q.track.name, "artist": q.track.artist}).status_code == 200
    seq = PARTIES[code].now_playing.seq
    r = client.post(f"/party/{code}/next", headers=hdr, json={"expected_seq": seq, "skipped": skipped})
    assert r.status_code == 200 and r.json()["changed"] is True


def _ids(code: str) -> list[str]:
    return [q.track.id for q in PARTIES[code].queue]


def _scores(code: str) -> dict[str, float]:
    return {q.track.id: q.score for q in PARTIES[code].queue}


# ── the penalty itself ─────────────────────────────

def test_skip_penalty_is_modest_for_the_track_lighter_for_its_genre_and_capped():
    skipped = Track(id="a", name="A", artist="X", genres=["pop", "dance pop"])
    same_genre = Track(id="b", name="B", artist="Y", genres=["pop"])
    other = Track(id="c", name="C", artist="Z", genres=["jazz"])
    one = [SkipRecord(track_id="a", genres=["pop", "dance pop"], by="host")]

    assert skip_penalty(skipped, one) == SKIP_TRACK_WEIGHT + SKIP_GENRE_WEIGHT  # two shared genres count once
    assert skip_penalty(same_genre, one) == SKIP_GENRE_WEIGHT
    assert 0 < skip_penalty(same_genre, one) < skip_penalty(skipped, one)
    assert skip_penalty(other, one) == 0
    assert skip_penalty(skipped, []) == 0

    many = one * 50
    assert skip_penalty(skipped, many) == SKIP_TRACK_CAP * SKIP_TRACK_WEIGHT + SKIP_GENRE_CAP * SKIP_GENRE_WEIGHT
    assert skip_penalty(skipped, many) <= 0.2  # never more than five votes' worth


# ── recording ──────────────────────────────────────

def test_next_press_records_a_skip_with_track_source_who_and_time(client: TestClient):
    code = _party(client)
    hdr = host_headers(code)
    assert client.post(f"/party/{code}/add-track", headers=hdr, json=YT).json()["added"] is True
    assert client.post(f"/party/{code}/play", headers=hdr, json={"track_id": YT["id"]}).status_code == 200
    seq = PARTIES[code].now_playing.seq

    assert client.post(f"/party/{code}/next", headers=hdr, json={"expected_seq": seq, "skipped": True}).status_code == 200

    [s] = PARTIES[code].skips
    assert (s.track_id, s.source, s.genres, s.by) == (YT["id"], "youtube", ["funk"], "host")
    assert s.at > 0


def test_a_track_that_ends_or_a_stale_press_is_not_a_skip(client: TestClient):
    code = _party(client)
    first = _ids(code)[0]
    _skip(client, code, first, skipped=False)  # track ended: the player calls next without skipped
    assert PARTIES[code].skips == []
    stale = PARTIES[code].now_playing.seq - 1
    client.post(f"/party/{code}/next", headers=host_headers(code), json={"expected_seq": stale, "skipped": True})
    assert PARTIES[code].skips == []


def test_guests_cannot_record_skips(client: TestClient):
    code = _party(client)
    guest = client.post(f"/party/{code}/join", json={"display_name": "Di", "genre": "jazz"}).json()
    r = client.post(f"/party/{code}/next", headers={"X-User-Key": guest["user_key"]}, json={"skipped": True})
    assert r.status_code == 403
    assert PARTIES[code].skips == []


# ── ranking ────────────────────────────────────────

def test_a_skipped_track_moves_down_and_its_genre_loses_a_little(client: TestClient):
    # Two guests bring 24 tracks, under the 25-track playlist, so no guest track is trimmed and each
    # one can be compared before and after; only the one padding slot may change.
    code = _party(client, ("pop", "rock"))
    before_ids, before = _ids(code), _scores(code)
    target = before_ids[1]
    target_genres = {g.lower() for g in PARTIES[code].queue[1].track.genres}

    _skip(client, code, target)
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    after_ids, after = _ids(code), _scores(code)

    assert after_ids.index(target) > before_ids.index(target)
    near = {"abs": 2e-4}  # scores are stored rounded to 4 places
    assert before[target] - after[target] == pytest.approx(SKIP_TRACK_WEIGHT + SKIP_GENRE_WEIGHT, **near)
    compared = 0
    for q in PARTIES[code].queue:
        if q.track.id == target or q.track.id not in before:
            continue
        compared += 1
        shares = bool({g.lower() for g in q.track.genres} & target_genres)
        lost = before[q.track.id] - after[q.track.id]
        assert lost == pytest.approx(SKIP_GENRE_WEIGHT if shares else 0, **near), q.track.id  # lighter, only that genre
    assert compared >= 23  # every guest track but the skipped one


def test_skips_stay_inside_their_party(client: TestClient):
    a, b = _party(client), _party(client)
    b_before = _scores(b)
    _skip(client, a, _ids(a)[0])
    client.post(f"/party/{b}/generate-queue", headers=host_headers(b))
    assert PARTIES[b].skips == []
    assert _scores(b) == b_before


# ── persistence ────────────────────────────────────

def test_skips_survive_a_restart_and_still_shape_the_ranking(client: TestClient, room_file):
    code = _party(client)
    target = _ids(code)[1]
    _skip(client, code, target)
    key = PARTIES[code].host_key
    saved = [s.model_dump() for s in PARTIES[code].skips]
    client.post(f"/party/{code}/generate-queue", headers=host_headers(code))
    ranked = _ids(code)

    PARTIES.clear()  # simulate the restart inside this process
    with TestClient(main.app) as fresh:
        assert [s.model_dump() for s in PARTIES[code].skips] == saved
        assert fresh.post(f"/party/{code}/generate-queue", headers={"X-Host-Key": key}).status_code == 200
        assert _ids(code) == ranked  # same penalised order after the restart


def test_with_trimming_a_skipped_track_can_lose_its_slot_to_the_same_guests_next_track(client: TestClient):
    """Skips and the 25-track trim together: three guests bring 36 tracks, so each gets about 8 turns.
    A skip pushes the guest's weakest picked track below their next candidate, so it drops out and
    that guest's next-best track takes the turn: the guest's share stays the same."""
    code = _party(client)  # pop, rock, edm: more candidates than the playlist holds
    own = [{t.id for t in m.candidate_tracks} for m in PARTIES[code].members]
    bo, others = own[1], own[0] | own[2]
    before = _scores(code)
    picked = sorted((t for t in bo if t in before and t not in others), key=before.__getitem__)
    target = picked[0]  # Bo's weakest track that only Bo brought
    bo_share = len(bo & set(before))

    _skip(client, code, target)
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    after = set(_ids(code))

    assert len(after) == 25
    assert target not in after
    assert len(bo & after) == bo_share  # the turn went to another of Bo's tracks
    assert (bo & after) - set(before)  # one Bo track that was trimmed before is in now


def test_next_while_paused_is_not_a_skip(client: TestClient):
    code = _party(client)
    hdr = host_headers(code)
    assert client.post(f"/party/{code}/add-track", headers=hdr, json=YT).json()["added"] is True
    assert client.post(f"/party/{code}/play", headers=hdr, json={"track_id": YT["id"]}).status_code == 200
    seq = PARTIES[code].now_playing.seq
    assert client.post(f"/party/{code}/playback", headers=hdr,
                       json={"seq": seq, "is_playing": False, "position_ms": 5000}).json()["changed"] is True

    assert client.post(f"/party/{code}/next", headers=hdr, json={"expected_seq": seq, "skipped": True}).status_code == 200
    assert PARTIES[code].skips == []
