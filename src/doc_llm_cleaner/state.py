"""Файл состояния `.textedit/state.toml`: модель, чтение, запись."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .files import atomic_write_bytes
from .models import StateError

SCHEMA = 1
KEEP_IMPORTED_EXPORTS = 50

_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
)


@dataclass
class HistoryEntry:
    at: str
    commit: str | None = None
    sha256: str = ""
    prev_sha256: str | None = None
    export_id: str | None = None


@dataclass
class UnitState:
    file: str
    kind: str
    anchor: str
    sha256: str
    edited_at: str
    edited_commit: str | None = None
    branch: str | None = None
    dirty: bool = False
    history: list[HistoryEntry] = field(default_factory=list)


@dataclass
class ExportRecord:
    export_id: str
    created_at: str
    commit: str | None = None
    status: str = "pending"  # pending | imported
    imported_at: str | None = None
    file: str | None = None
    units: dict[str, str] = field(default_factory=dict)


@dataclass
class State:
    units: dict[str, UnitState] = field(default_factory=dict)
    exports: dict[str, ExportRecord] = field(default_factory=dict)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _norm_dt(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def load_state(path: Path) -> State:
    if not path.exists():
        return State()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StateError(f"не удалось прочитать state {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise StateError(f"ошибка TOML в state {path}: {exc}") from exc
    schema = data.get("schema", 1)
    if schema != SCHEMA:
        raise StateError(f"неподдерживаемая версия схемы state: {schema!r}")

    state = State()
    raw_units = data.get("units", {})
    if not isinstance(raw_units, dict):
        raise StateError("state: секция units должна быть таблицей")
    for key, raw in raw_units.items():
        if not isinstance(raw, dict):
            raise StateError(f"state: units.{key} должна быть таблицей")
        history_raw = raw.get("history", [])
        history: list[HistoryEntry] = []
        if isinstance(history_raw, list):
            for h in history_raw:
                if not isinstance(h, dict):
                    continue
                history.append(
                    HistoryEntry(
                        at=_norm_dt(h.get("at", "")),
                        commit=h.get("commit"),
                        sha256=str(h.get("sha256", "")),
                        prev_sha256=h.get("prev_sha256"),
                        export_id=h.get("export_id"),
                    )
                )
        state.units[str(key)] = UnitState(
            file=str(raw.get("file", "")),
            kind=str(raw.get("kind", "")),
            anchor=str(raw.get("anchor", "")),
            sha256=str(raw.get("sha256", "")),
            edited_at=_norm_dt(raw.get("edited_at", "")),
            edited_commit=raw.get("edited_commit"),
            branch=raw.get("branch"),
            dirty=bool(raw.get("dirty", False)),
            history=history,
        )

    raw_exports = data.get("exports", {})
    if not isinstance(raw_exports, dict):
        raise StateError("state: секция exports должна быть таблицей")
    for key, raw in raw_exports.items():
        if not isinstance(raw, dict):
            raise StateError(f"state: exports.{key} должна быть таблицей")
        units_raw = raw.get("units", {})
        units = {str(k): str(v) for k, v in units_raw.items()} if isinstance(units_raw, dict) else {}
        imported_at = raw.get("imported_at")
        state.exports[str(key)] = ExportRecord(
            export_id=str(key),
            created_at=_norm_dt(raw.get("created_at", "")),
            commit=raw.get("commit"),
            status=str(raw.get("status", "pending")),
            imported_at=_norm_dt(imported_at) if imported_at is not None else None,
            file=raw.get("file"),
            units=units,
        )
    return state


def _q(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _dt(value: str) -> str:
    if _DATETIME_RE.match(value):
        return value
    return _q(value)


def serialize_state(state: State) -> str:
    lines: list[str] = [f"schema = {SCHEMA}", ""]

    units_sorted = sorted(
        state.units.items(), key=lambda kv: (kv[1].file, kv[1].anchor, kv[0])
    )
    for key, u in units_sorted:
        qk = _q(key)
        lines.append(f"[units.{qk}]")
        lines.append(f"file = {_q(u.file)}")
        lines.append(f"kind = {_q(u.kind)}")
        lines.append(f"anchor = {_q(u.anchor)}")
        lines.append(f"sha256 = {_q(u.sha256)}")
        lines.append(f"edited_at = {_dt(u.edited_at)}")
        if u.edited_commit is not None:
            lines.append(f"edited_commit = {_q(u.edited_commit)}")
        if u.branch is not None:
            lines.append(f"branch = {_q(u.branch)}")
        lines.append(f"dirty = {'true' if u.dirty else 'false'}")
        for h in u.history:
            lines.append("")
            lines.append(f"[[units.{qk}.history]]")
            lines.append(f"at = {_dt(h.at)}")
            if h.commit is not None:
                lines.append(f"commit = {_q(h.commit)}")
            lines.append(f"sha256 = {_q(h.sha256)}")
            if h.prev_sha256 is not None:
                lines.append(f"prev_sha256 = {_q(h.prev_sha256)}")
            if h.export_id is not None:
                lines.append(f"export_id = {_q(h.export_id)}")
        lines.append("")

    for key in sorted(state.exports):
        exp = state.exports[key]
        lines.append(f"[exports.{_q(key)}]")
        lines.append(f"created_at = {_dt(exp.created_at)}")
        if exp.commit is not None:
            lines.append(f"commit = {_q(exp.commit)}")
        lines.append(f"status = {_q(exp.status)}")
        if exp.imported_at is not None:
            lines.append(f"imported_at = {_dt(exp.imported_at)}")
        if exp.file is not None:
            lines.append(f"file = {_q(exp.file)}")
        if exp.units:
            pairs = ", ".join(f"{_q(k)} = {_q(v)}" for k, v in sorted(exp.units.items()))
            lines.append(f"units = {{ {pairs} }}")
        else:
            lines.append("units = {}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


class StateSaver:
    """Атомарная запись state (вынесено для тестируемости)."""

    @staticmethod
    def save(path: Path, state: State) -> None:
        text = serialize_state(state)
        atomic_write_bytes(path, text.encode("utf-8"))


def save_state(path: Path, state: State) -> None:
    StateSaver.save(path, state)


def prune_exports(state: State, keep_imported: int = KEEP_IMPORTED_EXPORTS) -> None:
    imported = sorted(
        (e for e in state.exports.values() if e.status == "imported"),
        key=lambda e: e.imported_at or e.created_at,
    )
    excess = len(imported) - keep_imported
    if excess > 0:
        for exp in imported[:excess]:
            state.exports.pop(exp.export_id, None)
