"""GitHub Copilot CLI session logs (JSONL)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from itertools import islice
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


def default_base_dir() -> Path:
    home = os.environ.get("COPILOT_HOME")
    root = Path(home).expanduser() if home else Path.home() / ".copilot"
    return root / "session-state"


class CopilotSource(Source):
    name = "copilot-cli"
    display_name = "GitHub Copilot CLI"

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else default_base_dir()

    def _files(self) -> list[Path]:
        if not self.base_dir.is_dir():
            return []
        files = list(self.base_dir.glob("*/events.jsonl"))
        files.extend(self.base_dir.glob("*.jsonl"))
        return sorted(files)

    def iter_sessions(self) -> Iterator[SessionRef]:
        for path in self._files():
            info = _peek(path)
            yield SessionRef(
                source=self.name,
                key=path_key(path),
                path=path,
                session_id=info.get("session_id") or path.parent.name,
                cwd=info.get("cwd"),
            )

    def parse(self, ref: SessionRef) -> ParsedSession:
        session = ParsedSession(
            path=str(ref.path),
            session_id=ref.session_id or ref.path.stem,
            cwd=ref.cwd,
            source=self.name,
            key=ref.key,
        )
        pending: dict[str, dict[str, Any]] = {}
        last_line = ""
        last_ts = None
        try:
            handle = ref.path.open("r", encoding="utf-8", errors="replace")
        except OSError:
            session.parse_errors += 1
            return session

        with handle:
            for lineno, raw in enumerate(handle, 1):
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

                data = as_dict(record.get("data"))
                event_type = str(record.get("type") or "")
                ts = parse_timestamp(record.get("timestamp")) or last_ts
                if ts is None:
                    session.parse_errors += 1
                    continue
                last_ts = ts

                if event_type == "session.start":
                    sid = data.get("sessionId") or data.get("session_id")
                    if sid:
                        session.session_id = str(sid)
                    cwd = _find_cwd(data)
                    if cwd:
                        session.cwd = cwd
                    continue

                if event_type == "assistant.message":
                    requests = data.get("toolRequests")
                    if isinstance(requests, list):
                        for request in requests:
                            if not isinstance(request, dict):
                                continue
                            call_id = str(
                                request.get("toolCallId") or request.get("tool_call_id") or ""
                            )
                            name = str(request.get("name") or "")
                            args = tool_args(request.get("arguments"))
                            pending[call_id] = {
                                "name": name,
                                "command": tool_command(name, args),
                                "paths": tool_paths(name, args),
                            }
                    text = content_text(data.get("content"))
                    if text:
                        session.events.append(
                            Event(
                                session_id=session.session_id,
                                ts=ts,
                                cwd=session.cwd or "",
                                kind="message",
                                output=text,
                                index=lineno * 1000,
                            )
                        )
                    continue

                if event_type == "tool.execution_start":
                    call_id = str(data.get("toolCallId") or data.get("tool_call_id") or "")
                    name = str(data.get("toolName") or data.get("tool_name") or "")
                    args = tool_args(data.get("arguments"))
                    command = tool_command(name, args)
                    paths = tool_paths(name, args)
                    added, removed = edit_stats(name, args)
                    pending[call_id] = {
                        "name": name,
                        "command": command,
                        "paths": paths,
                    }
                    if command:
                        session.events.append(
                            Event(
                                session_id=session.session_id,
                                ts=ts,
                                cwd=session.cwd or "",
                                kind="command",
                                command=command,
                                index=lineno * 1000,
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
                                index=lineno * 1000,
                            )
                        )
                    continue

                if event_type == "tool.execution_complete":
                    call_id = str(data.get("toolCallId") or data.get("tool_call_id") or "")
                    call = pending.pop(call_id, {})
                    name = str(data.get("toolName") or call.get("name") or "")
                    args = tool_args(data.get("arguments"))
                    command = call.get("command") or tool_command(name, args)
                    paths = list(call.get("paths") or tool_paths(name, args))
                    output = tool_output(
                        data.get("result"), data.get("error") or data.get("message")
                    )
                    session.events.append(
                        Event(
                            session_id=session.session_id,
                            ts=ts,
                            cwd=session.cwd or "",
                            kind="result",
                            command=command,
                            paths=paths,
                            output=output,
                            failed=failed_from_result(
                                data.get("is_error"), output, success=data.get("success")
                            ),
                            index=lineno * 1000,
                        )
                    )

        session.last_line_hash = sha1_text(last_line) if last_line else ""
        return session


def _peek(path: Path) -> dict[str, str | None]:
    info: dict[str, str | None] = {"cwd": None, "session_id": None}
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in islice(handle, 200):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                data = as_dict(record.get("data"))
                if record.get("type") == "session.start":
                    info["cwd"] = _find_cwd(data)
                    sid = data.get("sessionId") or data.get("session_id")
                    if sid:
                        info["session_id"] = str(sid)
                    break
    except OSError:
        return info

    if not info["cwd"]:
        workspace = path.parent / "workspace.yaml"
        try:
            for line in workspace.read_text(encoding="utf-8", errors="replace").splitlines():
                if ":" not in line:
                    continue
                key, value = line.split(":", 1)
                if key.strip().lower() in {"cwd", "workspace", "workspace_root", "path"}:
                    value = value.strip().strip("\"'")
                    if value:
                        info["cwd"] = value
                        break
        except OSError:
            pass
    return info


def _find_cwd(data: dict[str, Any]) -> str | None:
    for key in ("cwd", "workingDirectory", "working_directory", "workspace", "path"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    context = data.get("context")
    if isinstance(context, dict):
        return _find_cwd(context)
    for value in data.values():
        if isinstance(value, dict):
            found = _find_cwd(value)
            if found:
                return found
    return None
