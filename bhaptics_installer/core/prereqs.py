"""Requirements the installer can check but not install itself.

    "prerequisites": [
      { "name": "CircuitLord's Titanfall 2 VR mod", "url": "...",
        "check": { "path_exists": "TF2VR" } },
      { "name": "Python 3.9-3.11", "url": "https://www.python.org/downloads/",
        "check": { "python": ">=3.9,<3.12" } },
      { "name": "RedHook", "url": "..." }            # no check: shown as a hint only
    ]
"""
from __future__ import annotations

import functools
import re
import subprocess
import sys
from pathlib import Path

from .util import satisfies


@functools.lru_cache(maxsize=1)
def python_on_path() -> str | None:
    try:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        out = subprocess.run(["python", "--version"], capture_output=True, text=True, timeout=10,
                             creationflags=flags)
        m = re.search(r"(\d+\.\d+\.\d+)", out.stdout + out.stderr)
        return m.group(1) if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def check(game_dir: Path, prereq: dict) -> bool | None:
    """True = present, False = missing, None = can't be checked (hint only)."""
    c = prereq.get("check")
    if not c:
        return None
    if "path_exists" in c:
        return (game_dir / c["path_exists"]).exists()
    if "any_exists" in c:
        return any((game_dir / p).exists() for p in c["any_exists"])
    if "python" in c:
        return satisfies(python_on_path(), c["python"])
    return None


def missing(game_dir: Path, prereqs: list[dict]) -> list[dict]:
    return [p for p in prereqs if check(game_dir, p) is False]


def hints(prereqs: list[dict]) -> list[dict]:
    """Prerequisites without a check - always shown as information."""
    return [p for p in prereqs if not p.get("check")]
