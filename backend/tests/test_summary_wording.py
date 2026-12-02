"""House style for the party summary every guest sees: no em or en dashes, and no talk of the method.

Seen on production on 2026-12-02 after #38: "spreading the top-scoring tracks—SZA, Sinatra, and Doja
Cat—so no single genre dominates" and "The algorithm balances the lineup", "the ML scores".
"""
import asyncio

from app.agents.llm_agent import SYSTEM_PROMPT, LLMAgent, sanitize_summary
from tests.stubs import StubProvider


def test_em_dashes_between_clauses_become_commas():
    raw = "Spreading the top tracks—SZA, Sinatra, and Doja Cat—so no single genre dominates."
    assert sanitize_summary(raw) == "Spreading the top tracks, SZA, Sinatra, and Doja Cat, so no single genre dominates."


def test_spaced_en_and_em_dashes_become_commas():
    assert sanitize_summary("Rock fans – and pop fans — share the night.") == (
        "Rock fans, and pop fans, share the night.")


def test_dash_next_to_punctuation_or_at_an_edge_leaves_no_stray_comma():
    assert sanitize_summary("—Big night—.") == "Big night."
    assert sanitize_summary("Guess what—? Swing meets synth.") == "Guess what? Swing meets synth."


def test_unicode_hyphens_become_plain_hyphens_and_plain_hyphens_stay():
    assert sanitize_summary("High‑energy K‐pop and lo-fi.") == "High-energy K-pop and lo-fi."


def test_agent_output_has_no_dashes():
    agent = LLMAgent([StubProvider(reply="Two crews—pop and rock—take turns all night.")])
    out = asyncio.run(agent.summarize_party_taste([], []))
    assert "—" not in out and "–" not in out
    assert out == "Two crews, pop and rock, take turns all night."


def test_prompt_asks_for_the_music_not_the_method_and_no_dashes():
    p = SYSTEM_PROMPT.lower()
    assert "never the method" in p
    for word in ("algorithms", "ml", "scores", "rankings"):
        assert word in p  # named as things not to mention
    assert "never dashes" in p
    assert "why the queue is fair" not in p  # the old wording invited method talk


def test_room_data_carries_no_method_labels():
    """The model repeated what it was shown: "ML-ranked" and per-track scores invited method talk."""
    from app.agents.llm_agent import build_summary_prompt
    from app.data import TRACK_CATALOG
    from app.models.schemas import QueueItem, UserProfile

    users = [UserProfile(id="u1", display_name="Maya", genre="rock")]
    queue = [QueueItem(track=TRACK_CATALOG["k10"], score=0.87)]
    prompt = build_summary_prompt(users, queue)
    assert "ML" not in prompt and "score" not in prompt.lower()
    assert "Queue (play order):\n1. 'Come As You Are' by 'Nirvana'" in prompt
