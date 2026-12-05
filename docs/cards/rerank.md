# Card: genre rerank

Code: `FairnessAgent.rerank` in `backend/app/agents/fairness_agent.py`

## The question

"Your ranking puts five pop songs in a row. How do you spread genres without losing the scores?"

## How to catch it

Spot it when a list is already sorted by score and the complaint is about runs of similar items next to each other. Do not re-score; walk the sorted list and, at each turn, take the best item that does not clash with the last few picks.

## Flowchart

```mermaid
flowchart TD
    A["LOOP: pick one track per turn until none are left"] --> B["STEP: collect the genres of the last two picks"]
    B --> C["STEP: scan in score order for the first track with none of those genres"]
    C --> D{"DECISION: nothing qualifies?"}
    D -- yes --> E["take the best-scored track anyway"]
    D -- no --> F["take the track the scan found"]
    F --> H{"DECISION: energy step from the last pick above 0.3, and one of the next 3 that fit is gentler and leaves the next turn a genre fit?"}
    H -- "yes, and this track has not given way before" --> I["take the gentler one; this track waits"]
    H -- no --> J["keep the track the scan found"]
    E --> A
    I --> A
    J --> A
    A -- empty --> G["RETURN: same tracks, genre-spread order"]
```

## Slips (what changed)

- The vote endpoint used to re-sort by score after each vote, which threw this order away. The benchmark measured it: after one vote the longest same-genre run went from 1.4 back to 6.3. Votes now call `reorder_after_vote`, which sorts and then runs this rerank.
- Night 2 (2026-12-02): an energy step was added after the genre scan (`MAX_ENERGY_JUMP` 0.3, `ENERGY_LOOKAHEAD` 3). It only chooses among tracks that already pass the genre rule, only when the turn after still has a genre fit, lets each track give way once, and is skipped in the fallback, so on every turn the genre rule and the chosen tracks still win (over a whole playlist clashes can still differ a little: 6.47 to 6.51 per 25-track playlist in the benchmark mixes). `rerank(..., max_energy_jump=None)` is the genre-only rule.
- Night 4 (2026-12-04): `rerank(..., arc=True)` (the `ENERGY_ARC` setting, off by default) replaces the once-per-track energy step with an energy arc over the night: among the same genre options (or the best 4 left in the fallback), the track closest to a rise-peak-wind-down target, the gentlest step when the genre rule leaves only big ones, and a crowded genre first so the arc does not pile it up at the end. `arc_order` puts the playing track first and played tracks last, so the arc runs in play order from where the night is. See README, Energy arc.
- Night 4 follow-ups: `rerank(..., gentle_forced=True)` (the `GENTLE_FORCED_STEP` setting, off by default) takes the gentlest genre fit when every fit is a big step, without the arc. With the arc on, votes beat the arc: no option scored below an upvoted one can go ahead of it.

## Interviewer questions

- "What is the complexity?" O(n^2): up to n turns, each scanning what is left, plus `list.remove`. The benchmark's one-genre case shows it: 0.043 ms at 25 tracks, 11.3 ms at 400.
- "Is this fair to guests?" It spreads genres, not guests. In the balanced 7-genre mix the benchmark shows round-robin serves guests far more evenly (plays min/max 0.67 vs 0.05).
- "What if every track is pop?" The fallback takes `remaining[0]`, so it degrades to plain score order instead of failing.

## Twists

- Heap-based rerank: keep one max-heap per genre and pop from the best heap whose genre is not in the window. About O(n log g) for g genres.
- Per-guest deficit: track how many plays each guest has had and boost the most under-served guest's best track (a round-robin that still respects scores).
- Make the window size a setting and benchmark 1, 2 and 3.
