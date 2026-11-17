from __future__ import annotations

import json
import re
from pathlib import Path

from worktrail.cli import main
from worktrail.trail import Trail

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


def test_scan_builds_threads_and_graph(tmp_path: Path, project: Path, outside: Path) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    scan(logs, project)

    journal = project / ".worktrail"
    threads = sorted((journal / "threads").glob("THR-*.md"))
    assert [path.name for path in threads] == ["THR-001.md", "THR-002.md", "THR-003.md"]

    index = (journal / "INDEX.md").read_text(encoding="utf-8")
    assert "## Threads" in index
    assert "THR-001 | fixed" in index
    # Sessions without a message fall back to their first command.
    assert "pytest tests/test_login.py -q" in index
    assert "Session 2222" not in index

    graph = json.loads((journal / "graph.json").read_text(encoding="utf-8"))
    thread = graph["threads"]["THR-001"]
    assert thread["issues"] == ["ISS-001"]
    assert thread["files"]["tests/test_login.py"]["edits"] == 1
    assert thread["key"] and re.fullmatch(r"[0-9a-f]{16}", thread["key"])
    assert str(project) not in json.dumps(graph)

    text = (journal / "threads" / "THR-001.md").read_text(encoding="utf-8")
    assert f"<!-- worktrail-key: {thread['key']} -->" in text
    assert "## Notes" in text


def test_map_ascii_and_unicode(tmp_path: Path, project: Path, outside: Path) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    scan(logs, project)

    trail = Trail(project)
    ascii_map = trail.render_map(unicode=False)
    assert ascii_map.isascii()
    assert "worktrail map - 3 threads" in ascii_map
    assert "tests/test_login.py" in ascii_map
    assert "ISS-001" in ascii_map

    unicode_map = trail.render_map(unicode=True)
    assert "├" in unicode_map or "└" in unicode_map
    assert "tests/test_login.py" in unicode_map


def test_mermaid_dedupes_issue_nodes(tmp_path: Path, project: Path, outside: Path) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    scan(logs, project)

    mermaid = Trail(project).render_map(mermaid=True)
    declarations = [line for line in mermaid.splitlines() if line.strip().startswith("ISS_001{")]
    assert len(declarations) == 1
    assert "(recurring)" in declarations[0]


def test_thread_notes_survive_rescan(tmp_path: Path, project: Path, outside: Path) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    scan(logs, project)

    thread_file = project / ".worktrail" / "threads" / "THR-001.md"
    with thread_file.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("keep this human note\n")
    before = thread_file.read_bytes()

    scan(logs, project)
    after = thread_file.read_bytes()
    assert before == after
    assert "keep this human note" in after.decode("utf-8")


def test_path_and_diff_views(tmp_path: Path, project: Path, outside: Path) -> None:
    logs = materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
    scan(logs, project)
    trail = Trail(project)

    path_view = trail.render_path("tests/test_login.py", unicode=False)
    assert path_view is not None
    assert "touched by 1 thread" in path_view
    assert "THR-001" in path_view
    assert path_view.isascii()

    missing = trail.render_path("src/does-not-exist.py")
    assert missing is None

    diff = trail.render_diff("THR-001", unicode=False)
    assert diff is not None
    assert "tests/test_login.py" in diff
    assert "+1/-1" in diff
    assert "ISS-001" in diff
    assert diff.isascii()

    assert trail.render_diff("THR-999") is None
