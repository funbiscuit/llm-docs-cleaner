"""Чтение и атомарная запись исходников с сохранением BOM/EOL/прав."""

from __future__ import annotations

import codecs
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .models import SourceError


@dataclass(frozen=True)
class FileEnvelope:
    encoding: str
    has_bom: bool
    eol: str
    final_newline: bool


@dataclass
class SourceFile:
    rel_path: str
    abs_path: Path
    text: str  # нормализованный LF-текст
    envelope: FileEnvelope


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def detect_eol(text: str) -> str:
    crlf = text.count("\r\n")
    lf_total = text.count("\n")
    lone_lf = lf_total - crlf
    return "\r\n" if crlf > 0 and crlf >= lone_lf else "\n"


def read_source(path: Path, rel_path: str) -> SourceFile:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SourceError(f"не удалось прочитать {rel_path}: {exc}") from exc
    has_bom = raw.startswith(codecs.BOM_UTF8)
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceError(f"{rel_path}: не UTF-8 ({exc})") from exc
    eol = detect_eol(decoded)
    normalized = normalize_newlines(decoded)
    final_newline = normalized.endswith("\n")
    return SourceFile(
        rel_path=rel_path,
        abs_path=path,
        text=normalized,
        envelope=FileEnvelope(
            encoding="utf-8",
            has_bom=has_bom,
            eol=eol,
            final_newline=final_newline,
        ),
    )


def render_bytes(normalized_text: str, envelope: FileEnvelope) -> bytes:
    text = normalized_text.replace("\n", envelope.eol) if envelope.eol != "\n" else normalized_text
    data = text.encode(envelope.encoding)
    if envelope.has_bom:
        data = codecs.BOM_UTF8 + data
    return data


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode: int | None = None
    if path.exists():
        try:
            mode = path.stat().st_mode & 0o7777
        except OSError:
            mode = None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_source(sf: SourceFile, normalized_text: str) -> None:
    data = render_bytes(normalized_text, sf.envelope)
    atomic_write_bytes(sf.abs_path, data)
