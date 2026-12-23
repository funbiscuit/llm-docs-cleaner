"""Экстракторы текстовых единиц из исходных файлов."""

from .docstring import (
    canonicalize_docstring_text,
    extract_docstring_blocks,
    extract_docstring_units,
    rebuild_docstring_block,
    validate_docstring_text,
)
from .javadoc import (
    canonicalize_javadoc_text,
    extract_javadoc_blocks,
    extract_javadoc_units,
    rebuild_javadoc_block,
    validate_javadoc_text,
)
from .markdown import canonical_markdown_text, extract_markdown_units, render_markdown_text

__all__ = [
    "canonicalize_docstring_text",
    "extract_docstring_blocks",
    "extract_docstring_units",
    "rebuild_docstring_block",
    "validate_docstring_text",
    "canonicalize_javadoc_text",
    "extract_javadoc_blocks",
    "extract_javadoc_units",
    "rebuild_javadoc_block",
    "validate_javadoc_text",
    "canonical_markdown_text",
    "extract_markdown_units",
    "render_markdown_text",
]
