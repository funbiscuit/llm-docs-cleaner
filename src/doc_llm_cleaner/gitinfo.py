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


@dataclass(frozen=True)
class GitCommit:
    hash: str
    short: str
    subject: str
    author: str
    date: str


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


def list_git_commits(root: Path, limit: int = 50) -> list[GitCommit]:
    """Последние коммиты репозитория (новые первыми)."""
    if not get_git_info(root).is_repo:
        return []
    res = _run_git(
        root,
        [
            "log",
            f"--max-count={max(1, limit)}",
            "--format=%H%x1f%h%x1f%aI%x1f%an%x1f%s",
        ],
        timeout=10.0,
    )
    if res is None or res.returncode != 0:
        return []
    commits: list[GitCommit] = []
    for raw in res.stdout.splitlines():
        parts = raw.split("\x1f", 4)
        if len(parts) != 5:
            continue
        commit_hash, short, date, author, subject = parts
        commits.append(
            GitCommit(
                hash=commit_hash,
                short=short,
                subject=subject,
                author=author,
                date=date,
            )
        )
    return commits


def commit_parent(root: Path, commit: str) -> str | None:
    res = _run_git(root, ["rev-parse", "--verify", f"{commit}^"])
    if res is None or res.returncode != 0:
        return None
    parent = res.stdout.strip()
    return parent or None


def commit_changed_files(root: Path, commit: str, parent: str | None) -> list[tuple[str | None, str | None]]:
    """Список (old_path, new_path) изменённых файлов коммита относительно первого родителя."""
    if parent:
        args = ["diff", "--name-status", parent, commit, "--"]
    else:
        args = ["diff-tree", "--root", "--no-commit-id", "--name-status", "-r", commit, "--"]
    res = _run_git(root, args, timeout=10.0)
    if res is None or res.returncode != 0:
        return []
    changes: list[tuple[str | None, str | None]] = []
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0].strip()
        if status.startswith(("R", "C")) and len(parts) >= 3:
            changes.append((parts[1], parts[2]))
        elif status.startswith("D") and len(parts) >= 2:
            changes.append((parts[1], None))
        elif len(parts) >= 2:
            changes.append((parts[1], parts[1]))
    return changes


def show_file_text(root: Path, commit: str | None, path: str | None) -> str | None:
    """Текст файла в коммите с нормализованными переводами строк."""
    if not commit or not path:
        return None
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "show", f"{commit}:{path}"],
            capture_output=True,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    try:
        text = res.stdout.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")
