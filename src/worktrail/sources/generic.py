"""Generic JSONL adapter for agents without a dedicated source.

This is intentionally shape-tolerant: it recognizes common record envelopes
(Anthropic content blocks, OpenAI tool calls, Codex-style payloads, and flat
tool/result records).  Users can point ``--logs-dir`` at any agent's JSONL
directory and get a best-effort journal.
"""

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

_CWD_KEYS = (
    "cwd",
    "directory",
    "workspace",
    "workspaceDirectory",
    "workspace_directory",
    "project_path",
    "projectPath",
    "projectRoot",
)
_SESSION_KEYS = ("sessionId", "session_id", "thread_id", "threadId", "id")
_TS_KEYS = ("timestamp", "ts", "time", "created_at", "createdAt")
_TOOL_USE_TYPES = {
    "tool_use",
    "tool_call",
    "function_call",
    "tool",
    "command",
    "shell",
    "exec",
}
_RESULT_TYPES = {
    "tool_result",
    "tool_output",
    "function_call_output",
    "command_output",
    "test_result",
    "result",
}


def default_base_dir() -> Path:
    value = os.environ.get("WORKTRAIL_LOGS_DIR")
    return Path(value).expanduser() if value else Path.home() / ".worktrail" / "logs"


class GenericJsonlSource(Source):
    name = "generic-jsonl"
    display_name = "Generic JSONL"

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else default_base_dir()

    def _files(self) -> list[Path]:
        if self.base_dir.is_file():
            return [self.base_dir]
        if not self.base_dir.is_dir():
            return []
        return sorted(self.base_dir.rglob("*.jsonl"))

    def iter_sessions(self) -> Iterator[SessionRef]:
        for path in self._files():
            info = _peek(path)
            yield SessionRef(
                source=self.name,
                key=path_key(path),
                path=path,
                session_id=info.get("session_id") or path.stem,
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

                cwd = _find_value(record, _CWD_KEYS)
                if cwd:
                    session.cwd = cwd
                sid = _find_value(record, _SESSION_KEYS)
                if sid:
                    session.session_id = sid

                ts = None
                for key in _TS_KEYS:
                    ts = parse_timestamp(record.get(key))
                    if ts:
                        break
                if ts is None:
                    payload = as_dict(record.get("payload"))
                    ts = parse_timestamp(payload.get("timestamp"))
                ts = ts or last_ts
                if ts is None:
                    session.parse_errors += 1
                    continue
                last_ts = ts

                payload = as_dict(record.get("payload"))
                if payload and record.get("type") in {
                    "response_item",
                    "event_msg",
                    "session_meta",
                    "turn_context",
                }:
                    _consume_codex_style(session, pending, record, payload, ts, lineno)
                    continue

                message = as_dict(record.get("message"))
                if message:
                    _consume_message(session, pending, message, ts, lineno)
                    if message.get("content") is not None or message.get("tool_calls"):
                        continue

                _consume_flat(session, pending, record, ts, lineno)

        session.last_line_hash = sha1_text(last_line) if last_line else ""
        return session


def _consume_codex_style(
    session: ParsedSession,
    pending: dict[str, dict[str, Any]],
    record: dict[str, Any],
    payload: dict[str, Any],
    ts: Any,
    lineno: int,
) -> None:
    if record.get("type") == "session_meta":
        cwd = payload.get("cwd")
        if isinstance(cwd, str) and cwd:
            session.cwd = cwd
        sid = payload.get("session_id") or payload.get("id")
        if sid:
            session.session_id = str(sid)
        return
    if record.get("type") == "turn_context":
        cwd = payload.get("cwd")
        if isinstance(cwd, str) and cwd:
            session.cwd = cwd
        return

    item_type = payload.get("type")
    if item_type == "message":
        text = content_text(payload.get("content"))
        if text:
            _message(session, ts, lineno, text)
        return
    if item_type in {"function_call", "custom_tool_call", "local_shell_call"}:
        name = str(payload.get("name") or "shell")
        raw_args = payload.get("arguments", payload.get("input", payload.get("action")))
        args = tool_args(raw_args)
        if not args and isinstance(raw_args, str):
            args = {"input": raw_args}
        _tool_use(session, pending, ts, lineno, name, args, str(payload.get("call_id") or ""))
        return
    if item_type in {"function_call_output", "custom_tool_call_output"}:
        call_id = str(payload.get("call_id") or "")
        call = pending.pop(call_id, {})
        output = tool_output(payload.get("output"))
        _result(
            session,
            ts,
            lineno,
            call.get("command"),
            list(call.get("paths") or []),
            output,
            failed_from_result(payload.get("is_error"), output, status=payload.get("status")),
        )
        return
    if item_type == "exec_command_end":
        call_id = str(payload.get("call_id") or "")
        call = pending.pop(call_id, {})
        command = call.get("command") or tool_command("shell", tool_args(payload.get("command")))
        output = tool_output(
            payload.get("aggregated_output") or payload.get("stdout") or payload.get("stderr")
        )
        exit_value = payload.get("exit_code")
        _result(
            session,
            ts,
            lineno,
            command,
            list(call.get("paths") or []),
            output,
            failed_from_result(None if exit_value is None else exit_value != 0, output),
        )


def _consume_message(
    session: ParsedSession,
    pending: dict[str, dict[str, Any]],
    message: dict[str, Any],
    ts: Any,
    lineno: int,
) -> None:
    content = message.get("content")
    if isinstance(content, str) and content:
        _message(session, ts, lineno, content)
    elif isinstance(content, list):
        for block_index, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            index = lineno * 1000 + block_index
            block_type = block.get("type")
            if block_type == "tool_use":
                name = str(block.get("name") or "")
                args = tool_args(block.get("input"))
                _tool_use(
                    session,
                    pending,
                    ts,
                    index,
                    name,
                    args,
                    str(block.get("id") or ""),
                )
            elif block_type == "tool_result":
                call = pending.pop(str(block.get("tool_use_id") or ""), {})
                output = tool_output(block.get("content"))
                _result(
                    session,
                    ts,
                    index,
                    call.get("command"),
                    list(call.get("paths") or []),
                    output,
                    failed_from_result(block.get("is_error"), output),
                )
            elif block_type == "text":
                text = content_text(block.get("text"))
                if text:
                    _message(session, ts, index, text)

    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list):
        for call_index, call in enumerate(tool_calls):
            if not isinstance(call, dict):
                continue
            function = as_dict(call.get("function"))
            name = str(call.get("name") or function.get("name") or "")
            args = tool_args(call.get("arguments", function.get("arguments")))
            _tool_use(
                session,
                pending,
                ts,
                lineno * 1000 + 900 + call_index,
                name,
                args,
                str(call.get("id") or ""),
            )

    function_call = as_dict(message.get("function_call"))
    if function_call:
        _tool_use(
            session,
            pending,
            ts,
            lineno * 1000 + 950,
            str(function_call.get("name") or ""),
            tool_args(function_call.get("arguments")),
            "function_call",
        )


def _consume_flat(
    session: ParsedSession,
    pending: dict[str, dict[str, Any]],
    record: dict[str, Any],
    ts: Any,
    lineno: int,
) -> None:
    record_type = str(record.get("type") or record.get("kind") or "").lower()
    name = str(
        record.get("name")
        or record.get("tool")
        or record.get("tool_name")
        or record.get("toolName")
        or ""
    )
    args = tool_args(record.get("input", record.get("arguments", record.get("args"))))
    if record_type in _TOOL_USE_TYPES or (name and args and record_type not in _RESULT_TYPES):
        call_id = str(
            record.get("id")
            or record.get("tool_use_id")
            or record.get("call_id")
            or record.get("toolCallId")
            or ""
        )
        _tool_use(session, pending, ts, lineno, name, args, call_id)
        return

    if record_type in _RESULT_TYPES:
        call_id = str(
            record.get("tool_use_id")
            or record.get("call_id")
            or record.get("toolCallId")
            or record.get("id")
            or ""
        )
        call = pending.pop(call_id, {})
        output = tool_output(
            record.get("output")
            if record.get("output") is not None
            else record.get("content", record.get("result", record.get("text")))
        )
        _result(
            session,
            ts,
            lineno,
            record.get("command") or call.get("command"),
            list(call.get("paths") or tool_paths(name, args)),
            output,
            failed_from_result(
                record.get("is_error", record.get("error")),
                output,
                success=record.get("success"),
                status=record.get("status"),
            ),
        )
        return

    text = content_text(record.get("text", record.get("content")))
    if text:
        _message(session, ts, lineno, text)


def _tool_use(
    session: ParsedSession,
    pending: dict[str, dict[str, Any]],
    ts: Any,
    index: int,
    name: str,
    args: dict[str, Any],
    call_id: str,
) -> None:
    command = tool_command(name, args)
    paths = tool_paths(name, args)
    added, removed = edit_stats(name, args)
    pending[call_id] = {"command": command, "paths": paths}
    if command:
        session.events.append(
            Event(
                session_id=session.session_id,
                ts=ts,
                cwd=session.cwd or "",
                kind="command",
                command=command,
                index=index,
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
                index=index,
            )
        )


def _result(
    session: ParsedSession,
    ts: Any,
    index: int,
    command: str | None,
    paths: list[str],
    output: str,
    failed: bool,
) -> None:
    session.events.append(
        Event(
            session_id=session.session_id,
            ts=ts,
            cwd=session.cwd or "",
            kind="result",
            command=command,
            paths=paths,
            output=output,
            failed=failed,
            index=index,
        )
    )


def _message(session: ParsedSession, ts: Any, index: int, text: str) -> None:
    session.events.append(
        Event(
            session_id=session.session_id,
            ts=ts,
            cwd=session.cwd or "",
            kind="message",
            output=text,
            index=index,
        )
    )


def _find_value(record: dict[str, Any], keys: tuple[str, ...], depth: int = 0) -> str | None:
    if depth > 4:
        return None
    for key in keys:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    for value in record.values():
        if isinstance(value, dict):
            found = _find_value(value, keys, depth + 1)
            if found:
                return found
    return None


def _peek(path: Path) -> dict[str, str | None]:
    info: dict[str, str | None] = {"cwd": None, "session_id": None}
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in islice(handle, 200):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                if not info["cwd"]:
                    info["cwd"] = _find_value(record, _CWD_KEYS)
                if not info["session_id"]:
                    info["session_id"] = _find_value(record, _SESSION_KEYS)
                if info["cwd"] and info["session_id"]:
                    break
    except OSError:
        pass
    return info
