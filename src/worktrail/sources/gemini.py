"""Gemini CLI and Qwen Code chat sessions (JSONL or legacy JSON)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..events import Event, ParsedSession
from ..util import path_key, sha1_text
from .base import SessionRef, Source
from .common import (
    content_text,
    edit_stats,
    failed_from_result,
    parse_timestamp,
    tool_args,
    tool_command,
    tool_output,
    tool_paths,
)


def default_gemini_dir() -> Path:
    home = os.environ.get("GEMINI_CLI_HOME")
    root = Path(home).expanduser() if home else Path.home() / ".gemini"
    return root / "tmp"


def default_qwen_dir() -> Path:
    home = os.environ.get("QWEN_HOME")
    root = Path(home).expanduser() if home else Path.home() / ".qwen"
    return root / "tmp"


class GeminiSource(Source):
    name = "gemini-cli"
    display_name = "Gemini CLI"

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else default_gemini_dir()

    def _files(self) -> list[Path]:
        if not self.base_dir.is_dir():
            return []
        files: list[Path] = []
        for project_dir in sorted(self.base_dir.iterdir()):
            chats = project_dir / "chats"
            if not chats.is_dir():
                continue
            for pattern in ("session-*.jsonl", "session-*.json", "*.jsonl"):
                files.extend(sorted(chats.rglob(pattern)))
        # De-duplicate while keeping order.
        return list(dict.fromkeys(files))

    def iter_sessions(self) -> Iterator[SessionRef]:
        for path in self._files():
            project_dir = _project_dir_for(path, self.base_dir)
            yield SessionRef(
                source=self.name,
                key=path_key(path),
                path=path,
                session_id=path.stem,
                cwd=_cwd_for_project(project_dir, self.base_dir),
                meta={"project_dir": str(project_dir) if project_dir else ""},
            )

    def parse(self, ref: SessionRef) -> ParsedSession:
        session = ParsedSession(
            path=str(ref.path),
            session_id=ref.session_id or ref.path.stem,
            cwd=ref.cwd,
            source=self.name,
            key=ref.key,
        )
        header: dict[str, Any] = {}
        messages: list[dict[str, Any]] = []
        last_line = ""

        if ref.path.suffix == ".jsonl":
            try:
                handle = ref.path.open("r", encoding="utf-8", errors="replace")
            except OSError:
                session.parse_errors += 1
                return session
            with handle:
                for _lineno, raw in enumerate(handle, 1):
                    session.lines += 1
                    line = raw.rstrip("\r\n")
                    if line.strip():
                        last_line = line
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        session.parse_errors += 1
                        continue
                    if not isinstance(record, dict):
                        session.parse_errors += 1
                        continue
                    if "$set" in record:
                        continue
                    if any(key in record for key in ("sessionId", "startTime", "projectHash")):
                        header.update(record)
                    if isinstance(record.get("messages"), list):
                        messages.extend(
                            item for item in record["messages"] if isinstance(item, dict)
                        )
                    elif record.get("type") or record.get("timestamp"):
                        messages.append(record)
        else:
            try:
                data = json.loads(ref.path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                session.parse_errors += 1
                return session
            if not isinstance(data, dict):
                session.parse_errors += 1
                return session
            header = data
            raw_messages = data.get("messages")
            if isinstance(raw_messages, list):
                messages = [item for item in raw_messages if isinstance(item, dict)]
            session.lines = len(messages)
            last_line = json.dumps(data, ensure_ascii=False)

        session.last_line_hash = sha1_text(last_line) if last_line else ""
        if header.get("sessionId"):
            session.session_id = str(header["sessionId"])

        start_ts = parse_timestamp(header.get("startTime"))
        last_ts = start_ts
        for index, message in enumerate(messages, 1):
            msg_ts = parse_timestamp(message.get("timestamp")) or last_ts or start_ts
            if msg_ts is None:
                session.parse_errors += 1
                continue
            last_ts = msg_ts

            msg_type = str(message.get("type") or "").lower()
            text = content_text(message.get("content"))
            if text and msg_type in {"user", "gemini", "model", "info", "warning", "error"}:
                session.events.append(
                    Event(
                        session_id=session.session_id,
                        ts=msg_ts,
                        cwd=session.cwd or "",
                        kind="message",
                        output=text,
                        index=index * 1000,
                    )
                )

            tool_calls = message.get("toolCalls")
            if not isinstance(tool_calls, list):
                continue
            for block_index, call in enumerate(tool_calls, 1):
                if not isinstance(call, dict):
                    continue
                call_ts = parse_timestamp(call.get("timestamp")) or msg_ts
                event_index = index * 1000 + block_index
                name = str(call.get("name") or "")
                args = tool_args(call.get("args"))
                command = tool_command(name, args)
                paths = tool_paths(name, args)
                added, removed = edit_stats(name, args)
                if command:
                    session.events.append(
                        Event(
                            session_id=session.session_id,
                            ts=call_ts,
                            cwd=session.cwd or "",
                            kind="command",
                            command=command,
                            index=event_index,
                        )
                    )
                elif paths:
                    session.events.append(
                        Event(
                            session_id=session.session_id,
                            ts=call_ts,
                            cwd=session.cwd or "",
                            kind="edit",
                            paths=paths,
                            added=added,
                            removed=removed,
                            index=event_index,
                        )
                    )

                status = call.get("status")
                result = call.get("result")
                if result is None:
                    result = call.get("resultDisplay")
                if result is None or status in {"executing", "scheduled", "validating"}:
                    continue
                output = tool_output(result)
                session.events.append(
                    Event(
                        session_id=session.session_id,
                        ts=call_ts,
                        cwd=session.cwd or "",
                        kind="result",
                        command=command,
                        paths=paths,
                        output=output,
                        failed=failed_from_result(None, output, status=status),
                        index=event_index + 500,
                    )
                )

        return session


class QwenSource(GeminiSource):
    name = "qwen-code"
    display_name = "Qwen Code"

    def __init__(self, base_dir: Path | None = None) -> None:
        super().__init__(base_dir or default_qwen_dir())


def _project_dir_for(path: Path, base_dir: Path) -> Path | None:
    try:
        relative = path.relative_to(base_dir)
    except ValueError:
        return None
    return base_dir / relative.parts[0] if relative.parts else None


def _cwd_for_project(project_dir: Path | None, base_dir: Path) -> str | None:
    if project_dir is None:
        return None
    marker = project_dir / ".project_root"
    try:
        if marker.is_file():
            value = marker.read_text(encoding="utf-8", errors="replace").strip()
            if value:
                return value
    except OSError:
        pass

    projects_file = base_dir.parent / "projects.json"
    try:
        data = json.loads(projects_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, dict):
        return None
    for cwd, slug in projects.items():
        if str(slug) == project_dir.name:
            return str(cwd)
    return None
