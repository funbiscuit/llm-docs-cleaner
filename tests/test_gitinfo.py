from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from doc_llm_cleaner.gitinfo import file_is_dirty, get_git_info


def test_non_repo(tmp_path: Path):
    info = get_git_info(tmp_path)
    assert info.is_repo is False
    assert info.commit is None
    assert info.branch is None
    assert file_is_dirty(tmp_path, "a.txt") is False


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("one\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    return tmp_path


def test_git_repo_info_and_dirty(git_repo: Path):
    info = get_git_info(git_repo)
    assert info.is_repo is True
    assert info.commit is not None and len(info.commit) == 40
    assert info.branch == "main"
    assert file_is_dirty(git_repo, "a.txt") is False

    (git_repo / "a.txt").write_text("two\n", encoding="utf-8")
    assert file_is_dirty(git_repo, "a.txt") is True
    # другой файл не затронут
    assert file_is_dirty(git_repo, "b.txt") is False


def test_repo_without_commits(tmp_path: Path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    info = get_git_info(tmp_path)
    assert info.is_repo is True
    assert info.commit is None
