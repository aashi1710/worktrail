from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from issuetrail.detect import process_sessions
from issuetrail.journal import Journal
from issuetrail.sources import create_source
from issuetrail.state import State

ERROR = (
    "Traceback (most recent call last):\n"
    '  File "tests/test_login.py", line 42\n'
    "TimeoutError: waiting for selector '#login' after 30000ms"
)


def _ms(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp() * 1000)


def _build_db(path: Path, project: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "create table session_v2 ("
        "id text primary key, directory text, title text, time_created integer)"
    )
    conn.execute(
        "create table session_message ("
        "id text primary key, session_id text, type text, seq integer, "
        "time_created integer, data text)"
    )
    conn.execute(
        "insert into session_v2 values (?, ?, ?, ?)",
        ("ses_test", str(project), "fixture", _ms("2026-11-10T09:00:00")),
    )
    content = [
        {
            "type": "tool",
            "name": "shell",
            "state": {
                "status": "completed",
                "input": {"command": "pytest tests/test_login.py -q"},
                "content": [{"type": "text", "text": ERROR}],
                "metadata": {"exit": 1, "truncated": False},
            },
        },
        {
            "type": "tool",
            "name": "write",
            "state": {
                "status": "completed",
                "input": {"path": "tests/test_login.py", "content": "# fixed"},
                "content": [{"type": "text", "text": "File written"}],
                "metadata": {"truncated": False},
            },
        },
        {
            "type": "tool",
            "name": "shell",
            "state": {
                "status": "completed",
                "input": {"command": "pytest tests/test_login.py -q"},
                "content": [{"type": "text", "text": "1 passed in 2.31s"}],
                "metadata": {"exit": 0, "truncated": False},
            },
        },
    ]
    data = {"time": {"created": _ms("2026-11-10T09:00:00")}, "content": content}
    conn.execute(
        "insert into session_message values (?, ?, ?, ?, ?, ?)",
        ("msg_1", "ses_test", "assistant", 1, _ms("2026-11-10T09:00:00"), json.dumps(data)),
    )
    conn.commit()
    conn.close()


def test_opencode_sqlite_source(tmp_path: Path, project: Path) -> None:
    db = tmp_path / "opencode.db"
    _build_db(db, project)
    source = create_source("opencode", tmp_path)
    refs = list(source.iter_sessions())
    assert len(refs) == 1
    assert refs[0].cwd == str(project)

    session = source.parse(refs[0])
    assert any(event.kind == "command" for event in session.events)
    assert any(event.kind == "edit" for event in session.events)

    journal = Journal(project)
    state = State(journal.dir / "state.json")
    process_sessions([session], journal, state)
    journal.save()
    assert len(journal.issues) == 1
    issue = next(iter(journal.issues.values()))
    assert issue.status == "fixed"
    assert any(entry.kind == "fixed" for entry in issue.timeline)
