"""GET /health names the commit it runs (acceptance pass 2026-12-03: testers had to infer it)."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import build_info

ROOT = Path(__file__).resolve().parents[2]
SHA = "77077e6f0c2b9a1d3e4f5a6b7c8d9e0f1a2b3c4d"


@pytest.fixture()
def no_commit(tmp_path, monkeypatch):
    """No env var and no build file; returns the build file path a test may write."""
    for name in build_info.ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "BUILD_COMMIT"
    monkeypatch.setattr(build_info, "BUILD_COMMIT_FILE", path)
    build_info.live_commit.cache_clear()
    yield path
    build_info.live_commit.cache_clear()


def test_health_says_unknown_without_a_commit(client: TestClient, no_commit):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["commit"] == "unknown"
    assert resp.json()["ok"] is True


def test_health_reads_the_file_the_deploy_workflow_writes(client: TestClient, no_commit):
    no_commit.write_text(SHA + "\n")
    assert client.get("/health").json()["commit"] == "77077e6"


def test_railway_github_sha_wins_over_the_file(client: TestClient, no_commit, monkeypatch):
    no_commit.write_text("1111111\n")
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", SHA.upper())
    assert client.get("/health").json()["commit"] == "77077e6"


def test_generic_commit_sha_variable(no_commit, monkeypatch):
    monkeypatch.setenv("COMMIT_SHA", "abcdef1234")
    assert build_info.live_commit() == "abcdef1"


@pytest.mark.parametrize("value", ["", "main", "abc12", "<script>", "12345678; rm -rf /", "g" * 40, "a" * 41])
def test_anything_that_is_not_a_sha_is_unknown(no_commit, monkeypatch, value):
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", value)
    no_commit.write_text(value)
    assert build_info.live_commit() == "unknown"


def test_an_unreadable_build_file_is_unknown_not_an_error(no_commit):
    no_commit.mkdir()  # a directory where the file should be: reading it raises OSError
    assert build_info.live_commit() == "unknown"


def test_the_deploy_workflow_writes_the_commit_before_railway_up():
    wf = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
    write = wf.find('"$DEPLOY_SHA" > backend/BUILD_COMMIT')
    assert write != -1
    assert write < wf.index("railway up backend")
    # railway up skips files git ignores, and the image copies the whole backend folder
    for ignore in (ROOT / ".gitignore", ROOT / "backend" / ".gitignore", ROOT / "backend" / ".dockerignore",
                   ROOT / "backend" / ".railwayignore"):
        if ignore.exists():
            assert "BUILD_COMMIT" not in ignore.read_text()
    assert "COPY . ." in (ROOT / "backend" / "Dockerfile").read_text()
    assert build_info.BUILD_COMMIT_FILE == ROOT / "backend" / "BUILD_COMMIT"
