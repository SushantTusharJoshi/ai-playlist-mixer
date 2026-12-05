"""Energy arc over the night (ENERGY_ARC, off by default): the rerank prefers a gentle rise to a peak and a
wind-down at the end, and when the genre rule leaves only big energy steps it takes the gentlest one; votes beat
the arc. GENTLE_FORCED_STEP (off by default) adds only the gentlest-step rule, without the arc. The chosen tracks
(the fair turns) never change; only their order does. With both settings off, today's order is unchanged."""
from __future__ import annotations

import hashlib
import random
import statistics

import pytest
from fastapi.testclient import TestClient

from app import main
from app.agents.fairness_agent import FairnessAgent, arc_level, arc_order, arc_targets, reorder_after_vote
from app.data import PARTIES
from app.models.schemas import QueueItem, Track
from app.playback import next_candidates
from benchmarks.fairness import longest_shared_genre_run
from tests.conftest import host_headers
from tests.test_energy_transitions import _big_jumps, _genre_clashes, _item


def _ids(queue: list[QueueItem]) -> list[str]:
    return [q.track.id for q in queue]


def _thirds(queue: list[QueueItem]) -> tuple[float, float, float]:
    """Mean energy of the first fifth, of the stretch around the peak (55% to 80%), and of the last fifth."""
    e = [q.track.energy for q in queue]
    n = len(e)
    return statistics.mean(e[:n // 5]), statistics.mean(e[int(n * 0.55):int(n * 0.8)]), statistics.mean(e[-(n // 5):])


# 15 tracks, each its own genre (so the genre rule never decides), scores falling, energies mixed.
ENERGIES = [0.9, 0.3, 0.8, 0.5, 0.95, 0.4, 0.7, 0.6, 0.85, 0.35, 0.65, 0.55, 0.75, 0.45, 0.88]
FIXED = [_item(f"t{i:02d}", 1.0 - i * 0.01, e) for i, e in enumerate(ENERGIES)]


def _benchmark_playlists(seeds=range(10)):
    """25-track playlists (what Generate builds) for the benchmark's five guest mixes."""
    from app.agents.ranking_agent import select_playlist
    from benchmarks.fairness import MIXES, make_guests, ranking_agent
    for genres in MIXES.values():
        for seed in seeds:
            guests = make_guests(genres, random.Random(seed))
            yield select_playlist(ranking_agent.rank(guests), guests, set(), 25)


def test_the_arc_is_off_by_default_and_todays_order_is_unchanged():
    assert main.settings.energy_arc is False
    assert main.settings.gentle_forced_step is False
    digest = hashlib.sha256()
    for chosen in _benchmark_playlists():
        for queue in (FairnessAgent().rerank(chosen), reorder_after_vote(chosen)):
            digest.update((",".join(_ids(queue)) + "\n").encode())
    # The same digest computed on main at d055511, before the arc existed.
    assert digest.hexdigest() == "b771efde968b7da9ce25bdac5cb4033d98e38c961dd23cea3b5ffa3fd449bcdd"


def test_the_arc_level_rises_gently_peaks_late_and_winds_down():
    levels = [arc_level(t / 10) for t in range(11)]
    peak = levels.index(max(levels))
    assert peak == 7  # 70% of the night
    assert all(a < b for a, b in zip(levels[:peak], levels[1:peak + 1], strict=False))  # rises
    assert all(a > b for a, b in zip(levels[peak:], levels[peak + 1:], strict=False))  # winds down
    assert levels[-1] < levels[peak] and levels[0] < levels[peak]


def test_targets_come_from_the_queues_own_energies():
    calm = [0.2, 0.25, 0.3, 0.35, 0.4]
    targets = arc_targets(calm)
    assert set(targets) <= set(calm)  # a calm room gets a calm arc, never a target it cannot meet
    assert targets[0] < max(targets) and targets[-1] < max(targets)


def test_a_fixed_set_rises_to_a_peak_and_winds_down_with_the_same_tracks():
    off = FairnessAgent().rerank(FIXED)
    on = FairnessAgent().rerank(FIXED, arc=True)
    assert sorted(_ids(on)) == sorted(_ids(FIXED))  # same tracks, only the order changes
    start, peak, end = _thirds(on)
    assert start < peak and end < peak
    off_start, off_peak, _ = _thirds(off)
    assert not off_start < off_peak  # today's order opens on its liveliest tracks
    # energies 0.5 0.3 0.4 0.7 0.6 0.8 0.85 0.9 0.95 0.75 0.65 0.88 0.55 0.45 0.35
    assert _ids(on) == ["t03", "t01", "t05", "t06", "t07", "t02", "t08", "t00", "t04",
                        "t12", "t10", "t14", "t11", "t13", "t09"]
    assert _big_jumps(on) < _big_jumps(off)


def test_a_forced_big_step_takes_the_gentler_genre_fit():
    # After a (energy 0.1) every genre fit is a big step: b 0.8 away, c 0.4 away. Today b goes next (best score).
    queue = [_item("a", 1.0, 0.1, ["pop"]), _item("b", 0.9, 0.9, ["jazz"]), _item("c", 0.8, 0.5, ["rock"])]
    assert _ids(FairnessAgent().rerank(queue)) == ["a", "b", "c"]
    assert _ids(FairnessAgent().rerank(queue, arc=True)) == ["a", "c", "b"]


def test_the_gentler_pick_never_pushes_the_next_turn_into_the_genre_fallback():
    """The PR #41 review case, with the arc on: t2 after t0 would leave t1 and t3 no genre fit."""
    queue = [_item("t0", 0.9, 0.79, ["latin", "rock"]), _item("t1", 0.8, 0.24, ["edm", "pop"]),
             _item("t2", 0.7, 0.79, ["jazz", "edm"]), _item("t3", 0.6, 0.64, ["jazz"])]
    genre_only = FairnessAgent().rerank(queue, max_energy_jump=None)
    on = FairnessAgent().rerank(queue, arc=True)
    assert _genre_clashes(on) <= _genre_clashes(genre_only)
    # After t2 the arc would like t3 (same energy), but then latin and rock are both in the last two picks and
    # nothing left fits: t0, the best-scored genre fit, goes instead, even though its step is big.
    queue = [_item("t0", 1.0, 0.8, ["rock"]), _item("t1", 0.9, 0.5, ["latin"]),
             _item("t2", 0.8, 0.2, ["pop", "latin"]), _item("t3", 0.7, 0.2, ["rock"]), _item("t4", 0.6, 0.9, ["rock"])]
    on = FairnessAgent().rerank(queue, arc=True)
    assert _ids(on) == ["t2", "t0", "t4", "t1", "t3"]
    assert _genre_clashes(on) == 2  # 3 if t3 went second


def test_a_crowded_genre_is_not_piled_up_at_the_end():
    # Four pop tracks out of seven: pop needs every third slot. Without the crowded rule the arc saves pop for
    # later and ends on t1, t2, t3, t6 (four pop in a row); with it pop is spread out.
    queue = [_item("t0", 1.0, 0.3, ["edm"]), _item("t1", 0.95, 0.8, ["pop"]), _item("t2", 0.9, 0.6, ["pop"]),
             _item("t3", 0.85, 0.8, ["pop"]), _item("t4", 0.8, 0.3, ["latin"]), _item("t5", 0.75, 0.4, ["rock"]),
             _item("t6", 0.7, 0.3, ["pop"])]
    on = FairnessAgent().rerank(queue, arc=True)
    assert _ids(on) == ["t2", "t0", "t5", "t6", "t4", "t1", "t3"]
    assert longest_shared_genre_run([q.track for q in on]) == 2
    assert _genre_clashes(on) == 2


def test_a_track_with_no_genre_is_not_held_back_by_the_crowded_rule():
    # A hand-added search result has no genres. Every genre is crowded near the end; the genre-less track still
    # takes its turn by the arc instead of waiting for the very end.
    queue = [_item("a", 0.9, 0.5, ["pop"]), Track(id="s", name="s", artist="x", genres=[], energy=0.5),
             _item("b", 0.7, 0.9, ["rock"])]
    queue = [q if isinstance(q, QueueItem) else QueueItem(track=q, score=0.8) for q in queue]
    assert _ids(FairnessAgent().rerank(queue, arc=True))[:2] == ["a", "s"]


def test_a_queue_built_mid_party_continues_the_arc():
    fresh = FairnessAgent().rerank(FIXED, arc=True)
    later = FairnessAgent().rerank(FIXED, arc=True, played=len(FIXED))  # half the night already played
    assert later[0].track.energy > fresh[0].track.energy  # no restart from the calmest track
    assert arc_targets(ENERGIES, len(ENERGIES))[0] > arc_targets(ENERGIES)[0]


def test_play_order_starts_at_the_playing_track_and_steps_gently_from_it():
    by_score = list(FIXED)
    history = ["gone1", "t00", "t01"]  # two played tracks are still in the queue
    order = arc_order(by_score, playing="t04", history=history)  # t04 (0.95) is playing
    assert sorted(_ids(order)) == sorted(_ids(FIXED))
    assert order[0].track.id == "t04"
    assert set(_ids(order[-2:])) == {"t00", "t01"}  # played tracks last: Next skips them
    assert abs(order[1].track.energy - 0.95) <= 0.3  # the first step is from the playing track
    rest = [q for q in by_score if q.track.id not in {"t04", "t00", "t01"}]
    # three played tracks and the playing one are behind the rest of the night
    assert order[1:-2] == FairnessAgent().rerank(rest, arc=True, played=4, before=[order[0]])


def test_across_the_benchmark_parties_the_arc_shows_without_costing_genre_spread():
    totals = {False: [0, 0, 0, 0, []], True: [0, 0, 0, 0, []]}
    for chosen in _benchmark_playlists():
        for arc, t in totals.items():
            queue = FairnessAgent().rerank(chosen, arc=arc)
            assert sorted(_ids(queue)) == sorted(_ids(chosen))
            start, peak, end = _thirds(queue)
            t[0] += _big_jumps(queue)
            t[1] += _genre_clashes(queue)
            t[2] += longest_shared_genre_run([q.track for q in queue])
            t[3] += start < peak > end
            t[4].append((start, peak))
    off, on = totals[False], totals[True]
    assert on[0] < off[0]  # fewer big energy jumps
    assert on[1] <= off[1]  # no more genre clashes
    assert on[2] <= off[2]  # no longer same-genre runs
    assert on[3] > 2 * off[3]  # the rise-and-wind-down shape holds in more than twice as many playlists
    assert statistics.mean(s for s, _ in on[4]) < statistics.mean(s for s, _ in off[4])  # calmer opening


@pytest.fixture()
def arc_on(monkeypatch):
    monkeypatch.setattr(main.settings, "energy_arc", True)


def _seven_genre_party(client: TestClient) -> str:
    code = client.post("/party/create", json={}).json()["code"]
    for i, genre in enumerate(["jazz", "edm", "indie", "hip hop", "r&b", "latin", "rock"]):
        assert client.post(f"/party/{code}/join", json={"display_name": f"G{i}", "genre": genre}).status_code == 200
    return code


def test_generate_and_votes_follow_the_arc_when_the_setting_is_on(client: TestClient, arc_on):
    code = _seven_genre_party(client)
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    queue = PARTIES[code].queue
    by_score = sorted(queue, key=lambda q: q.score, reverse=True)
    assert _ids(queue) == _ids(FairnessAgent().rerank(by_score, arc=True))
    assert _ids(queue) != _ids(FairnessAgent().rerank(by_score))  # the setting changes the order

    # Mid-party: queue[5] is playing, four queue tracks and two others were played before it.
    p = PARTIES[code]
    playing = queue[5].track.id
    p.now_playing.track_id = playing
    p.history = ["gone1", "gone2"] + _ids(queue[:4])
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    queue = p.queue
    ids = _ids(queue)
    played_here = [i for i in ids if i in set(p.history)]  # played tracks Generate picked again
    assert ids[0] == playing
    assert set(ids[len(ids) - len(played_here):]) == set(played_here)  # played tracks go last
    middle = queue[1:len(queue) - len(played_here)]
    rest = sorted(middle, key=lambda q: q.score, reverse=True)
    assert _ids(middle) == _ids(FairnessAgent().rerank(rest, arc=True, played=6 + 1, before=queue[:1]))
    assert _ids(next_candidates(p)) == _ids(middle)  # Next walks the arc from where the night is

    voted = queue[-1].track.id
    reply = client.post(f"/party/{code}/vote", json={"track_id": voted, "value": 1}, headers=host_headers(code))
    assert reply.status_code == 200
    queue = p.queue
    assert queue[0].track.id == playing
    assert _ids(queue) == _ids(reorder_after_vote(queue, arc=True, playing=playing, history=p.history))


def test_generate_keeps_todays_order_when_the_setting_is_off(client: TestClient):
    code = _seven_genre_party(client)
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    queue = PARTIES[code].queue
    by_score = sorted(queue, key=lambda q: q.score, reverse=True)
    assert _ids(queue) == _ids(FairnessAgent().rerank(by_score))


# Follow-ups: the gentler forced step as its own setting (GENTLE_FORCED_STEP), and votes beat the arc.

def test_the_gentler_forced_step_works_without_the_arc():
    # After a (energy 0.1) every genre fit is a big step: b 0.8 away, c 0.4 away.
    queue = [_item("a", 1.0, 0.1, ["pop"]), _item("b", 0.9, 0.9, ["jazz"]), _item("c", 0.8, 0.5, ["rock"])]
    assert _ids(FairnessAgent().rerank(queue)) == ["a", "b", "c"]  # today: the best-scored fit
    assert _ids(FairnessAgent().rerank(queue, gentle_forced=True)) == ["a", "c", "b"]
    assert _ids(FairnessAgent().rerank(queue, arc=True)) == ["a", "c", "b"]  # the arc keeps using it


def test_the_gentler_forced_step_never_pushes_the_next_turn_into_the_genre_fallback():
    # c is the gentler step after a, but after a and c (pop, rock) b (jazz, rock) would not fit: b goes.
    queue = [_item("a", 1.0, 0.1, ["pop"]), _item("b", 0.9, 0.9, ["jazz", "rock"]), _item("c", 0.8, 0.5, ["rock"])]
    assert _ids(FairnessAgent().rerank(queue, gentle_forced=True)) == ["a", "b", "c"]


def test_across_the_benchmark_parties_the_gentler_forced_step_shrinks_the_biggest_steps():
    def biggest(queue):
        return max(abs(a.track.energy - b.track.energy) for a, b in zip(queue, queue[1:], strict=False))
    off, on, off_clash, on_clash = [], [], 0, 0
    for chosen in _benchmark_playlists():
        a, b = FairnessAgent().rerank(chosen), FairnessAgent().rerank(chosen, gentle_forced=True)
        assert sorted(_ids(b)) == sorted(_ids(chosen))
        off.append(biggest(a))
        on.append(biggest(b))
        off_clash += _genre_clashes(a)
        on_clash += _genre_clashes(b)
    assert statistics.mean(on) < statistics.mean(off)
    assert on_clash <= off_clash


def _voted(item: QueueItem, votes: int) -> QueueItem:
    return item.model_copy(update={"votes": votes})


def test_votes_beat_the_arc():
    # t00 is best-scored and lively (0.9); without votes the arc holds it for the peak (slot 7).
    assert _ids(FairnessAgent().rerank(FIXED, arc=True)).index("t00") == 7
    # Upvoted, it keeps its score slot: first.
    queue = [_voted(q, 1) if q.track.id == "t00" else q for q in FIXED]
    assert _ids(FairnessAgent().rerank(queue, arc=True))[0] == "t00"


def test_an_upvoted_track_is_never_placed_after_a_lower_scored_track():
    upvoted = {"t04", "t08"}  # lively (0.95, 0.85), scored 0.96 and 0.92
    queue = [_voted(q, 2) if q.track.id in upvoted else q for q in FIXED]
    order = FairnessAgent().rerank(queue, arc=True)
    for i, q in enumerate(order):
        if q.track.id in upvoted:
            assert all(p.score > q.score for p in order[:i])
    # a downvoted or unvoted track is still placed by the arc
    downvoted = [_voted(q, -1) if q.track.id == "t00" else q for q in FIXED]
    assert _ids(FairnessAgent().rerank(downvoted, arc=True)).index("t00") > 0


def test_generate_and_votes_use_the_gentler_forced_step_setting(client: TestClient, monkeypatch):
    monkeypatch.setattr(main.settings, "gentle_forced_step", True)
    # A hip hop and jazz party: here the setting changes the order (on the seven-genre party it does not).
    code = client.post("/party/create", json={}).json()["code"]
    for i, genre in enumerate(["hip hop", "jazz"]):
        assert client.post(f"/party/{code}/join", json={"display_name": f"G{i}", "genre": genre}).status_code == 200
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    queue = PARTIES[code].queue
    by_score = sorted(queue, key=lambda q: q.score, reverse=True)
    assert _ids(queue) == _ids(FairnessAgent().rerank(by_score, gentle_forced=True))
    assert _ids(queue) != _ids(FairnessAgent().rerank(by_score))  # the setting is used
    voted = queue[-1].track.id
    assert client.post(f"/party/{code}/vote", json={"track_id": voted, "value": 1},
                       headers=host_headers(code)).status_code == 200
    queue = PARTIES[code].queue
    assert _ids(queue) == _ids(reorder_after_vote(queue, gentle_forced=True))
