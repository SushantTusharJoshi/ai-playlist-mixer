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


def test_always_kept_tracks_stay_even_past_the_size():
    """`keep` (Generate passes the now-playing track) is never trimmed, even when it alone exceeds the size."""
    keep = {f"k{i}" for i in range(32)}
    ranked = [_item(f"k{i}", 0.5) for i in range(32)] + [_item("g", 0.9)]
    users = [UserProfile(id="u", display_name="U", candidate_tracks=[Track(id="g", name="g", artist="x")])]
    out = select_playlist(ranked, users, keep=keep, target=25)
    assert len(out) == 32 and "g" not in {q.track.id for q in out}
    assert {q.track.id for q in out} == keep

    # What Generate does: one playing track, scored lowest, against 30 better candidates.
    users = [UserProfile(id="u", display_name="U", candidate_tracks=[Track(id=f"c{i}", name="c", artist="x") for i in range(30)])]
    ranked = [_item(f"c{i}", 0.9 - i * 0.01) for i in range(30)] + [_item("np", 0.01)]
    ids = [q.track.id for q in select_playlist(ranked, users, keep={"np"}, target=25)]
    assert len(ids) == 25 and "np" in ids
    assert set(ids) - {"np"} == {f"c{i}" for i in range(24)}  # the playing track takes one slot of 25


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


def test_one_guest_hand_adding_25_tracks_does_not_crowd_out_the_others(client: TestClient):
    """Each kept hand-added track counts as that guest's turn, so the other guests still get theirs."""
    code = client.post("/party/create", json={}).json()["code"]
    keys = [client.post(f"/party/{code}/join", json={"display_name": n, "genre": g}).json()["user_key"]
            for n, g in [("Ann", "pop"), ("Bo", "rock"), ("Cy", "edm")]]
    mine = [f"yt-a{i:02d}0000000" for i in range(25)]
    for tid in mine:
        assert client.post(f"/party/{code}/add-track", headers={"X-User-Key": keys[0]},
                           json={"id": tid, "name": tid, "artist": "x"}).json()["added"]
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200

    queue = PARTIES[code].queue
    ids = {q.track.id for q in queue}
    ann, bo, cy = _own(code)
    assert len(queue) == 25
    assert len(bo & ids) >= 25 // 3 and len(cy & ids) >= 25 // 3  # Bo and Cy still get an even share
    ann_tracks = (set(mine) | ann) & ids
    assert 1 <= len(ann_tracks) <= -(-25 // 3)  # Ann's turns: at most one more than an even share
    assert ann_tracks <= set(mine)  # Ann's turns go to the tracks she added first
    assert all(any(r == "added by Ann" for r in q.reasons) for q in queue if q.track.id in mine)


def test_hand_added_tracks_take_their_owners_turns_in_the_selection():
    users = [UserProfile(id=u, display_name=u, candidate_tracks=[Track(id=f"{u}{i}", name="t", artist="x") for i in range(10)])
             for u in ("a", "b")]
    ranked = [_item(f"h{i}", 0.99 - i * 0.001) for i in range(10)]  # a's hand-added, all scored highest
    ranked += [_item(f"{u}{i}", 0.5 - i * 0.001) for u in ("a", "b") for i in range(10)]
    ranked.sort(key=lambda q: q.score, reverse=True)
    out = select_playlist(ranked, users, keep=set(), target=10, added={f"h{i}": "a" for i in range(10)})
    ids = [q.track.id for q in out]
    assert sorted(i for i in ids if i.startswith("h")) == [f"h{i}" for i in range(5)]  # a's 5 turns, best first
    assert sorted(i for i in ids if i.startswith("b")) == [f"b{i}" for i in range(5)]  # b's 5 turns
    assert not any(i.startswith("a") for i in ids)


def test_older_saves_without_added_by_find_the_owner_by_the_credit_name(client: TestClient):
    """Queue items saved before added_by existed: the "added by <name>" credit picks the guest whose turns they take."""
    code = client.post("/party/create", json={}).json()["code"]
    keys = [client.post(f"/party/{code}/join", json={"display_name": n, "genre": g}).json()["user_key"]
            for n, g in [("Ann", "pop"), ("Bo", "rock"), ("Cy", "edm")]]
    mine = [f"yt-o{i:02d}0000000" for i in range(25)]
    for tid in mine:
        client.post(f"/party/{code}/add-track", headers={"X-User-Key": keys[0]}, json={"id": tid, "name": tid, "artist": "x"})
    for q in PARTIES[code].queue:
        assert q.added_by.startswith("user-")
        q.added_by = ""  # as an older save would have it
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200

    ids = {q.track.id for q in PARTIES[code].queue}
    ann, bo, cy = _own(code)
    ann_tracks = (set(mine) | ann) & ids
    # Matched to Ann, her hand-added tracks fill Ann's own turns (a name not matched to a guest would
    # get turns of its own on top of Ann's).
    assert 1 <= len(ann_tracks) <= -(-25 // 3) and ann_tracks <= set(mine)
    assert len(bo & ids) >= 25 // 3 and len(cy & ids) >= 25 // 3


def test_a_hand_added_track_in_another_guests_candidates_keeps_its_credit_and_adders_turn(client: TestClient):
    """README "How fairness works" step 1: a hand-added track keeps its "added by" credit and competes for its
    adder's turns, also when the same catalog track is one of another guest's candidates."""
    code = _generate(client, AVAILABLE_GENRES[:7])  # seven guests, trimmed to 25 by turns
    hdr = host_headers(code)
    first, second = PARTIES[code].members[:2]
    ids = {q.track.id for q in PARTIES[code].queue}
    # A track of the first guest's candidates that lost every turn in the first Generate.
    track = next(t for t in reversed(first.candidate_tracks) if t.id not in ids)
    second_key = next(k for k, uid in PARTIES[code].member_keys.items() if uid == second.id)
    sent = {**track.model_dump(), "youtube_id": "abcdefghijk"}  # as added from a YouTube match
    added = client.post(f"/party/{code}/add-track", headers={"X-User-Key": second_key}, json=sent)
    assert added.json()["added"]

    for _ in range(2):  # and it stays credited when Generate runs again
        assert client.post(f"/party/{code}/generate-queue", headers=hdr).status_code == 200
        item = next((q for q in PARTIES[code].queue if q.track.id == track.id), None)
        assert item is not None, "the hand-added track was dropped"
        assert f"added by {second.display_name}" in item.reasons
        assert item.added_by == second.id
        assert item.track.youtube_id == "abcdefghijk"  # it keeps the source it was added with
        assert len(PARTIES[code].queue) == 25


def test_a_hand_added_track_that_is_another_guests_candidate_is_a_turn_for_its_adder_only():
    users = [UserProfile(id=u, display_name=u, candidate_tracks=[Track(id=f"{u}{i}", name="t", artist="x") for i in range(10)])
             for u in ("a", "b")]
    ranked = [_item(f"{u}{i}", 0.9 - i * 0.01 - (0.001 if u == "b" else 0)) for u in ("a", "b") for i in range(10)]
    ranked.sort(key=lambda q: q.score, reverse=True)
    # b added a0 by hand: a0 is b's turn, so a still gets five turns with its other tracks.
    out = select_playlist(ranked, users, keep=set(), target=10, added={"a0": "b"})
    ids = {q.track.id for q in out}
    assert ids == {"a1", "a2", "a3", "a4", "a5", "a0", "b0", "b1", "b2", "b3"}
