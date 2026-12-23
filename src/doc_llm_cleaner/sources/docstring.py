"""Python docstrings: извлечение через AST, канонизация и обратная сборка.

Единица — docstring модуля, класса или функции/метода (включая async и
вложенные определения). Текст канонизируется по мотивам ``inspect.cleandoc``:
первая строка без ведущих пробелов, у остальных снимается общий отступ,
хвостовые пробелы и пустые строки по краям убираются. Неизменившиеся строки
при обратной сборке переносятся из исходника байт в байт.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

from ..models import DocstringLayout, SourceError, Unit, make_unit_id

_STRING_RE = re.compile(r"^([rRuU]{0,2})(\"\"\"|'''|\"|')")


@dataclass
class DocstringBlock:
    anchor: str
    text: str
    start_line: int
    end_line: int
    layout: DocstringLayout


def _byte_col_to_char(line: str, byte_col: int) -> int:
    """col_offset в ast — это смещение в UTF-8 байтах, переводим в символы."""
    if byte_col <= 0:
        return 0
    try:
        return len(line.encode("utf-8")[:byte_col].decode("utf-8"))
    except UnicodeDecodeError:
        return min(len(line), byte_col)


def _canonicalize_entries(entries: list[tuple[str, str | None]]) -> list[tuple[str, str | None]]:
    if not entries:
        return []
    lines = [entry[0] for entry in entries]
    margin: int | None = None
    for line in lines[1:]:
        if line.strip():
            indent = len(line) - len(line.lstrip())
            margin = indent if margin is None else min(margin, indent)
    if margin is None:
        margin = 0

    out: list[tuple[str, str | None]] = [(lines[0].lstrip().rstrip(), entries[0][1])]
    for content, raw in entries[1:]:
        if content.strip():
            dedented = content[margin:]
        else:
            dedented = ""
        out.append((dedented.rstrip(), raw))
    while out and out[0][0] == "":
        out.pop(0)
    while out and out[-1][0] == "":
        out.pop()
    return out


def _parse_literal(raw_literal: str) -> tuple[str, str, str] | None:
    match = _STRING_RE.match(raw_literal)
    if not match:
        return None
    prefix, quote = match.group(1), match.group(2)
    if not raw_literal.endswith(quote) or len(raw_literal) < len(prefix) + 2 * len(quote):
        return None
    inner = raw_literal[len(prefix) + len(quote) : -len(quote)]
    return prefix, quote, inner


def _docstring_constant(stmt: ast.stmt) -> ast.Constant | None:
    if (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    ):
        return stmt.value
    return None


def _build_block(
    node: ast.Constant,
    lines: list[str],
    anchor: str,
) -> DocstringBlock | None:
    if node.lineno is None or node.end_lineno is None:
        return None
    start_line = node.lineno - 1
    end_line = node.end_lineno - 1
    if start_line < 0 or end_line >= len(lines):
        return None
    start_col = _byte_col_to_char(lines[start_line], node.col_offset or 0)
    end_col = _byte_col_to_char(lines[end_line], node.end_col_offset or 0)
    start_line_text = lines[start_line]
    end_line_text = lines[end_line]
    prefix_ws = start_line_text[:start_col]
    if prefix_ws.strip() != "":
        return None  # строка начинается не на своей строке
    if end_line_text[end_col:].strip() != "":
        return None  # после литерала на той же строке есть код

    if start_line == end_line:
        raw_literal = start_line_text[start_col:end_col]
    else:
        middle = lines[start_line + 1 : end_line]
        raw_literal = "\n".join([start_line_text[start_col:], *middle, end_line_text[:end_col]])
    parsed = _parse_literal(raw_literal)
    if parsed is None:
        return None
    prefix, quote, inner = parsed
    indent = prefix_ws

    if start_line == end_line:
        canonical = _canonicalize_entries([(inner, None)])
        if not canonical:
            return None
        logical_lines = tuple(content for content, _ in canonical)
        layout = DocstringLayout(
            indent=indent,
            prefix=prefix,
            quote=quote,
            single_line=True,
            first_on_opener=True,
            logical_lines=logical_lines,
            raw_by_logical=tuple(raw for _, raw in canonical),
        )
        return DocstringBlock(
            anchor=anchor,
            text="\n".join(logical_lines),
            start_line=start_line,
            end_line=end_line,
            layout=layout,
        )

    open_end = start_col + len(prefix) + len(quote)
    closing_start = end_col - len(quote)
    start_tail = start_line_text[open_end:]
    end_pre = end_line_text[:closing_start]
    entries: list[tuple[str, str | None]] = [(start_tail, None)]
    for raw_line in lines[start_line + 1 : end_line]:
        entries.append((raw_line, raw_line))
    entries.append((end_pre, None))
    canonical = _canonicalize_entries(entries)
    if not canonical:
        return None
    logical_lines = tuple(content for content, _ in canonical)
    raw_by = tuple(raw for _, raw in canonical)
    tail_nonempty = bool(start_tail.strip())
    pre_nonempty = bool(end_pre.strip())
    layout = DocstringLayout(
        indent=indent,
        prefix=prefix,
        quote=quote,
        single_line=False,
        first_on_opener=tail_nonempty,
        logical_lines=logical_lines,
        raw_by_logical=raw_by,
        opener_raw=None if tail_nonempty else start_line_text,
        closer_raw=None if pre_nonempty else end_line_text,
    )
    return DocstringBlock(
        anchor=anchor,
        text="\n".join(logical_lines),
        start_line=start_line,
        end_line=end_line,
        layout=layout,
    )


def extract_docstring_blocks(text: str) -> list[DocstringBlock]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise SourceError(
            f"ошибка синтаксиса Python: {exc.msg} (строка {exc.lineno})"
        ) from exc

    lines = text.split("\n")
    blocks: list[DocstringBlock] = []

    def add_docstring(body: list[ast.stmt], path: list[str]) -> None:
        if not body:
            return
        const = _docstring_constant(body[0])
        if const is None:
            return
        anchor = ".".join(path) if path else "<module>"
        block = _build_block(const, lines, anchor)
        if block is not None:
            blocks.append(block)

    def walk(node: ast.AST, path: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                child_path = [*path, child.name]
                add_docstring(child.body, child_path)
                walk(child, child_path)
            else:
                walk(child, path)

    add_docstring(tree.body, [])
    walk(tree, [])

    blocks.sort(key=lambda b: (b.start_line, b.end_line))
    counts: dict[str, int] = {}
    for idx, block in enumerate(blocks):
        n = counts.get(block.anchor, 0) + 1
        counts[block.anchor] = n
        if n > 1:
            blocks[idx] = replace(block, anchor=f"{block.anchor}~{n}")
    return blocks


def extract_docstring_units(rel_file: str, text: str) -> list[Unit]:
    try:
        blocks = extract_docstring_blocks(text)
    except SourceError as exc:
        raise SourceError(f"{rel_file}: {exc}") from exc
    units: list[Unit] = []
    for block in blocks:
        uid = make_unit_id("docstring", rel_file, block.anchor)
        units.append(
            Unit(
                id=uid,
                file=rel_file,
                kind="docstring",
                anchor=block.anchor,
                text=block.text,
                start_line=block.start_line,
                end_line=block.end_line,
                layout=block.layout,
            )
        )
    return units


def canonicalize_docstring_text(text: str) -> str:
    entries = [(line, None) for line in text.split("\n")]
    return "\n".join(content for content, _ in _canonicalize_entries(entries))


def validate_docstring_text(text: str, quote: str = '"""') -> str | None:
    if not text.strip():
        return "пустой текст docstring"
    if quote in text:
        return f"текст содержит {quote} и закроет строку"
    if len(quote) == 1 and "\n" in text:
        return "однострочная кавычка не допускает перевод строки"
    trailing_backslashes = len(text) - len(text.rstrip("\\"))
    if trailing_backslashes % 2 == 1:
        return "текст заканчивается нечётным числом обратных слэшей"
    return None


def _synthesize_line(indent: str, line: str) -> str:
    if line == "":
        return ""
    return indent + line


def _rebuild_rest(
    old_lines: list[str],
    old_raw: list[str | None],
    new_lines: list[str],
    indent: str,
) -> list[str]:
    out: list[str] = []
    matcher = SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i1, i2):
                raw = old_raw[k]
                line = new_lines[j1 + (k - i1)]
                out.append(raw if raw is not None else _synthesize_line(indent, line))
        else:
            for line in new_lines[j1:j2]:
                out.append(_synthesize_line(indent, line))
    return out


def rebuild_docstring_block(layout: DocstringLayout, new_text: str) -> list[str]:
    new_lines = new_text.split("\n")
    indent = layout.indent
    prefix = layout.prefix
    quote = layout.quote

    if layout.single_line and len(new_lines) == 1:
        return [f"{indent}{prefix}{quote}{new_lines[0]}{quote}"]

    if layout.first_on_opener and not layout.single_line:
        out: list[str] = [f"{indent}{prefix}{quote}{new_lines[0]}"]
        out.extend(
            _rebuild_rest(
                list(layout.logical_lines)[1:],
                list(layout.raw_by_logical)[1:],
                new_lines[1:],
                indent,
            )
        )
        out.append(layout.closer_raw if layout.closer_raw is not None else f"{indent}{quote}")
        return out

    out = [layout.opener_raw if layout.opener_raw is not None else f"{indent}{prefix}{quote}"]
    out.extend(
        _rebuild_rest(
            list(layout.logical_lines),
            list(layout.raw_by_logical),
            new_lines,
            indent,
        )
    )
    out.append(layout.closer_raw if layout.closer_raw is not None else f"{indent}{quote}")
    return out
