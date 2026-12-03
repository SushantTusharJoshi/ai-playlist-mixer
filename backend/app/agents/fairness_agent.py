from app.models.schemas import QueueItem

# Energy transitions: a step in energy (0 to 1) larger than this between two neighbours is a big jump.
MAX_ENERGY_JUMP = 0.3
# How many of the next tracks that fit the genre rule are looked at for a smoother step.
ENERGY_LOOKAHEAD = 3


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
               max_energy_jump: float | None = MAX_ENERGY_JUMP) -> list[QueueItem]:
        final: list[QueueItem] = []
        remaining = queue[:]
        passed: set[str] = set()  # tracks already passed over once for energy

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

            # DECISION: a big energy jump from the last pick gives way, once per track, to the best of the next
            # few tracks that fit the genre rule and step more gently, but only if the turn after it still has a
            # track that fits the genre rule; the chosen tracks never change
            if final and max_energy_jump is not None and selected.track.id not in passed:
                last = final[-1].track.energy
                if abs(selected.track.energy - last) > max_energy_jump:
                    smoother = next((o for o in options[1:] if abs(o.track.energy - last) <= max_energy_jump
                                     and _next_turn_fits(final + [o], remaining, o, max_same_genre_window)), None)
                    if smoother is not None:
                        passed.add(selected.track.id)
                        selected = smoother

            final.append(selected)
            remaining.remove(selected)

        # RETURN: same tracks, genre-spread order with gentler energy steps
        return final


def _next_turn_fits(final: list[QueueItem], remaining: list[QueueItem], taken: QueueItem, window: int) -> bool:
    """After `taken` is picked, some other remaining track still shares no genre with the last `window`
    picks (or nothing is left), so the energy step never pushes the next turn into the genre fallback."""
    recent = {g.lower() for item in final[-window:] for g in item.track.genres}
    rest = [q for q in remaining if q is not taken]
    return not rest or any(not {g.lower() for g in q.track.genres} & recent for q in rest)


def reorder_after_vote(queue: list[QueueItem]) -> list[QueueItem]:
    """After a vote: sort by the new scores, then apply the same genre rerank as Generate Queue.

    Sorting alone (the old vote path) threw away the rerank, so one vote brought back
    long same-genre runs; see benchmarks/results/fairness.md, row after_vote_sort_only.
    """
    return FairnessAgent().rerank(sorted(queue, key=lambda x: x.score, reverse=True))
