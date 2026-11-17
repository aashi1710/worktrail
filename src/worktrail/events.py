"""Normalized events emitted by session-log sources."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

EventKind = Literal["command", "edit", "result", "message"]


@dataclass
class Event:
    """One normalized thing that happened inside a coding-agent session."""

    session_id: str
    ts: datetime
    cwd: str
    kind: EventKind
    command: str | None = None
    paths: list[str] = field(default_factory=list)
    output: str | None = None
    failed: bool | None = None
    # Approximate line churn for edit events, when the log exposes it.
    added: int = 0
    removed: int = 0
    # 1-based line number in the source log. Used to deduplicate journal
    # entries when a session log is re-analyzed.
    index: int = 0


@dataclass
class ParsedSession:
    """A parsed session log file."""

    path: str
    session_id: str
    cwd: str | None
    events: list[Event] = field(default_factory=list)
    lines: int = 0
    parse_errors: int = 0
    last_line_hash: str = ""
    source: str = ""
    key: str = ""
    title: str = ""

    @property
    def first_ts(self) -> datetime:
        if self.events:
            return min(event.ts for event in self.events)
        return datetime.max
