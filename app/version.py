"""One version string that tells deployments apart.

`0.10.0` stayed `0.10.0` through six deploys, so `/health` could not answer the
only question it is asked after a deploy: *is the new code running?* The base
version is still the release number; the commit is appended when one is known:

    0.11.0+3a3fc38

The commit comes from `PERRON_COMMIT` (set as a build arg by `deploy/install.sh`
and baked into the image) or, when running from a checkout, from `git rev-parse`.
`PERRON_VERSION` overrides the whole string for a one-off build.
"""

from __future__ import annotations

import os
import subprocess
from functools import lru_cache
from pathlib import Path

#: Keep in sync with pyproject.toml (tests/test_version.py checks it).
VERSION = "0.11.0"


@lru_cache(maxsize=1)
def git_commit() -> str:
    """Short commit from the environment, else from the checkout; '' if unknown."""
    for name in ("PERRON_COMMIT", "GIT_COMMIT"):
        value = os.environ.get(name, "").strip()
        if value:
            return value[:12]
    try:
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=2,
        )
        if result.returncode == 0:
            return result.stdout.strip()[:12]
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def version_string() -> str:
    override = os.environ.get("PERRON_VERSION", "").strip()
    if override:
        return override
    commit = git_commit()
    return f"{VERSION}+{commit}" if commit else VERSION


def version_info() -> dict[str, str | None]:
    return {"version": version_string(), "base": VERSION, "commit": git_commit() or None}


__all__ = ["VERSION", "git_commit", "version_info", "version_string"]