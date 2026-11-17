from __future__ import annotations

from pathlib import Path

import pytest

from issuetrail.detect import process_sessions
from issuetrail.gating import same_path
from issuetrail.journal import Journal
from issuetrail.sources import create_source
from issuetrail.state import State

from .conftest import FIXTURES, materialize

CASES = [
    ("claude-code", "claude-code"),
    ("codex", "codex"),
    ("gemini-cli", "gemini"),
    ("qwen-code", "qwen"),
    ("copilot-cli", "copilot"),
    ("cline", "cline"),
    ("generic-jsonl", "generic"),
]


@pytest.mark.parametrize(("agent", "folder"), CASES)
def test_each_source_produces_a_fix(
    agent: str, folder: str, tmp_path: Path, project: Path, outside: Path
) -> None:
    logs = materialize(FIXTURES / folder, tmp_path / "logs", project, outside)
    source = create_source(agent, logs)
    refs = [ref for ref in source.iter_sessions() if ref.cwd and same_path(ref.cwd, project)]
    assert refs, f"{agent} discovered no sessions for the project"

    parsed = [source.parse(ref) for ref in refs]
    journal = Journal(project)
    state = State(journal.dir / "state.json")
    process_sessions(parsed, journal, state)
    journal.save()

    assert journal.issues, f"{agent} produced no issues"
    fixed_entries = [
        entry
        for issue in journal.issues.values()
        for entry in issue.timeline
        if entry.kind == "fixed"
    ]
    assert fixed_entries, f"{agent} did not detect a fix"
    assert all("sk-test" not in issue.text for issue in journal.issues.values())
    assert "dev@example.com" not in (journal.dir / "INDEX.md").read_text(encoding="utf-8")


def test_claude_fixture_has_open_and_recurring_issues(
    tmp_path: Path, project: Path, outside: Path
) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    source = create_source("claude-code", logs)
    parsed = [
        source.parse(ref)
        for ref in source.iter_sessions()
        if ref.cwd and same_path(ref.cwd, project)
    ]
    journal = Journal(project)
    state = State(journal.dir / "state.json")
    process_sessions(parsed, journal, state)
    journal.save()

    statuses = sorted(issue.status for issue in journal.issues.values())
    assert statuses == ["open", "recurring"]
    recurring = next(issue for issue in journal.issues.values() if issue.status == "recurring")
    assert recurring.occurrences == 2
    assert any(entry.kind == "fixed" for entry in recurring.timeline)


def test_cross_agent_same_error_merges_into_one_issue(
    tmp_path: Path, project: Path, outside: Path
) -> None:
    claude_logs = materialize(FIXTURES / "claude-code", tmp_path / "claude", project, outside)
    codex_logs = materialize(FIXTURES / "codex", tmp_path / "codex", project, outside)

    for agent, logs in (("claude-code", claude_logs), ("codex", codex_logs)):
        source = create_source(agent, logs)
        parsed = [
            source.parse(ref)
            for ref in source.iter_sessions()
            if ref.cwd and same_path(ref.cwd, project)
        ]
        journal = Journal(project)
        state = State(journal.dir / "state.json")
        process_sessions(parsed, journal, state)
        journal.save()

    journal = Journal(project)
    timeout_issues = [issue for issue in journal.issues.values() if "timeouterror" in issue.error]
    assert len(timeout_issues) == 1
    issue = timeout_issues[0]
    assert any(entry.kind == "recurred" for entry in issue.timeline)
    assert issue.occurrences == 3
