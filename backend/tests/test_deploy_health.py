"""The deploy waits for /health to serve the deployed commit, not just any 200 (review of PR #42).

Runs .github/scripts/wait_for_health.py, the script the "Wait for /health" step of deploy.yml runs,
against a local HTTP server. No network beyond 127.0.0.1.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "wait_for_health.py"
SHA = "22b797c1d2e3f4a5b6c7d8e9f0a1b2c3d4e5f6a7"
OLD = {"ok": True, "commit": "77077e6"}
NEW = {"ok": True, "commit": "22b797c"}


@pytest.fixture()
def health():
    """A local /health that answers each request with the next (status, body) in `answers`; the last repeats."""
    answers: list[tuple[int, object]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server API)
            status, body = answers[0] if len(answers) == 1 else answers.pop(0)
            raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield answers, f"http://127.0.0.1:{server.server_address[1]}/health"
    server.shutdown()


def _wait(url: str, sha: str = SHA, deadline: str = "1.5"):
    env = {"HEALTH_URL": url, "DEPLOY_SHA": sha, "HEALTH_DEADLINE_SECONDS": deadline, "HEALTH_RETRY_SECONDS": "0.1",
           "PATH": "/usr/bin:/bin"}
    return subprocess.run([sys.executable, "-I", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)


def test_passes_when_health_serves_the_deployed_commit(health):
    answers, url = health
    answers.append((200, NEW))
    out = _wait(url)
    assert out.returncode == 0, out.stdout
    assert "returned 200 with commit 22b797c" in out.stdout


def test_a_200_from_the_old_deployment_fails_at_the_deadline(health):
    """The case the review named: Railway rejects the build, the old commit keeps answering 200."""
    answers, url = health
    answers.append((200, OLD))
    out = _wait(url)
    assert out.returncode == 1
    assert "::error::" in out.stdout and "did not serve commit 22b797c" in out.stdout
    assert "commit 77077e6" in out.stdout


def test_waits_through_the_old_commit_and_errors_until_the_new_one_is_live(health):
    answers, url = health
    answers += [(502, "bad gateway"), (200, "not json"), (200, OLD), (200, {"ok": True, "commit": "unknown"}),
                (200, NEW)]
    out = _wait(url, deadline="10")
    assert out.returncode == 0, out.stdout
    assert out.stdout.count("Waiting for commit 22b797c") == 4


@pytest.mark.parametrize("body", [{"ok": True, "commit": "unknown"}, {"ok": True}, [1, 2], {"commit": 22}])
def test_unknown_or_missing_commit_never_passes(health, body):
    answers, url = health
    answers.append((200, body))
    assert _wait(url, deadline="0.5").returncode == 1


def test_no_answer_fails_at_the_deadline():
    out = _wait("http://127.0.0.1:9/health", deadline="0.5")
    assert out.returncode == 1
    assert "status none" in out.stdout


@pytest.mark.parametrize("sha", ["", "main", "abc12", "22b797c; curl evil"])
def test_a_bad_deploy_sha_is_refused(health, sha):
    _, url = health
    assert _wait(url, sha=sha).returncode == 2


def test_the_deploy_workflow_waits_with_the_script_after_railway_up():
    wf = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
    step = wf[wf.index("- name: Wait for /health"):]
    assert "run: python3 .github/scripts/wait_for_health.py" in step
    assert wf.index("railway up backend") < wf.index("- name: Wait for /health")
    # HEALTH_URL and DEPLOY_SHA come from the job env, so the script checks the commit that was uploaded
    assert "DEPLOY_SHA: ${{ github.event.workflow_run.head_sha || github.sha }}" in wf
    assert "HEALTH_URL:" in wf
    assert "curl" not in step  # the old any-200 loop is gone
