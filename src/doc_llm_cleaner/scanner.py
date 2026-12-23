"""Обход файлов по конфигу и сборка единиц текста."""

from __future__ import annotations

import os
from pathlib import Path

from .config import Config, SourceRule
from .files import FileEnvelope, SourceFile, read_source
from .globs import dir_can_be_pruned, match_any
from .models import ScanResult, SourceError, Unit
from .sources import extract_docstring_units, extract_javadoc_units, extract_markdown_units


def extract_units_for_rule(rule: SourceRule, rel: str, text: str) -> list[Unit]:
    """Извлекает юниты по правилу из уже прочитанного нормализованного текста."""
    if rule.type == "markdown":
        sf = SourceFile(
            rel_path=rel,
            abs_path=Path(rel),
            text=text,
            envelope=FileEnvelope("utf-8", False, "\n", text.endswith("\n")),
        )
        return extract_markdown_units(sf)
    if rule.type == "javadoc":
        include_private = bool(rule.options.get("include_private", True))
        return extract_javadoc_units(rel, text, include_private=include_private)
    if rule.type == "docstring":
        return extract_docstring_units(rel, text)
    return []


def discover_files(config: Config) -> list[tuple[SourceRule, list[tuple[str, Path]]]]:
    """Возвращает для каждого правила отсортированный список (rel_path, abs_path)."""
    root = config.root
    all_files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir_path = Path(dirpath).relative_to(root)
        rel_dir = "" if rel_dir_path == Path(".") else rel_dir_path.as_posix()
        kept: list[str] = []
        for name in sorted(dirnames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if dir_can_be_pruned(rel, config.exclude):
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if match_any(rel, config.exclude):
                continue
            all_files.append(rel)
    all_files.sort()

    result: list[tuple[SourceRule, list[tuple[str, Path]]]] = []
    for rule in config.sources:
        matched: list[tuple[str, Path]] = []
        for rel in all_files:
            if not match_any(rel, rule.include):
                continue
            if rule.exclude and match_any(rel, rule.exclude):
                continue
            if config.exclude and match_any(rel, config.exclude):
                continue
            matched.append((rel, root / rel))
        result.append((rule, matched))
    return result


def scan_workspace(config: Config) -> ScanResult:
    scan = ScanResult()
    seen_files: set[str] = set()
    files_with_units: set[str] = set()
    units_by_id: dict[str, Unit] = {}

    for rule, files in discover_files(config):
        for rel, abs_path in files:
            seen_files.add(rel)
            try:
                sf = read_source(abs_path, rel)
                extracted = extract_units_for_rule(rule, rel, sf.text)
            except SourceError as exc:
                scan.warnings.append(str(exc))
                continue
            for unit in extracted:
                files_with_units.add(rel)
                prev = units_by_id.get(unit.id)
                if prev is None:
                    units_by_id[unit.id] = unit
                elif prev.sha256 != unit.sha256 or prev.file != unit.file:
                    scan.warnings.append(
                        f"конфликт id {unit.id}: {prev.file} и {unit.file} (оставлен первый)"
                    )

    scan.units = sorted(units_by_id.values(), key=lambda u: (u.file, u.start_line, u.id))
    scan.files_seen = len(seen_files)
    scan.files_with_units = len(files_with_units)
    return scan
