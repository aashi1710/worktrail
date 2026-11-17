from __future__ import annotations

from pathlib import Path

from issuetrail.state import State


def test_state_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    state = State(path)
    state.mark_entry("ISS-001|s1|10|symptom")
    state.mark_session(
        key="claude-code:C:/logs/a.jsonl",
        size=100,
        lines=10,
        last_line_hash="abc",
        session_id="s1",
        cwd="C:/project",
    )
    state.save()

    loaded = State.load(path)
    assert loaded.has_entry("ISS-001|s1|10|symptom")
    assert loaded.session_unchanged("claude-code:C:/logs/a.jsonl", 100, "abc")
    assert not loaded.session_unchanged("claude-code:C:/logs/a.jsonl", 99, "abc")


def test_malformed_state_is_tolerated(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")
    loaded = State.load(path)
    assert not loaded.processed_entries
    assert loaded.warnings
