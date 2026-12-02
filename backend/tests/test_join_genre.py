"""Genre is optional on the join page, so the server takes a join without one (acceptance pass 2026-12-02, Fix 2).

Before: "" got 400 "Pick from: [...]" and a missing field got 422, while the page said "Pick a genre
(optional)". Now an empty, null or missing genre joins; the guest brings no genre candidates of their
own, and ranking, fairness, padding and the summary still work. A genre that is not on the list is
still refused.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main
from app.agents.llm_agent import build_summary_prompt, template_summary
from app.agents.ranking_agent import PADDED_REASON
from app.data import PARTIES
from tests.conftest import host_headers


@pytest.fixture(autouse=True)
def _template_summary(monkeypatch):
    """No model in these tests: the room gets the template summary."""
    monkeypatch.setattr(main, "llm_agent", None)


def _join(client: TestClient, code: str, body: dict) -> dict:
    resp = client.post(f"/party/{code}/join", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.parametrize("body", [
    {"display_name": "Omar Haddad", "genre": ""},
    {"display_name": "Omar Haddad"},
    {"display_name": "Omar Haddad", "genre": None},
    {"display_name": "Omar Haddad", "genre": "   "},
])
def test_a_join_without_a_genre_goes_through(client: TestClient, party_code: str, body: dict):
    d = _join(client, party_code, body)
    assert d["members"] == [{"id": d["user_id"], "display_name": "Omar Haddad", "genre": ""}]
    m = PARTIES[party_code].members[0]
    assert m.genre == "" and m.top_genres == [] and m.candidate_tracks == []
    assert (m.preferred_energy, m.preferred_danceability) == (0.5, 0.5)


def test_a_genre_that_is_not_on_the_list_is_still_refused(client: TestClient, party_code: str):
    resp = client.post(f"/party/{party_code}/join", json={"display_name": "Omar", "genre": "polka"})
    assert resp.status_code == 400 and resp.json()["detail"].startswith("Pick from: ")
    assert PARTIES[party_code].members == []
    # a listed genre in any case still joins with its own candidates
    _join(client, party_code, {"display_name": "Ava", "genre": " Jazz "})
    assert PARTIES[party_code].members[0].genre == "jazz" and PARTIES[party_code].members[0].candidate_tracks


def test_generate_with_only_a_genre_less_guest_pads_the_playlist(client: TestClient, party_code: str):
    _join(client, party_code, {"display_name": "Omar", "genre": ""})
    resp = client.post(f"/party/{party_code}/generate-queue", headers=host_headers(party_code))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["queue"]) == 25
    assert all(PADDED_REASON in q["reasons"] for q in body["queue"])
    assert body["ai_summary"] == "1 guest so far. The queue takes turns, so everyone hears their own picks."


def test_generate_with_a_genre_less_guest_keeps_every_other_guests_share(client: TestClient, party_code: str):
    genres = ["pop", "hip hop", "rock", "edm", "jazz"]
    for i, g in enumerate(genres):
        _join(client, party_code, {"display_name": f"Guest {i}", "genre": g})
        if i == 1:
            omar = _join(client, party_code, {"display_name": "Omar"})  # joins in the middle of the turn order
    resp = client.post(f"/party/{party_code}/generate-queue", headers=host_headers(party_code))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    queue = {q["track_id"] for q in body["queue"]}
    assert len(body["queue"]) == 25 and len(queue) == 25
    # 5 guests with candidates share 25 turns: each gets at least 5 of their own tracks
    for m in PARTIES[party_code].members:
        if m.genre:
            assert len(queue & {t.id for t in m.candidate_tracks}) >= 5, m.genre
    # the genre rerank still ran over the chosen tracks
    from app.agents.fairness_agent import reorder_after_vote
    saved = PARTIES[party_code].queue
    assert [q.track.id for q in reorder_after_vote(saved)] == [q["track_id"] for q in body["queue"]]
    # the template counts only the genres guests picked, and the genre-less guest is still a guest
    assert body["ai_summary"] == template_summary(PARTIES[party_code].members)
    assert body["ai_summary"].startswith("6 guests so far, into ")
    assert len(body["similarity"]["matrix"]) == 6
    # the genre-less guest can still vote and add like anyone else
    tid = body["queue"][3]["track_id"]
    assert client.post(f"/party/{party_code}/vote", json={"track_id": tid, "value": 1},
                       headers={"X-User-Key": omar["user_key"]}).status_code == 200


def test_the_summary_prompt_names_a_missing_genre():
    from app.models.schemas import UserProfile
    prompt = build_summary_prompt([UserProfile(id="u1", display_name="Omar", genre="")], [])
    assert "- guest: 'Omar'; genre=none; energy=0.5" in prompt
