"""A veto replacement prefers a track whose energy fits its neighbours (acceptance 2026-12-03: "veto
replacements ignore energy"). Same rule as the rerank's energy step: MAX_ENERGY_JUMP, ENERGY_LOOKAHEAD and
_next_turn_fits. The genre rule still wins, and nothing else in the queue changes."""
from __future__ import annotations

import random

from fastapi.testclient import TestClient

from app import main
from app.agents.fairness_agent import ENERGY_LOOKAHEAD, MAX_ENERGY_JUMP
from app.agents.ranking_agent import best_replacement
from app.data import PARTIES
from app.models.schemas import QueueItem, Track
from tests.conftest import host_headers


def item(tid: str, score: float, genre: str, energy: float) -> QueueItem:
    return QueueItem(track=Track(id=tid, name=tid, artist="a", genres=[genre], energy=energy), score=score)


BEFORE = [item("x", 0.5, "jazz", 0.5), item("y", 0.5, "pop", 0.5)]


def test_a_smoother_genre_fit_replaces_a_big_jump():
    ranked = [item("rock", 0.9, "rock", 0.95), item("edm", 0.8, "edm", 0.6)]
    assert best_replacement(ranked, set(), BEFORE).track.id == "edm"
    # the best track goes in when it already steps gently
    assert best_replacement([item("rock", 0.9, "rock", 0.7), *ranked[1:]], set(), BEFORE).track.id == "rock"


def test_the_track_after_the_slot_counts_as_a_neighbour():
    after = item("z", 0.5, "latin", 0.95)
    ranked = [item("rock", 0.9, "rock", 0.5), item("edm", 0.8, "edm", 0.75)]
    assert best_replacement(ranked, set(), BEFORE).track.id == "rock"  # no track after: 0.5 to 0.5 is fine
    assert best_replacement(ranked, set(), BEFORE, [after]).track.id == "edm"  # 0.5 to 0.95 is a jump; 0.75 fits both


def test_the_genre_rule_wins_over_energy():
    # "pop2" steps gently but shares pop with the track before the slot: the jumpy rock track goes in
    ranked = [item("rock", 0.9, "rock", 0.95), item("pop2", 0.8, "pop", 0.5)]
    assert best_replacement(ranked, set(), BEFORE).track.id == "rock"
    # with no genre fit at all there is no energy step: the best eligible track, as before
    only_pop = [item("pop2", 0.9, "pop", 0.95), item("pop3", 0.8, "jazz", 0.5)]
    assert best_replacement(only_pop, set(), BEFORE).track.id == "pop2"


def test_only_the_next_few_genre_fits_are_looked_at():
    jumpy = [item(f"j{i}", 0.9 - i / 100, g, 0.95) for i, g in enumerate(["rock", "edm", "latin", "country"])]
    assert len(jumpy) == ENERGY_LOOKAHEAD + 1
    ranked = [*jumpy, item("late", 0.5, "k-pop", 0.5)]  # smooth, but past the lookahead
    assert best_replacement(ranked, set(), BEFORE).track.id == "j0"
    assert best_replacement(ranked, {"j3"}, BEFORE).track.id == "late"  # now it is within the next three


def test_a_smoother_track_that_would_clash_with_the_track_after_is_not_taken():
    after = item("z", 0.5, "edm", 0.5)
    ranked = [item("rock", 0.9, "rock", 0.95), item("edm2", 0.8, "edm", 0.5), item("latin", 0.7, "latin", 0.6)]
    # edm2 steps gently but would put two edm tracks side by side: latin goes in
    assert best_replacement(ranked, set(), BEFORE, [after]).track.id == "latin"
    # with no other smooth fit, the best genre fit stays
    assert best_replacement(ranked, {"latin"}, BEFORE, [after]).track.id == "rock"


def test_a_smoother_track_that_would_clash_with_the_track_two_after_is_not_taken():
    """Review of PR #44: the slot is one of the two tracks before the second track after it."""
    before = [item("x", 0.5, "edm", 0.4), item("y", 0.5, "rock", 0.4)]
    after = [item("z", 0.5, "jazz", 0.4), item("w", 0.5, "pop", 0.4)]
    ranked = [item("latin", 0.9, "latin", 0.95), item("pop2", 0.8, "pop", 0.4), item("k", 0.7, "k-pop", 0.5)]
    # pop2 steps gently but would sit next-but-one to the pop track: k-pop goes in
    assert best_replacement(ranked, set(), before, after).track.id == "k"
    assert best_replacement(ranked, {"k"}, before, after).track.id == "latin"  # no other smooth fit
    assert best_replacement(ranked, {"k"}, before, after[:1]).track.id == "pop2"  # only one track after


def test_no_neighbours_means_the_best_genre_fit():
    ranked = [item("rock", 0.9, "rock", 0.95), item("edm", 0.8, "edm", 0.1)]
    assert best_replacement(ranked, set(), []).track.id == "rock"
    assert best_replacement(ranked, {"rock", "edm"}, []) is None


def _party(client: TestClient) -> str:
    code = client.post("/party/create", json={}).json()["code"]
    for i, g in enumerate(("pop", "rock", "edm", "jazz")):
        client.post(f"/party/{code}/join", json={"display_name": f"G{i}", "genre": g})
    assert client.post(f"/party/{code}/generate-queue", headers=host_headers(code)).status_code == 200
    return code


def _setup(p, slot: int) -> tuple[list[QueueItem], list[QueueItem], set[str]]:
    """The genre fits a veto at `slot` would choose from, best first, the two tracks before it, and the excluded ids."""
    pool = {t.id for u in p.members for t in u.candidate_tracks}
    padding = [t for tid, t in main.TRACK_CATALOG.items() if tid not in pool]
    ranked = main.ranking_agent.rank(p.members, votes=p.votes, extra=padding, skips=p.skips)
    exclude = {q.track.id for q in p.queue} | p.vetoed | set(p.history)
    before = p.queue[slot - 2:slot]
    recent = {g.lower() for q in before for g in q.track.genres}
    fits = [q for q in ranked if q.track.id not in exclude and not {g.lower() for g in q.track.genres} & recent]
    return fits[:ENERGY_LOOKAHEAD + 1], before, exclude


def _with_energy(q: QueueItem, energy: float) -> QueueItem:
    return q.model_copy(update={"track": q.track.model_copy(update={"energy": energy})})


def test_through_the_api_the_replacement_fits_the_energy_and_nothing_else_changes(client: TestClient):
    code = _party(client)
    p = PARTIES[code]
    ids = [q.track.id for q in p.queue]
    # Find a slot and a neighbour energy where the old choice (the best genre fit) is a big jump and a later
    # genre fit steps gently and keeps the track after the slot apart in genre. Both neighbours get that energy.
    found = None
    for slot in range(2, len(ids)):
        fits, before, exclude = _setup(p, slot)
        nxt = p.queue[slot + 1] if slot + 1 < len(ids) else None
        nxt2 = {g.lower() for q in p.queue[slot + 2:slot + 3] for g in q.track.genres}
        for e in (i / 100 for i in range(101)):
            if fits and abs(fits[0].track.energy - e) > MAX_ENERGY_JUMP:
                smooth = [o for o in fits[1:] if abs(o.track.energy - e) <= MAX_ENERGY_JUMP and not (
                    nxt and {g.lower() for g in nxt.track.genres} & {g.lower() for q in (before[-1], o) for g in q.track.genres})
                    and not {g.lower() for g in o.track.genres} & nxt2]
                if smooth:
                    found = (slot, e, fits, before, exclude, smooth[0])
                    break
        if found:
            break
    assert found, "no slot to test in this party"
    slot, energy, fits, before, exclude, expected = found
    p.queue[slot - 1] = _with_energy(p.queue[slot - 1], energy)
    if slot + 1 < len(ids):
        p.queue[slot + 1] = _with_energy(p.queue[slot + 1], energy)

    r = client.post(f"/party/{code}/veto", json={"track_id": ids[slot]}, headers=host_headers(code))
    assert r.status_code == 200
    new = r.json()["replacement"]["track_id"]
    after = [q.track.id for q in PARTIES[code].queue]
    assert new == expected.track.id and new != fits[0].track.id  # the energy picked it, not the score alone
    assert abs(PARTIES[code].queue[slot].track.energy - energy) <= MAX_ENERGY_JUMP
    # the genre rule still holds: no genre shared with the two tracks before the slot
    recent = {g.lower() for q in before for g in q.track.genres}
    assert not {g.lower() for g in PARTIES[code].queue[slot].track.genres} & recent
    # same length, every other track in the same place, and the replacement is a new, eligible track
    assert len(after) == len(ids) and after[:slot] == ids[:slot] and after[slot + 1:] == ids[slot + 1:]
    assert new not in exclude and main.VETO_REASON in PARTIES[code].queue[slot].reasons


def _old_rule(ranked: list[QueueItem], exclude: set[str], before: list[QueueItem]) -> QueueItem | None:
    """best_replacement before this change: the best genre fit, or the best eligible track."""
    eligible = [q for q in ranked if q.track.id not in exclude]
    recent = {g.lower() for q in before for g in q.track.genres}
    return next((q for q in eligible if not {g.lower() for g in q.track.genres} & recent), eligible[0] if eligible else None)


def test_energy_only_chooses_among_the_same_genre_fits():
    """Over many random rooms: same eligible tracks, the genre rule holds whenever it held before, the pick is
    the old pick or one of the next few genre fits, and it never steps further than the old pick did."""
    rng = random.Random(7)
    genres = ["pop", "rock", "edm", "jazz", "latin", "k-pop"]
    changed = 0
    for _ in range(500):
        ranked = sorted((item(f"t{i}", rng.random(), rng.choice(genres), round(rng.random(), 2)) for i in range(12)),
                        key=lambda q: q.score, reverse=True)
        before = [item(f"b{i}", 0.5, rng.choice(genres), round(rng.random(), 2)) for i in range(rng.randint(0, 2))]
        after = [item(f"a{i}", 0.5, rng.choice(genres), round(rng.random(), 2)) for i in range(rng.choice([0, 1, 2, 2]))]
        exclude = {q.track.id for q in ranked if rng.random() < 0.3}
        old, new = _old_rule(ranked, exclude, before), best_replacement(ranked, exclude, before, after)
        if old is None:
            assert new is None
            continue
        recent = {g.lower() for q in before for g in q.track.genres}
        fits = [q for q in ranked if q.track.id not in exclude and not {g.lower() for g in q.track.genres} & recent]
        if not fits:
            assert new is old  # no genre fit: no energy step
            continue
        assert new in fits[:ENERGY_LOOKAHEAD + 1] and new.track.id not in exclude
        if new is not old:
            changed += 1
            near = [q.track.energy for q in before[-1:] + after[:1]]
            if len(after) > 1:  # the swap never puts a genre clash on the track two after the slot
                assert not {g.lower() for g in new.track.genres} & {g.lower() for g in after[1].track.genres}
            assert all(abs(new.track.energy - e) <= MAX_ENERGY_JUMP for e in near)
            assert any(abs(old.track.energy - e) > MAX_ENERGY_JUMP for e in near)
    assert changed > 50, changed  # the energy step really happens in random rooms
