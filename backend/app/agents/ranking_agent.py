from collections import defaultdict

from app.agents.fairness_agent import ENERGY_LOOKAHEAD, MAX_ENERGY_JUMP, _next_turn_fits
from app.agents.voting_agent import skip_penalty
from app.agents.voting_agent import vote_boost as clamped_vote_boost
from app.ml.features import user_track_affinity
from app.models.schemas import QueueItem, SkipRecord, Track, UserProfile


class RankingAgent:
    """
    Hybrid recommender baseline:
    - content-based affinity
    - multi-user coverage
    - popularity
    - vote updates
    Later: swap this with LambdaMART / LightGBMRanker / contextual bandit.
    """

    def build_candidate_pool(self, users: list[UserProfile], extra: list[Track] | None = None) -> list[Track]:
        by_id: dict[str, Track] = {}
        for user in users:
            for track in user.candidate_tracks:
                by_id[track.id] = track
        for track in extra or []:
            by_id.setdefault(track.id, track)
        return list(by_id.values())

    # What it does: scores every guest's candidate track for the whole room and sorts best first.
    # Catch it: "How do you rank songs for a group instead of one listener?"
    # Card: docs/cards/ranking-score.md
    def rank(self, users: list[UserProfile], votes: dict[str, int] | None = None,
             extra: list[Track] | None = None, skips: list[SkipRecord] | None = None) -> list[QueueItem]:
        votes = votes or defaultdict(int)
        skips = skips or []
        # STEP: pool every guest's candidate tracks plus tracks added to the queue by hand, de-duplicated by id
        candidates = self.build_candidate_pool(users, extra)
        queue: list[QueueItem] = []

        # LOOP: score each candidate against every guest
        for track in candidates:
            # STEP: affinity per guest; a guest is matched at 0.55 or more
            affinities = {u.id: user_track_affinity(track, u) for u in users}
            matched_users = [uid for uid, score in affinities.items() if score >= 0.55]
            avg_affinity = sum(affinities.values()) / max(len(affinities), 1)
            coverage = len(matched_users) / max(len(users), 1)
            vote_boost = clamped_vote_boost(votes.get(track.id, 0))
            # STEP: this party's skips cost the track a little, and its genres less
            penalty = skip_penalty(track, skips)

            # STEP: blend average affinity, coverage, popularity, the clamped vote boost and the skip penalty
            score = 0.55 * avg_affinity + 0.30 * coverage + 0.10 * track.popularity + vote_boost - penalty

            reasons = []
            if coverage >= 0.5:
                reasons.append("matches multiple guests")
            if track.popularity >= 0.85:
                reasons.append("recognizable party track")
            if vote_boost > 0:
                reasons.append("boosted by guest votes")

            queue.append(
                QueueItem(
                    track=track,
                    score=round(score, 4),
                    reasons=reasons,
                    votes=votes.get(track.id, 0),
                    matched_users=matched_users,
                )
            )

        # RETURN: best score first (the genre rerank runs after this)
        return sorted(queue, key=lambda x: x.score, reverse=True)


def best_replacement(ranked: list[QueueItem], exclude: set[str], before: list[QueueItem],
                     after: list[QueueItem] | None = None) -> QueueItem | None:
    """The best-scored track not in `exclude`, preferring one that shares no genre with `before`
    (the tracks just ahead of the empty slot), the same rule as the genre rerank. None if nothing is eligible.

    Energy, with the rerank's own rule: if that track steps more than MAX_ENERGY_JUMP from a neighbour (the
    track just before the slot, or the first of `after`, the tracks just after it), the best of the next
    ENERGY_LOOKAHEAD tracks that also share no genre with `before` and step MAX_ENERGY_JUMP or less from both
    neighbours goes in instead, as long as the track after the slot still shares no genre with the two tracks
    before it (_next_turn_fits) and the track after that shares no genre with it (the slot is one of its two
    predecessors).
    The genre rule wins: with no track that fits it there is no energy step, and the best eligible track goes in.
    """
    eligible = [q for q in ranked if q.track.id not in exclude]
    if not eligible:
        return None
    recent = {g.lower() for q in before for g in q.track.genres}
    # STEP: the best track that fits the genre rule, and the next few that also fit
    fits = [q for q in eligible if not {g.lower() for g in q.track.genres} & recent][:ENERGY_LOOKAHEAD + 1]
    # DECISION: nothing fits the genre rule, so take the best eligible track anyway (no energy step then)
    if not fits:
        return eligible[0]
    after = after or []
    neighbours = [q.track.energy for q in before[-1:] + after[:1]]

    def smooth(q: QueueItem) -> bool:
        return all(abs(q.track.energy - e) <= MAX_ENERGY_JUMP for e in neighbours)

    # DECISION: a big energy step gives way to the best smoother genre fit, if the track after the slot still
    # fits the genre rule with it
    if smooth(fits[0]):
        return fits[0]
    def keeps_after_apart(o: QueueItem) -> bool:
        later = {g.lower() for q in after[1:2] for g in q.track.genres}
        return _next_turn_fits(before + [o], after[:1], o, 2) and not {g.lower() for g in o.track.genres} & later

    return next((o for o in fits[1:] if smooth(o) and keeps_after_apart(o)), fits[0])


PLAYLIST_MIN, PLAYLIST_MAX = 20, 30
PADDED_REASON = "picked to fill the playlist"


def playlist_target(size: int) -> int:
    """The configured playlist size, kept between 20 and 30 tracks."""
    return min(max(size, PLAYLIST_MIN), PLAYLIST_MAX)


def select_playlist(ranked: list[QueueItem], users: list[UserProfile], keep: set[str],
                    target: int, added: dict[str, str] | None = None) -> list[QueueItem]:
    """Choose `target` tracks from `ranked` (best score first), returned best score first.

    - Tracks in `keep` (now playing) always stay and count toward the target.
    - `added` maps hand-added track ids to who added them (a guest id, "host", or a name).
    - Few: every guest-provided and hand-added track goes in, then the best-scored other
      candidates pad it.
    - Many: guests take turns (join order, then the host and anyone else who added tracks).
      On a turn a guest takes their best-scored remaining hand-added track, or else their
      best-scored remaining own candidate, so every guest gets an even share before anyone
      gets more, and hand-adding many tracks cannot crowd the others out. A hand-added track that
      is also another guest's candidate is a turn for its adder only. Hand-added tracks
      that did not win a turn are left out of this playlist (a choice the owner can change).
    """
    added = added or {}
    # STEP: the tracks that always stay
    chosen = [q for q in ranked if q.track.id in keep]
    taken = {q.track.id for q in chosen}
    slots = target - len(chosen)
    if slots <= 0:
        return chosen
    provided = {t.id for u in users for t in u.candidate_tracks}
    pool = [q for q in ranked if (q.track.id in provided or q.track.id in added) and q.track.id not in taken]
    # DECISION: guests gave few tracks, so take them all and pad with the best of the rest
    if len(pool) <= slots:
        padding = [q for q in ranked
                   if q.track.id not in provided and q.track.id not in added and q.track.id not in taken]
        padding = padding[:slots - len(pool)]
        for q in padding:
            q.reasons = q.reasons + [PADDED_REASON]
        picked = pool + padding
    else:
        # LOOP: guests gave many, so take turns: each guest's best remaining hand-added track, else own track
        order = {q.track.id: i for i, q in enumerate(pool)}

        def best_first(ids) -> list[str]:
            return sorted((i for i in ids if i in order), key=order.__getitem__)

        def hand_added(owner: str) -> list[str]:
            return best_first(tid for tid, who in added.items() if who == owner)

        guest_ids = {u.id for u in users}
        others = list(dict.fromkeys(added[q.track.id] for q in pool
                                    if q.track.id in added and added[q.track.id] not in guest_ids))
        # A hand-added track is its adder's turn only, even when it is also in another guest's candidates.
        own = [hand_added(u.id) + best_first(t.id for t in u.candidate_tracks if t.id not in added) for u in users]
        own += [hand_added(who) for who in others]
        picked_ids: list[str] = []
        while len(picked_ids) < slots and any(own):
            for mine in own:
                while mine and mine[0] in taken:
                    mine.pop(0)
                if mine and len(picked_ids) < slots:
                    taken.add(mine[0])
                    picked_ids.append(mine.pop(0))
        picked = [pool[order[i]] for i in picked_ids]
    # RETURN: best score first, so the genre rerank sees the same order as before
    return sorted(chosen + picked, key=lambda x: x.score, reverse=True)
