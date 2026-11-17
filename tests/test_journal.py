from __future__ import annotations

from datetime import datetime
from pathlib import Path

from issuetrail.journal import Journal, TimelineEntry
from issuetrail.signature import extract_signature
from issuetrail.state import State


def _signature():
    signature = extract_signature("TimeoutError: waiting for selector '#login'")
    assert signature is not None
    return signature


def test_create_issue_and_write_files(project: Path) -> None:
    journal = Journal(project)
    state = State(journal.dir / "state.json")
    signature = _signature()
    issue = journal.create(signature, datetime(2026, 11, 10, 9, 0), "session-one")
    journal.record(
        issue,
        TimelineEntry("2026-11-10", "session-one", "symptom", "symptom: timeout"),
        "entry-1",
        state,
    )
    journal.save()

    assert issue.path is not None
    text = issue.path.read_text(encoding="utf-8")
    assert "# ISS-001:" in text
    assert "- Status: open" in text
    assert "- Signature: " + signature.hash in text
    assert "- First seen: 2026-11-10   Last seen: 2026-11-10   Occurrences: 1" in text
    assert "symptom: timeout" in text
    assert (journal.dir / "INDEX.md").is_file()
    assert "ISS-001 | open | last 2026-11-10 | seen 1x" in journal.read_index()


def test_fix_updates_status_and_index(project: Path) -> None:
    journal = Journal(project)
    state = State(journal.dir / "state.json")
    signature = _signature()
    issue = journal.create(signature, datetime(2026, 11, 10), "s1")
    journal.record(
        issue,
        TimelineEntry("2026-11-10", "s1", "symptom", "symptom: timeout"),
        "k1",
        state,
    )
    journal.record(
        issue,
        TimelineEntry(
            "2026-11-10",
            "s1",
            "fixed",
            "fixed: edited `tests/test_login.py`",
            ["cause: changed `tests/test_login.py`, TimeoutError"],
        ),
        "k2",
        state,
    )
    journal.save()
    assert journal.find("ISS-001").status == "fixed"
    assert "seen 1x" in journal.read_index()


def test_human_edits_are_preserved(project: Path) -> None:
    journal = Journal(project)
    state = State(journal.dir / "state.json")
    signature = _signature()
    issue = journal.create(signature, datetime(2026, 11, 10), "s1")
    journal.record(
        issue, TimelineEntry("2026-11-10", "s1", "symptom", "symptom: timeout"), "k1", state
    )
    journal.save()

    path = issue.path
    assert path is not None
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\nHuman note: this was a Playwright upgrade.\n")

    reloaded = Journal(project)
    issue = reloaded.find("ISS-001")
    assert issue is not None
    reloaded.record(issue, TimelineEntry("2026-11-15", "s2", "recurred", "recurred"), "k2", state)
    reloaded.save()

    text = path.read_text(encoding="utf-8")
    assert "Human note: this was a Playwright upgrade." in text
    assert "recurred" in text
    assert "- Status: recurring" in text


def test_index_is_newest_first(project: Path) -> None:
    journal = Journal(project)
    state = State(journal.dir / "state.json")
    sig_a = extract_signature("TimeoutError: waiting for selector")
    sig_b = extract_signature("ModuleNotFoundError: No module named 'x'")
    assert sig_a and sig_b
    first = journal.create(sig_a, datetime(2026, 11, 10), "s1")
    second = journal.create(sig_b, datetime(2026, 11, 12), "s2")
    journal.record(first, TimelineEntry("2026-11-10", "s1", "symptom", "symptom: a"), "a", state)
    journal.record(second, TimelineEntry("2026-11-12", "s2", "symptom", "symptom: b"), "b", state)
    journal.save()
    lines = journal.read_index().splitlines()
    assert lines[1].startswith("ISS-002")
    assert lines[2].startswith("ISS-001")
