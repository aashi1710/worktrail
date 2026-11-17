from __future__ import annotations

import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def materialize(src: Path, dst: Path, project: Path, outside: Path | None = None) -> Path:
    """Copy a fixture tree and substitute temporary project paths."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    project_text = str(project).replace("\\", "/")
    outside_text = str(outside or project.parent / "outside").replace("\\", "/")
    for path in dst.rglob("*"):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        text = text.replace("__PROJECT__", project_text)
        text = text.replace("__OUTSIDE__", outside_text)
        path.write_text(text, encoding="utf-8", newline="\n")
    return dst


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname = "fixture-project"\nversion = "0.0.0"\n',
        encoding="utf-8",
    )
    (root / "tests").mkdir()
    (root / "tests" / "test_login.py").write_text("# fixture\n", encoding="utf-8")
    return root


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    root = tmp_path / "outside"
    root.mkdir()
    return root


@pytest.fixture
def logs(tmp_path: Path, project: Path, outside: Path) -> Path:
    return materialize(FIXTURES / "claude-code", tmp_path / "logs", project, outside)
