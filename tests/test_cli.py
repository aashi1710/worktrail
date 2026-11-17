from __future__ import annotations

from pathlib import Path

from issuetrail.cli import main

from .conftest import FIXTURES, materialize


def snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_scan_is_idempotent(tmp_path: Path, project: Path, outside: Path) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    args = [
        "scan",
        "--path",
        str(project),
        "--agent",
        "claude-code",
        "--logs-dir",
        str(logs),
        "--quiet",
    ]
    assert main(args) == 0
    first = snapshot(project)
    assert ".issuetrail/INDEX.md" in first

    assert main(args) == 0
    second = snapshot(project)
    assert first == second


def test_scan_creates_expected_journal(tmp_path: Path, project: Path, outside: Path) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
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

    journal_dir = project / ".issuetrail"
    index = (journal_dir / "INDEX.md").read_text(encoding="utf-8")
    assert "ISS-001 | recurring" in index
    assert "ISS-002 | open" in index
    assert "seen 2x" in index

    issue = (journal_dir / "issues" / "ISS-001.md").read_text(encoding="utf-8")
    assert "# ISS-001:" in issue
    assert "- Status: recurring" in issue
    assert "symptom:" in issue
    assert "fixed: edited `tests/test_login.py`" in issue
    assert "recurred" in issue

    all_text = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in journal_dir.rglob("*")
        if path.is_file()
    )
    assert "sk-test-abcdef" not in all_text
    assert "dev@example.com" not in all_text


def test_session_outside_project_writes_nothing(
    tmp_path: Path, project: Path, outside: Path
) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    for path in list(logs.glob("*.jsonl")):
        if "outside" not in path.name:
            path.unlink()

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
    assert not (project / ".issuetrail").exists()


def test_dry_run_writes_nothing(tmp_path: Path, project: Path, outside: Path) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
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
                "--dry-run",
            ]
        )
        == 0
    )
    assert not (project / ".issuetrail").exists()


def test_doctor_reports_parse_warnings(
    tmp_path: Path, project: Path, outside: Path, capsys
) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    assert (
        main(
            [
                "doctor",
                "--path",
                str(project),
                "--agent",
                "claude-code",
                "--logs-dir",
                str(logs),
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "Session logs found: 4" in output
    assert "Sessions parsed in project: 3" in output
    assert "Sessions skipped (no project): 1" in output
    assert "Parse warnings: 1" in output


def test_index_and_show(tmp_path: Path, project: Path, outside: Path, capsys) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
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
    capsys.readouterr()

    assert main(["index", "--path", str(project)]) == 0
    assert "ISS-001 | recurring" in capsys.readouterr().out

    assert main(["show", "ISS-1", "--path", str(project)]) == 0
    assert "# ISS-001:" in capsys.readouterr().out

    assert main(["show", "ISS-999", "--path", str(project)]) == 1
