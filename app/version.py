"""Gateway version, shown in the Web UI footer, startup log and /api/version.

VERSION is bumped by hand on each release. When the gateway runs from a git
checkout, the exact commit, branch and commit date are added automatically,
so it is always clear which build is installed.
"""

from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path

VERSION = "0.7.0"

ROOT = Path(__file__).resolve().parent.parent


def _git(*args: str) -> str:
    try:
        out = subprocess.run(
            # safe.directory: the service runs as root, the checkout may be
            # owned by another user and git would refuse to read it.
            ["git", "-c", f"safe.directory={ROOT}", "-C", str(ROOT), *args],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


@lru_cache(maxsize=1)
def version_info() -> dict[str, str]:
    info = {"version": VERSION, "commit": "", "branch": "", "date": "", "dirty": ""}
    commit = _git("rev-parse", "--short", "HEAD")
    if commit:
        info["commit"] = commit
        branch = _git("rev-parse", "--abbrev-ref", "HEAD")
        info["branch"] = "" if branch == "HEAD" else branch
        info["date"] = _git("log", "-1", "--format=%cs")
        if _git("status", "--porcelain", "--untracked-files=no"):
            info["dirty"] = "yes"  # files changed locally on the server
    return info


@lru_cache(maxsize=1)
def version_string() -> str:
    """E.g. ``0.7.0 (7d720dd, claude/modest-hopper-eiyhc7, 2026-12-10)``."""
    info = version_info()
    parts = [p for p in (info["commit"], info["branch"], info["date"]) if p]
    if info["dirty"]:
        parts.append("modified")
    return f"{info['version']} ({', '.join(parts)})" if parts else info["version"]
