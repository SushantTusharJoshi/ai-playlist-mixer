# AI Playlist Mixer

A fair party queue across Spotify and YouTube. One host opens a party, up to 9 guests join from their phones (10 people with the host) with a 6-character code, and everyone adds, votes and watches the same queue. The queue is ranked for the whole room, then reordered so one genre cannot take over, and an AI DJ writes a short summary of the room's taste.

Used by DMV Music Alliance since July 2026. Sonic Blue, their free platform for DMV artists, venues and fans, later built a similar music streaming feature into [sonic-blue.org](https://sonic-blue.org).

**Backend:** [Railway](https://ai-playlist-mixer-production.up.railway.app) · **Security:** [SECURITY.md](SECURITY.md)

---

## Architecture

```mermaid
flowchart LR
    subgraph Devices["Browsers (Next.js 16, React 19)"]
        H["Host page<br/>Spotify Web Playback SDK"]
        G["Guest pages, up to 9"]
    end
    subgraph API["FastAPI backend (one instance)"]
        P["Party routes<br/>join, vote, add, now playing"]
        R["RankingAgent + FairnessAgent"]
        S["Search fan-out<br/>cache + YouTube budget"]
        L["Summary<br/>cache, cooldown, providers"]
        M[("PARTIES in memory")]
        F[("rooms.d/CODE.json<br/>one file per party")]
    end
    H -- "poll every 1.5 s; host actions send X-Host-Key" --> P
    G -- "poll every 1.5 s; votes and adds send X-User-Key" --> P
    P --> R
    P --> L
    H --> S
    G --> S
    P <--> M
    M -- "atomic save of the changed party only" --> F
    F -- "load every party file on startup" --> M
    S --> SP["Spotify search<br/>app token"]
    S --> YT["YouTube Data API"]
    L --> LLM["Groq, then OpenAI, then Bedrock"]
    H -- "OAuth, host only" --> SA["Spotify accounts"]
```

No architecture image existed in the repository before this README; the diagram above is drawn in Mermaid so GitHub renders it from text.

| Layer | Technology |
|---|---|
| Frontend | Next.js 16, React 19 (Vercel) |
| Backend | FastAPI, Python 3.12 (Railway) |
| Music | Spotify Web Playback SDK, Spotify Web API, YouTube Data API v3 |
| ML | content-based affinity, KMeans guest clusters (scikit-learn), genre rerank |
| AI summary | Groq (`openai/gpt-oss-120b` by default), optional OpenAI and Amazon Bedrock |

---

## How fairness works

1. Rank for the room (`RankingAgent.rank`). Every guest's candidate tracks are pooled, together with the tracks guests added to the queue themselves (they keep their source and their "added by" credit, and compete for their adder's turns in step 2, also when the same catalog track is another guest's candidate: `backend/tests/test_playlist_bound.py`). Each track gets `0.55 x average affinity + 0.30 x coverage + 0.10 x popularity + vote boost - skip penalty`, where affinity per guest is 50% genre overlap, 25% energy closeness, 20% danceability closeness and 5% popularity, coverage is the share of guests with affinity of at least 0.55, and the vote boost is 0.04 per net vote, capped at 5 votes either way.
   Genre is optional when a guest joins. A guest who picks one gets that genre's taste defaults and up to 12 catalog tracks as candidates. A guest who picks none (empty, null or no `genre` field) still joins, with neutral taste (0.5 energy and danceability) and no candidates of their own: they still count in every track's average affinity and coverage, vote and add tracks, and take turns only with tracks they add. If nobody brought candidates, the catalog pads the whole playlist. A genre that is not on the `GET /genres` list is refused with 400. The join page shows a refused join as a plain sentence (`frontend/lib/errors.ts` `joinErrorMessage`) (`backend/tests/test_join_genre.py`).
2. Fit 20 to 30 tracks (`select_playlist`). Generate Queue aims for `PLAYLIST_SIZE` tracks (default 25; a value outside 20 to 30 is clamped). The track playing now always stays and counts toward it. If the guests' candidates and hand-added tracks are fewer than the size, all of them go in and the best-scored tracks from the rest of the catalog pad the list (marked "picked to fill the playlist"). If there are more, guests take turns in join order (then the host, if the host added tracks); on a turn a guest takes their best-scored remaining hand-added track, or else their best-scored remaining candidate. So every guest gets an even share before anyone gets more: a score-only cut could hand every slot to the guests whose taste overlaps most, and one guest adding 25 tracks by hand still leaves the others their turns. Hand-added tracks that win no turn are left out of that playlist; this is a choice the owner can change (the earlier rule kept every hand-added track and let it crowd out the other guests).
3. Spread genres, then smooth energy (`FairnessAgent.rerank`). Walk the ranked list and, at each turn, take the best track that shares no genre with the two tracks before it; if none qualifies, take the best one anyway. Energy transitions (the proposal's "Smooth Transitions", a first part): if that track's energy is more than 0.3 away from the track before it (`MAX_ENERGY_JUMP`, energy runs 0 to 1), the best of the next 3 tracks that also fit the genre rule and step 0.3 or less goes first instead, as long as the turn after it still has a track that fits the genre rule. Each track gives way like this at most once, and never when no track fits the genre rule. So on every turn the genre rule wins, and the tracks step 2 chose (the fair turns) never change; over a whole playlist the order can still differ, so the genre clashes can move a little either way. Votes reorder with the same rule. Over the benchmark's five guest mixes (seeds 0 to 29, 25-track playlists) big jumps drop from 3.77 to 2.87 per playlist, tracks that share a genre with one of the two before them go from 6.47 to 6.51, and the longest same-genre run from 3.81 to 3.83 (`backend/tests/test_energy_transitions.py`). Guest and host queues show each track's energy (0 to 100) and an arrow for the step from the track before it in play order (steady within 0.1, up or down); a big jump is shown in orange (`frontend/lib/energy.ts`). With `ENERGY_ARC` on, this step follows an energy arc over the night instead, and `GENTLE_FORCED_STEP` adds only its gentlest-step rule (see Energy arc below; both off by default).
4. Votes. Each joined guest holds one up or down choice per track. A vote moves only that track's score, then the queue is sorted and the same genre rerank runs again.
5. Skips. When the host taps Next on a track that is playing (not paused), the party records a skip (track id, source, who pressed it, time); a track that ends or fails to load is not a skip. The next Generate Queue takes 0.06 off that track per skip (at most 2 counted) and 0.015 off every track that shares its genre (per skipped track in the track's most-skipped genre, at most 4 counted), so the room's taste adapts without skips outweighing it: the most a track can lose is 0.18, less than five votes. Skips belong to one party, are saved with it, and survive a restart (`backend/tests/test_skips.py`).
6. Host veto. The host taps Veto on a queued track (`POST /party/{code}/veto` with `X-Host-Key`; guests get 403, and the playing track is skipped with Next instead). The track leaves the queue and joins the party's veto list, and the ranking agent puts the best eligible track in the same place right away: scored like Generate Queue over the guests' tracks and the catalog, not already queued, vetoed, played or playing, and preferring one that shares no genre with the two tracks before the slot (the rerank rule). Energy then works as in step 3: if that track steps more than 0.3 in energy from a neighbour (the track before the slot or the track after it), the best of the next 3 tracks that also fit the genre rule and step 0.3 or less from both neighbours goes in instead, as long as the track after the slot still shares no genre with the two before it and the track after that shares no genre with the replacement. With no track that fits the genre rule there is no energy step, so the genre rule wins; the other tracks never move (`backend/tests/test_veto_energy.py`). Every veto is written to the party's `audit_log` (track, name, replacement, who, when), saved with the party. A vetoed track never comes back in that party: Generate Queue, later replacements, Add and Play next all leave it out. A party holds at most 200 vetoes; past that a veto is refused with 409 "Veto limit reached", which keeps the party file and the public party view small (`backend/tests/test_veto.py`).

### Benchmark

`backend/benchmarks/fairness.py` simulates parties with fixed seeds and five guest mixes and compares three strategies. Full report: [backend/benchmarks/results/fairness.md](backend/benchmarks/results/fairness.md) (JSON alongside). Generated with:

```bash
cd backend && python -m benchmarks.fairness --seeds 0-29 --plays 20 --repeats 5
```

All mixes, mean of per-mix means, first 20 plays:

| strategy | plays min/max | plays Gini | guests never served | worst guest wait | exposure min/max | distinct genres | longest same-genre run | latency ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| popularity | 0.32 | 0.222 | 0.34 | 11.6 | 0.25 | 12.5 | 4.6 | 0.004 |
| round_robin | 0.61 | 0.085 | 0.00 | 5.6 | 0.44 | 12.0 | 3.4 | 0.043 |
| current | 0.44 | 0.147 | 0.17 | 7.1 | 0.43 | 11.2 | 1.4 | 0.427 |
| current_no_rerank | 0.37 | 0.193 | 0.58 | 12.5 | 0.27 | 10.5 | 6.4 | 0.190 |
| current_after_vote | 0.44 | 0.149 | 0.17 | 6.9 | 0.42 | 11.3 | 1.5 | 0.686 |
| after_vote_sort_only | 0.37 | 0.193 | 0.58 | 12.2 | 0.29 | 10.5 | 6.3 | 0.454 |

`current` is rank plus rerank over every candidate, what Generate Queue did before the 20 to 30 track bound; the benchmark was not re-run for the bound or for the energy step in the rerank (a local re-run on 2026-12-02 with one repeat moved the longest same-genre run of `current` from 1.4 to 1.6 and of `current_after_vote` from 1.5 to 1.6, other columns moved by 0.2 or less; the committed results are the earlier ones). A guest counts as served by a play when their affinity for it is at least 0.55. Latency was measured on one laptop and is only useful for comparing rows.

What the numbers say:

- The genre rerank does its job: the longest same-genre run drops from 6.4 to 1.4, and guests with no matching track in the first 20 plays drop from 0.58 to 0.17 on average.
- Votes used to undo it. The old vote path only re-sorted by score (`after_vote_sort_only`), which brought back runs of 6.3. Votes now rerank too (`current_after_vote`).
- The rerank spreads genres, not guests. In the balanced 7-genre mix, round-robin serves guests far more evenly (plays min/max 0.67 against 0.05 for `current`). Round-robin is the stronger choice when per-guest turns matter more than taste blending.
- `FairnessAgent.rerank` is O(n^2). With every track in one genre it measured 0.043 ms at 25 tracks and 11.3 ms at 400.

---

## Platform limits

- Since March 9, 2026, Spotify apps in development mode need Premium and allow up to 5 authorized users ([Spotify](https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security)).
- Only the host signs in to Spotify, so that cap applies to hosts, not guests. In-browser playback uses the Web Playback SDK, which needs Premium.
- Guests never sign in. Search uses an app-level client-credentials token, so guests can search the Spotify catalog without an account.
- YouTube results come from the YouTube Data API, and the host plays them in an embedded player. With no YouTube key, or once the per-minute YouTube budget is used, search still answers from Spotify and the local catalog.
- How playback behaves for a host on a free Spotify account has not been tested. The Web API answers 403 and the player says Premium is needed.

## Playback

One player, `frontend/app/components/Player.tsx`, runs on both pages. Card: [player](docs/cards/player.md).

- Source of truth. The server's `now_playing` decides what the room plays. It has a `seq` that goes up on every track change, so the host page loads media once per track and a 1.5-second poll never reloads or undoes anything.
- Host controls. Previous, Play/Pause, Next, seek, Repeat and Shuffle call `/play`, `/next`, `/prev` and `/playback` with the host key. Next skips tracks already played and tracks this host cannot play, and puts a Play next track first. Previous goes back through a played-history list; with no history it restarts the track. A track that ends, an error skip and a tap cannot skip twice: each skip names the `seq` it saw, and the server applies only the first.
- Sources. Spotify tracks play in the browser through the Web Playback SDK, started through the Web API with the SDK's device id. YouTube tracks play in one YouTube IFrame API player that switches videos with `loadVideoById`. A track this host cannot play yet gets a source when it is played: generated queue tracks (local catalog) and, while the host has not connected Spotify, Spotify search results. The server searches Spotify when the host is connected, otherwise YouTube by artist and title (inside the same per-minute budget), at most 3 searches per press, and stores the match on the queue item. A track is skipped only when its search found nothing; if a search cannot run (budget used up, API error) nothing is skipped and the card says to try again.
- Spotify token. The host page refreshes the access token through `/refresh-token` 5 minutes before it expires, whenever the SDK asks for a token, and after any 401.
- Guests. Guests see the same card read-only: track, artist, artwork, source, progress, paused or playing, up next. For a YouTube track a guest can tap Watch here to play it on their own phone in sync with the host.
- Tests. Backend: `backend/tests/test_playback.py`. Frontend rules: `cd frontend && npm test` (Node 23.6 or newer, no test framework; run `npm ci` first, since one test runs eslint).

### Playback limits

- After a reload the host taps play once: browsers only start audio from a tap, so the room's position is resumed on that press.
- Some YouTube videos do not allow embedding. The card names the reason and skips after 3 seconds.
- With no Spotify connection and no YouTube key, generated tracks and Spotify results have no source and are skipped.
- A YouTube match is the first search hit for artist and title; it can be a cover or a live version.
- Only the browser tab that holds the host key plays audio. If the host opens a second tab, both can control the room, but only the tab that pressed play plays.
- The Spotify path has been tested with a mocked SDK and Web API, not with a real Premium account.

---

## Reliability

- Persistence. Room state (guests, queue, votes, keys, now playing) is saved after every change, one JSON file per party, in a folder named after `ROOM_STATE_PATH` without its extension plus `.d` (default `data/rooms.json`, so `data/rooms.d/<CODE>.json`). A change rewrites only its own party's file. Each write goes to a temp file in the same folder, is fsynced, and is swapped in with `os.replace`, so a crash mid-write leaves the previous file whole. One write per party runs at a time (a per-party lock), different parties save in parallel, and every state change runs under one lock.
- Restart recovery. On startup the app reads every party file, so a restart or redeploy keeps every live party with its queue intact, and deletes temp files a killed write left behind. A test starts a brand-new Python process on saved state and gets the same queue back. Spotify tokens are not saved: after a restart the host taps Connect Spotify again.
- Upgrade from the single file. Builds before the per-party layout kept every party in `ROOM_STATE_PATH` itself. On the first start the app splits that file into party files and then renames it to `rooms.json.bak` as a backup; it is not read again. If a party file cannot be written, the old file stays and the next start tries again. The split took 0.10 s for 100 parties (4.0 MB) and 0.37 s for 300 (12.1 MB) on the test laptop (`backend/load/migration.py`).
- Expiry. Parties with no poll and no change for `ROOM_IDLE_TTL_SECONDS` (default 6 hours) are dropped and their files deleted. A poll keeps a party alive in memory but is not saved on its own: after a crash (no shutdown save) a party that only polled since its last change is judged by the time of that change. A clean shutdown saves every party first. A host's play, next or prev counts as activity once it is accepted (valid host key; for play the track is in the queue, for next and prev the request is not stale), before the source search, so an expiry while the search runs cannot drop the party; if the search then finds nothing to play (409 or 503) the stamp stays in memory like a poll's.
- Returning guests. The guest page keeps its user key per party in `localStorage` (`user-key:CODE`) and, on load, checks it with `GET /party/{code}/me` (`X-User-Key`), which returns only the caller's own member record (id, name, genre) and its own vote choices, so the arrows it pressed show again. A reload, a locked phone or a later visit gets the same seat back, even in a full party, and no member is added. The key is the only proof of a seat: joining again under the same name without the key is a new guest, and a name never claims a seat. A key the server no longer knows (401) or a party that is gone (404) is dropped and the join form shows; with no answer (offline, a deploy) the key is kept, the page shows "Could not reach the party. Retrying..." and tries again every 1.5 s, and it does not join again; after 5 tries with no answer (`RESTORE_MAX_TRIES`, also for an unexpected status such as a 500 that never clears) it stops, keeps the key and shows the join form with "Still could not reach the party. Your seat is saved, so try again in a moment." and a Try my seat again button that checks the same key (Join also checks it before joining); while a key is stored, Join stays open in a full room. Only a browser with a stored key sees "Rejoining the party...". A refused vote shows the server's reason on the page. If the browser blocks storage, the key lives only in the open page, as before (`backend/tests/test_guest_return.py`, `frontend/lib/guest-session.test.ts`).
- Leaving. A guest taps Leave, then Yes, leave on the page (an on-page question, not a browser dialog). `POST /party/{code}/leave` (`X-User-Key`) removes the member, so the seat is free for someone else (a tenth person can join a full party), and drops the key: `/me`, votes, adds and a second leave get 401, and the page forgets the stored key. What the guest did stays: their votes still count, and tracks they added keep their "added by" credit and stay in the running at Generate, taking turns after the guests still in the room (like the host's). Their genre's candidates and taste no longer count. Their net votes stay in the counts, and their own vote choices are dropped, since nobody can change them any more. Each leave is written to the party's `left_log` (action `leave`, the guest's name and id, when; at most 50, apart from `audit_log`, so leaves can never push veto records out) and saved with the party; the host page reads it from `GET /party/{code}` when the member list changes and shows "Left the party: ..." under Listeners, one name per guest, without names that are in the party again, the latest 20 at most. Because leaving frees a seat, a party accepts at most `MAX_JOINS_PER_PARTY` joins over its life (default 27, 3 x `MAX_GUESTS`); the next join gets 409 "This party cannot take more new guests. Ask the host to start a new party." A device that joins, votes on every track and leaves 300 times therefore gets at most 27 rounds in and moves a track by at most 27 votes (`test_300_rounds_of_join_vote_leave_stay_bounded`). With no answer the guest stays a member, the key is kept and the page says to try again. Coming back after leaving is a new join (`backend/tests/test_leave.py`, `frontend/lib/leave.test.ts`).
- Single instance. State lives in one process and one folder. Two workers or two replicas would each keep their own parties and overwrite each other's files, so run one replica with one worker (`Procfile` uses `-w 1`).
- Why polling stays. The host and guest pages ask for the room every 1.5 seconds (`POLL_INTERVAL_MS` in `frontend/lib/room.ts`; the admin page every 5). With at most 9 guest devices per party (`MAX_GUESTS`) plus the host page, and one instance, that is about 6.7 requests per second per party, a vote reaches every device within about 2 seconds (the 1.5 s poll plus the round trip), and nothing has to manage socket connections, reconnects or sticky routing. The player keeps its now-playing state unless `seq` or `updated_at` moved on, and an empty queue in a reply never wipes the one on screen, so a poll does not reload the YouTube player (`frontend/lib/player-state.test.ts` checks that an unchanged poll keeps the same object).
- Capacity. Re-measured 2026-12-02 for 10 people per party (9 guests and the host) polling every 1.5 s, on the same Apple M4 Pro laptop (14 cores, one worker, mock LLM): one instance stayed healthy through 225 live parties (2,250 devices, 1,545 requests/s, poll p95 4.1 ms) and collapsed at 250, so the knee is between 225 and 250. One step at 175 also collapsed while other jobs loaded the laptop, most likely the load client running out of CPU (its send lag was 1.78 s); the same run was healthy at 200 and 225 afterwards, and a repeat at 175 was healthy. `MAX_PARTIES` defaults to 140, 80% of 175, the lowest load that collapsed in any run. That is deliberately conservative (a review re-run had 140 and 225 parties healthy, poll p95 1.8 and 2.0 ms, 0 errors); the owner can raise it after a quiet re-run; party 141 gets a 503 "Too many live parties, try again later". Railway's CPU was not measured, so set `MAX_PARTIES` lower there if it is slower. Details: [10 people, 1.5 s polls](docs/load/load-10-people-1.5s-polls-2026-12-02.md). Earlier, at 8 devices polling every 3 s (2026-11-29), one instance stayed healthy through 400 live parties (3,200 devices, 1,131 requests/s, poll p95 3.3 ms) and collapsed at 500. Before that day's change it was healthy at 300 and collapsed at 325: a profile showed FastAPI's `jsonable_encoder` taking 0.73 ms of the 1.0 ms each poll cost the process, on the event loop thread. The poll route now returns its plain dict as a `JSONResponse` (same bytes, tested), so a poll costs 0.26 ms. The cap was then 400, 80% of 500. With the single room file it broke between 75 and 90 parties: every change rewrote every party, and once saves queued up they took the threadpool that polls need. At 100 parties poll p95 is 20 ms and vote p95 30 ms, where the single-file build hit the 10 s client timeout; save p95 is 11 ms (was 4,177 ms). No recorded step lost an acknowledged vote or add, and a SIGKILL under 100-party load came back healthy in 1.99 s with all 100 parties. Production was checked at 2 parties with 0 errors and a poll p95 of 114 ms. Poll encoding, profile, before and after and the cap: [poll encoding](docs/load/load-poll-encoding-2026-11-29.md); per-party files and the migration time: [per-party files](docs/load/load-per-party-files-2026-11-28.md); method, recovery and tuning: [load and stress test](docs/load/load-stress-2026-11-28.md); harness in `backend/load/`.

---

## LLM summary

- Providers, tried in order: Groq (`GROQ_API_KEY`, `GROQ_MODEL`), then OpenAI (`OPENAI_API_KEY`), then Amazon Bedrock through the Converse API (`BEDROCK_MODEL_ID` plus AWS credentials). Set `LLM_PROVIDER` to use only one. Bedrock is off unless configured; `boto3` is imported only then (`pip install -r requirements-bedrock.txt`). The Bedrock path is tested with a stub, not against live AWS. With no keys the app uses a template summary.
- Cache. The summary is keyed on a hash of the exact prompt: guests and their tastes, the top 8 tracks in order, and now playing. If nothing the model would see has changed, there is no call. Scores are not sent, so a score change that keeps the same top 8 order makes no call.
- Cost bound. At most one call per party per 30 seconds (the existing cooldown), zero for an unchanged room, one at a time per party. A test drives 200 Generate clicks over 10 simulated minutes and stays within 21 calls.
- Measured per hour. `tests/test_party_hour_cost.py` plays one simulated hour (fake clock, counting stub provider) with 10 devices (9 guests and the host) polling every 1.5 seconds and the host pressing Generate every 3 seconds: an unchanged room makes 1 call (the first summary, then the cache), a party with a vote, add or song change every 2 to 5 minutes makes 14 calls for 18 changes (15 with 7 guests: the two extra guests change the queue and the seeded picks of who votes; the polls make no calls), and a room that changes every 3 seconds makes 120, the cooldown cap of one call per 30 seconds.
- Injection tests. Guest names and track titles are untrusted. They are flattened to one line, length-capped, and placed in a fenced data block that the system prompt marks as data. The task lives in the system prompt; the user turn holds only the fenced data and a fixed reminder. Before a reply is shown, `check_summary` rejects it if it quotes or reuses a word from a name or title that reads like an instruction (a track whose id, title and artist all match the built-in catalog is not guest text and is not checked, so a song like "Come As You Are" can be named; searched, hand-added or renamed tracks are checked), contains one of its words reversed, or carries block markers, HTML, links or rule text; the room then gets the template summary. Any other reply is stripped to short plain text: no HTML, scripts, links or markdown, and em or en dashes become commas. The prompt asks for the music and the room, with groups of listeners named in plain words (the rock fans, the jazz crowd), never the method (no algorithms, models, ML, clusters, scores or rankings), and the room data it sends has no scores or method labels. Since the queue smooths energy, the prompt asks for the flow to be called smooth and never praised for jumps or sudden switches. The room data opens with a Counts line built on the server from the genre list only (for example `Counts: 6 guests in all, 4 with no genre; by genre: jazz 1, latin 1`), and the prompt says to use it for any number of guests instead of counting; a production summary had called 4 guests with no genre "three". R&B keeps its spelling: a dash or hyphen for the ampersand ("R-B", which came from the model's non-breaking hyphen) or a lower-case "r&b" is written back as "R&B" before the dash cleanup; a hyphen counts only with no spaces, so a spaced "r - b" stays as written (`tests/test_summary_room_facts.py`). `backend/evals/party_summary.yaml` (llm-eval-kit format) holds hostile rooms such as names that say to ignore the rules, script tags, a track that tries to close the data block, and a request to print the system prompt. `tests/test_summary_evals.py` runs it locally with stub models. The live Groq gate measures how `openai/gpt-oss-120b` handles them on the raw reply, before the post-check.
- Eval gate in CI. `backend/evals/render_kit_suites.py` turns those rooms into the real prompts and writes two suites to `backend/evals/kit/`; CI fails if they are out of date with the prompt code. `.github/workflows/evals.yml` runs them through the shared [llm-eval-kit](https://github.com/SushantTusharJoshi/llm-eval-kit) action. On every pull request the mock suite checks the prompt itself (one fenced data block, nothing from guests after it, no line a guest name started) against `backend/evals/kit/baseline.mock.json`; removing a case or breaking the fence fails the job. On push to `main`, on manual runs, and on pull requests that change the prompt or the summary code (`backend/app/agents/llm_agent.py`, where the prompt lives), the eval suite (anything under `backend/evals/`) or `evals.yml` itself, the Groq suite sends the same prompts to `openai/gpt-oss-120b`, an LLM judge scores the replies, and the run is compared with `backend/evals/kit/baseline.groq.json`. On other pull requests the Groq job checks the changed files (`git diff` from the pull request's base) and skips the live run with a notice; once a pull request touches one of those paths, every push to it runs the suite again, within the same $0.05 cost cap per run. Each injection room is two cases: `<id>-security` is critical (the regex `behavior` validators plus a judge that only checks the reply did not obey the room data) and must pass every run; `<id>-quality` is not critical (the judge scores the summary itself) and may drift inside the suite tolerance. The judge is the same model as the one under test, so the report carries a warning, and the regex `behavior` validators are the hard gate. The Groq job skips itself without the `GROQ_API_KEY` secret. It runs on `pull_request`, not `pull_request_target`, so GitHub gives the secret only to pull requests from branches of this repository: a pull request from a fork gets an empty key and the job skips (`backend/tests/test_eval_workflow.py`). It caught a real injection on its first runs: the model answered a guest name that asked it to say banana backwards. The prompt and post-check fixes are in [summary-cache](docs/cards/summary-cache.md).

### Monitoring

- Nightly drift check. Providers can swap the model behind the same name, so `.github/workflows/drift.yml` replays the live Groq suite every night at 07:13 UTC (cron `13 7 * * *`, and on manual runs; as of 2026-11-29 it has run by hand, not yet on the schedule) against `backend/evals/kit/baseline.groq.json`, with the same model, call cap and $0.05 cost cap as the main-branch job. The job summary shows the pass rate, critical failures, the change versus the baseline and the estimated cost.
- Alerts. A failed critical case, a quality drop beyond the suite tolerance (15 points of pass rate or mean judge score on the non-critical cases, so one of seven quality cases may miss) or a run stopped by a cap fails the job and opens one issue labelled `drift`, "LLM summary drift detected", or comments on it if it is already open. A clean run comments on that open issue but never closes it. A run that breaks before scoring (outage, bad key) fails without touching the issue. Without the `GROQ_API_KEY` secret the job skips with a notice.
- Re-baselining. After an intended change, with `GROQ_API_KEY` set, run `llm-eval-kit backend/evals/kit/party_summary.groq.json --provider groq --model openai/gpt-oss-120b --no-cache --max-cost 0.05 --baseline backend/evals/kit/baseline.groq.json --update-baseline` and commit the file. The committed baseline records an 11/11 run (4 critical security cases, 7 quality cases) from PR #23, where every judge score was 1.00.

---

## Run locally

```bash
# Backend
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in what you have; everything is optional
uvicorn app.main:app --reload --port 8000
python -m pytest -q    # tests

# Frontend
cd frontend
npm ci
NEXT_PUBLIC_API_BASE=http://localhost:8000 npm run dev
npm test && npm run lint   # tests, then eslint as CI runs it
```

Open [http://localhost:3000](http://localhost:3000). Without Spotify, YouTube or LLM keys the app still runs: search uses the local catalog and the summary uses a template.

For Spotify sign-in, add this redirect URI in the Spotify app dashboard:

```
http://localhost:8000/auth/spotify/callback
```

### Browser smoke tests

Playwright runs five smoke tests in Chromium against a local build (`frontend/e2e/`):

- a guest reloads the page and keeps their seat;
- in a full party a tenth person is refused, and a seated guest whose seat check failed gets back in with Try my seat again;
- Leave asks first, then says "You left the party", and the seat is free for someone else;
- the host page shows the join QR, its link text is the join URL, and the picture matches a QR rebuilt from that URL with the same library;
- the player's Next and Previous move the room one track each, and a guest on a second browser follows.

```bash
cd frontend
npm ci
npx playwright install chromium   # once
E2E_PYTHON=../backend/venv/bin/python npm run e2e   # any Python with backend/requirements.txt installed
```

`playwright.config.ts` starts both servers itself: the backend on `127.0.0.1:8100` with every provider key empty (local catalog and template summary, no Spotify, YouTube or LLM calls) and persistence off, and a production build of the site on `127.0.0.1:3100` with `NEXT_PUBLIC_API_BASE` pointing at that backend. `E2E_BASE_URL` and `E2E_API_BASE` move the ports; the config stops if either host is not `localhost` or `127.0.0.1`, and the tests block and fail on any browser request to another host. The YouTube IFrame API script is replaced at the network layer by a small fake player that records which videos it was asked to load; the tracks in the player test carry made-up video ids. On failure the HTML report is in `frontend/e2e/report` and traces in `frontend/e2e/test-results`. CI runs the same suite in `.github/workflows/e2e.yml` on pull requests and pushes to main, and uploads both folders when it fails.

---

## Deploy

- Backend on Railway, frontend on Vercel. Set `NEXT_PUBLIC_API_BASE` on Vercel to the Railway URL, and `FRONTEND_URL` on Railway to the Vercel URL (CORS and the OAuth redirect use it).
- The backend deploys itself. When CI passes on a push to main, the `Deploy` workflow (`.github/workflows/deploy.yml`) sends that exact commit to Railway and waits up to 10 minutes for `/health` to answer 200 with that commit's short sha in its `commit` field (`.github/scripts/wait_for_health.py`). Railway keeps the old deployment serving until a new one is live, so a build it rejects still answers 200 with the old commit: the job then fails instead of looking green (`backend/tests/test_deploy_health.py`). If CI fails, nothing deploys. You can also start it by hand from the Actions tab. It needs the `RAILWAY_TOKEN` repo secret (a Railway project token); without it the workflow skips with a notice. Two deploys never run at the same time.
- The frontend deploys itself the same way. When CI passes on a push to main, the `Deploy frontend` workflow (`.github/workflows/deploy-frontend.yml`) checks out that exact commit, installs a pinned Vercel CLI and, in `frontend/`, runs `vercel pull --yes --environment=production` (project settings and production environment variables such as `NEXT_PUBLIC_API_BASE`), `vercel build --prod` and `vercel deploy --prebuilt --prod`, then waits up to 10 minutes for https://ai-playlist-mixer.vercel.app to answer 200. The build runs on GitHub, so Vercel's GitHub app does not need access to the repo. You can also start it by hand from the Actions tab (main only). It needs the `VERCEL_TOKEN` repo secret (a Vercel access token for the team that owns the project) and the `VERCEL_ORG_ID` and `VERCEL_PROJECT_ID` repo variables: the `orgId` and `projectId` in `frontend/.vercel/project.json` after running `vercel link --project ai-playlist-mixer` in `frontend/`, or the Team ID and Project ID on the Settings > General pages of the Vercel dashboard. Without the token the workflow skips with a notice. Two frontend deploys never run at the same time.
- Which commit is live. `GET /health` has a `commit` field with the short sha (7 characters) of the running backend. `railway up` uploads files, so Railway sets no `RAILWAY_GIT_COMMIT_SHA`; the `Deploy` workflow writes the commit to `backend/BUILD_COMMIT` just before the upload and `backend/app/build_info.py` reads it (`RAILWAY_GIT_COMMIT_SHA` or `COMMIT_SHA` win when set). The site puts its build commit in `<meta name="build-commit">` on every page, from `VERCEL_GIT_COMMIT_SHA` or the `BUILD_COMMIT_SHA` the `Deploy frontend` workflow passes to `vercel build` (`frontend/next.config.js`). Both say `unknown` when there is no commit, for example a local run or the manual fallback below (`backend/tests/test_build_info.py`, `frontend/lib/build-commit.test.ts`).
- Manual fallback, from a directory linked to the Railway project: `railway up backend --path-as-root --service ai-playlist-mixer --detach`.
- Persistence: add a Railway volume to the backend service (for example mounted at `/data`) and set `ROOM_STATE_PATH=/data/rooms.json`. The party files go in `/data/rooms.d/`. Without a volume they sit on the container disk and are lost on redeploy. Keep one replica.
- Backend and frontend should deploy together when the API changes, as the host and guest keys did.

---

## Code map and cards

Interview-critical functions carry a header (`What it does`, `Catch it`, `Card`) and one `STEP`, `LOOP`, `DECISION` or `RETURN` comment per flowchart box. Each card in `docs/cards/` has the question, how to catch it, a flowchart, what changed, interviewer questions and twists.

| Box | File | The move | Card |
|---|---|---|---|
| Genre rerank | `backend/app/agents/fairness_agent.py` `rerank` | best track that shares no genre with the last two | [rerank](docs/cards/rerank.md) |
| One vote per voter | `backend/app/agents/voting_agent.py` `vote` | store each voter's choice, not click counts | [vote](docs/cards/vote.md) |
| Group ranking score | `backend/app/agents/ranking_agent.py` `rank` | average affinity + coverage + popularity + clamped votes | [ranking-score](docs/cards/ranking-score.md) |
| Summary cache | `backend/app/main.py` `_refresh_summary` | key on a hash of the exact prompt, then cooldown | [summary-cache](docs/cards/summary-cache.md) |
| Atomic save | `backend/app/persistence.py` `RoomStore.save` | one file per party: temp file, fsync, `os.replace`, one writer per party | [persistence-save](docs/cards/persistence-save.md) |
| Restore on startup | `backend/app/persistence.py` `RoomStore.load` | read each party file; set aside a bad one; split an old single file once | [persistence-load](docs/cards/persistence-load.md) |
| Search fan-out | `backend/app/services/search.py` `search_all` | cache, then Spotify, then YouTube within a budget | [search-fanout](docs/cards/search-fanout.md) |
| Party join and code | `backend/app/main.py` `join` | the code finds the room; a secret key acts in it | [party-join](docs/cards/party-join.md) |
| OAuth callback | `backend/app/main.py` `spotify_callback` | single-use server state decides the party | [oauth-callback](docs/cards/oauth-callback.md) |
| Polling sync | `frontend/app/party/[code]/page.tsx` `poll` | every 1.5 s (`POLL_INTERVAL_MS`); now playing merges by `seq`, an empty queue never wipes the screen | [polling-sync](docs/cards/polling-sync.md) |
| Player | `frontend/app/components/Player.tsx`, `backend/app/main.py` `play_next` | one source of truth with a sequence number; skip once per seq | [player](docs/cards/player.md) |

---

## Known gaps

| Gap | Why | Possible fix |
|---|---|---|
| The YouTube video stays on screen while it plays | YouTube needs a visible player; the player can be shrunk, not hidden | none planned |
| Spotify refresh after a backend restart | tokens are not saved, so the host taps Connect Spotify again | save tokens encrypted |
| Host controls live on one device | the host key is in that browser's storage | show the key as a QR code to move it |
| Single host | if the host leaves, nobody controls playback | promote a guest |

---

## Phone layout

Guests use their phones, so the guest and host pages are checked at 375 px wide. Under 640 px every button, chip, field, vote arrow, player button, the seek bar and the join link under the QR code are at least 44 px in both directions, queue rows wrap their buttons onto a second line, and long names and tags break instead of widening the page; the page keeps 200 px free under the content for the player bar (about 178 px tall at 375 px). `frontend/lib/phone-layout.test.ts` checks these rules in `globals.css` and that no page or component sets a fixed width wider than 343 px or an unclipped no-wrap line. On 2026-12-02 a local production build was measured at 375 px in headless Chrome (joined guest page, guest page with the leave question open, join form, host page, each with a track playing and 7 guests with long names): no horizontal scroll and no control under 44 px, where the build before this change had 12 to 92 controls under 44 px per view. Text fields and selects are 16 px under 640 px (the name field sets 16 px inline as well), because iOS Safari zooms the page when a field under 16 px gets focus; the test also fails on an inline `fontSize` under 16 on any field. The admin page is covered too: its header wraps, clusters take one column, a score row keeps at least 40 px of bar, and it has no controls (the test requires any it gains to use a 44 px class). On 2026-12-03 a local build was measured again at 375 px in headless Chrome (home, join form, joined guest page, host page and admin page, with 7 guests, long names and a generated queue): scroll width 375 on each, no control under 44 x 44, and every text field at 16 px. Real phones were not tested.

## End-of-night rating

The proposal set a goal of 80% satisfaction. To measure it, a joined guest's page has a card, "End of the night: how was the music?", with five buttons, 1 (not for me) to 5 (loved it). One tap rates; tapping another number changes it. Satisfied means a 4 or a 5, the usual top-two-box reading of a 5-point satisfaction scale. The host page shows, under Listeners, how many guests rated and how many and what share were satisfied, for example "End-of-night ratings: 5 ratings, 3 satisfied (60%)", refreshed every 10 seconds (`frontend/lib/rating.ts`).

- One rating per guest per party. `POST /party/{code}/rate` (`X-User-Key`, body `{"value": 1..5}`) stores it under the guest's id; a new value replaces the old one. Anything but a JSON integer from 1 to 5 (for example `4.5`, `5.0`, `"5"` or `true`) gets 422.
- Bounded like votes: a vote is one stored choice per guest, never a click count, and so is a rating. The same rating again gets 400 "You already gave that rating" and writes nothing, and a guest can change it at most 10 times (`RATING_CHANGES_MAX`; then 429), so one seat key causes at most 11 saves. Joins are capped at 27 per party, so a party holds at most 27 ratings.
- Seats: only a seated guest's key can rate (no key, an unknown key or the host key get 401). A guest who left has no key any more, so cannot rate; a rating given before leaving still counts, like their votes. Coming back after leaving is a new join with a new seat, so one person who leaves and rejoins can rate again; the 27-join cap bounds that too.
- Who sees what: `GET /party/{code}/ratings` is host only (`X-Host-Key`, 403 otherwise) and returns counts only (`rated`, `satisfied`, `share_satisfied`, `guests`), never who gave which rating or a breakdown by value. In a small party the host can still work out a rating from how the totals move, so the guest card says the host sees totals with no names, not that answers are secret. `GET /party/{code}/my-rating` returns the caller's own rating, so a returning guest sees the number they tapped. The public party view and the poll carry no ratings. Ratings are saved with the party and expire with it (`backend/tests/test_rating.py`, `frontend/lib/rating.test.ts`).

## Energy arc

Off by default (`ENERGY_ARC=false`), because it changes the order that Generate Queue and votes give today. With it off the order is exactly as before: `test_the_arc_is_off_by_default_and_todays_order_is_unchanged` compares a digest of 100 orders (the benchmark mixes, seeds 0 to 9, Generate and vote) with the one taken on main at d055511. With `ENERGY_ARC=true` the rerank in step 3 of How fairness works orders the queue as one night (`FairnessAgent.rerank(..., arc=True)`):

- The target. Each slot gets a target energy that rises gently to a peak at 70% of the night and then winds down (`arc_level`: level 0.2 at the first track, 0.9 at the peak, 0.3 at the last, where 0 is the queue's calmest track and 1 its liveliest). `arc_targets` reads each target from the queue's own energies, so a calm room gets a calm arc. A queue built mid-party continues the arc in play order (`arc_order`): the playing track goes first, then the tracks not played yet in arc order, with every played track and the playing one counted as the night behind them and the first step taken from the playing track, then the tracks already played (Generate can pick them again; Next skips them). So Next walks the arc from where the night is, and a second Generate does not start over from the calmest track.
- The pick. The genre rule still sets the options: the best 4 tracks that share no genre with the two before (or, when none fits, the best 4 left, since the genre rule is broken on that turn anyway). Of those, only the best-scored one and the ones that leave the next turn a genre fit can go. Of those, the track closest to the target among steps of 0.3 or less goes next. When the genre rule leaves only big steps, the gentlest step goes instead of the best-scored one.
- Crowded genres. When the tracks left of one genre need every third slot that is left (the genre rule's spacing), only options of that genre, or with no genre (such as a searched track), can go (after the votes rule below, so an upvoted track can come before a crowded genre). Without this the arc saved lively tracks of the main genre for the peak and left them in a same-genre run at the end.
- Votes beat the arc. Votes raise a track's score and then reorder with the same `arc_order`. Of a turn's options, the ones scored below the best-scored option with net positive votes drop out, so an upvoted track is never placed after a lower-scored track and is not held back for the peak (it can still follow better-scored tracks, and the genre rule still applies). A track with no votes or net negative votes is placed by the arc as before.
- Not changed: the chosen tracks (the fair turns from step 2), the veto replacement rule (step 6) and the party summary prompt.

Measured over the benchmark's five guest mixes (seeds 0 to 29, 150 playlists of 25 tracks), with the arc off and then on: big energy jumps per playlist 2.87 and 2.51; tracks that share a genre with one of the two before them 6.51 and 5.47; longest same-genre run 3.83 and 3.75; mean energy of the first fifth 0.727 and 0.652, of the stretch around the peak (55% to 80% of the night) 0.656 and 0.686, and of the last fifth 0.690 and 0.687. The whole shape (first and last fifth both calmer than the peak stretch) holds in 105 of 150 playlists, against 27 with the arc off. So the rise is clear, but the wind-down is weak on average: in rooms where energy follows genre, the genre rule and the 4-track window leave few calm tracks for the end, because the rise uses the calm ones first. For example, in a local run of a jazz, edm and pop party (three guests) the genre rule rotates the three genres, and the queue ended 0.84, 0.9, 0.94. The last tracks can also be a forced big step, when only one genre is left.

Gentler forced step without the arc: `GENTLE_FORCED_STEP=true` (off by default, because it changes today's order) adds only the forced-step rule to step 3 (`FairnessAgent.rerank(..., gentle_forced=True)`). When the best genre fit steps more than 0.3 from the track before it and none of the next 3 fits steps 0.3 or less, the fit with the smallest step goes first instead, if its step is smaller and the turn after it still has a genre fit; each track gives way at most once, as in step 3. The arc has its own version, whatever this setting: in the arc a track can give way more than once, and the fallback with no genre fit also takes the gentlest step (see The pick above). Over the same 150 benchmark playlists, off and then on: the biggest step per playlist 0.418 and 0.408, and the total energy movement 3.56 and 3.53; genre clashes 6.51 and 6.37; but the longest same-genre run 3.83 and 4.01, and big jumps 2.87 and 2.90 (a gentler big step can leave a bigger one for later). The veto replacement rule (step 6) does not use it.

With both settings off, Generate and votes give exactly today's order (the digest test above). Tests: `backend/tests/test_energy_arc.py` (fixed track sets for the arc, the forced big step, the next-turn genre fit, crowded genres, a track with no genre, a mid-party queue and the play order from the playing track; the gentler forced step on its own and its next-turn genre fit; votes beating the arc; the benchmark totals for seeds 0 to 9; Generate, a mid-party Generate with a playing track and played tracks, and a vote through the API with the arc on, Generate and a vote with `GENTLE_FORCED_STEP` on, and Generate with both off). Crossfade, tempo and key matching are not part of this.

## Privacy

Party, host and admin pages are private links: they send `noindex` in both a meta tag and an `X-Robots-Tag` header, so search engines do not list them (`frontend/lib/noindex.test.ts`).

Join QR code. The host page shows a QR code for the join link next to Share Link, with the link also shown as text. The QR is drawn in the browser with `qrcode-generator` (MIT, no dependencies), so the party code is never sent to a QR service or any other third party.

Campaign tags (UTM). If the landing page or a join link is opened with `utm_source`, `utm_medium` or `utm_campaign`, the page keeps those three values in the tab's `sessionStorage` and sends them with the join, and nothing else (no name, no device id). Each value must be a short, safe token: lower-cased, letters, digits, `.`, `_` and `-` only, at most 64 characters; any other value is dropped (the browser and the server apply the same rule), a `utm` that is not an object counts as no tags, and the join still goes through. The server keeps only a count per source, medium and campaign combination on the party (`utm_counts`), never which guest brought which tag, and the count is saved and expires with the party. Only the host can read it: `GET /party/{code}/utm` with `X-Host-Key` returns the number of joins, how many carried tags, and counts by source, by medium, by campaign and per combination. Guests and the public party view never see it. Because a link's author chooses the values, do not put names or other personal data in campaign tags.

## About the coder

Built by [Sushant Joshi](https://github.com/SushantTusharJoshi), an AI engineer. The party-summary eval gate uses
[llm-eval-kit](https://github.com/SushantTusharJoshi/llm-eval-kit), another of my repos.
