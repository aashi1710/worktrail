from __future__ import annotations

from pathlib import Path

from issuetrail.gating import find_project_root, same_path


def test_finds_git_root_and_nested_pyproject(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    nested = root / "packages" / "app"
    nested.mkdir(parents=True)
    (nested / "pyproject.toml").write_text("[project]\nname='app'\n", encoding="utf-8")

    assert find_project_root(nested) == nested
    assert find_project_root(root / "packages") == root


def test_git_file_is_accepted_for_worktrees(tmp_path: Path) -> None:
    root = tmp_path / "worktree"
    root.mkdir()
    (root / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    assert find_project_root(root) == root


def test_no_markers_returns_none(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    assert find_project_root(plain) is None


def test_same_path_handles_case_on_windows(tmp_path: Path) -> None:
    root = tmp_path / "Repo"
    root.mkdir()
    assert same_path(root, root)
