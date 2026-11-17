"""Cline family task histories (Cline, Roo Code, Kilo Code)."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..events import Event, ParsedSession
from ..util import path_key, sha1_text
from .base import SessionRef, Source
from .common import (
    as_dict,
    content_text,
    edit_stats,
    failed_from_result,
    parse_timestamp,
    tool_args,
    tool_command,
    tool_output,
    tool_paths,
)

_EXTENSION_IDS = (
    "saoudrizwan.claude-dev",
    "rooveterinaryinc.roo-cline",
    "kilocode.kilo-code",
)
_WORKSPACE_RE = re.compile(
    r"(?:Current Workspace Directory|Workspace Directory|workspace_root)\s*[\(:]\s*([^\n)]+)",
    re.IGNORECASE,
)


def _vscode_global_storage_roots() -> list[Path]:
    roots: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        for app in ("Code", "Cursor", "Windsurf", "VSCodium"):
            roots.append(Path(appdata) / app / "User" / "globalStorage")
    home = Path.home()
    roots.append(home / ".config" / "Code" / "User" / "globalStorage")
    roots.append(home / "Library" / "Application Support" / "Code" / "User" / "globalStorage")
    return roots


def default_base_dirs() -> list[Path]:
    dirs: list[Path] = []
    for storage in _vscode_global_storage_roots():
        for ext in _EXTENSION_IDS:
            candidate = storage / ext
            if candidate.is_dir():
                dirs.append(candidate)
    cline_data = os.environ.get("CLINE_DATA_DIR")
    cline_root = Path(cline_data).expanduser() if cline_data else Path.home() / ".cline" / "data"
    if cline_root.is_dir():
        dirs.append(cline_root)
    return dirs


class ClineSource(Source):
    name = "cline"
    display_name = "Cline / Roo Code / Kilo Code"

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dirs = [Path(base_dir)] if base_dir else default_base_dirs()

    def _task_dirs(self) -> list[Path]:
        tasks: list[Path] = []
        for base in self.base_dirs:
            if not base.is_dir():
                continue
            candidates = [base / "tasks", base]
            for candidate in candidates:
                if not candidate.is_dir():
                    continue
                for task_dir in sorted(candidate.iterdir()):
                    if not task_dir.is_dir():
                        continue
                    if any(
                        (task_dir / name).is_file()
                        for name in ("api_conversation_history.json", "ui_messages.json")
                    ):
                        tasks.append(task_dir)
        return list(dict.fromkeys(tasks))

    def iter_sessions(self) -> Iterator[SessionRef]:
        task_history = self._task_history()
        for task_dir in self._task_dirs():
            cwd = _cwd_from_metadata(task_dir)
            if not cwd:
                entry = task_history.get(task_dir.name) or {}
                cwd = entry.get("cwdOnTaskInitialization") or entry.get("cwd")
            yield SessionRef(
                source=self.name,
                key=path_key(task_dir),
                path=task_dir,
                session_id=task_dir.name,
                cwd=str(cwd) if cwd else None,
            )

    def _task_history(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for base in self.base_dirs:
            for path in (base / "state" / "taskHistory.json", base / "taskHistory.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
                except (OSError, ValueError):
                    continue
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict) and item.get("id"):
                            result[str(item["id"])] = item
        return result

    def parse(self, ref: SessionRef) -> ParsedSession:
        session = ParsedSession(
            path=str(ref.path),
            session_id=ref.session_id or ref.path.name,
            cwd=ref.cwd,
            source=self.name,
            key=ref.key,
        )
        ui_messages = _load_json_list(ref.path / "ui_messages.json")
        history = _load_json_list(ref.path / "api_conversation_history.json")
        metadata = _load_json_dict(ref.path / "task_metadata.json")

        if not session.cwd:
            session.cwd = _cwd_from_metadata(ref.path) or _cwd_from_ui(ui_messages)
        if not session.cwd and history:
            session.cwd = _cwd_from_history(history)

        base_ts = (
            parse_timestamp(metadata.get("createdAt"))
            or parse_timestamp(metadata.get("created_at"))
            or _ts_from_task_id(ref.path.name)
        )
        ts_by_index = _timestamps_by_index(ui_messages)
        last_ts = base_ts

        if history:
            for msg_index, message in enumerate(history):
                if not isinstance(message, dict):
                    continue
                ts = ts_by_index.get(msg_index) or last_ts or base_ts
                if ts is None:
                    session.parse_errors += 1
                    continue
                last_ts = ts
                content = message.get("content")
                if isinstance(content, str):
                    session.events.append(
                        Event(
                            session_id=session.session_id,
                            ts=ts,
                            cwd=session.cwd or "",
                            kind="message",
                            output=content_text(content),
                            index=msg_index * 1000,
                        )
                    )
                    continue
                if not isinstance(content, list):
                    continue
                for block_index, block in enumerate(content):
                    if not isinstance(block, dict):
                        continue
                    event_index = msg_index * 1000 + block_index
                    block_type = block.get("type")
                    if block_type == "tool_use":
                        name = str(block.get("name") or "")
                        args = tool_args(block.get("input"))
                        tool_id = str(block.get("id") or "")
                        command = tool_command(name, args)
                        paths = tool_paths(name, args)
                        session.events.append(
                            _tool_event(
                                session, ts, event_index, name, args, command, paths, tool_id
                            )
                        )
                        # Keep the pairing on the event payload for the result.
                        session.events[-1]._tool_id = tool_id  # type: ignore[attr-defined]
                    elif block_type == "tool_result":
                        tool_id = str(block.get("tool_use_id") or "")
                        command, paths = _lookup_tool(session, tool_id)
                        output = tool_output(block.get("content"))
                        session.events.append(
                            Event(
                                session_id=session.session_id,
                                ts=ts,
                                cwd=session.cwd or "",
                                kind="result",
                                command=command,
                                paths=paths,
                                output=output,
                                failed=failed_from_result(block.get("is_error"), output),
                                index=event_index,
                            )
                        )
                    elif block_type == "text":
                        text = content_text(block.get("text"))
                        if text:
                            session.events.append(
                                Event(
                                    session_id=session.session_id,
                                    ts=ts,
                                    cwd=session.cwd or "",
                                    kind="message",
                                    output=text,
                                    index=event_index,
                                )
                            )
        else:
            _parse_ui_messages(session, ui_messages, base_ts)

        session.lines = len(history) or len(ui_messages)
        last_line = (
            json.dumps(history[-1] if history else ui_messages[-1], ensure_ascii=False)
            if (history or ui_messages)
            else ""
        )
        session.last_line_hash = sha1_text(last_line) if last_line else ""
        return session


def _tool_event(
    session: ParsedSession,
    ts: datetime,
    index: int,
    name: str,
    args: dict[str, Any],
    command: str | None,
    paths: list[str],
    tool_id: str,
) -> Event:
    added, removed = edit_stats(name, args)
    if command:
        return Event(
            session_id=session.session_id,
            ts=ts,
            cwd=session.cwd or "",
            kind="command",
            command=command,
            index=index,
        )
    if paths:
        return Event(
            session_id=session.session_id,
            ts=ts,
            cwd=session.cwd or "",
            kind="edit",
            paths=paths,
            added=added,
            removed=removed,
            index=index,
        )
    return Event(
        session_id=session.session_id,
        ts=ts,
        cwd=session.cwd or "",
        kind="message",
        output=name,
        index=index,
    )


def _lookup_tool(session: ParsedSession, tool_id: str) -> tuple[str | None, list[str]]:
    for event in reversed(session.events):
        if getattr(event, "_tool_id", None) == tool_id:
            return event.command, list(event.paths)
    return None, []


def _parse_ui_messages(
    session: ParsedSession, messages: list[Any], base_ts: datetime | None
) -> None:
    pending: dict[str, Any] = {}
    last_ts = base_ts
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        ts = parse_timestamp(message.get("ts")) or last_ts or base_ts
        if ts is None:
            session.parse_errors += 1
            continue
        last_ts = ts
        kind = str(message.get("say") or message.get("ask") or "")
        text = content_text(message.get("text"))
        if kind in {"command", "execute_command"}:
            pending["command"] = text
            session.events.append(
                Event(
                    session_id=session.session_id,
                    ts=ts,
                    cwd=session.cwd or "",
                    kind="command",
                    command=text,
                    index=index * 1000,
                )
            )
        elif kind in {"command_output", "completion_result"}:
            command = pending.pop("command", None)
            if command or text:
                session.events.append(
                    Event(
                        session_id=session.session_id,
                        ts=ts,
                        cwd=session.cwd or "",
                        kind="result",
                        command=command,
                        output=text,
                        failed=failed_from_result(None, text),
                        index=index * 1000,
                    )
                )
        elif kind in {"tool", "use_mcp_server"}:
            payload = as_dict(text)
            tool_name = str(payload.get("tool") or payload.get("toolName") or "")
            args = tool_args(payload)
            paths = tool_paths(tool_name, args)
            command = tool_command(tool_name, args)
            added, removed = edit_stats(tool_name, args)
            if command:
                session.events.append(
                    Event(
                        session_id=session.session_id,
                        ts=ts,
                        cwd=session.cwd or "",
                        kind="command",
                        command=command,
                        index=index * 1000,
                    )
                )
            elif paths:
                session.events.append(
                    Event(
                        session_id=session.session_id,
                        ts=ts,
                        cwd=session.cwd or "",
                        kind="edit",
                        paths=paths,
                        added=added,
                        removed=removed,
                        index=index * 1000,
                    )
                )
        elif kind == "error":
            session.events.append(
                Event(
                    session_id=session.session_id,
                    ts=ts,
                    cwd=session.cwd or "",
                    kind="result",
                    output=text,
                    failed=True,
                    index=index * 1000,
                )
            )
        elif text:
            session.events.append(
                Event(
                    session_id=session.session_id,
                    ts=ts,
                    cwd=session.cwd or "",
                    kind="message",
                    output=text,
                    index=index * 1000,
                )
            )


def _load_json_list(path: Path) -> list[Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _load_json_dict(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _cwd_from_metadata(task_dir: Path) -> str | None:
    metadata = _load_json_dict(task_dir / "task_metadata.json")
    for key in (
        "cwdOnTaskInitialization",
        "cwd",
        "workspace",
        "workspaceRoot",
        "workspaceDirectory",
    ):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    environment = metadata.get("environment_history")
    if isinstance(environment, list):
        for item in environment:
            if isinstance(item, dict):
                for key in ("cwd", "workspace", "workspaceDirectory"):
                    value = item.get(key)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
    return None


def _cwd_from_history(history: list[Any]) -> str | None:
    for message in history[:3]:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        text = content_text(content)
        match = _WORKSPACE_RE.search(text)
        if match:
            return match.group(1).strip()
    return None


def _cwd_from_ui(messages: list[Any]) -> str | None:
    for message in messages[:5]:
        if isinstance(message, dict):
            match = _WORKSPACE_RE.search(content_text(message.get("text")))
            if match:
                return match.group(1).strip()
    return None


def _timestamps_by_index(messages: list[Any]) -> dict[int, datetime]:
    result: dict[int, datetime] = {}
    for message in messages:
        if not isinstance(message, dict):
            continue
        ts = parse_timestamp(message.get("ts"))
        index = message.get("conversationHistoryIndex")
        if ts is not None and isinstance(index, int):
            result[index] = ts
    return result


def _ts_from_task_id(task_id: str) -> datetime | None:
    digits = "".join(char for char in task_id if char.isdigit())
    if len(digits) < 12:
        return None
    try:
        return datetime.fromtimestamp(int(digits[:13]) / 1000, tz=timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None
