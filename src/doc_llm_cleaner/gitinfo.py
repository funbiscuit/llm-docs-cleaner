"""Информация из git: HEAD, ветка, незакоммиченные правки файла."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GitInfo:
    is_repo: bool
    commit: str | None = None
    branch: str | None = None


def _run_git(root: Path, args: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def get_git_info(root: Path) -> GitInfo:
    res = _run_git(root, ["rev-parse", "--is-inside-work-tree"])
    if res is None or res.returncode != 0 or res.stdout.strip() != "true":
        return GitInfo(False, None, None)
    head = _run_git(root, ["rev-parse", "HEAD"])
    commit = head.stdout.strip() if head and head.returncode == 0 and head.stdout.strip() else None
    br = _run_git(root, ["symbolic-ref", "--short", "HEAD"])
    branch = br.stdout.strip() if br and br.returncode == 0 and br.stdout.strip() else None
    return GitInfo(True, commit=commit, branch=branch)


def file_is_dirty(root: Path, rel_file: str) -> bool:
    res = _run_git(root, ["status", "--porcelain", "--", rel_file])
    if res is None or res.returncode != 0:
        return False
    return bool(res.stdout.strip())
