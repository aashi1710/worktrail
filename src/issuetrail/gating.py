"""Project detection and journal location."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_MARKERS = (
    ".git",
    "pyproject.toml",
    "package.json",
    "go.mod",
    "Cargo.toml",
    "pom.xml",
)

JOURNAL_DIR_NAME = ".issuetrail"


def is_project_dir(path: Path) -> bool:
    """Return True when *path* looks like the root of a real project."""
    return any((path / marker).exists() for marker in PROJECT_MARKERS)


def find_project_root(start: str | Path) -> Path | None:
    """Return the nearest project root at or above *start*, or None.

    ``.git`` may be a directory (normal clone) or a file (git worktree), so
    ``exists()`` is deliberately used instead of ``is_dir()``.
    """
    path = Path(start).expanduser()
    try:
        path = path.resolve()
    except OSError:
        path = path.absolute()

    if path.is_file():
        path = path.parent

    for candidate in (path, *path.parents):
        if is_project_dir(candidate):
            return candidate
    return None


def journal_dir(root: Path) -> Path:
    """Return the journal directory for *root* (not created here)."""
    return root / JOURNAL_DIR_NAME


def same_path(a: str | Path, b: str | Path) -> bool:
    """Case-aware path comparison that works on Windows and POSIX."""
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))
