"""Rule-based issue lifecycle detection (no LLM)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from .events import Event, ParsedSession
from .journal import Issue, Journal, TimelineEntry
from .redact import redact
from .signature import Signature, extract_signature
from .state import State
from .util import stable_key


@dataclass
class DetectionStats:
    sessions: int = 0
    symptoms: int = 0
    recurrences: int = 0
    fixes: int = 0
    skipped_events: int = 0
    links: list[tuple[str, str, str]] = field(default_factory=list)


@dataclass
class _Pending:
    issue: Issue
    command: str | None
    edited: set[str] = field(default_factory=set)


_ERROR_TYPE_RE = re.compile(r"\b([A-Za-z_][\w.]*(?:Error|Exception|Failure|Timeout))\b")


def process_sessions(
    sessions: list[ParsedSession],
    journal: Journal,
    state: State,
) -> DetectionStats:
    stats = DetectionStats(sessions=len(sessions))
    ordered = sorted(sessions, key=lambda session: (session.first_ts, session.source, session.key))
    for session in ordered:
        process_session(session, journal, state, stats)
    return stats


def process_session(
    session: ParsedSession,
    journal: Journal,
    state: State,
    stats: DetectionStats,
) -> None:
    pending: dict[str, _Pending] = {}
    for event in session.events:
        if event.kind == "edit":
            for item in pending.values():
                item.edited.update(path for path in event.paths if path)
            continue
        if event.kind != "result":
            continue

        if event.failed and event.output:
            signature = extract_signature(event.output)
            if signature is None:
                stats.skipped_events += 1
                continue
            issue = journal.match(signature)
            symptom_key = _key(issue.id if issue else "?", session, event, "symptom")
            if issue is None:
                issue = journal.create(
                    signature,
                    event.ts,
                    session.session_id,
                )
                symptom_key = _key(issue.id, session, event, "symptom")
                force = state.has_entry(symptom_key)
                if journal.record(
                    issue,
                    _symptom_entry(session, event, signature),
                    symptom_key,
                    state,
                    force=force,
                ):
                    stats.symptoms += 1
                    _link(stats, session, issue, "symptom")
            else:
                if not state.has_entry(symptom_key):
                    recurrence_key = _key(issue.id, session, event, "recurred")
                    if journal.record(
                        issue,
                        _recurrence_entry(session, event),
                        recurrence_key,
                        state,
                    ):
                        stats.recurrences += 1
                        _link(stats, session, issue, "recurred")
            pending[issue.id] = _Pending(
                issue=issue,
                command=_normalize_command(event.command),
            )
            continue

        if event.failed is False and event.command:
            for issue_id, item in list(pending.items()):
                if not item.edited:
                    continue
                if not commands_equivalent(item.command, event.command):
                    continue
                fixed_key = _key(item.issue.id, session, event, "fixed")
                cause = _cause(item.edited, signature_error_type(item.issue), journal.root)
                if journal.record(
                    item.issue,
                    _fixed_entry(session, event, item.edited, journal.root, cause),
                    fixed_key,
                    state,
                ):
                    stats.fixes += 1
                    _link(stats, session, item.issue, "fixed")
                del pending[issue_id]


def _link(stats: DetectionStats, session: ParsedSession, issue: Issue, kind: str) -> None:
    """Remember which session produced an issue event (used by the trail map)."""
    key = stable_key(f"{session.source}:{session.key}")
    item = (key, issue.id, kind)
    if item not in stats.links:
        stats.links.append(item)


def commands_equivalent(first: str | None, second: str | None) -> bool:
    left = _normalize_command(first)
    right = _normalize_command(second)
    if not left or not right:
        return False
    if left == right:
        return True
    return SequenceMatcher(None, left, right).ratio() >= 0.9


def _normalize_command(command: str | None) -> str | None:
    if not command:
        return None
    text = re.sub(r"\s+", " ", command.strip())
    text = re.sub(r"^(?:cd\s+[^&]+&&\s*)", "", text)
    return text.rstrip(";").strip()


def _key(issue_id: str, session: ParsedSession, event: Event, kind: str) -> str:
    return f"{issue_id}|{session.source}:{session.key}|{event.index}|{kind}"


def _symptom_entry(session: ParsedSession, event: Event, signature: Signature) -> TimelineEntry:
    symptom = redact(signature.raw)
    symptom = re.sub(r"\s+", " ", symptom).strip()[:200]
    return TimelineEntry(
        date=event.ts.date().isoformat(),
        session_id=session.session_id,
        kind="symptom",
        text=f"symptom: {symptom}",
    )


def _recurrence_entry(session: ParsedSession, event: Event) -> TimelineEntry:
    return TimelineEntry(
        date=event.ts.date().isoformat(),
        session_id=session.session_id,
        kind="recurred",
        text="recurred",
    )


def _fixed_entry(
    session: ParsedSession,
    event: Event,
    edited: set[str],
    root: Path,
    cause: str,
) -> TimelineEntry:
    paths = _display_paths(edited, root)
    edited_text = ", ".join(f"`{path}`" for path in paths)
    return TimelineEntry(
        date=event.ts.date().isoformat(),
        session_id=session.session_id,
        kind="fixed",
        text=f"fixed: edited {edited_text}" if edited_text else "fixed",
        extra=[f"cause: {cause}"],
    )


def _cause(paths: set[str], error_type: str, root: Path) -> str:
    display = _display_paths(paths, root)
    if display:
        return f"changed {', '.join(f'`{path}`' for path in display)}, {error_type}"
    return f"fixed after {error_type}"


def _display_paths(paths: set[str], root: Path) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    for raw in sorted(paths):
        path = Path(raw)
        display = raw
        try:
            resolved = path.resolve()
            if resolved.is_relative_to(root):
                display = str(resolved.relative_to(root))
        except (OSError, ValueError):
            display = path.name
        display = redact(display).replace("\\", "/")
        if display and display not in seen:
            seen.add(display)
            values.append(display)
    if len(values) > 3:
        return values[:3] + [f"and {len(values) - 3} more"]
    return values


def signature_error_type(issue: Issue) -> str:
    """Best-effort error type with the original casing (e.g. ``TimeoutError``)."""
    for text in (issue.title, issue.error):
        match = _ERROR_TYPE_RE.search(text)
        if match:
            return match.group(1)
    for entry in issue.timeline:
        match = _ERROR_TYPE_RE.search(entry.text)
        if match:
            return match.group(1)
    return "error"
