"""История git: какие юниты менялись в коммитах."""

from __future__ import annotations

from .config import Config, SourceRule
from .gitinfo import commit_changed_files, commit_parent, list_git_commits, show_file_text
from .globs import match_any
from .models import SourceError, Unit
from .scanner import extract_units_for_rule

HISTORY_COMMIT_LIMIT = 50


def _matching_rules(config: Config, rel: str) -> list[SourceRule]:
    result: list[SourceRule] = []
    for rule in config.sources:
        if not match_any(rel, rule.include):
            continue
        if rule.exclude and match_any(rel, rule.exclude):
            continue
        if config.exclude and match_any(rel, config.exclude):
            continue
        result.append(rule)
    return result


def _units_for_content(config: Config, rel: str, text: str) -> dict[str, Unit]:
    units: dict[str, Unit] = {}
    for rule in _matching_rules(config, rel):
        try:
            extracted = extract_units_for_rule(rule, rel, text)
        except SourceError:
            continue
        for unit in extracted:
            units.setdefault(unit.id, unit)
    return units


def _changed_unit_ids_for_commit(
    config: Config, commit_hash: str, parent: str | None, valid_ids: set[str]
) -> set[str]:
    changed_ids: set[str] = set()
    for old_path, new_path in commit_changed_files(config.root, commit_hash, parent):
        if not new_path:
            continue
        if not _matching_rules(config, new_path):
            continue
        new_text = show_file_text(config.root, commit_hash, new_path)
        if new_text is None:
            continue
        old_text = show_file_text(config.root, parent, old_path) if parent and old_path else None
        new_units = _units_for_content(config, new_path, new_text)
        old_units = _units_for_content(config, new_path, old_text) if old_text is not None else {}
        for uid, unit in new_units.items():
            if uid not in valid_ids:
                continue
            old_unit = old_units.get(uid)
            if old_unit is None or old_unit.text != unit.text:
                changed_ids.add(uid)
    return changed_ids


def collect_commit_history(
    config: Config, valid_unit_ids: set[str], limit: int = HISTORY_COMMIT_LIMIT
) -> list[dict]:
    """Последние коммиты, реально изменившие хотя бы один текущий юнит."""
    if not valid_unit_ids:
        return []
    result: list[dict] = []
    for commit in list_git_commits(config.root, limit=limit):
        parent = commit_parent(config.root, commit.hash)
        changed = _changed_unit_ids_for_commit(config, commit.hash, parent, valid_unit_ids)
        result.append(
            {
                "hash": commit.hash,
                "short": commit.short,
                "subject": commit.subject,
                "author": commit.author,
                "date": commit.date,
                "changed_unit_ids": sorted(changed),
            }
        )
    return result
