"""Generated playlists hold 20 to 30 tracks (default 25): pad when guests bring few, trim fairly when
they bring many, keep hand-added and now-playing tracks, and keep the genre rerank."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import main
from app.agents.fairness_agent import FairnessAgent
from app.agents.ranking_agent import PADDED_REASON, playlist_target, select_playlist
from app.data import AVAILABLE_GENRES, PARTIES
from app.models.schemas import QueueItem, Track, UserProfile
from tests.conftest import host_headers


def _generate(client: TestClient, genres: list[str]) -> str:
    code = client.post("/party/create", json={}).json()["code"]
    for i, genre in enumerate(genres):
        assert client.post(f"/party/{code}/join", json={"display_name": f"G{i}", "genre": genre}).status_code == 200
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    return code


def _own(code: str) -> list[set[str]]:
    return [{t.id for t in m.candidate_tracks} for m in PARTIES[code].members]


def _item(tid: str, score: float, genres=("g",)) -> QueueItem:
    return QueueItem(track=Track(id=tid, name=tid, artist="a", genres=list(genres)), score=score)


def test_the_size_defaults_to_25_and_stays_between_20_and_30():
    assert main.settings.playlist_size == 25
    assert playlist_target(25) == 25
    assert playlist_target(5) == 20
    assert playlist_target(99) == 30


def test_few_guest_tracks_are_padded_from_the_pool_to_25(client: TestClient):
    code = _generate(client, ["jazz"])  # one guest brings 12 tracks
    queue = PARTIES[code].queue
    ids = {q.track.id for q in queue}
    assert len(queue) == 25
    assert _own(code)[0] <= ids  # every guest track is in
    padded = [q for q in queue if PADDED_REASON in q.reasons]
    assert len(padded) == 25 - len(_own(code)[0])
    assert not {q.track.id for q in padded} & _own(code)[0]


def test_padding_takes_the_best_scored_other_candidates():
    users = [UserProfile(id="u", display_name="U", candidate_tracks=[Track(id="a", name="a", artist="x")])]
    ranked = [_item("p1", 0.9), _item("a", 0.8), _item("p2", 0.7), _item("p3", 0.1)]
    out = select_playlist(ranked, users, keep=set(), target=3)
    assert [q.track.id for q in out] == ["p1", "a", "p2"]


def test_many_guest_tracks_are_trimmed_to_25_with_a_fair_share_each(client: TestClient):
    code = _generate(client, AVAILABLE_GENRES[:7])  # seven guests, about 80 tracks
    queue = PARTIES[code].queue
    ids = {q.track.id for q in queue}
    assert len(queue) == 25
    for own in _own(code):
        assert len(own & ids) >= 25 // 7, own  # nobody is left with fewer than an even share


def test_trim_takes_turns_instead_of_cutting_by_score():
    loud = UserProfile(id="a", display_name="A", candidate_tracks=[Track(id=f"a{i}", name="t", artist="x") for i in range(20)])
    quiet = UserProfile(id="b", display_name="B", candidate_tracks=[Track(id=f"b{i}", name="t", artist="x") for i in range(20)])
    ranked = [_item(f"a{i}", 0.9 - i * 0.001) for i in range(20)] + [_item(f"b{i}", 0.5 - i * 0.001) for i in range(20)]
    out = select_playlist(ranked, [loud, quiet], keep=set(), target=20)
    ids = [q.track.id for q in out]
    assert len(ids) == 20
    assert sum(i.startswith("a") for i in ids) == 10 and sum(i.startswith("b") for i in ids) == 10
    assert {f"b{i}" for i in range(10)} <= set(ids)  # each guest's best ten
    assert [q.score for q in out] == sorted((q.score for q in out), reverse=True)


def test_hand_added_tracks_are_kept_and_count_toward_the_size(client: TestClient):
    code = _generate(client, AVAILABLE_GENRES[:7])
    hdr = host_headers(code)
    added = [f"yt-{'abcdefghij'[i]}0000000000" for i in range(3)]
    for tid in added:
        assert client.post(f"/party/{code}/add-track", headers=hdr, json={"id": tid, "name": tid, "artist": "x"}).json()["added"]
    client.post(f"/party/{code}/generate-queue", headers=hdr)
    ids = [q.track.id for q in PARTIES[code].queue]
    assert len(ids) == 25 and set(added) <= set(ids)


def test_more_hand_added_tracks_than_the_size_are_all_kept():
    ranked = [_item(f"h{i}", 0.5) for i in range(32)] + [_item("g", 0.9)]
    users = [UserProfile(id="u", display_name="U", candidate_tracks=[Track(id="g", name="g", artist="x")])]
    out = select_playlist(ranked, users, keep={f"h{i}" for i in range(32)}, target=25)
    assert len(out) == 32 and "g" not in {q.track.id for q in out}


def test_the_size_is_configurable(client: TestClient, monkeypatch):
    for size in (20, 30):
        monkeypatch.setattr(main.settings, "playlist_size", size)
        assert len(PARTIES[_generate(client, ["jazz"])].queue) == size
        assert len(PARTIES[_generate(client, AVAILABLE_GENRES[:7])].queue) == size


def test_generating_again_does_not_pile_up_padding_or_drop_the_playing_track(client: TestClient):
    code = _generate(client, AVAILABLE_GENRES[:7])
    hdr = host_headers(code)
    last = PARTIES[code].queue[-1].track
    client.post(f"/party/{code}/now-playing", headers=hdr, json={"track_id": last.id, "name": last.name, "artist": last.artist})
    client.post(f"/party/{code}/join", json={"display_name": "Late", "genre": "jazz"})  # changes the trim
    for _ in range(3):
        client.post(f"/party/{code}/generate-queue", headers=hdr)
    ids = [q.track.id for q in PARTIES[code].queue]
    assert len(ids) == 25 and last.id in ids

    solo = _generate(client, ["jazz"])
    for _ in range(3):
        client.post(f"/party/{solo}/generate-queue", headers=host_headers(solo))
    assert len(PARTIES[solo].queue) == 25  # padding from earlier runs is not kept as if hand-added


def test_the_genre_rerank_still_orders_the_bounded_playlist(client: TestClient):
    for genres in (["jazz"], AVAILABLE_GENRES[:7]):
        queue = PARTIES[_generate(client, genres)].queue
        by_score = sorted(queue, key=lambda q: q.score, reverse=True)
        assert [q.track.id for q in FairnessAgent().rerank(by_score)] == [q.track.id for q in queue]
