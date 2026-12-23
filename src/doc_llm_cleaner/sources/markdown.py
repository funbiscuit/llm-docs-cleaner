"""Markdown: единица — файл целиком."""

from __future__ import annotations

from ..files import SourceFile
from ..models import Unit, make_unit_id


def canonical_markdown_text(normalized_text: str) -> str:
    """Текст без завершающего перевода строки (он хранится в envelope)."""
    return normalized_text[:-1] if normalized_text.endswith("\n") else normalized_text


def render_markdown_text(new_text: str, sf: SourceFile) -> str:
    """Собирает нормализованный текст файла из канонического текста юнита.

    Если в исходнике был финальный перевод строки или новый текст сам им
    заканчивается, добавляем завершающий `\\n`, чтобы канонизация при обратном
    чтении дала ровно `new_text`.
    """
    if sf.envelope.final_newline or new_text.endswith("\n"):
        return new_text + "\n"
    return new_text


def extract_markdown_units(sf: SourceFile) -> list[Unit]:
    text = canonical_markdown_text(sf.text)
    anchor = ""
    uid = make_unit_id("markdown", sf.rel_path, anchor)
    lines_count = max(1, len(sf.text.split("\n")) - (1 if sf.envelope.final_newline else 0))
    return [
        Unit(
            id=uid,
            file=sf.rel_path,
            kind="markdown",
            anchor=anchor,
            text=text,
            start_line=0,
            end_line=lines_count - 1,
            layout=None,
        )
    ]
