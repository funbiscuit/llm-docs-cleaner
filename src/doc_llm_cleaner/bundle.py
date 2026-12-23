"""Пакет обмена (bundle): генерация, разбор, экранирование."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .files import normalize_newlines
from .models import ServiceError, Unit

ID_RE = re.compile(r"^[0-9a-f]{12}$")

HEADER_RE = re.compile(r"^[ \t]*<<<MT-BUNDLE[ \t]+(\{.*\})[ \t]*>>>[ \t]*$")
BUNDLE_END_RE = re.compile(r"^[ \t]*<<<MT-BUNDLE-END[ \t]*>>>[ \t]*$")
UNIT_START_RE = re.compile(r"^[ \t]*<<<MT-UNIT[ \t]+(\{.*\})[ \t]*>>>[ \t]*$")
UNIT_END_RE = re.compile(r"^[ \t]*<<<MT-UNIT-END[ \t]+([0-9a-f]{12})[ \t]*>>>[ \t]*$")

_ESCAPE_RE = re.compile(r"^([ \t]*)(\\*)(<<<MT-.*)$")
_UNESCAPE_RE = re.compile(r"^([ \t]*)\\(\\*<<<MT-.*)$")

DEFAULT_INSTRUCTIONS = """## Как вернуть результат

- Правьте только текст между строками `<<<MT-UNIT …>>>` и `<<<MT-UNIT-END …>>>`.
- Строки-маркеры не меняйте, не удаляйте и не добавляйте; порядок блоков сохраняйте.
- Верните файл целиком одним сообщением в одном блоке кода или файлом.
- Для `javadoc` текст записан без `/** */` и без звёздочек — верните его в том же виде.
- Блоки без правок верните без изменений."""


def escape_content_line(line: str) -> str:
    m = _ESCAPE_RE.match(line)
    if m:
        return f"{m.group(1)}{m.group(2)}\\{m.group(3)}"
    return line


def unescape_content_line(line: str) -> str:
    m = _UNESCAPE_RE.match(line)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    return line


def decode_bundle_bytes(data: bytes) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ServiceError(f"пакет не в UTF-8: {exc}") from exc
    return normalize_newlines(text)


def render_bundle(
    units: list[Unit],
    *,
    export_id: str,
    created_at: str,
    commit: str | None,
    instructions: str = DEFAULT_INSTRUCTIONS,
) -> str:
    header = {
        "v": 1,
        "export_id": export_id,
        "created_at": created_at,
        "commit": commit,
        "units": len(units),
    }
    parts: list[str] = [
        f"<<<MT-BUNDLE {json.dumps(header, ensure_ascii=False, separators=(',', ':'))}>>>",
        "",
        "# Пакет текстов для редактуры",
        "",
        instructions.strip(),
    ]
    for unit in units:
        parts.append("")
        title_anchor = unit.anchor if unit.anchor else "файл целиком"
        parts.append(
            f"## {unit.file} · {title_anchor} · {unit.kind} · "
            f"стр. {unit.start_line + 1}–{unit.end_line + 1}"
        )
        parts.append("")
        meta = {
            "id": unit.id,
            "kind": unit.kind,
            "file": unit.file,
            "anchor": unit.anchor,
        }
        parts.append(
            f"<<<MT-UNIT {json.dumps(meta, ensure_ascii=False, separators=(',', ':'))}>>>"
        )
        for line in unit.text.split("\n"):
            parts.append(escape_content_line(line))
        parts.append(f"<<<MT-UNIT-END {unit.id}>>>")
    parts.append("")
    parts.append("<<<MT-BUNDLE-END>>>")
    return "\n".join(parts) + "\n"


@dataclass
class BundleHeader:
    version: int
    export_id: str
    created_at: str | None = None
    commit: str | None = None
    units_count: int | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class ParsedUnit:
    id: str
    kind: str
    file: str
    anchor: str
    text: str
    start_line: int
    end_line: int


@dataclass
class ParsedBundle:
    header: BundleHeader | None = None
    units: list[ParsedUnit] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _parse_header(json_str: str, lineno: int, result: ParsedBundle) -> BundleHeader | None:
    try:
        payload = json.loads(json_str)
    except json.JSONDecodeError as exc:
        result.errors.append(f"строка {lineno}: некорректный JSON в MT-BUNDLE ({exc})")
        return None
    if not isinstance(payload, dict):
        result.errors.append(f"строка {lineno}: MT-BUNDLE должен содержать JSON-объект")
        return None
    export_id = payload.get("export_id")
    if not isinstance(export_id, str) or not export_id:
        result.errors.append(f"строка {lineno}: в MT-BUNDLE нет export_id")
        return None
    units_count = payload.get("units")
    return BundleHeader(
        version=payload.get("v", 1) if isinstance(payload.get("v", 1), int) else 1,
        export_id=export_id,
        created_at=payload.get("created_at"),
        commit=payload.get("commit"),
        units_count=units_count if isinstance(units_count, int) else None,
        raw=payload,
    )


def _parse_unit_meta(json_str: str, lineno: int, result: ParsedBundle) -> dict | None:
    try:
        payload = json.loads(json_str)
    except json.JSONDecodeError as exc:
        result.errors.append(f"строка {lineno}: некорректный JSON в MT-UNIT ({exc})")
        return None
    if not isinstance(payload, dict):
        result.errors.append(f"строка {lineno}: MT-UNIT должен содержать JSON-объект")
        return None
    uid = payload.get("id")
    kind = payload.get("kind")
    file = payload.get("file")
    anchor = payload.get("anchor")
    if not isinstance(uid, str) or not ID_RE.match(uid):
        result.errors.append(f"строка {lineno}: некорректный id в MT-UNIT ({uid!r})")
        return None
    if not isinstance(kind, str) or not kind:
        result.errors.append(f"строка {lineno}: нет kind в MT-UNIT ({uid})")
        return None
    if not isinstance(file, str) or not file:
        result.errors.append(f"строка {lineno}: нет file в MT-UNIT ({uid})")
        return None
    if not isinstance(anchor, str):
        result.errors.append(f"строка {lineno}: некорректный anchor в MT-UNIT ({uid})")
        return None
    return {"id": uid, "kind": kind, "file": file, "anchor": anchor}


def parse_bundle(text: str) -> ParsedBundle:
    text = normalize_newlines(text)
    result = ParsedBundle()
    lines = text.split("\n")

    active = False
    meta: dict | None = None
    start_line = 0
    content: list[str] = []
    seen_ids: set[str] = set()

    for lineno, line in enumerate(lines, start=1):
        m_start = UNIT_START_RE.match(line)
        m_end = UNIT_END_RE.match(line)
        stripped = line.lstrip(" \t")

        if active:
            if m_end:
                end_id = m_end.group(1)
                if meta is None:
                    pass  # ошибка уже записана при разборе стартового маркера
                elif end_id != meta["id"]:
                    result.errors.append(
                        f"строка {lineno}: id в MT-UNIT-END ({end_id}) не совпадает с {meta['id']}"
                    )
                else:
                    uid = meta["id"]
                    if uid in seen_ids:
                        result.errors.append(
                            f"строка {start_line}: дублирующийся id {uid}, блок пропущен"
                        )
                    else:
                        seen_ids.add(uid)
                        body = "\n".join(unescape_content_line(x) for x in content)
                        result.units.append(
                            ParsedUnit(
                                id=uid,
                                kind=meta["kind"],
                                file=meta["file"],
                                anchor=meta["anchor"],
                                text=body,
                                start_line=start_line,
                                end_line=lineno,
                            )
                        )
                active = False
                meta = None
                content = []
                continue
            if m_start:
                prev_id = meta["id"] if meta else "?"
                result.errors.append(
                    f"строка {start_line}: не найден MT-UNIT-END (id {prev_id})"
                )
                active = True
                start_line = lineno
                meta = _parse_unit_meta(m_start.group(1), lineno, result)
                content = []
                continue
            if meta is not None:
                if stripped.startswith("<<<MT-"):
                    result.warnings.append(
                        f"строка {lineno}: нераспознанный маркер внутри блока {meta['id']} "
                        "оставлен как текст"
                    )
                content.append(line)
            continue

        if m_start:
            active = True
            start_line = lineno
            meta = _parse_unit_meta(m_start.group(1), lineno, result)
            content = []
            continue
        if m_end:
            result.errors.append(
                f"строка {lineno}: MT-UNIT-END без начала блока (id {m_end.group(1)})"
            )
            continue
        m_header = HEADER_RE.match(line)
        if m_header:
            if result.header is None:
                result.header = _parse_header(m_header.group(1), lineno, result)
            else:
                result.warnings.append(f"строка {lineno}: повторный MT-BUNDLE проигнорирован")
            continue
        if BUNDLE_END_RE.match(line):
            continue
        if stripped.startswith("<<<MT-"):
            result.warnings.append(f"строка {lineno}: нераспознанный маркер вне блока пропущен")

    if active:
        prev_id = meta["id"] if meta else "?"
        result.errors.append(f"строка {start_line}: не найден MT-UNIT-END (id {prev_id})")

    if result.header and result.header.units_count is not None:
        if result.header.units_count != len(result.units):
            result.warnings.append(
                f"в шапке указано {result.header.units_count} юнитов, найдено {len(result.units)}"
            )
    return result
