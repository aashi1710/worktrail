"""OpenAI Codex CLI rollout logs (JSONL)."""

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
    codex_home = os.environ.get("CODEX_HOME")
    root = Path(codex_home).expanduser() if codex_home else Path.home() / ".codex"
    return root / "sessions"


class CodexSource(Source):
    name = "codex"
    display_name = "OpenAI Codex CLI"

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else default_base_dir()

    def _files(self) -> list[Path]:
        if not self.base_dir.is_dir():
            return []
        return sorted(self.base_dir.rglob("rollout-*.jsonl"))

    def iter_sessions(self) -> Iterator[SessionRef]:
        for path in self._files():
            meta = _read_meta(path)
            yield SessionRef(
                source=self.name,
                key=path_key(path),
                path=path,
                session_id=meta.get("session_id"),
                cwd=meta.get("cwd"),
            )

    def parse(self, ref: SessionRef) -> ParsedSession:
        session = ParsedSession(
            path=str(ref.path),
            session_id=ref.session_id or ref.path.stem,
            cwd=ref.cwd,
            source=self.name,
            key=ref.key,
        )
        records: list[tuple[int, dict[str, Any]]] = []
        last_line = ""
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
                records.append((lineno, record))
        session.last_line_hash = sha1_text(last_line) if last_line else ""

        meta = _meta_from_records(records)
        if meta.get("cwd"):
            session.cwd = meta["cwd"]
        if meta.get("session_id"):
            session.session_id = meta["session_id"]

        canonical_results = {
            str(as_dict(record.get("payload")).get("call_id"))
            for _, record in records
            if record.get("type") == "event_msg"
            and as_dict(record.get("payload")).get("type") == "exec_command_end"
            and as_dict(record.get("payload")).get("call_id")
        }

        pending: dict[str, dict[str, Any]] = {}
        last_ts = None
        for lineno, record in records:
            payload = as_dict(record.get("payload"))
            ts = parse_timestamp(record.get("timestamp")) or last_ts
            if ts is None:
                session.parse_errors += 1
                continue
            last_ts = ts

            if record.get("type") == "turn_context":
                cwd = payload.get("cwd")
                if isinstance(cwd, str) and cwd:
                    session.cwd = cwd
                continue

            if record.get("type") == "event_msg" and payload.get("type") == "exec_command_end":
                call_id = str(payload.get("call_id") or "")
                call = pending.pop(call_id, {})
                command = call.get("command") or tool_command(
                    "shell", tool_args(payload.get("command"))
                )
                output = tool_output(
                    payload.get("aggregated_output")
                    or payload.get("stdout")
                    or payload.get("stderr")
                )
                exit_code = payload.get("exit_code")
                failed = failed_from_result(
                    None if exit_code is None else exit_code != 0,
                    output,
                )
                session.events.append(
                    Event(
                        session_id=session.session_id,
                        ts=ts,
                        cwd=session.cwd or "",
                        kind="result",
                        command=command,
                        paths=list(call.get("paths") or []),
                        output=output,
                        failed=failed,
                        index=lineno * 1000,
                    )
                )
                continue

            if record.get("type") != "response_item":
                continue

            item_type = payload.get("type")
            if item_type == "message":
                text = content_text(payload.get("content"))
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

            if item_type in {"function_call", "custom_tool_call"}:
                call_id = str(payload.get("call_id") or "")
                name = str(payload.get("name") or "")
                raw_args = payload.get("arguments", payload.get("input"))
                args = tool_args(raw_args)
                if not args and isinstance(raw_args, str):
                    args = {"input": raw_args}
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

            if item_type == "local_shell_call":
                call_id = str(payload.get("call_id") or "")
                args = tool_args(payload.get("action"))
                command = tool_command("shell", args)
                pending[call_id] = {"command": command, "paths": []}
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
                continue

            if item_type in {"function_call_output", "custom_tool_call_output"}:
                call_id = str(payload.get("call_id") or "")
                if call_id in canonical_results:
                    continue
                call = pending.pop(call_id, {})
                output = tool_output(payload.get("output"))
                session.events.append(
                    Event(
                        session_id=session.session_id,
                        ts=ts,
                        cwd=session.cwd or "",
                        kind="result",
                        command=call.get("command"),
                        paths=list(call.get("paths") or []),
                        output=output,
                        failed=failed_from_result(
                            payload.get("is_error"), output, status=payload.get("status")
                        ),
                        index=lineno * 1000,
                    )
                )

        return session


def _read_meta(path: Path) -> dict[str, str | None]:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in islice(handle, 50):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get("type") == "session_meta":
                    payload = as_dict(record.get("payload"))
                    cwd = payload.get("cwd")
                    sid = payload.get("session_id") or payload.get("id")
                    return {
                        "cwd": cwd if isinstance(cwd, str) else None,
                        "session_id": str(sid) if sid else None,
                    }
    except OSError:
        return {}
    return {}


def _meta_from_records(records: list[tuple[int, dict[str, Any]]]) -> dict[str, str | None]:
    for _, record in records:
        if record.get("type") == "session_meta":
            payload = as_dict(record.get("payload"))
            cwd = payload.get("cwd")
            sid = payload.get("session_id") or payload.get("id")
            return {
                "cwd": cwd if isinstance(cwd, str) else None,
                "session_id": str(sid) if sid else None,
            }
    return {}
