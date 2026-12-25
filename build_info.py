"""Which commit this copy of the game was built from.

The ``GIT_COMMIT`` environment variable (a Docker build argument) says so if it
is set. Otherwise it is read from ``.git``, of which the Docker image holds just
the files that name the commit (see .dockerignore).
"""

from __future__ import annotations

import os
import re
from functools import cache
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_COMMIT = re.compile(r"[0-9a-f]{7,64}")
_SHORT = 7


@cache
def commit() -> str | None:
    """The full hash of the commit, or None if there is no telling."""
    return _as_commit(os.environ.get("GIT_COMMIT", "")) or read_commit(_ROOT)


def label() -> str:
    """The commit as the player sees it."""
    return f"build {(commit() or 'unknown')[:_SHORT]}"


def read_commit(root: Path) -> str | None:
    """The commit checked out in the repository at *root*, without needing git itself."""
    git = root / ".git"
    head = _read(git / "HEAD")
    if not head.startswith("ref: "):
        return _as_commit(head)
    ref = head.removeprefix("ref: ")
    return _as_commit(_read(git / ref)) or _packed(_read(git / "packed-refs"), ref)


def _packed(refs: str, ref: str) -> str | None:
    """The commit *ref* has in the text of a packed-refs file, made of "<hash> <ref>" lines."""
    for line in refs.splitlines():
        value, _, name = line.partition(" ")
        if name == ref:
            return _as_commit(value)
    return None


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _as_commit(text: str) -> str | None:
    return text if _COMMIT.fullmatch(text) else None
