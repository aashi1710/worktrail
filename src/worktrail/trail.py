"""Project trail: threads, the file/issue graph, and map/path/diff views.

An *issue* answers "what broke?".  A *thread* answers "what happened in this
session and which files did it touch?".  Threads make the journal useful for
features and refactors too, without giving up the issue lifecycle.

Thread files are regenerated from logs, but everything after ``## Notes`` is
preserved, so humans can annotate a thread without it being overwritten.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .events import Event, ParsedSession
from .gating import journal_dir
from .journal import Journal
from .redact import redact
from .signature import extract_signature
from .util import atomic_write_text, stable_key

THREADS_DIR_NAME = "threads"
GRAPH_NAME = "graph.json"
RENDER_BEGIN = "<!-- worktrail:begin -->"
RENDER_END = "<!-- worktrail:end -->"
NOTES_HEADING = "## Notes"
_KEY_RE = re.compile(r"<!--\s*worktrail-key:\s*(.*?)\s*-->")
_TITLE_RE = re.compile(r"^#\s+(THR-\d+):\s*(.*)$")
_STATUS_RE = re.compile(r"^- Status:\s*(.*)$", re.MULTILINE)
_STARTED_RE = re.compile(r"^- Started:\s*(\S*)\s+Ended:\s*(\S*)", re.MULTILINE)
_ISSUES_RE = re.compile(r"^- Issues:\s*(.*)$", re.MULTILINE)
_FILES_RE = re.compile(r"^- Files:\s*(.*)$", re.MULTILINE)
_BACKTICK_RE = re.compile(r"`([^`]+)`")

STATUS_GLYPHS = {
    "fixed": "✓",
    "failed": "✗",
    "clean": "·",
    "open": "○",
    "recurring": "↻",
}

_GLYPHS_UNICODE = {
    **STATUS_GLYPHS,
    "sep": " · ",
    "arrow": "→",
    "branch": "├─",
    "last": "└─",
    "pipe": "│  ",
    "blank": "   ",
    "none": "—",
}
_GLYPHS_ASCII = {
    "fixed": "+",
    "failed": "x",
    "clean": ".",
    "open": "o",
    "recurring": "~",
    "sep": " - ",
    "arrow": "->",
    "branch": "|-",
    "last": "`-",
    "pipe": "|  ",
    "blank": "   ",
    "none": "-",
}

_MAX_STEPS = 40
_MAX_COMMANDS = 8


def _glyphs(unicode: bool | None = None) -> dict[str, str]:
    """Unicode drawing characters when the output stream can encode them."""
    if unicode is None:
        unicode = _stdout_supports_unicode()
    return _GLYPHS_UNICODE if unicode else _GLYPHS_ASCII


def _stdout_supports_unicode() -> bool:
    encoding = getattr(sys.stdout, "encoding", None)
    if not encoding:
        return False
    try:
        "".join(_GLYPHS_UNICODE.values()).encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return False
    return True


@dataclass
class FileTouch:
    """How one file was touched during a thread."""

    path: str
    added: int = 0
    removed: int = 0
    edits: int = 0


@dataclass
class Thread:
    """One agent session, reduced to the part worth remembering."""

    id: str
    key: str
    number: int
    title: str
    goal: str = ""
    status: str = "clean"
    started: str = ""
    ended: str = ""
    sessions: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    files: dict[str, FileTouch] = field(default_factory=dict)
    steps: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)

    @property
    def date(self) -> str:
        return self.ended or self.started or "?"

    def file_count(self) -> int:
        return len(self.files)

    def churn(self) -> tuple[int, int]:
        return (
            sum(touch.added for touch in self.files.values()),
            sum(touch.removed for touch in self.files.values()),
        )


class Trail:
    """The project's thread history plus a compact graph of what touched what."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.dir = journal_dir(root)
        self.threads_dir = self.dir / THREADS_DIR_NAME
        self.graph_path = self.dir / GRAPH_NAME
        self.threads: dict[str, Thread] = {}
        self._by_key: dict[str, Thread] = {}
        self._notes: dict[str, str] = {}
        self.issue_meta: dict[str, dict] = {}
        self._next_number = 1
        self._touched: set[str] = set()
        self._load()

    # ------------------------------------------------------------------ load

    def _load(self) -> None:
        for thread in self._load_graph():
            self._register(thread)
        for path in self._thread_files():
            text = _read(path)
            info = _parse_thread_file(text)
            if info is None:
                continue
            existing = self.threads.get(info.id)
            if existing is None:
                self._register(info)
            elif not existing.key:
                existing.key = info.key
            self._notes[info.id] = _notes_from(text)

    def _load_graph(self) -> list[Thread]:
        try:
            data = json.loads(self.graph_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, dict):
            return []
        raw_issues = data.get("issues")
        if isinstance(raw_issues, dict):
            self.issue_meta = {
                str(key): value for key, value in raw_issues.items() if isinstance(value, dict)
            }
        raw_threads = data.get("threads")
        if not isinstance(raw_threads, dict):
            return []
        threads: list[Thread] = []
        for thread_id, item in raw_threads.items():
            if not isinstance(item, dict):
                continue
            files: dict[str, FileTouch] = {}
            raw_files = item.get("files")
            if isinstance(raw_files, dict):
                for name, stats in raw_files.items():
                    stats = stats if isinstance(stats, dict) else {}
                    files[str(name)] = FileTouch(
                        path=str(name),
                        added=_int(stats.get("added")),
                        removed=_int(stats.get("removed")),
                        edits=_int(stats.get("edits")),
                    )
            threads.append(
                Thread(
                    id=str(thread_id),
                    key=str(item.get("key") or ""),
                    number=_thread_number(str(thread_id)),
                    title=str(item.get("title") or ""),
                    goal=str(item.get("goal") or ""),
                    status=str(item.get("status") or "clean"),
                    started=str(item.get("started") or ""),
                    ended=str(item.get("ended") or ""),
                    sessions=[str(value) for value in item.get("sessions") or []],
                    issues=[str(value) for value in item.get("issues") or []],
                    files=files,
                    commands=[str(value) for value in item.get("commands") or []],
                )
            )
        return threads

    def _thread_files(self) -> list[Path]:
        if not self.threads_dir.is_dir():
            return []
        return sorted(self.threads_dir.glob("THR-*.md"))

    def _register(self, thread: Thread) -> None:
        if not thread.id:
            return
        self.threads[thread.id] = thread
        if thread.key:
            self._by_key[thread.key] = thread
        self._next_number = max(self._next_number, thread.number + 1)

    # ----------------------------------------------------------------- build

    def build(
        self,
        sessions: list[ParsedSession],
        links: list[tuple[str, str, str]],
        journal: Journal,
    ) -> None:
        """Rebuild one thread per parsed session, reusing ids by session key."""
        for session in sorted(sessions, key=lambda item: (item.first_ts, item.source, item.key)):
            key = stable_key(f"{session.source}:{session.key}")
            thread = self._by_key.get(key)
            if thread is None:
                thread = Thread(
                    id=f"THR-{self._next_number:03d}",
                    key=key,
                    number=self._next_number,
                    title="",
                )
                self._next_number += 1
                self._register(thread)
            _fill_thread(thread, session, links, journal)
            linked = sorted(
                {issue_id for link_key, issue_id, _ in links if link_key == key},
                key=_issue_number,
            )
            thread.issues = sorted(set(linked) | set(thread.issues), key=_issue_number)
            self._touched.add(thread.id)

    # ----------------------------------------------------------------- graph

    def graph(self, journal: Journal) -> dict:
        threads: dict[str, dict] = {}
        files: dict[str, dict] = {}
        issues: dict[str, dict] = {}
        for thread in self.threads.values():
            threads[thread.id] = {
                "key": thread.key,
                "title": thread.title,
                "goal": thread.goal,
                "status": thread.status,
                "started": thread.started,
                "ended": thread.ended,
                "sessions": list(thread.sessions),
                "issues": list(thread.issues),
                "commands": list(thread.commands),
                "files": {
                    name: {
                        "added": touch.added,
                        "removed": touch.removed,
                        "edits": touch.edits,
                    }
                    for name, touch in sorted(thread.files.items())
                },
            }
            for name, touch in thread.files.items():
                entry = files.setdefault(
                    name,
                    {"threads": set(), "issues": set(), "added": 0, "removed": 0, "edits": 0},
                )
                entry["threads"].add(thread.id)
                entry["added"] += touch.added
                entry["removed"] += touch.removed
                entry["edits"] += touch.edits
        for issue in journal.issues.values():
            linked = sorted(
                (thread for thread in self.threads.values() if issue.id in thread.issues),
                key=lambda item: item.number,
            )
            touched: set[str] = set()
            for thread in linked:
                touched.update(thread.files)
            for name in touched:
                files.setdefault(
                    name,
                    {"threads": set(), "issues": set(), "added": 0, "removed": 0, "edits": 0},
                )["issues"].add(issue.id)
            issues[issue.id] = {
                "title": issue.title,
                "status": issue.status,
                "occurrences": issue.occurrences,
                "threads": [thread.id for thread in linked],
                "files": sorted(touched),
            }
        return {
            "version": 1,
            "threads": threads,
            "issues": issues,
            "files": {
                name: {
                    "threads": sorted(entry["threads"], key=lambda value: _thread_number(value)),
                    "issues": sorted(entry["issues"], key=_issue_number),
                    "added": entry["added"],
                    "removed": entry["removed"],
                    "edits": entry["edits"],
                }
                for name, entry in sorted(files.items())
            },
        }

    # ------------------------------------------------------------------ save

    def save(self, dry_run: bool = False, journal: Journal | None = None) -> list[str]:
        if not self.threads and not self.dir.exists():
            return []
        changed: list[str] = []
        for thread in sorted(self.threads.values(), key=lambda item: item.number):
            if thread.id not in self._touched:
                continue
            path = self.threads_dir / f"{thread.id}.md"
            notes = self._notes.get(thread.id) or _notes_from(_read(path))
            text = render_thread(thread, notes)
            if read_text(path) != text:
                changed.append(thread.id)
                if not dry_run:
                    atomic_write_text(path, text)
        if journal is not None and not dry_run:
            payload = json.dumps(self.graph(journal), indent=2, sort_keys=True, ensure_ascii=False)
            payload += "\n"
            if read_text(self.graph_path) != payload:
                atomic_write_text(self.graph_path, payload)
        return changed

    # ----------------------------------------------------------------- index

    def index_lines(self) -> list[str]:
        ordered = sorted(
            self.threads.values(),
            key=lambda thread: (thread.ended, thread.number),
            reverse=True,
        )
        lines = []
        for thread in ordered:
            files = thread.file_count()
            files_text = f"{files} file" if files == 1 else f"{files} files"
            title = (thread.title or "Untitled").replace("|", "-")
            lines.append(
                f"{thread.id} | {thread.status} | last {thread.date} | {files_text} | {title}"
            )
        return lines

    def find(self, thread_id: str) -> Thread | None:
        return self.threads.get(thread_id)

    # ------------------------------------------------------------------ view

    def render_map(self, mermaid: bool = False, unicode: bool | None = None) -> str:
        if mermaid:
            return self._render_mermaid()
        return self._render_ascii_map(_glyphs(unicode))

    def _render_ascii_map(self, g: dict[str, str]) -> str:
        threads = sorted(self.threads.values(), key=lambda item: item.number)
        issue_ids = sorted(
            {issue for thread in threads for issue in thread.issues}, key=_issue_number
        )
        files = sorted({name for thread in threads for name in thread.files})
        counts = g["sep"].join(
            [
                f"{len(threads)} thread{'' if len(threads) == 1 else 's'}",
                f"{len(issue_ids)} issue{'' if len(issue_ids) == 1 else 's'}",
                f"{len(files)} file{'' if len(files) == 1 else 's'}",
            ]
        )
        lines = [f"worktrail map{g['sep']}{counts}", "", "Threads"]
        if not threads:
            lines.append(f"  (no sessions yet {g['none']} run `worktrail scan`)")
        for index, thread in enumerate(threads):
            last = index == len(threads) - 1
            branch = g["last"] if last else g["branch"]
            child = g["blank"] if last else g["pipe"]
            glyph = g.get(thread.status, g["clean"])
            lines.append(f"{branch} {glyph} {thread.id}  {thread.date}  {thread.title}")
            names = sorted(thread.files)
            for file_index, name in enumerate(names):
                file_last = file_index == len(names) - 1
                touch = thread.files[name]
                stats = f"  +{touch.added}/-{touch.removed}" if touch.edits else ""
                arm = g["last"] if file_last else g["branch"]
                lines.append(f"{child}{arm} {name}{stats}")
            if thread.issues:
                lines.append(f"{child}{g['last']} issues: {', '.join(thread.issues)}")
            if not thread.files and not thread.issues:
                lines.append(f"{child}{g['last']} (no files or issues)")
        lines.extend(["", "Issues"])
        if not issue_ids:
            lines.append("  (none)")
        for index, issue_id in enumerate(issue_ids):
            last = index == len(issue_ids) - 1
            branch = g["last"] if last else g["branch"]
            child = g["blank"] if last else g["pipe"]
            linked = [thread for thread in threads if issue_id in thread.issues]
            meta = self.issue_meta.get(issue_id, {})
            status = str(meta.get("status") or "open")
            glyph = g.get(status, g["open"])
            title = str(meta.get("title") or "")
            lines.append(f"{branch} {glyph} {issue_id}  {title or '(issue)'}")
            for thread in linked:
                lines.append(f"{child}{g['last']} {thread.id} ({thread.status})")
        return "\n".join(lines)

    def _render_mermaid(self) -> str:
        lines = ["flowchart LR"]
        seen_files: set[str] = set()
        seen_issues: set[str] = set()
        for thread in sorted(self.threads.values(), key=lambda item: item.number):
            node = _node_id(thread.id)
            label = _mermaid_label(f"{thread.id} {thread.title}")
            lines.append(f'  {node}["{label}"]')
            for name in sorted(thread.files):
                file_node = _node_id("file", name)
                if file_node not in seen_files:
                    seen_files.add(file_node)
                    lines.append(f'  {file_node}["{_mermaid_label(name)}"]')
                lines.append(f"  {node} -->|edited| {file_node}")
            for issue_id in thread.issues:
                issue_node = _node_id(issue_id)
                if issue_node not in seen_issues:
                    seen_issues.add(issue_node)
                    meta = self.issue_meta.get(issue_id, {})
                    status = str(meta.get("status") or "?")
                    title = str(meta.get("title") or "")
                    label = _mermaid_label(f"{issue_id} ({status}) {title}".strip())
                    lines.append(f'  {issue_node}{{{{"{label}"}}}}')
                lines.append(f"  {issue_node} -.->|{thread.status}| {node}")
        return "\n".join(lines)

    def render_path(self, query: str, unicode: bool | None = None) -> str | None:
        g = _glyphs(unicode)
        needle = query.replace("\\", "/").strip().strip("./")
        matches = [
            thread
            for thread in sorted(self.threads.values(), key=lambda item: item.number)
            if any(
                name == needle or name.endswith("/" + needle) or Path(name).name == needle
                for name in thread.files
            )
        ]
        if not matches:
            return None
        shown = query.replace("\\", "/")
        totals = [
            touch
            for thread in matches
            for name, touch in thread.files.items()
            if name == needle or name.endswith("/" + needle) or Path(name).name == needle
        ]
        added = sum(touch.added for touch in totals)
        removed = sum(touch.removed for touch in totals)
        issues = sorted({issue for thread in matches for issue in thread.issues}, key=_issue_number)
        lines = [
            f"{shown}",
            g["sep"].join(
                [
                    f"touched by {len(matches)} thread{'' if len(matches) == 1 else 's'}",
                    f"+{added}/-{removed} lines",
                    f"{len(issues)} linked issue{'' if len(issues) == 1 else 's'}",
                ]
            ),
            "",
        ]
        for thread in matches:
            lines.append(f"{thread.date}  {thread.id}  {thread.title}")
            extras = f"issues {', '.join(thread.issues)}" if thread.issues else ""
            lines.append(f"  {thread.status}" + (f"{g['sep']}{extras}" if extras else ""))
            for command in thread.commands[:2]:
                lines.append(f"  $ {command}")
        return "\n".join(lines)

    def render_diff(self, thread_id: str, unicode: bool | None = None) -> str | None:
        g = _glyphs(unicode)
        thread = self.threads.get(thread_id)
        if thread is None:
            return None
        added, removed = thread.churn()
        sessions = ", ".join(_short(value) for value in thread.sessions) or "?"
        lines = [
            g["sep"].join([thread.id, thread.title]),
            g["sep"].join(
                [
                    thread.status,
                    f"{thread.started} {g['arrow']} {thread.ended}",
                    f"session {sessions}",
                ]
            ),
            "",
            "Files",
        ]
        if not thread.files:
            lines.append("  (no file edits logged)")
        for name, touch in sorted(thread.files.items()):
            lines.append(
                f"  M {name}  (+{touch.added}/-{touch.removed}, "
                f"{touch.edits} edit{'' if touch.edits == 1 else 's'})"
            )
        if thread.files:
            lines.append(f"  total: +{added}/-{removed}")
        lines.extend(["", "Commands"])
        if not thread.commands:
            lines.append("  (none)")
        for command in thread.commands:
            lines.append(f"  $ {command}")
        lines.extend(["", "Issues"])
        if not thread.issues:
            lines.append("  (none)")
        for issue_id in thread.issues:
            lines.append(f"  {issue_id}")
        return "\n".join(lines)


# --------------------------------------------------------------------- fill


def _fill_thread(
    thread: Thread,
    session: ParsedSession,
    links: list[tuple[str, str, str]],
    journal: Journal,
) -> None:
    key = stable_key(f"{session.source}:{session.key}")
    dates = sorted(event.ts.date().isoformat() for event in session.events)
    thread.started = dates[0] if dates else ""
    thread.ended = dates[-1] if dates else ""
    thread.sessions = _session_ids(session)

    goal = _goal(session)
    thread.goal = goal
    thread.title = _title(session, goal)

    files: dict[str, FileTouch] = {}
    steps: list[str] = []
    commands: list[str] = []
    failures = 0
    previous_status = thread.status
    for event in session.events:
        stamp = _stamp(event)
        if event.kind == "edit":
            for name in _relative_paths(event.paths, journal.root):
                touch = files.setdefault(name, FileTouch(path=name))
                touch.added += max(0, event.added)
                touch.removed += max(0, event.removed)
                touch.edits += 1
            shown = ", ".join(_relative_paths(event.paths, journal.root)[:2])
            churn = f" (+{event.added}/-{event.removed})" if event.added or event.removed else ""
            if shown and len(steps) < _MAX_STEPS:
                steps.append(f"{stamp} edited `{shown}`{churn}")
            continue
        if event.kind == "command" and event.command:
            command = _trim(redact(event.command), 90)
            if command and command not in commands:
                commands.append(command)
            if len(steps) < _MAX_STEPS:
                steps.append(f"{stamp} ran `{command}`")
            continue
        if event.kind == "result" and event.failed:
            failures += 1
            signature = extract_signature(event.output or "")
            name = redact(signature.title) if signature else "failed"
            if len(steps) < _MAX_STEPS:
                steps.append(f"{stamp} failed: {_trim(name, 100)}")
    thread.files = files
    thread.steps = steps
    thread.commands = commands[:_MAX_COMMANDS]
    fixed = any(link_key == key and kind == "fixed" for link_key, _, kind in links)
    if fixed or previous_status == "fixed":
        thread.status = "fixed"
    elif failures:
        thread.status = "failed"
    else:
        thread.status = "clean"


def _goal(session: ParsedSession) -> str:
    for event in session.events:
        if event.kind == "message" and event.output:
            text = redact(_collapse(event.output))
            if text:
                return _trim(text, 200)
    return ""


def _title(session: ParsedSession, goal: str) -> str:
    if session.title:
        return _trim(redact(_collapse(session.title)), 70)
    if goal:
        return _trim(goal.split(". ")[0].rstrip("."), 70)
    for event in session.events:
        if event.kind == "command" and event.command:
            return _trim(redact(_collapse(event.command)), 70)
    return f"Session {_short(session.session_id)}"


def _session_ids(session: ParsedSession) -> list[str]:
    values = {session.session_id} if session.session_id else set()
    for event in session.events:
        if event.session_id:
            values.add(event.session_id)
    return sorted(values)


def _stamp(event: Event) -> str:
    return event.ts.strftime("%Y-%m-%d %H:%M")


def _relative_paths(paths: list[str], root: Path) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        display = _relative_path(raw, root)
        if display and display not in seen:
            seen.add(display)
            values.append(display)
    return values


def _relative_path(raw: str, root: Path) -> str | None:
    if not raw:
        return None
    path = Path(raw)
    try:
        resolved = path.resolve() if path.is_absolute() else (root / path).resolve()
        if not resolved.is_relative_to(root):
            return None
        display = resolved.relative_to(root).as_posix()
    except (OSError, ValueError):
        return None
    return display or None


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _trim(text: str, limit: int) -> str:
    text = _collapse(text)
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def _short(value: str) -> str:
    return (value or "?")[:4]


def _int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _thread_number(thread_id: str) -> int:
    match = re.fullmatch(r"THR-(\d+)", thread_id)
    return int(match.group(1)) if match else 0


def _issue_number(issue_id: str) -> int:
    match = re.fullmatch(r"ISS-(\d+)", issue_id)
    return int(match.group(1)) if match else 0


def _node_id(prefix: str, value: str = "") -> str:
    raw = f"{prefix}_{value}" if value else prefix
    return re.sub(r"[^A-Za-z0-9_]", "_", raw)


def _mermaid_label(value: str) -> str:
    return value.replace('"', "'").replace("[", "(").replace("]", ")")[:60]


# ------------------------------------------------------------------ render


def render_thread(thread: Thread, notes: str) -> str:
    issue_text = ", ".join(thread.issues) if thread.issues else "-"
    files = ", ".join(f"`{name}`" for name in sorted(thread.files)) or "-"
    session_text = ", ".join(_short(value) for value in thread.sessions) or "-"
    lines = [
        f"# {thread.id}: {thread.title}",
        f"<!-- worktrail-key: {thread.key} -->",
        f"- Status: {thread.status}",
        f"- Started: {thread.started}   Ended: {thread.ended}",
        f"- Sessions: {session_text}",
        f"- Issues: {issue_text}",
        f"- Files: {files}",
        "",
        RENDER_BEGIN,
        "## Goal",
        thread.goal or "(no message logged)",
        "",
        "## Trail",
    ]
    lines.extend(f"- {step}" for step in thread.steps)
    if not thread.steps:
        lines.append("- (no tool activity)")
    lines.extend([RENDER_END, "", NOTES_HEADING])
    if notes:
        lines.append(notes.rstrip())
    return "\n".join(lines).rstrip() + "\n"


def _notes_from(text: str) -> str:
    if NOTES_HEADING not in text:
        return ""
    tail = text.split(NOTES_HEADING, 1)[1]
    return tail.strip("\n")


def _parse_thread_file(text: str) -> Thread | None:
    title = _TITLE_RE.search(text)
    if title is None:
        return None
    thread_id, heading = title.groups()
    key_match = _KEY_RE.search(text)
    status = _STATUS_RE.search(text)
    dates = _STARTED_RE.search(text)
    issues = _ISSUES_RE.search(text)
    files = _FILES_RE.search(text)
    thread = Thread(
        id=thread_id,
        key=key_match.group(1) if key_match else "",
        number=_thread_number(thread_id),
        title=heading.strip(),
        status=status.group(1).strip() if status else "clean",
        started=dates.group(1) if dates else "",
        ended=dates.group(2) if dates else "",
        issues=[
            value.strip()
            for value in issues.group(1).split(",")
            if value.strip().startswith("ISS-")
        ]
        if issues
        else [],
        files={
            name: FileTouch(path=name)
            for name in (_BACKTICK_RE.findall(files.group(1)) if files else [])
        },
    )
    return thread


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def read_text(path: Path) -> str:
    """Public read helper that returns '' for missing files."""
    return _read(path)
