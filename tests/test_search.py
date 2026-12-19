from __future__ import annotations

import json
from pathlib import Path

from worktrail.cli import main

from .conftest import FIXTURES, materialize


def scan(logs: Path, project: Path) -> None:
    assert (
        main(
            [
                "scan",
                "--path",
                str(project),
                "--agent",
                "claude-code",
                "--logs-dir",
                str(logs),
                "--quiet",
            ]
        )
        == 0
    )


def test_search_finds_issue_thread_and_file(
    tmp_path: Path, project: Path, outside: Path, capsys
) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    scan(logs, project)
    capsys.readouterr()

    assert main(["search", "TimeoutError", "--path", str(project)]) == 0
    out = capsys.readouterr().out
    assert "[issue] ISS-001" in out
    assert "TimeoutError" in out

    assert main(["search", "login.py", "--path", str(project), "--type", "file"]) == 0
    out = capsys.readouterr().out
    assert "[file] tests/test_login.py" in out
    assert "THR-001" in out

    assert main(["search", "pytest", "--path", str(project), "--type", "thread"]) == 0
    out = capsys.readouterr().out
    assert "[thread] THR-001" in out


def test_search_status_filter_and_json(
    tmp_path: Path, project: Path, outside: Path, capsys
) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    scan(logs, project)
    capsys.readouterr()

    assert (
        main(
            [
                "search",
                "TimeoutError",
                "--path",
                str(project),
                "--type",
                "issue",
                "--status",
                "fixed",
                "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["query"] == "TimeoutError"
    assert payload["matches"] == []

    assert (
        main(
            [
                "search",
                "TimeoutError",
                "--path",
                str(project),
                "--type",
                "issue",
                "--status",
                "recurring",
                "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert [m["id"] for m in payload["matches"]] == ["ISS-001"]


def test_search_no_match_and_no_project(
    tmp_path: Path, project: Path, outside: Path, capsys
) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    scan(logs, project)
    capsys.readouterr()

    assert main(["search", "zzzz-not-found", "--path", str(project)]) == 0
    out = capsys.readouterr().out
    assert "no matches" in out

    missing = tmp_path / "nope"
    missing.mkdir()
    assert main(["search", "x", "--path", str(missing)]) == 1
    err = capsys.readouterr().err
    assert "no project root found" in err
