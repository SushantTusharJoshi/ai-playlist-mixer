"""The live party summary eval also runs on pull requests that change the prompt or the summary code.

Reads .github/workflows/evals.yml and runs its path-filter step in a scratch git repository. No model is called.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_TEXT = (ROOT / ".github" / "workflows" / "evals.yml").read_text()
WORKFLOW = yaml.safe_load(WORKFLOW_TEXT)
JOBS = WORKFLOW["jobs"]
GROQ = JOBS["party-summary-groq"]
STEPS = {s.get("id") or s.get("name") or s.get("uses"): s for s in GROQ["steps"]}


def test_both_jobs_run_on_pull_requests_and_never_with_pull_request_target():
    triggers = WORKFLOW[True]  # YAML 1.1 reads the `on:` key as True
    assert "pull_request" in triggers and "push" in triggers and "workflow_dispatch" in triggers
    assert "pull_request_target" not in WORKFLOW_TEXT  # that event would hand fork code the secrets
    assert "if" not in JOBS["party-summary-mock"]  # the mock eval still runs on every pull request
    for event in ("push", "workflow_dispatch", "pull_request"):
        assert f"github.event_name == '{event}'" in GROQ["if"]


def test_pull_requests_never_share_a_queue_with_main_runs():
    """Review of PR #44: a pull request push in the same group would cancel a waiting main run."""
    assert GROQ["concurrency"] == {"group": "party-summary-groq-${{ github.event.pull_request.number || 'main' }}",
                                   "cancel-in-progress": False}


def test_without_the_secret_only_the_skip_notice_runs():
    assert GROQ["env"]["GROQ_API_KEY"] == "${{ secrets.GROQ_API_KEY }}"
    notice = STEPS["Skip without a key"]
    assert notice["if"] == "${{ env.GROQ_API_KEY == '' }}"
    for step in GROQ["steps"]:
        if step is not notice:
            assert "env.GROQ_API_KEY != ''" in step["if"], step


def test_the_live_suite_and_its_report_wait_for_the_path_filter():
    live = STEPS["Party summary suite (Groq, judged, vs baseline)"]
    assert live["with"]["provider"] == "groq"
    assert "steps.paths.outputs.run == 'true'" in live["if"]
    assert "steps.paths.outputs.run == 'true'" in STEPS["Upload report"]["if"]
    checkout = next(s for s in GROQ["steps"] if str(s.get("uses", "")).startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] == 0


def _git(repo: Path, *args: str) -> str:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "HOME": str(repo)}
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True).stdout.strip()


def _filter(tmp_path: Path, changed: str | None, event: str = "pull_request") -> str:
    """Make a base commit, a pull request commit that touches `changed`, run the step, return its `run` output."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for path in ("README.md", "backend/app/main.py", "backend/app/agents/llm_agent.py",
                 "backend/evals/party_summary.yaml", "backend/evals/kit/party_summary.groq.json",
                 ".github/workflows/evals.yml", ".github/workflows/ci.yml"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("v1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    if changed:
        (repo / changed).parent.mkdir(parents=True, exist_ok=True)
        (repo / changed).write_text("v2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "pr")
    head = _git(repo, "rev-parse", "HEAD")
    out = tmp_path / "github_output"
    out.write_text("")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "EVENT": event, "BASE_SHA": base, "HEAD_SHA": head,
           "GITHUB_OUTPUT": str(out)}
    subprocess.run(["bash", "-e", "-c", STEPS["paths"]["run"]], cwd=repo, env=env, check=True, capture_output=True)
    return out.read_text().strip()


@pytest.mark.parametrize("changed", ["backend/app/agents/llm_agent.py", "backend/evals/party_summary.yaml",
                                     "backend/evals/kit/party_summary.groq.json", "backend/evals/new_case.yaml",
                                     ".github/workflows/evals.yml"])
def test_a_pull_request_that_changes_the_prompt_code_or_suite_runs_the_live_eval(tmp_path, changed):
    assert _filter(tmp_path, changed) == "run=true"


@pytest.mark.parametrize("changed", ["README.md", "backend/app/main.py", ".github/workflows/ci.yml", None])
def test_other_pull_requests_skip_the_live_eval(tmp_path, changed):
    assert _filter(tmp_path, changed) == "run=false"


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
def test_push_and_manual_runs_always_run(tmp_path, event):
    assert _filter(tmp_path, "README.md", event=event) == "run=true"
