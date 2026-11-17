"""OpenCode session storage (SQLite)."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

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


def default_db_paths() -> list[Path]:
    paths: list[Path] = []
    explicit = os.environ.get("OPENCODE_DB")
    if explicit:
        paths.append(Path(explicit).expanduser())
    data_dir = os.environ.get("OPENCODE_DATA_DIR")
    if data_dir:
        paths.append(Path(data_dir).expanduser() / "opencode.db")
    paths.append(Path.home() / ".local" / "share" / "opencode" / "opencode.db")
    for env in ("LOCALAPPDATA", "APPDATA"):
        value = os.environ.get(env)
        if value:
            paths.append(Path(value) / "opencode" / "opencode.db")
    return list(dict.fromkeys(paths))


class OpenCodeSource(Source):
    name = "opencode"
    display_name = "OpenCode"

    def __init__(self, base_dir: Path | None = None) -> None:
        if base_dir is None:
            self.db_paths = [path for path in default_db_paths() if path.is_file()]
        else:
            path = Path(base_dir)
            self.db_paths = [path if path.is_file() else path / "opencode.db"]

    def _connect(self, path: Path) -> sqlite3.Connection | None:
        try:
            uri = f"file:{path.as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error:
            return None

    def iter_sessions(self) -> Iterator[SessionRef]:
        for db_path in self.db_paths:
            if not db_path.is_file():
                continue
            conn = self._connect(db_path)
            if conn is None:
                continue
            try:
                rows = conn.execute(
                    "select id, directory, title, time_created from session_v2 "
                    "order by time_created"
                ).fetchall()
            except sqlite3.Error:
                rows = []
            finally:
                conn.close()
            for row in rows:
                session_id = str(row["id"])
                yield SessionRef(
                    source=self.name,
                    key=f"{path_key(db_path)}::{session_id}",
                    path=db_path,
                    session_id=session_id,
                    cwd=str(row["directory"]) if row["directory"] else None,
                    meta={"title": str(row["title"]) if row["title"] else ""},
                )

    def parse(self, ref: SessionRef) -> ParsedSession:
        session = ParsedSession(
            path=str(ref.path),
            session_id=ref.session_id or "",
            cwd=ref.cwd,
            source=self.name,
            key=ref.key,
            title=str(ref.meta.get("title") or ""),
        )
        conn = self._connect(ref.path)
        if conn is None:
            session.parse_errors += 1
            return session

        last_data = ""
        try:
            rows = conn.execute(
                "select id, type, seq, time_created, data from session_message "
                "where session_id = ? order by seq",
                (session.session_id,),
            ).fetchall()
        except sqlite3.Error:
            rows = []
        finally:
            conn.close()

        session.lines = len(rows)
        for row in rows:
            try:
                data = json.loads(row["data"])
            except (TypeError, ValueError):
                session.parse_errors += 1
                continue
            if not isinstance(data, dict):
                session.parse_errors += 1
                continue
            last_data = row["data"]

            time_info = data.get("time")
            ts = None
            if isinstance(time_info, dict):
                ts = parse_timestamp(time_info.get("created") or time_info.get("completed"))
            ts = ts or parse_timestamp(row["time_created"])
            if ts is None:
                session.parse_errors += 1
                continue

            content = data.get("content")
            if isinstance(content, str):
                session.events.append(
                    Event(
                        session_id=session.session_id,
                        ts=ts,
                        cwd=session.cwd or "",
                        kind="message",
                        output=content_text(content),
                        index=int(row["seq"]) * 1000,
                    )
                )
                continue
            if not isinstance(content, list):
                continue

            for block_index, block in enumerate(content):
                if not isinstance(block, dict):
                    continue
                index = int(row["seq"]) * 1000 + block_index
                block_type = block.get("type")
                if block_type == "text":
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
                    continue
                if block_type != "tool":
                    continue

                name = str(block.get("name") or "")
                state = block.get("state") if isinstance(block.get("state"), dict) else {}
                args = tool_args(state.get("input"))
                command = tool_command(name, args)
                paths = tool_paths(name, args)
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

                status = state.get("status")
                if status not in {"completed", "error"}:
                    continue
                output = tool_output(
                    state.get("content") or state.get("output"),
                    state.get("error"),
                )
                metadata = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}
                exit_value = metadata.get("exit")
                failed = failed_from_result(
                    None if exit_value is None else exit_value != 0,
                    output,
                    status=status,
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
                        failed=failed,
                        index=index + 500,
                    )
                )

        session.last_line_hash = sha1_text(last_data) if last_data else ""
        return session
