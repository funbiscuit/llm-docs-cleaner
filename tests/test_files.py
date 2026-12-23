from __future__ import annotations

import codecs
import os
from pathlib import Path

import pytest

from doc_llm_cleaner.files import (
    FileEnvelope,
    atomic_write_bytes,
    detect_eol,
    normalize_newlines,
    read_source,
    render_bytes,
    write_source,
)
from doc_llm_cleaner.models import SourceError


def test_detect_eol():
    assert detect_eol("a\nb\n") == "\n"
    assert detect_eol("a\r\nb\r\n") == "\r\n"
    assert detect_eol("a\r\nb\nc\r\n") == "\r\n"
    assert detect_eol("просто текст") == "\n"


def test_normalize_newlines():
    assert normalize_newlines("a\r\nb\rc\n") == "a\nb\nc\n"


def test_read_source_lf(tmp_path: Path):
    p = tmp_path / "a.md"
    p.write_text("Привет\nмир\n", encoding="utf-8")
    sf = read_source(p, "a.md")
    assert sf.text == "Привет\nмир\n"
    assert sf.envelope == FileEnvelope("utf-8", False, "\n", True)


def test_read_source_crlf_bom_no_final(tmp_path: Path):
    raw = codecs.BOM_UTF8 + "Привет\r\nмир".encode("utf-8")
    p = tmp_path / "a.md"
    p.write_bytes(raw)
    sf = read_source(p, "a.md")
    assert sf.envelope.has_bom is True
    assert sf.envelope.eol == "\r\n"
    assert sf.envelope.final_newline is False
    assert sf.text == "Привет\nмир"
    assert render_bytes(sf.text, sf.envelope) == raw


def test_read_source_invalid_utf8(tmp_path: Path):
    p = tmp_path / "bad.java"
    p.write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(SourceError, match="не UTF-8"):
        read_source(p, "bad.java")


def test_write_source_preserves_bom_eol_and_content(tmp_path: Path):
    p = tmp_path / "docs" / "a.md"
    raw = codecs.BOM_UTF8 + "старое\r\nсодержимое\r\n".encode("utf-8")
    p.parent.mkdir(parents=True)
    p.write_bytes(raw)
    os.chmod(p, 0o640)
    sf = read_source(p, "docs/a.md")
    write_source(sf, "новое\nсодержимое\n")
    assert p.read_bytes() == codecs.BOM_UTF8 + "новое\r\nсодержимое\r\n".encode("utf-8")
    assert (p.stat().st_mode & 0o777) == 0o640


def test_atomic_write_bytes_replaces(tmp_path: Path):
    p = tmp_path / "x.txt"
    p.write_bytes(b"old")
    atomic_write_bytes(p, b"new")
    assert p.read_bytes() == b"new"
    assert not [x for x in tmp_path.iterdir() if x.name.endswith(".tmp")]
