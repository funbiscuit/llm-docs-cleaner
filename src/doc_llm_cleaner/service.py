"""Сервисный слой: скан, экспорт, анализ импорта и применение правок."""

from __future__ import annotations

import difflib
import re
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime

from .bundle import ParsedBundle, parse_bundle, render_bundle
from .config import Config
from .files import atomic_write_bytes, read_source, write_source
from .gitinfo import file_is_dirty, get_git_info
from .history import collect_commit_history
from .models import DocstringLayout, JavadocLayout, ServiceError, SourceError, Unit, text_sha256
from .scanner import scan_workspace
from .sources import (
    canonical_markdown_text,
    canonicalize_docstring_text,
    canonicalize_javadoc_text,
    extract_docstring_units,
    extract_javadoc_units,
    extract_markdown_units,
    rebuild_docstring_block,
    rebuild_javadoc_block,
    render_markdown_text,
    validate_docstring_text,
    validate_javadoc_text,
)
from .state import (
    ExportRecord,
    HistoryEntry,
    UnitState,
    load_state,
    now_iso,
    prune_exports,
    save_state,
)

EXPORT_ID_RE = re.compile(r"^E-\d{8}-\d{6}-[0-9a-f]{4}$")
BUNDLE_WARN_CHARS = 40000


# ----------------------------------------------------------------------------
# Просмотр юнитов
# ----------------------------------------------------------------------------


def build_units_payload(config: Config) -> dict:
    scan = scan_workspace(config)
    state = load_state(config.state_path)
    units_payload: list[dict] = []
    seen_ids: set[str] = set()
    for unit in scan.units:
        st = state.units.get(unit.id)
        if st is None:
            status = "new"
        elif st.sha256 == unit.sha256:
            status = "edited"
        else:
            status = "changed_after_edit"
        units_payload.append(
            {
                "id": unit.id,
                "file": unit.file,
                "kind": unit.kind,
                "anchor": unit.anchor,
                "text": unit.text,
                "size": unit.size,
                "sha256": unit.sha256,
                "start_line": unit.start_line,
                "end_line": unit.end_line,
                "status": status,
                "edited_at": st.edited_at if st else None,
                "edited_commit": st.edited_commit if st else None,
                "branch": st.branch if st else None,
                "dirty": st.dirty if st else None,
                "history": [asdict(h) for h in st.history] if st else [],
            }
        )
        seen_ids.add(unit.id)

    stale: list[dict] = []
    for uid, st in sorted(state.units.items(), key=lambda kv: (kv[1].file, kv[1].anchor)):
        if uid in seen_ids:
            continue
        stale.append(
            {
                "id": uid,
                "file": st.file,
                "kind": st.kind,
                "anchor": st.anchor,
                "text": "",
                "size": 0,
                "sha256": st.sha256,
                "start_line": None,
                "end_line": None,
                "status": "stale",
                "edited_at": st.edited_at,
                "edited_commit": st.edited_commit,
                "branch": st.branch,
                "dirty": st.dirty,
                "history": [asdict(h) for h in st.history],
            }
        )

    git = get_git_info(config.root)
    valid_ids = {u["id"] for u in units_payload}
    commits = collect_commit_history(config, valid_ids) if git.is_repo else []
    return {
        "root": str(config.root),
        "config_path": str(config.path),
        "state_path": str(config.state_path),
        "units": units_payload,
        "stale": stale,
        "commits": commits,
        "files": {"seen": scan.files_seen, "with_units": scan.files_with_units},
        "warnings": scan.warnings,
        "git": {
            "is_repo": git.is_repo,
            "commit": git.commit,
            "branch": git.branch,
        },
    }


def get_unit_detail(config: Config, unit_id: str) -> dict | None:
    payload = build_units_payload(config)
    for unit in payload["units"]:
        if unit["id"] == unit_id:
            return unit
    for unit in payload["stale"]:
        if unit["id"] == unit_id:
            return unit
    return None


# ----------------------------------------------------------------------------
# Экспорт
# ----------------------------------------------------------------------------


@dataclass
class ExportResult:
    export_id: str
    created_at: str
    filename: str
    path: str
    bundle_text: str
    unit_ids: list[str]
    chars: int
    warning: str | None = None

    def to_dict(self) -> dict:
        return {
            "export_id": self.export_id,
            "created_at": self.created_at,
            "filename": self.filename,
            "path": self.path,
            "unit_ids": self.unit_ids,
            "chars": self.chars,
            "warning": self.warning,
            "download_url": f"/api/exports/{self.export_id}",
        }


def _new_export_id(now: datetime, existing: set[str]) -> str:
    while True:
        eid = f"E-{now:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        if eid not in existing:
            return eid


def create_export(config: Config, unit_ids: list[str]) -> ExportResult:
    if not unit_ids:
        raise ServiceError("не выбрано ни одного юнита")
    scan = scan_workspace(config)
    by_id = {u.id: u for u in scan.units}
    ordered: list[Unit] = []
    seen: set[str] = set()
    unknown: list[str] = []
    for uid in unit_ids:
        if uid in seen:
            continue
        seen.add(uid)
        unit = by_id.get(uid)
        if unit is None:
            unknown.append(uid)
        else:
            ordered.append(unit)
    if unknown:
        raise ServiceError("неизвестные id юнитов: " + ", ".join(unknown))

    ordered.sort(key=lambda u: (u.file, u.start_line, u.id))
    state = load_state(config.state_path)
    now = datetime.now().astimezone()
    created_at = now.isoformat(timespec="seconds")
    export_id = _new_export_id(now, set(state.exports))
    git = get_git_info(config.root)
    bundle_text = render_bundle(
        ordered,
        export_id=export_id,
        created_at=created_at,
        commit=git.commit,
    )
    filename = f"{export_id}.md"
    path = config.exports_dir / filename
    atomic_write_bytes(path, bundle_text.encode("utf-8"))

    state.exports[export_id] = ExportRecord(
        export_id=export_id,
        created_at=created_at,
        commit=git.commit,
        status="pending",
        file=filename,
        units={u.id: u.sha256 for u in ordered},
    )
    prune_exports(state)
    save_state(config.state_path, state)

    warning = None
    if len(bundle_text) > BUNDLE_WARN_CHARS:
        warning = (
            f"пакет получился большим ({len(bundle_text)} символов): чатовая модель может "
            f"обрезать ответ — лучше разбить на несколько пакетов"
        )
    return ExportResult(
        export_id=export_id,
        created_at=created_at,
        filename=filename,
        path=str(path),
        bundle_text=bundle_text,
        unit_ids=[u.id for u in ordered],
        chars=len(bundle_text),
        warning=warning,
    )


def get_export_path(config: Config, export_id: str) -> str | None:
    if not EXPORT_ID_RE.match(export_id):
        return None
    path = config.exports_dir / f"{export_id}.md"
    if not path.is_file():
        return None
    return str(path)


# ----------------------------------------------------------------------------
# Импорт: анализ
# ----------------------------------------------------------------------------


def make_diff(old: str, new: str) -> str:
    return "\n".join(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile="сейчас",
            tofile="из ответа",
            lineterm="",
        )
    )


def build_diff_chunks(old: str, new: str, context: int = 3) -> list[dict]:
    """Структурированные diff-чанки (как в GitLab): заголовок хунка и строки."""
    old_lines = old.split("\n")
    new_lines = new.split("\n")
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    chunks: list[dict] = []
    for group in matcher.get_grouped_opcodes(context):
        lines_out: list[dict] = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for k in range(i2 - i1):
                    lines_out.append(
                        {
                            "kind": "equal",
                            "old_line": i1 + k + 1,
                            "new_line": j1 + k + 1,
                            "text": old_lines[i1 + k],
                        }
                    )
            elif tag == "delete":
                for k in range(i1, i2):
                    lines_out.append(
                        {"kind": "del", "old_line": k + 1, "new_line": None, "text": old_lines[k]}
                    )
            elif tag == "insert":
                for k in range(j1, j2):
                    lines_out.append(
                        {"kind": "add", "old_line": None, "new_line": k + 1, "text": new_lines[k]}
                    )
            elif tag == "replace":
                for k in range(i1, i2):
                    lines_out.append(
                        {"kind": "del", "old_line": k + 1, "new_line": None, "text": old_lines[k]}
                    )
                for k in range(j1, j2):
                    lines_out.append(
                        {"kind": "add", "old_line": None, "new_line": k + 1, "text": new_lines[k]}
                    )
        old_start = group[0][1] + 1
        old_count = group[-1][2] - group[0][1]
        new_start = group[0][3] + 1
        new_count = group[-1][4] - group[0][3]
        chunks.append(
            {
                "header": f"@@ -{old_start},{old_count} +{new_start},{new_count} @@",
                "lines": lines_out,
            }
        )
    return chunks


@dataclass
class ImportUnitResult:
    id: str
    file: str
    kind: str
    anchor: str
    status: str  # changed | unchanged | conflict | unknown | mismatch | not_found | invalid
    old_text: str = ""
    new_text: str = ""
    old_sha256: str | None = None
    new_sha256: str | None = None
    message: str = ""
    diff: str = ""
    diff_chunks: list[dict] = field(default_factory=list)
    default_accept: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ImportAnalysis:
    export_id: str | None
    export_known: bool
    units: list[ImportUnitResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "export_id": self.export_id,
            "export_known": self.export_known,
            "units": [u.to_dict() for u in self.units],
            "errors": self.errors,
            "warnings": self.warnings,
            "missing_ids": self.missing_ids,
            "counts": {
                status: sum(1 for u in self.units if u.status == status)
                for status in ("changed", "unchanged", "conflict", "unknown", "mismatch", "not_found", "invalid")
            },
        }


def analyze_import(config: Config, bundle_text: str) -> ImportAnalysis:
    parsed: ParsedBundle = parse_bundle(bundle_text)
    state = load_state(config.state_path)
    scan = scan_workspace(config)
    scan_by_id = {u.id: u for u in scan.units}
    export_id = parsed.header.export_id if parsed.header else None
    export_rec = state.exports.get(export_id) if export_id else None
    errors = list(parsed.errors)
    warnings = list(parsed.warnings)
    if export_id and export_rec is None:
        warnings.append(
            f"экспорт {export_id} не найден в состоянии — конфликты по нему не проверить"
        )

    results: list[ImportUnitResult] = []
    for pu in parsed.units:
        scan_unit = scan_by_id.get(pu.id)
        st = state.units.get(pu.id)
        in_export = export_rec is not None and pu.id in export_rec.units

        if scan_unit is None and st is None and not in_export:
            results.append(
                ImportUnitResult(
                    id=pu.id,
                    file=pu.file,
                    kind=pu.kind,
                    anchor=pu.anchor,
                    status="unknown",
                    new_text=pu.text,
                    message="юнит с таким id не найден в состоянии и текущих файлах",
                )
            )
            continue

        ref: tuple[str, str, str] | None = None
        if st is not None:
            ref = (st.file, st.kind, st.anchor)
        elif scan_unit is not None:
            ref = (scan_unit.file, scan_unit.kind, scan_unit.anchor)
        if ref is not None and ref != (pu.file, pu.kind, pu.anchor):
            results.append(
                ImportUnitResult(
                    id=pu.id,
                    file=pu.file,
                    kind=pu.kind,
                    anchor=pu.anchor,
                    status="mismatch",
                    new_text=pu.text,
                    message=f"метаданные не совпадают с состоянием: {ref[0]} · {ref[1]} · {ref[2]}",
                )
            )
            continue

        if pu.kind == "javadoc":
            new_text = canonicalize_javadoc_text(pu.text)
            err = validate_javadoc_text(new_text)
            if err is not None:
                results.append(
                    ImportUnitResult(
                        id=pu.id,
                        file=pu.file,
                        kind=pu.kind,
                        anchor=pu.anchor,
                        status="invalid",
                        new_text=pu.text,
                        message=err,
                    )
                )
                continue
        elif pu.kind == "docstring":
            new_text = canonicalize_docstring_text(pu.text)
            if scan_unit is not None:
                quote = (
                    scan_unit.layout.quote
                    if isinstance(scan_unit.layout, DocstringLayout)
                    else '"""'
                )
                err = validate_docstring_text(new_text, quote)
                if err is not None:
                    results.append(
                        ImportUnitResult(
                            id=pu.id,
                            file=pu.file,
                            kind=pu.kind,
                            anchor=pu.anchor,
                            status="invalid",
                            new_text=pu.text,
                            message=err,
                        )
                    )
                    continue
        elif pu.kind == "markdown":
            new_text = pu.text
        else:
            results.append(
                ImportUnitResult(
                    id=pu.id,
                    file=pu.file,
                    kind=pu.kind,
                    anchor=pu.anchor,
                    status="invalid",
                    new_text=pu.text,
                    message=f"неизвестный kind {pu.kind!r}",
                )
            )
            continue

        new_sha = text_sha256(new_text)
        if scan_unit is None:
            results.append(
                ImportUnitResult(
                    id=pu.id,
                    file=pu.file,
                    kind=pu.kind,
                    anchor=pu.anchor,
                    status="not_found",
                    new_text=new_text,
                    new_sha256=new_sha,
                    message="юнит не найден в текущих файлах",
                )
            )
            continue

        h_now = scan_unit.sha256
        h_export = export_rec.units.get(pu.id) if export_rec is not None else None
        h_state = st.sha256 if st is not None else None
        baseline = h_export if h_export is not None else (h_state if h_state is not None else h_now)

        if new_sha == h_now or (h_export is not None and new_sha == h_export):
            status = "unchanged"
            message = ""
        elif h_now != baseline:
            status = "conflict"
            message = "файл изменился после экспорта"
        else:
            status = "changed"
            message = ""

        diff = make_diff(scan_unit.text, new_text) if status in ("changed", "conflict") else ""
        chunks = (
            build_diff_chunks(scan_unit.text, new_text) if status in ("changed", "conflict") else []
        )
        results.append(
            ImportUnitResult(
                id=pu.id,
                file=scan_unit.file,
                kind=scan_unit.kind,
                anchor=scan_unit.anchor,
                status=status,
                old_text=scan_unit.text,
                new_text=new_text,
                old_sha256=h_now,
                new_sha256=new_sha,
                message=message,
                diff=diff,
                diff_chunks=chunks,
                default_accept=(status == "changed"),
            )
        )

    missing_ids: list[str] = []
    if export_rec is not None:
        parsed_ids = {pu.id for pu in parsed.units}
        missing_ids = [uid for uid in export_rec.units if uid not in parsed_ids]

    return ImportAnalysis(
        export_id=export_id,
        export_known=export_rec is not None,
        units=results,
        errors=errors,
        warnings=warnings,
        missing_ids=missing_ids,
    )


# ----------------------------------------------------------------------------
# Импорт: применение
# ----------------------------------------------------------------------------


@dataclass
class AppliedUnit:
    id: str
    file: str
    kind: str
    anchor: str
    old_sha256: str
    new_sha256: str
    dirty: bool

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SkippedUnit:
    id: str
    status: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ApplyReport:
    export_id: str | None
    timestamp: str
    commit: str | None
    branch: str | None
    applied: list[AppliedUnit] = field(default_factory=list)
    skipped: list[SkippedUnit] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    files_written: list[str] = field(default_factory=list)
    state_updated: bool = False

    def to_dict(self) -> dict:
        return {
            "export_id": self.export_id,
            "timestamp": self.timestamp,
            "commit": self.commit,
            "branch": self.branch,
            "applied": [a.to_dict() for a in self.applied],
            "skipped": [s.to_dict() for s in self.skipped],
            "errors": self.errors,
            "files_written": self.files_written,
            "state_updated": self.state_updated,
        }


def apply_import(
    config: Config,
    bundle_text: str,
    accept_ids: list[str] | None = None,
) -> ApplyReport:
    analysis = analyze_import(config, bundle_text)
    state = load_state(config.state_path)
    all_ids = {r.id for r in analysis.units}
    accept_all = accept_ids is None
    if accept_all:
        accepted = {r.id for r in analysis.units if r.status == "changed"}
    else:
        accepted = set(accept_ids)

    report = ApplyReport(
        export_id=analysis.export_id,
        timestamp=now_iso(),
        commit=None,
        branch=None,
    )

    selected: list[ImportUnitResult] = []
    for r in analysis.units:
        if r.id in accepted:
            if r.status == "changed":
                selected.append(r)
            elif r.status == "conflict":
                report.skipped.append(
                    SkippedUnit(r.id, "conflict", r.message or "файл изменился после экспорта")
                )
            elif r.status == "unchanged":
                report.skipped.append(SkippedUnit(r.id, "unchanged", "нет изменений"))
            else:
                report.skipped.append(SkippedUnit(r.id, r.status, r.message or "не готов к применению"))
        elif accept_all and r.status not in ("changed", "unchanged"):
            report.skipped.append(SkippedUnit(r.id, r.status, r.message or "не готов к применению"))
    for uid in sorted(accepted - all_ids):
        report.skipped.append(SkippedUnit(uid, "unknown", "id отсутствует в пакете"))

    if not selected:
        return report

    now = datetime.now().astimezone()
    timestamp = now.isoformat(timespec="seconds")
    git = get_git_info(config.root)
    report.timestamp = timestamp
    report.commit = git.commit
    report.branch = git.branch

    by_file: dict[str, list[ImportUnitResult]] = {}
    for r in selected:
        by_file.setdefault(r.file, []).append(r)

    applied: list[AppliedUnit] = []
    for rel_file in sorted(by_file):
        items = by_file[rel_file]
        kind = items[0].kind
        if any(it.kind != kind for it in items):
            report.errors.append(f"{rel_file}: смешанные типы юнитов в одном файле — файл пропущен")
            for it in items:
                report.skipped.append(SkippedUnit(it.id, "invalid", "смешанные типы в файле"))
            continue
        abs_path = config.root / rel_file
        try:
            sf = read_source(abs_path, rel_file)
        except SourceError as exc:
            report.errors.append(str(exc))
            for it in items:
                report.skipped.append(SkippedUnit(it.id, "not_found", "файл недоступен"))
            continue

        try:
            if kind == "markdown":
                fresh_by_id = {u.id: u for u in extract_markdown_units(sf)}
            elif kind == "docstring":
                fresh_by_id = {u.id: u for u in extract_docstring_units(rel_file, sf.text)}
            else:
                fresh_by_id = {
                    u.id: u for u in extract_javadoc_units(rel_file, sf.text, include_private=True)
                }
        except SourceError as exc:
            report.errors.append(str(exc))
            for it in items:
                report.skipped.append(SkippedUnit(it.id, "invalid", "не удалось разобрать файл"))
            continue

        applicable: list[tuple[ImportUnitResult, Unit]] = []
        for it in items:
            fu = fresh_by_id.get(it.id)
            if fu is None:
                report.skipped.append(
                    SkippedUnit(it.id, "not_found", "юнит пропал из файла перед применением")
                )
                continue
            if fu.sha256 != it.old_sha256:
                report.skipped.append(
                    SkippedUnit(it.id, "conflict", "файл изменился между анализом и применением")
                )
                continue
            applicable.append((it, fu))
        if not applicable:
            continue

        ok = True
        modified: str = sf.text
        if kind == "markdown":
            it, _fu = applicable[0]
            modified = render_markdown_text(it.new_text, sf)
            if canonical_markdown_text(modified) != it.new_text:
                report.errors.append(
                    f"{rel_file}: не удалось верифицировать markdown после сборки — файл не изменён"
                )
                ok = False
        else:
            lines = sf.text.split("\n")
            for it, fu in sorted(applicable, key=lambda pair: pair[1].start_line, reverse=True):
                if kind == "docstring":
                    if not isinstance(fu.layout, DocstringLayout):
                        report.errors.append(
                            f"{rel_file}: нет layout docstring для {it.id} — файл не изменён"
                        )
                        ok = False
                        break
                    block_lines = rebuild_docstring_block(fu.layout, it.new_text)
                else:
                    if not isinstance(fu.layout, JavadocLayout):
                        report.errors.append(
                            f"{rel_file}: нет layout javadoc для {it.id} — файл не изменён"
                        )
                        ok = False
                        break
                    block_lines = rebuild_javadoc_block(fu.layout, it.new_text)
                lines[fu.start_line : fu.end_line + 1] = block_lines
            if ok:
                modified = "\n".join(lines)
                try:
                    if kind == "docstring":
                        verify_units = {
                            u.id: u for u in extract_docstring_units(rel_file, modified)
                        }
                    else:
                        verify_units = {
                            u.id: u
                            for u in extract_javadoc_units(
                                rel_file, modified, include_private=True
                            )
                        }
                except SourceError as exc:
                    report.errors.append(
                        f"{rel_file}: проверка после сборки не прошла: {exc} — файл не изменён"
                    )
                    verify_units = {}
                    ok = False
                if ok:
                    for it, _fu in applicable:
                        vu = verify_units.get(it.id)
                        if vu is None or vu.sha256 != it.new_sha256:
                            report.errors.append(
                                f"{rel_file}: проверка после сборки не прошла для {it.id} — файл не изменён"
                            )
                            ok = False
                            break

        if not ok:
            for it, _fu in applicable:
                report.skipped.append(
                    SkippedUnit(it.id, "verify_failed", "не прошла проверка после сборки")
                )
            continue

        dirty = file_is_dirty(config.root, rel_file) if git.is_repo else False
        try:
            write_source(sf, modified)
        except OSError as exc:
            report.errors.append(f"{rel_file}: не удалось записать файл: {exc}")
            for it, _fu in applicable:
                report.skipped.append(SkippedUnit(it.id, "write_failed", "ошибка записи"))
            continue

        report.files_written.append(rel_file)
        for it, _fu in applicable:
            applied.append(
                AppliedUnit(
                    id=it.id,
                    file=rel_file,
                    kind=kind,
                    anchor=it.anchor,
                    old_sha256=it.old_sha256 or "",
                    new_sha256=it.new_sha256 or "",
                    dirty=dirty,
                )
            )

    if applied:
        applied_ids = {a.id for a in applied}
        for r in selected:
            if r.id not in applied_ids:
                continue
            a = next(x for x in applied if x.id == r.id)
            prev = state.units.get(a.id)
            history = list(prev.history) if prev is not None else []
            history.append(
                HistoryEntry(
                    at=timestamp,
                    commit=git.commit,
                    sha256=a.new_sha256,
                    prev_sha256=a.old_sha256,
                    export_id=analysis.export_id,
                )
            )
            state.units[a.id] = UnitState(
                file=a.file,
                kind=a.kind,
                anchor=a.anchor,
                sha256=a.new_sha256,
                edited_at=timestamp,
                edited_commit=git.commit,
                branch=git.branch,
                dirty=a.dirty,
                history=history,
            )
        if analysis.export_id and analysis.export_id in state.exports:
            rec = state.exports[analysis.export_id]
            rec.status = "imported"
            rec.imported_at = timestamp
        save_state(config.state_path, state)
        report.state_updated = True

    report.applied = applied
    return report
