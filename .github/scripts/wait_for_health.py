"""Wait until the backend's /health serves the commit that was just deployed.

Used by the "Wait for /health" step of .github/workflows/deploy.yml. A 200 alone proves nothing: Railway
keeps the old deployment serving until the new one is live, so a build Railway rejects still answers 200,
from the old commit. This passes only when /health answers 200 with `commit` equal to the short sha
(7 characters) of DEPLOY_SHA, which backend/app/build_info.py reads from the BUILD_COMMIT file the
workflow writes. Anything else (an old commit, "unknown", no JSON, a 5xx, no answer) is retried until
the deadline, and then the step fails with what /health last said.

Environment: HEALTH_URL and DEPLOY_SHA (required), HEALTH_DEADLINE_SECONDS (default 600) and
HEALTH_RETRY_SECONDS (default 15). Exit 0 when the commit is live, 1 at the deadline, 2 on bad input.
Standard library only.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

_SHA = re.compile(r"[0-9a-f]{7,40}")


def check(url: str, timeout: float = 10) -> tuple[int | None, str | None]:
    """One request: (HTTP status or None with no answer, the `commit` field or None)."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            status, body = resp.status, resp.read(65536)
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        return None, None
    try:
        commit = json.loads(body).get("commit")
    except (ValueError, AttributeError):
        commit = None
    return status, commit if isinstance(commit, str) else None


def main() -> int:
    url = os.environ.get("HEALTH_URL", "")
    sha = os.environ.get("DEPLOY_SHA", "").strip().lower()
    if not url or not _SHA.fullmatch(sha):
        print("::error::HEALTH_URL and a git sha in DEPLOY_SHA are required")
        return 2
    want = sha[:7]
    deadline = time.monotonic() + float(os.environ.get("HEALTH_DEADLINE_SECONDS", "600"))
    retry = float(os.environ.get("HEALTH_RETRY_SECONDS", "15"))
    while True:
        status, commit = check(url)
        if status == 200 and commit == want:
            print(f"Health check passed: {url} returned 200 with commit {want}")
            return 0
        said = f"status {status if status is not None else 'none'}, commit {commit or 'none'}"
        if time.monotonic() >= deadline:
            print(f"::error::{url} did not serve commit {want} in time (last answer: {said}); "
                  "Railway may have rejected the build and kept the old deployment")
            return 1
        print(f"Waiting for commit {want} ({said}); retrying in {retry:g}s", flush=True)
        time.sleep(retry)


if __name__ == "__main__":
    sys.exit(main())
