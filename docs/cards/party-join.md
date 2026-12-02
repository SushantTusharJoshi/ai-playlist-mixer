# Card: party code and join

Code: `join` and `_code` in `backend/app/main.py`

## The question

"The party code is in a public link. What can someone do with only the code?"

## How to catch it

Separate "can find the room" from "can act in the room". A short shareable code is fine for finding; actions need a secret handed to the device that earned it (created the party, or joined it).

## Flowchart

```mermaid
flowchart TD
    A["STEP: find the party by code; unknown is 404"] --> B{"DECISION: genre empty or on the list, and a non-blank name?"}
    B -- no --> X["400"]
    B -- yes --> C{"DECISION: fewer than 9 guests (10 people with the host)?"}
    C -- no --> Y["400 party is full"]
    C -- yes --> D["STEP: build the taste profile from genre defaults; no genre: neutral taste, no candidates"]
    D --> E["RETURN: user id plus a secret user key"]
```

## Slips (what changed)

- Join now returns a `user_key` (`secrets.token_urlsafe(16)`); votes and additions need it.
- Names are capped at 40 characters and flattened to one line.
- Genre is optional, as the join page says: an empty, null or missing genre joins with no candidates of their own (it used to be 400 or 422). A genre not on the list is still 400 (`backend/tests/test_join_genre.py`).
- The 9-guest check runs under `STATE_LOCK`; a test runs 20 parallel joins and gets exactly 9.
- A guest who reloads keeps their seat: the page stores the user key per party in `localStorage` and checks it with `GET /party/{code}/me`, which returns only that key's own member record and its own vote choices. With no answer it says "Could not reach the party. Retrying..." and tries again every 1.5 s. Before, the key lived only in page memory, so a reload joined again as a second member with the same name, or got 400 in a full party (`backend/tests/test_guest_return.py`).

## Interviewer questions

- "How guessable is a code?" 36^6, about 2.2 billion, drawn with `secrets.choice`. Guessing a given party at 1,000 requests a second takes about 12.6 days on average; with many live parties a hit on any one comes sooner (about 4.3 hours at the 140-party cap). Either way a guessed code only gives guest powers now.
- "What does the code alone allow?" Reading the room (poll, leaderboard) and joining. Host actions need the host key; votes and additions need a user key.
- "Can a guest see others' keys?" No: poll and `GET /party/{code}` leave out every key and token.
- "Can someone take a guest's seat by joining with their name?" No: a name is just text. Only the stored key gets a seat back, and joining with the same name makes a new member.

## Twists

- Longer or word-based codes (for example three short words) for easier sharing with more entropy.
- Host approval for joins.
- Rate-limit join attempts per code.
