"""Claude Code session logs (JSONL)."""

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
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    if config:
        return Path(config).expanduser() / "projects"
    return Path.home() / ".claude" / "projects"


class ClaudeCodeSource(Source):
    name = "claude-code"
    display_name = "Claude Code"

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else default_base_dir()

    def _files(self) -> list[Path]:
        if not self.base_dir.is_dir():
            return []
        files = []
        for path in sorted(self.base_dir.rglob("*.jsonl")):
            if "subagents" in {part.lower() for part in path.parts}:
                continue
            files.append(path)
        return files

    def iter_sessions(self) -> Iterator[SessionRef]:
        for path in self._files():
            yield SessionRef(
                source=self.name,
                key=path_key(path),
                path=path,
                cwd=_peek_cwd(path),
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
        last_ts = None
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

                cwd = record.get("cwd")
                if isinstance(cwd, str) and cwd.strip():
                    session.cwd = cwd.strip()
                sid = record.get("sessionId")
                if isinstance(sid, str) and sid.strip():
                    session.session_id = sid.strip()

                ts = parse_timestamp(record.get("timestamp")) or last_ts
                if ts is None:
                    session.parse_errors += 1
                    continue
                last_ts = ts

                message = as_dict(record.get("message"))
                content = message.get("content")
                if content is None:
                    continue

                if isinstance(content, str):
                    session.events.append(
                        Event(
                            session_id=session.session_id,
                            ts=ts,
                            cwd=session.cwd or "",
                            kind="message",
                            output=content_text(content),
                            index=lineno * 1000,
                        )
                    )
                    continue

                if not isinstance(content, list):
                    continue
                for block_index, block in enumerate(content):
                    if not isinstance(block, dict):
                        continue
                    index = lineno * 1000 + block_index
                    block_type = block.get("type")
                    if block_type == "tool_use":
                        name = str(block.get("name") or "")
                        args = tool_args(block.get("input"))
                        tool_id = str(block.get("id") or "")
                        pending[tool_id] = {
                            "name": name,
                            "command": tool_command(name, args),
                            "paths": tool_paths(name, args),
                        }
                        command = pending[tool_id]["command"]
                        paths = pending[tool_id]["paths"]
                        added, removed = edit_stats(name, args)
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
                    elif block_type == "tool_result":
                        tool_id = str(block.get("tool_use_id") or "")
                        call = pending.pop(tool_id, {})
                        output = tool_output(block.get("content"), record.get("toolUseResult"))
                        explicit = block.get("is_error")
                        session.events.append(
                            Event(
                                session_id=session.session_id,
                                ts=ts,
                                cwd=session.cwd or "",
                                kind="result",
                                command=call.get("command"),
                                paths=list(call.get("paths") or []),
                                output=output,
                                failed=failed_from_result(explicit, output),
                                index=index,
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
                                    index=index,
                                )
                            )

        session.last_line_hash = sha1_text(last_line) if last_line else ""
        return session


def _peek_cwd(path: Path) -> str | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in islice(handle, 200):
                if '"cwd"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                cwd = record.get("cwd") if isinstance(record, dict) else None
                if isinstance(cwd, str) and cwd.strip():
                    return cwd.strip()
    except OSError:
        return None
    return None
