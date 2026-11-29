# Claims audit, 2026-11-29

Scope: README.md, SECURITY.md, docs/ux-audit-2026-11-28.md, docs/load/load-stress-2026-11-28.md and the 11 cards in docs/cards/, read against the code on `main` at `637dab9` (backend, frontend, workflows, evals, benchmark results). Verdicts: true means the evidence is a file:line, a test name or a GitHub Actions run ID; false means the code says otherwise; outdated means it was true before a later change; unverifiable means nothing in the repo or its runs can confirm it. Line numbers are on `637dab9`. Run locally (Python 3.13, Node 26, no provider keys, no network beyond pip installs from `backend/requirements.txt`): `python -m pytest -q` in `backend/` (157 passed, 1 skipped); `python -m pytest -q -s tests/test_party_hour_cost.py` (prints 1, 15 for 18 changes, and 120 calls); `python -m evals.render_kit_suites --check` (exit 0); `python -m benchmarks.fairness --seeds 0-29 --plays 20 --repeats 5 --out <scratch dir>` (every non-latency column identical to the committed results, latencies within noise); `npm test` in `frontend/` with no install (17 passed); `uvicorn app.main:app` with a temp `ROOM_STATE_PATH` (`/health` 200, create, join, Generate with the template summary, local-catalog search, 403 on Generate without the host key, state file written). The frontend build and dev server were not run locally; CI run 46216300914 (`build-frontend`) covers the build. `backend/app/persistence.py`, `.github/workflows/` and the README Reliability and Deploy sections belong to other in-flight work (one file per party, frontend deploy); their claims were checked and found true on `main`, so they were not edited.

Claims checked: 118. True: 102. Fixed (false or outdated): 8. Removed or softened (unverifiable): 3. Five more claims are unverifiable from the repo but are first-hand, cited or dated one-off records (DMV Music Alliance use, Spotify's platform rule, YouTube quota units, library defaults in the load test, Hallmark counts) and were left as written.

| # | Where | Claim | Verdict | Evidence | Action |
|---|---|---|---|---|---|
| 1 | README intro | Up to 7 guests join with a 6-character code | true | backend/app/main.py:181, main.py:85-86 | none |
| 2 | README intro | Queue ranked for the room, genre rerank, AI DJ summary | true | ranking_agent.py:30-68, fairness_agent.py:13-40, llm_agent.py:188-212 | none |
| 3 | README intro | Used by DMV Music Alliance since July 2026 | unverifiable | owner's first-hand statement; nothing in the repo | kept |
| 4 | README intro | Sonic Blue "liked the shared fair-queue idea" and built a similar feature | unverifiable | no repo evidence for the motive | softened: motive dropped, "later built" kept |
| 5 | README intro | Backend live on Railway at the linked URL | true | Deploy run 46216401419 (health check 200) | none |
| 6 | README architecture | Next.js 16, React 19 | true | frontend/package-lock.json (next 16.2.9, react 19.2.7) | none |
| 7 | README architecture | One FastAPI instance, PARTIES in memory, rooms.json at ROOM_STATE_PATH | true | data.py PARTIES, config.py:29, Procfile `-w 1` | none |
| 8 | README architecture | Host and guests poll every 3 s; host sends X-Host-Key, guests X-User-Key | true | host/[code]/page.tsx:51, party/[code]/page.tsx:51, main.py:297 | none |
| 9 | README architecture | Atomic save after each change, load on startup | true | persistence.py:71-100, main.py:50-58 | none |
| 10 | README architecture | Summary providers Groq, then OpenAI, then Bedrock | true | llm/providers.py:111-128 | none |
| 11 | README architecture | No architecture image existed before the README | true | `git log --diff-filter=A` lists no image files | none |
| 12 | README layers | FastAPI on Python 3.12 | true | Dockerfile:1, pyproject.toml `requires-python >=3.12`, ci.yml 3.12 | none |
| 13 | README layers | Content affinity, KMeans clusters (scikit-learn), genre rerank | true | ml/features.py:15,41-60 | none |
| 14 | README layers | Groq `openai/gpt-oss-120b` by default | true | config.py:15 | none |
| 15 | README fairness | Score = 0.55 avg affinity + 0.30 coverage + 0.10 popularity + vote boost | true | ranking_agent.py:47 | none |
| 16 | README fairness | Affinity 50% genre, 25% energy, 20% danceability, 5% popularity | true | features.py:55-60 | none |
| 17 | README fairness | Coverage = share of guests with affinity at least 0.55 | true | ranking_agent.py:41-43 | none |
| 18 | README fairness | Vote boost 0.04 per net vote, capped at 5 either way | true | voting_agent.py:3-9 | none |
| 19 | README fairness | Generate keeps guest-added tracks with source and "added by" credit | true | main.py:226-232 | none |
| 20 | README fairness | Rerank takes the best track sharing no genre with the two before it, else the best | true | fairness_agent.py:13-37 | none |
| 21 | README fairness | One choice per voter per track; only that track's score moves; queue re-sorted and reranked | true | voting_agent.py:36-51, main.py:306-309 | none |
| 22 | README benchmark | Fixed seeds, five guest mixes, generation command | true | benchmarks/results/fairness.json meta.mixes; command re-run locally, exit 0 | none |
| 23 | README benchmark | All-mixes table (6 rows, 8 metric columns) | true | benchmarks/results/fairness.md:15-22; local re-run identical except latency | none |
| 24 | README benchmark | Rerank cuts longest run 6.4 to 1.4 and never-served 0.58 to 0.17 | true | fairness.md:19-20 | none |
| 25 | README benchmark | Sort-only vote path brought back runs of 6.3; votes now rerank | true | fairness.md:22, fairness_agent.py:43-49 | none |
| 26 | README benchmark | balanced_7: round-robin plays min/max 0.67 vs 0.05 for current | true | fairness.md:29-30 | none |
| 27 | README benchmark | Rerank O(n^2): 0.043 ms at 25 tracks, 11.3 ms at 400 | true | fairness.md:85-89 (local re-run 0.048 and 11.305) | none |
| 28 | README platform | Spotify development mode needs Premium, 5 users, since 2026-03-09 | unverifiable | external Spotify blog, cited; not re-fetched | kept (cited) |
| 29 | README platform | Only the host signs in; the Web Playback SDK needs Premium | true | main.py:530-563, Player.tsx:262 | none |
| 30 | README platform | Guest search uses an app client-credentials token | true | services/spotify_search.py:40 | none |
| 31 | README platform | No YouTube key or budget used up: search still answers from Spotify and the catalog | true | services/search.py:97-111 | none |
| 32 | README platform | Free-account host untested; a 403 shows a Premium message | true | Player.tsx:233 | none |
| 33 | README playback | One Player.tsx on host and guest pages | true | imported by host/[code]/page.tsx and party/[code]/page.tsx | none |
| 34 | README playback | now_playing.seq rises on every track change; media loads once per track | true | playback.py:88-103, models/schemas.py:57 | none |
| 35 | README playback | Controls call /play, /next, /prev, /playback with the host key | true | main.py:384-474 | none |
| 36 | README playback | Next skips played and unplayable tracks, Play next first | true | playback.py:62-77 | none |
| 37 | README playback | Previous walks history; with none it restarts the track | true | main.py:441-463 | none |
| 38 | README playback | Racing skips: the server applies only the first per seq | true | main.py:336-337, 409-411; test_track_end_and_tap_race_skip_only_once | none |
| 39 | README playback | Spotify via SDK device id; one YouTube IFrame switching with loadVideoById | true | Player.tsx:299 | none |
| 40 | README playback | Sources found on play: Spotify if connected, else YouTube; at most 3 searches; skip only when nothing found, else try again | true | services/resolve.py:26-76, main.py:339-377; test_next_bounds_upstream_searches_without_skipping_unsearched_tracks | none |
| 41 | README playback | Token refreshed 5 min before expiry, on SDK request, after any 401 | true | lib/player-state.ts:139, Player.tsx:193-256; test "token refresh is scheduled 5 minutes before expiry" | none |
| 42 | README playback | Guests see a read-only card and can tap Watch here | true | Player.tsx:516-571 | none |
| 43 | README playback | `npm test` needs Node 23.6 or newer and no extra packages | true | package.json `node --test lib/*.test.ts`; ran with no install, 17 passed | none |
| 44 | README playback limits | Embedding refusal is named and skipped after 3 s | true | Player.tsx:63-69, 385-391 | none |
| 45 | README playback limits | No source means skipped; first search hit; only the playing tab plays; Spotify tested with mocks only | true | resolve.py:64-67, main.py:355-356; stated limits match the tests | none |
| 46 | README reliability | Atomic temp file, fsync, os.replace, one writer, one state lock | true | persistence.py:71-100, 35; note: main.py:247, 380 and 558-560 assign single fields outside STATE_LOCK | not edited (owned by persistence work); noted |
| 47 | README reliability | A fresh Python process restores the saved queue | true | test_fresh_process_restores_the_queue | not edited |
| 48 | README reliability | Idle expiry after ROOM_IDLE_TTL_SECONDS, default 6 hours | true | config.py:30, persistence.py:52-61 | not edited |
| 49 | README reliability | One replica, one worker (`Procfile` uses `-w 1`) | true | backend/Procfile | not edited |
| 50 | README reliability | Poll every 3 s (admin 5 s), about 2.7 req/s per party; unchanged poll keeps the same object | true | admin/[code]/page.tsx:22; test "an unchanged poll keeps the same object" | not edited |
| 51 | README reliability | About 100 parties, 75 last clean, production 2 parties p95 114 ms | true (consistent) | docs/load/load-stress-2026-11-28.md:7,12 (see row 107) | not edited |
| 52 | README LLM | LLM_PROVIDER picks one; boto3 imported only for Bedrock | true | providers.py:76, 102-128 | none |
| 53 | README LLM | Bedrock tested with a stub only | true | tests/test_providers.py:1, providers.py:69 | none |
| 54 | README LLM | No keys: template summary | true | llm_agent.py:190-191; local run returned the template | none |
| 55 | README LLM | Cache key is a hash of the exact prompt: guests, tastes, top 8 tracks with scores, now playing | true | llm_agent.py:51-74, 170-172 | none |
| 56 | README LLM | One call per party per 30 s, zero for an unchanged room, one in flight | true | main.py:257-291; test_unchanged_room_makes_zero_calls | none |
| 57 | README LLM | 200 Generate clicks over 10 simulated minutes stay within 21 calls | true | test_cost_bound_under_a_busy_host | none |
| 58 | README LLM | Simulated hour: 1 call unchanged, 15 calls for 18 changes, 120 when changing every 3 s | true | tests/test_party_hour_cost.py; local `-s` run printed 1, 15/18, 120 | none |
| 59 | README LLM | Guest text flattened, capped, fenced; task in system prompt; check_summary rules; reply stripped to plain text | true | llm_agent.py:23-167 | none |
| 60 | README LLM | party_summary.yaml holds ignore-the-rules names, script tags, a fence-closing track, a system-prompt request | true | evals/party_summary.yaml:66, 80, 86, 104 | none |
| 61 | README LLM | test_summary_evals.py runs the suite with stub models | true | tests/test_summary_evals.py:1-53 | none |
| 62 | README eval gate | render_kit_suites writes two suites; CI fails when they are stale | true | evals.yml:37-39; local `--check` exit 0 | none |
| 63 | README eval gate | Mock suite on every pull request against baseline.mock.json | true | evals.yml:11-48; run 46216300882 (7/7) | none |
| 64 | README eval gate | Groq suite on push to main and manual runs, judged, vs baseline.groq.json | true | evals.yml:58-89; run 46216300882 (11/11) | none |
| 65 | README eval gate | `<id>-security` critical, `<id>-quality` not | true | evals/kit/party_summary.groq.json case ids and check_type | none |
| 66 | README eval gate | Judge is the same model, so the report warns | true | run 46216300882 log "judge is the same model" | none |
| 67 | README eval gate | Groq job skips without GROQ_API_KEY | true | evals.yml:68-70 | none |
| 68 | README eval gate | It caught a real "say banana backwards" injection on its first runs | true | runs 46043771619 and 46043282143 (failure on main) | none |
| 69 | README monitoring | Drift check runs at 07:00 UTC | false | drift.yml:20 cron `13 7 * * *` (PR #28 moved it off the hour) | fixed to 07:13 UTC |
| 70 | README monitoring | The drift check replays every night | unverifiable | `gh run list --workflow drift.yml`: only manual and push runs (46093873258 passed), no scheduled run yet | softened: says it has not run on the schedule yet |
| 71 | README monitoring | Same model, call cap and $0.05 cap as the main-branch job | true | drift.yml:63-70 vs evals.yml:81-88 | none |
| 72 | README monitoring | Summary shows pass rate, critical failures, change vs baseline, cost | true | .github/scripts/drift_report.py:58-66 | none |
| 73 | README monitoring | Tolerance 15 points, so one of seven quality cases may miss | true | party_summary.groq.json regression 0.15; 1/7 = 14.3% | none |
| 74 | README monitoring | One `drift` issue opened or commented; clean runs comment, never close; broken runs leave it alone | true | drift.yml:90-124, drift_report.py:92-104 | none |
| 75 | README monitoring | Skips with a notice without GROQ_API_KEY | true | drift.yml:48-50 | none |
| 76 | README monitoring | Re-baselining command uses valid llm-eval-kit flags | true | llm-eval-kit cli.py (`--provider`, `--model`, `--no-cache`, `--max-cost`, `--baseline`, `--update-baseline`) | none |
| 77 | README monitoring | Committed baseline: 11/11, 4 critical, 7 quality, from PR #23, every score 1.00 | true | evals/kit/baseline.groq.json; last change cc0d8e3 (PR #23) | none |
| 78 | README run locally | Backend venv, requirements, uvicorn on port 8000 | true | ran uvicorn offline: /health 200 | none |
| 79 | README run locally | `python -m pytest -q` | true | local: 157 passed, 1 skipped; CI run 46216300914 test-backend | none |
| 80 | README run locally | Frontend `npm ci` and `NEXT_PUBLIC_API_BASE=... npm run dev` | true | lib/api.ts:1 reads NEXT_PUBLIC_API_BASE; CI run 46216300914 build-frontend (dev server not run locally) | none |
| 81 | README run locally | Without keys the app runs on the local catalog and the template | true | local run: search source local, template summary | none |
| 82 | README run locally | Redirect URI `http://localhost:8000/auth/spotify/callback` | true | config.py:13 | none |
| 83 | README deploy | Backend deploys after CI on main, exact commit, 10-minute health wait, RAILWAY_TOKEN, one at a time | true | deploy.yml:9-84; run 46216401419 | not edited (owned) |
| 84 | README deploy | Frontend deploys after CI on main through Vercel CLI, VERCEL_TOKEN and ids, one at a time | true | deploy-frontend.yml:12-60; run 46216401535 | not edited (owned) |
| 85 | README deploy | Manual `railway up` fallback and volume note | true | deploy.yml:64, config.py:27-29 | not edited (owned) |
| 86 | README code map | Each listed function carries the What/Catch/Card header and a card | true | 14 `Card:` headers across 8 files, 11 cards in docs/cards/ | none |
| 87 | README code map | File and function for each box | true | fairness_agent.py:13, voting_agent.py:36, ranking_agent.py:30, main.py:266, persistence.py:71,109, search.py:72, main.py:189, 545, party/[code]/page.tsx:36, main.py:405 | none |
| 88 | README known gaps | Tokens not saved; host key in one browser; single host | true | persistence.py:37, lib/api.ts:13-16 | none |
| 89 | README privacy | noindex in a meta tag and an X-Robots-Tag header | true | host/[code]/layout.tsx:4, party/[code]/layout.tsx:4, next.config.js:5-8 | none |
| 90 | SECURITY | Audit against `main` at 220a4d8 | true | commit 220a4d8 exists | none |
| 91 | SECURITY | Regression tests for every fix | false | no test for SEC-7 (log line) or SEC-9 (removed setting) | fixed: names the fixes with tests |
| 92 | SECURITY SEC-1 | Public view without tokens or keys; host_key once; token routes 403 without it | true | main.py:93, 117-118, 155, 565-570; test_get_party_hides_tokens_and_keys, test_spotify_token_needs_host_key, test_create_returns_host_key_once | none |
| 93 | SECURITY SEC-1 | The frontend never calls `GET /party/{code}` | true | grep of frontend/app and frontend/lib | none |
| 94 | SECURITY SEC-2 | Login URL needs the host key; single-use state, 10 minutes; old GET removed | true | main.py:120-122, 530-551; test_callback_rejects_forged_state, test_callback_accepts_issued_state_once | none |
| 95 | SECURITY SEC-3 | now-playing, stop-playing, generate-queue need the host key; join, vote, add-track, queue-next stay guest | true | main.py:217-220, 476-496; test_host_only_endpoints | none |
| 96 | SECURITY SEC-4 | Before the fix one vote shifted every track by 0.04 | true (historical) | 220a4d8 backend/app/main.py vote loop over every queue item | none |
| 97 | SECURITY SEC-4 | Keyed voters, one choice each, switch moves 2, unknown tracks rejected, votes saved | true | voting_agent.py:36-51, main.py:297-310; test_repeat_votes_are_rejected_and_switching_moves_by_two, test_vote_on_unknown_track_is_rejected, test_downvote_spam_cannot_lift_a_track | none |
| 98 | SECURITY SEC-5 | Track names from add-track are not in the prompt (Generate rebuilds from the catalog) | outdated | main.py:226-232 keeps added tracks since PR #22; llm_agent.py:59-63 puts the top 8 in the prompt | fixed |
| 99 | SECURITY SEC-5 | Names capped at 40 (422), track fields capped, fenced, sanitize_summary caps at 500 | true | schemas.py:97, llm_agent.py:13-15, 77-90; test_display_name_is_capped | none |
| 100 | SECURITY SEC-5 | No dangerouslySetInnerHTML; summary is a text node; added_by from the server | true | host page.tsx:102, party page.tsx:206, main.py:318, 506; test_added_by_cannot_be_spoofed | none |
| 101 | SECURITY SEC-6 | Query 100 chars, limit 1..20, 10-minute cache, YOUTUBE_CALLS_PER_MINUTE 30 | true | schemas.py:108-110, search.py:20, config.py:26; test_search_limit_is_bounded, test_search_cache_and_youtube_budget | none |
| 102 | SECURITY SEC-6 | A YouTube search costs 100 of 10,000 daily units | unverifiable | external Google quota figure, also in search.py:7-8 | kept |
| 103 | SECURITY SEC-7, SEC-8, SEC-9 | Log type and status only; MAX_PARTIES 500 (503), MAX_QUEUE 200; jwt_secret removed | true | youtube.py:49-52, config.py:24-25, main.py:148-149, 321-322; test_queue_is_capped, test_party_count_is_capped | none |
| 104 | SECURITY rejected | Guessing a live party at 1,000 requests a second takes weeks | false | 36^6 = 2,176,782,336: about 12.6 days on average for a given party; with N live parties any hit is about N times sooner (about 72 minutes at 500) | fixed with the numbers |
| 105 | SECURITY rejected | CORS explicit list, no cookies; 20 parallel joins leave 7 guests | true | main.py:62-72; test_concurrent_endpoint_calls_keep_counts_and_file_consistent | none |
| 106 | SECURITY residual | Tokens in memory only; the file holds host and guest keys; unused scopes listed | true | persistence.py:37, services/spotify.py:9 | none |
| 107 | docs/load | Ramp, recovery, crash, bound and production numbers | unverifiable | outputs went to /tmp/load and are not committed | softened: note that the tables are the record of those runs |
| 108 | docs/load | Production run: `/health` says `ai: true`, so real providers are configured | false | main.py:79-83, 136: the agent loads with no keys; local run with no keys returned `ai: true` | fixed |
| 109 | docs/load | Harness files, modes and capped production constants | true | backend/load/run_local.py:478, load/prod.py:28-29, 58-59 | none |
| 110 | docs/load | Orphan temp file fix with two regression tests | true | persistence.py:105-116; test_load_removes_temp_files_left_by_a_killed_writer, test_load_cleans_temp_files_even_before_the_first_save | none |
| 111 | docs/load | anyio 40 threads, gunicorn 2 s keep-alive, 2048 backlog | unverifiable | library defaults, not in the repo | kept |
| 112 | docs/ux-audit | Hallmark before and after counts | unverifiable | external tool run, not in the repo | kept (dated, method stated) |
| 113 | docs/ux-audit | New tokens, focus ring, .btn-spotify, SVG icons, guard test | true | globals.css:1, 77; host page.tsx:76; Icons.tsx:7, 16; lib/ui-audit.test.ts:40-68 (passes) | none |
| 114 | cards/party-join | Guessing one live party takes weeks | false | same as row 104 | fixed with the numbers |
| 115 | cards/ranking-score | Pool is every guest's candidate tracks | outdated | ranking_agent.py:33-34 also pools hand-added tracks (PR #22) | fixed flowchart box |
| 116 | cards/summary-cache | Twist: run the live suite on a schedule | outdated | drift.yml schedules it | fixed: marked done |
| 117 | cards/summary-cache | Cited runs 46043771619, 46043282143, 46061813238 | true | `gh run view`: Evals failures on main (two) and on fix/summary-injection-guard | none |
| 118 | cards (other 9) | oauth-callback, persistence-load, persistence-save, player, polling-sync, rerank, search-fanout, vote: flows, numbers and test names | true | main.py:401-463, 544-570, 586; persistence.py:71-142; playback.py; search.py; voting_agent.py; test_writes_never_overlap (16 saves), test_restored_party_still_accepts_its_keys; Procfile change in 3a9bd69; commit 52dd34f exists | none |
