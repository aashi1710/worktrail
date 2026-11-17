"""Source interface: a session-log format that yields normalized events."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..events import ParsedSession


@dataclass(frozen=True)
class SessionRef:
    """A cheap reference to one session, discovered before full parsing."""

    source: str
    key: str
    path: Path
    session_id: str | None = None
    cwd: str | None = None
    meta: dict[str, Any] = field(default_factory=dict, compare=False)


class Source(ABC):
    """A coding-agent session-log source.

    Implementations must be defensive: unknown records are ignored, malformed
    records are counted, and discovery never raises for a missing directory.
    """

    name: str
    display_name: str

    @abstractmethod
    def iter_sessions(self) -> Iterator[SessionRef]:
        """Yield cheap session references. Must not raise when unavailable."""

    @abstractmethod
    def parse(self, ref: SessionRef) -> ParsedSession:
        """Parse *ref* into normalized events. Must not raise on bad data."""

    def available(self) -> bool:
        """Return True when this source's storage exists on this machine."""
        return any(True for _ in self.iter_sessions())
