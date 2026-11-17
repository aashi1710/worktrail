"""Small filesystem and hashing helpers."""

from __future__ import annotations

import hashlib
import os
import tempfile
from contextlib import suppress
from pathlib import Path


def atomic_write_text(path: Path, text: str) -> None:
    """Write *text* to *path* atomically (same-directory temp + replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def path_key(path: str | Path) -> str:
    """Stable key for paths on case-insensitive and case-sensitive systems."""
    return os.path.normcase(os.path.abspath(str(path)))


def stable_key(value: str) -> str:
    """Short, path-free identity token written into the journal."""
    return sha1_text(value)[:16]
