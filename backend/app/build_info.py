"""Which commit this process runs, for GET /health.

Railway sets RAILWAY_GIT_COMMIT_SHA only when it builds from its GitHub source. This repo deploys with
`railway up` from .github/workflows/deploy.yml, so that workflow writes the commit it deploys to
backend/BUILD_COMMIT before the upload, and the Dockerfile copies it into the image. COMMIT_SHA is
for any other host. Anything missing or not a git sha gives "unknown", never an error.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

BUILD_COMMIT_FILE = Path(__file__).resolve().parent.parent / "BUILD_COMMIT"
ENV_NAMES = ("RAILWAY_GIT_COMMIT_SHA", "COMMIT_SHA")
_SHA = re.compile(r"[0-9a-f]{7,40}")


def _short(value: str | None) -> str | None:
    value = (value or "").strip().lower()
    return value[:7] if _SHA.fullmatch(value) else None


@lru_cache(maxsize=1)
def live_commit() -> str:
    """Short sha (7 characters) of the running build, or "unknown"."""
    for name in ENV_NAMES:
        sha = _short(os.environ.get(name))
        if sha:
            return sha
    try:
        sha = _short(BUILD_COMMIT_FILE.read_text(encoding="ascii", errors="replace")[:100])
    except OSError:
        sha = None
    return sha or "unknown"
