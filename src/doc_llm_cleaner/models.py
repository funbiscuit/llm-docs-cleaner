"""Общие модели: ошибки, единица текста, хеши."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


class AppError(Exception):
    """Базовая ошибка утилиты, пригодная для показа пользователю."""


class ConfigError(AppError):
    pass


class StateError(AppError):
    pass


class SourceError(AppError):
    pass


class ServiceError(AppError):
    pass


def make_unit_id(kind: str, file: str, anchor: str) -> str:
    raw = f"{kind}\0{file}\0{anchor}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:12]


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class JavadocLayout:
    """Всё, что нужно, чтобы собрать javadoc-блок обратно в файл."""

    indent: str
    single_line: bool
    logical_lines: tuple[str, ...]
    raw_by_logical: tuple[str | None, ...]
    opener_raw: str | None = None
    closer_raw: str | None = None


@dataclass(frozen=True)
class DocstringLayout:
    """Всё, что нужно, чтобы собрать Python-docstring обратно в файл."""

    indent: str
    prefix: str
    quote: str
    single_line: bool
    first_on_opener: bool
    logical_lines: tuple[str, ...]
    raw_by_logical: tuple[str | None, ...]
    opener_raw: str | None = None
    closer_raw: str | None = None


@dataclass(frozen=True)
class Unit:
    id: str
    file: str
    kind: str
    anchor: str
    text: str
    start_line: int  # 0-based, включительно
    end_line: int  # 0-based, включительно
    layout: JavadocLayout | DocstringLayout | None = None

    @property
    def sha256(self) -> str:
        return text_sha256(self.text)

    @property
    def size(self) -> int:
        return len(self.text)


@dataclass
class ScanResult:
    units: list[Unit] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files_seen: int = 0
    files_with_units: int = 0
