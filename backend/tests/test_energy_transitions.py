"""Energy transitions (proposal, Release 2 "Smooth Transitions"): the rerank avoids a big energy jump
between neighbours when one of the next few tracks that fit the genre rule steps more gently and the
turn after it still has a genre fit. Per turn the genre rule wins and the chosen tracks (fair turns)
never change; over a whole playlist the genre clashes can differ slightly (see README)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.agents.fairness_agent import MAX_ENERGY_JUMP, FairnessAgent, reorder_after_vote
from app.data import PARTIES
from app.models.schemas import QueueItem, Track
from tests.conftest import host_headers


def _item(tid: str, score: float, energy: float, genres=None) -> QueueItem:
    return QueueItem(track=Track(id=tid, name=tid, artist="a", genres=genres or [tid], energy=energy), score=score)


def _big_jumps(queue: list[QueueItem]) -> int:
    return sum(abs(a.track.energy - b.track.energy) > MAX_ENERGY_JUMP for a, b in zip(queue, queue[1:], strict=False))


def _genre_clashes(queue: list[QueueItem]) -> int:
    def g(q): return {x.lower() for x in q.track.genres}
    return sum(bool(g(q) & set().union(*(g(p) for p in queue[max(i - 2, 0):i]))) for i, q in enumerate(queue) if i)


def test_a_big_jump_gives_way_to_a_gentler_next_track():
    queue = [_item("a", 0.9, 0.2), _item("b", 0.8, 0.9), _item("c", 0.7, 0.3), _item("d", 0.6, 0.85)]
    old = FairnessAgent().rerank(queue, max_energy_jump=None)
    new = FairnessAgent().rerank(queue)
    assert [q.track.id for q in old] == ["a", "b", "c", "d"]  # score order: three big jumps
    assert [q.track.id for q in new] == ["a", "c", "b", "d"]  # one big jump left
    assert (_big_jumps(old), _big_jumps(new)) == (3, 1)


def test_the_genre_rule_still_wins_over_energy():
    # b is the gentle step after a, but shares a's genre; c fits the genre rule, so c goes next.
    queue = [_item("a", 0.9, 0.5, ["pop"]), _item("c", 0.8, 0.95, ["jazz"]), _item("b", 0.7, 0.5, ["pop"])]
    assert [q.track.id for q in FairnessAgent().rerank(queue)] == ["a", "c", "b"]


def test_a_track_is_passed_over_for_energy_at_most_once():
    # x is best-scored but far from everything; it waits one turn, then goes even though the jump is big.
    queue = [_item("s", 1.0, 0.2), _item("x", 0.9, 0.95)] + [_item(f"t{i}", 0.8 - i * 0.01, 0.2) for i in range(6)]
    ids = [q.track.id for q in FairnessAgent().rerank(queue)]
    assert ids[:3] == ["s", "t0", "x"]


def test_only_the_next_few_tracks_are_looked_at():
    # the only gentle step is the last of many: too far down to jump ahead of better-scored tracks
    queue = [_item("s", 1.0, 0.1)] + [_item(f"h{i}", 0.9 - i * 0.01, 0.9) for i in range(6)] + [_item("g", 0.1, 0.1)]
    ids = [q.track.id for q in FairnessAgent().rerank(queue)]
    assert ids[1] == "h0" and ids[-1] == "g"


def test_generate_keeps_the_fair_turns_and_smooths_energy(client: TestClient):
    code = client.post("/party/create", json={}).json()["code"]
    for i, genre in enumerate(["jazz", "edm", "indie", "hip hop", "r&b", "latin", "rock"]):
        assert client.post(f"/party/{code}/join", json={"display_name": f"G{i}", "genre": genre}).status_code == 200
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    queue = PARTIES[code].queue
    by_score = sorted(queue, key=lambda q: q.score, reverse=True)
    genre_only = FairnessAgent().rerank(by_score, max_energy_jump=None)
    assert {q.track.id for q in queue} == {q.track.id for q in genre_only}  # same tracks: turns unchanged
    assert [q.track.id for q in queue] == [q.track.id for q in FairnessAgent().rerank(by_score)]
    assert _big_jumps(queue) < _big_jumps(genre_only)
    assert _genre_clashes(queue) <= _genre_clashes(genre_only)
    # votes keep the same rule
    assert [q.track.id for q in reorder_after_vote(queue)] == [q.track.id for q in FairnessAgent().rerank(by_score)]


def test_the_poll_and_generate_reply_carry_each_tracks_energy(client: TestClient):
    code = client.post("/party/create", json={}).json()["code"]
    client.post(f"/party/{code}/join", json={"display_name": "Ann", "genre": "edm"})
    body = client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).json()
    polled = client.get(f"/party/{code}/poll").json()
    for reply in (body, polled):
        assert all(0 <= q["energy"] <= 1 for q in reply["queue"])


def test_across_the_benchmark_parties_energy_jumps_drop_and_genre_runs_do_not_grow():
    """25-track playlists (what Generate builds) for the benchmark's five guest mixes, seeds 0 to 9."""
    import random

    from app.agents.ranking_agent import select_playlist
    from benchmarks.fairness import MIXES, longest_shared_genre_run, make_guests, ranking_agent

    totals = {None: [0, 0], MAX_ENERGY_JUMP: [0, 0]}
    for genres in MIXES.values():
        for seed in range(10):
            guests = make_guests(genres, random.Random(seed))
            chosen = select_playlist(ranking_agent.rank(guests), guests, set(), 25)
            for jump in totals:
                queue = FairnessAgent().rerank(chosen, max_energy_jump=jump)
                assert {q.track.id for q in queue} == {q.track.id for q in chosen}
                totals[jump][0] += _big_jumps(queue)
                totals[jump][1] += longest_shared_genre_run([q.track for q in queue])
    (off_jumps, off_runs), (on_jumps, on_runs) = totals[None], totals[MAX_ENERGY_JUMP]
    assert on_jumps < 0.8 * off_jumps
    assert on_runs <= off_runs


def test_the_energy_step_never_pushes_the_next_turn_into_the_genre_fallback():
    """Review of PR #41, should fix 1: taking t2 for its gentle step after t0 left no genre fit for the next turn."""
    queue = [_item("t0", 0.9, 0.79, ["latin", "rock"]), _item("t1", 0.8, 0.24, ["edm", "pop"]),
             _item("t2", 0.7, 0.79, ["jazz", "edm"]), _item("t3", 0.6, 0.64, ["jazz"])]
    genre_only = FairnessAgent().rerank(queue, max_energy_jump=None)
    new = FairnessAgent().rerank(queue)
    assert _genre_clashes(genre_only) == 1
    assert _genre_clashes(new) == 1  # was 2: t0, t2 left t1 and t3 no genre fit
    assert [q.track.id for q in new][:2] != ["t0", "t2"]
