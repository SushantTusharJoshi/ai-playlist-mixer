from collections import Counter

from app.models.schemas import QueueItem

# Energy transitions: a step in energy (0 to 1) larger than this between two neighbours is a big jump.
MAX_ENERGY_JUMP = 0.3
# How many of the next tracks that fit the genre rule are looked at for a smoother step.
ENERGY_LOOKAHEAD = 3
# Energy arc over the night (the ENERGY_ARC setting, off by default). The target at each point of the night is a
# level within the queue's own energies (0 is its calmest track, 1 its liveliest): it rises gently from
# ARC_START to ARC_PEAK at ARC_PEAK_AT of the night, then winds down to ARC_END at the last track.
ARC_START, ARC_PEAK, ARC_PEAK_AT, ARC_END = 0.2, 0.9, 0.7, 0.3


class FairnessAgent:
    """
    ML concept: diversity-aware reranking.
    Prevents one genre or one listener type from dominating the queue, then smooths energy where it can.
    """

    # What it does: reorders a score-sorted queue so no track shares a genre with the two before it, when it can,
    # and avoids a big energy jump when one of the next few tracks that fit is smoother.
    # Catch it: "Your ranking puts five pop songs in a row. How do you spread genres without losing the scores?"
    # Card: docs/cards/rerank.md
    def rerank(self, queue: list[QueueItem], max_same_genre_window: int = 2,
               max_energy_jump: float | None = MAX_ENERGY_JUMP, arc: bool = False,
               played: int = 0, before: list[QueueItem] | None = None,
               gentle_forced: bool = False) -> list[QueueItem]:
        """`arc` turns on the energy arc (see _arc_pick and arc_order); `played` is how many slots of the night
        are already behind this queue, so a queue built mid-party continues the arc instead of restarting it;
        `before` are tracks already placed ahead of it (the playing track), for the genre rule and the first step;
        `gentle_forced` (GENTLE_FORCED_STEP) takes the gentlest genre fit when every fit is a big step (the arc
        has its own version of this in _arc_pick)."""
        final: list[QueueItem] = list(before or [])
        start = len(final)
        remaining = queue[:]
        passed: set[str] = set()  # tracks already passed over once for energy
        targets = arc_targets([q.track.energy for q in queue], played) if arc else []

        # LOOP: pick one track per turn until none are left
        while remaining:
            # STEP: collect the genres of the last two picks
            recent_genres = []
            for item in final[-max_same_genre_window:]:
                recent_genres.extend([g.lower() for g in item.track.genres])

            # STEP: scan in score order for the first tracks with none of those genres
            fits = []
            for item in remaining:
                item_genres = {g.lower() for g in item.track.genres}
                if not item_genres.intersection(recent_genres):
                    fits.append(item)
                    if len(fits) > ENERGY_LOOKAHEAD:
                        break

            # DECISION: nothing qualifies, so take the best-scored track anyway (no energy step then)
            options = fits or remaining[:1]
            selected = options[0]

            # DECISION: energy arc on, so pick by the arc instead of the once-per-track step below; with no genre
            # fit the genre rule is broken this turn anyway, so the arc chooses among the best few tracks left
            if arc:
                selected = _arc_pick(fits or remaining[:ENERGY_LOOKAHEAD + 1], final, remaining,
                                     max_same_genre_window, targets[len(final) - start], max_energy_jump)
                final.append(selected)
                remaining.remove(selected)
                continue

            # DECISION: a big energy jump from the last pick gives way, once per track, to the best of the next
            # few tracks that fit the genre rule and step more gently, but only if the turn after it still has a
            # track that fits the genre rule; the chosen tracks never change
            if final and max_energy_jump is not None and selected.track.id not in passed:
                last = final[-1].track.energy
                if abs(selected.track.energy - last) > max_energy_jump:
                    smoother = next((o for o in options[1:] if abs(o.track.energy - last) <= max_energy_jump
                                     and _next_turn_fits(final + [o], remaining, o, max_same_genre_window)), None)
                    # DECISION: GENTLE_FORCED_STEP on and every fit steps big, so the gentlest fit that still
                    # leaves the next turn a genre fit goes instead, under the same once-per-track rule
                    if smoother is None and gentle_forced:
                        smoother = min((o for o in options[1:]
                                        if _next_turn_fits(final + [o], remaining, o, max_same_genre_window)),
                                       key=lambda o: abs(o.track.energy - last), default=None)
                        if smoother is not None and abs(smoother.track.energy - last) >= abs(selected.track.energy - last):
                            smoother = None
                    if smoother is not None:
                        passed.add(selected.track.id)
                        selected = smoother

            final.append(selected)
            remaining.remove(selected)

        # RETURN: same tracks, genre-spread order with gentler energy steps
        return final[start:]


def _next_turn_fits(final: list[QueueItem], remaining: list[QueueItem], taken: QueueItem, window: int) -> bool:
    """After `taken` is picked, some other remaining track still shares no genre with the last `window`
    picks (or nothing is left), so the energy step never pushes the next turn into the genre fallback."""
    recent = {g.lower() for item in final[-window:] for g in item.track.genres}
    rest = [q for q in remaining if q is not taken]
    return not rest or any(not {g.lower() for g in q.track.genres} & recent for q in rest)


def arc_level(t: float) -> float:
    """The arc's level (0 calmest, 1 liveliest) at fraction `t` of the night (0 first track, 1 last)."""
    if t <= ARC_PEAK_AT:
        return ARC_START + (ARC_PEAK - ARC_START) * t / ARC_PEAK_AT
    return ARC_PEAK + (ARC_END - ARC_PEAK) * (t - ARC_PEAK_AT) / (1 - ARC_PEAK_AT)


def arc_targets(energies: list[float], played: int = 0) -> list[float]:
    """The target energy for each slot of a queue with these track energies, when `played` tracks of the
    night are already behind it: the queue's own energy at the arc's level, so a calm room gets a calm arc."""
    ordered = sorted(energies)
    n = len(ordered)
    last = max(played + n - 1, 1)
    return [ordered[round(arc_level((played + i) / last) * (n - 1))] for i in range(n)]


def _arc_pick(options: list[QueueItem], final: list[QueueItem], remaining: list[QueueItem], window: int,
              target: float, max_jump: float | None) -> QueueItem:
    """Energy arc: pick one of the options (the best few genre fits, or the best few tracks left when none fits).

    - Votes beat the arc: options scored below the best-scored option with net positive votes drop out, so an
      upvoted track is never placed after a lower-scored track (it can still follow better-scored ones).
    - Crowded genre: when the tracks left of one genre need every third slot that is left (the genre rule's
      spacing), only options of a crowded genre (or with no genre) stay, so the arc never piles them into a
      run at the end.
    - Of those, the best-scored one plus those that leave the next turn a genre fit.
    - Of those, the closest to the arc's target among gentle steps (0.3 or less from the last pick), or, when
      the genre rule leaves only big steps, the gentlest step. Ties keep score order.
    """
    # STEP: votes beat the arc: nothing scored below an upvoted option can go ahead of it (options are in score order)
    voted = next((i for i, o in enumerate(options) if o.votes > 0), None)
    if voted is not None:
        options = options[:voted + 1]
    # STEP: a crowded genre goes first, so the arc does not push its tracks to the end of the night
    count = Counter(g.lower() for q in remaining for g in {x.lower() for x in q.track.genres})
    crowded = {g for g, c in count.items() if c * (window + 1) >= len(remaining)}
    # (a track with no genre, such as a hand-added search result, can never make a run, so it always stays)
    options = [o for o in options if not o.track.genres or {g.lower() for g in o.track.genres} & crowded] or options
    # STEP: never push the next turn into the genre fallback (the best-scored option is always allowed)
    allowed = [options[0]] + [o for o in options[1:] if _next_turn_fits(final + [o], remaining, o, window)]
    last = final[-1].track.energy if final else None

    def step(o: QueueItem) -> float:
        return 0.0 if last is None else abs(o.track.energy - last)

    gentle = [o for o in allowed if max_jump is None or step(o) <= max_jump]
    # DECISION: a gentle step exists, so take the one closest to the arc's target
    if gentle:
        return min(gentle, key=lambda o: abs(o.track.energy - target))
    # RETURN: the genre rule forces a big step, so take the gentlest one
    return min(allowed, key=step)


def arc_order(queue: list[QueueItem], playing: str = "", history: list[str] | None = None) -> list[QueueItem]:
    """ENERGY_ARC: a score-sorted queue in play order for the rest of the night.

    The playing track goes first, then the tracks not played yet in arc order, continuing from the slots of the
    night already behind them (each played track and the playing one) and stepping from the playing track, then
    the tracks already played, which Next skips. So Next walks the arc from where the night is.
    """
    played = set(history or []) - {playing}
    head = [q for q in queue if playing and q.track.id == playing][:1]
    done = [q for q in queue if q.track.id in played]
    rest = [q for q in queue if q not in head and q not in done]
    arc = FairnessAgent().rerank(rest, arc=True, played=len(played) + len(head), before=head)
    return head + arc + done


def reorder_after_vote(queue: list[QueueItem], arc: bool = False, playing: str = "",
                       history: list[str] | None = None, gentle_forced: bool = False) -> list[QueueItem]:
    """After a vote: sort by the new scores, then apply the same genre rerank as Generate Queue
    (with the energy arc on, the same arc_order; `gentle_forced` as in rerank).

    Sorting alone (the old vote path) threw away the rerank, so one vote brought back
    long same-genre runs; see benchmarks/results/fairness.md, row after_vote_sort_only.
    """
    by_score = sorted(queue, key=lambda x: x.score, reverse=True)
    return arc_order(by_score, playing, history) if arc else FairnessAgent().rerank(by_score, gentle_forced=gentle_forced)
