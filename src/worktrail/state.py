"""Persistent scan state: processed sessions, entries, and LLM cache."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .util import atomic_write_text


class State:
    version = 1

    def __init__(self, path: Path) -> None:
        self.path = path
        self.sessions: dict[str, dict[str, Any]] = {}
        self.processed_entries: set[str] = set()
        self.llm_cache: dict[str, str] = {}
        self.warnings: list[str] = []

    @classmethod
    def load(cls, path: Path) -> State:
        state = cls(path)
        if not path.is_file():
            return state
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            state.warnings.append(f"could not read state file {path}")
            return state
        if not isinstance(data, dict):
            state.warnings.append(f"malformed state file {path}")
            return state
        sessions = data.get("sessions")
        if isinstance(sessions, dict):
            state.sessions = {
                str(key): value for key, value in sessions.items() if isinstance(value, dict)
            }
        entries = data.get("processed_entries")
        if isinstance(entries, list):
            state.processed_entries = {str(item) for item in entries}
        cache = data.get("llm_cache")
        if isinstance(cache, dict):
            state.llm_cache = {str(key): str(value) for key, value in cache.items()}
        return state

    def has_entry(self, key: str) -> bool:
        return key in self.processed_entries

    def mark_entry(self, key: str) -> None:
        self.processed_entries.add(key)

    def clear_entries(self) -> None:
        self.processed_entries.clear()

    def mark_session(
        self,
        key: str,
        size: int,
        lines: int,
        last_line_hash: str,
        session_id: str,
        cwd: str,
    ) -> None:
        self.sessions[key] = {
            "size": size,
            "lines": lines,
            "last_line_hash": last_line_hash,
            "session_id": session_id,
            "cwd": cwd,
        }

    def session_unchanged(self, key: str, size: int, last_line_hash: str) -> bool:
        existing = self.sessions.get(key)
        if not existing:
            return False
        return existing.get("size") == size and existing.get("last_line_hash") == last_line_hash

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "sessions": dict(sorted(self.sessions.items())),
            "processed_entries": sorted(self.processed_entries),
            "llm_cache": dict(sorted(self.llm_cache.items())),
        }

    def save(self, dry_run: bool = False) -> None:
        if dry_run:
            return
        atomic_write_text(
            self.path,
            json.dumps(self.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        )
