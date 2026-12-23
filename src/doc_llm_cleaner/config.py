"""Конфиг textedit.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import ConfigError

DEFAULT_CONFIG_NAME = "textedit.toml"
KNOWN_SOURCE_TYPES = ("markdown", "javadoc", "docstring")
SOURCE_TYPE_ALIASES = {"python": "docstring"}


@dataclass
class SourceRule:
    type: str
    include: tuple[str, ...]
    exclude: tuple[str, ...] = ()
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class Config:
    path: Path
    root: Path
    schema: int
    state_path: Path
    exports_dir: Path
    exclude: tuple[str, ...]
    sources: tuple[SourceRule, ...]


def _resolve(root: Path, value: Any, field_name: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"поле {field_name!r} должно быть непустой строкой")
    p = Path(value)
    return (p if p.is_absolute() else root / p).resolve()


def _str_list(value: Any, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise ConfigError(f"поле {field_name!r} должно быть списком непустых строк")
    return tuple(value)


def load_config(path: str | Path) -> Config:
    config_path = Path(path).expanduser().resolve()
    if not config_path.is_file():
        raise ConfigError(f"конфиг не найден: {config_path}")
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"не удалось прочитать {config_path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"ошибка TOML в {config_path}: {exc}") from exc

    schema = data.get("schema", 1)
    if schema != 1:
        raise ConfigError(f"неподдерживаемая версия схемы конфига: {schema!r}")

    root = config_path.parent
    state_path = _resolve(root, data.get("state", ".textedit/state.toml"), "state")
    exports_dir = _resolve(root, data.get("exports_dir", ".textedit/exports"), "exports_dir")
    exclude = _str_list(data.get("exclude", []), "exclude")

    raw_sources = data.get("source", [])
    if not isinstance(raw_sources, list):
        raise ConfigError("секции [[source]] должны задаваться списком таблиц")
    sources: list[SourceRule] = []
    for idx, raw in enumerate(raw_sources, start=1):
        if not isinstance(raw, dict):
            raise ConfigError(f"[[source]] #{idx}: ожидалась таблица")
        raw_type = raw.get("type")
        src_type = SOURCE_TYPE_ALIASES.get(raw_type, raw_type)
        if src_type not in KNOWN_SOURCE_TYPES:
            raise ConfigError(
                f"[[source]] #{idx}: неизвестный тип {raw_type!r}, "
                f"доступны: {', '.join(KNOWN_SOURCE_TYPES)}"
            )
        include = _str_list(raw.get("include"), f"source #{idx}.include")
        if not include:
            raise ConfigError(f"[[source]] #{idx}: поле include не может быть пустым")
        exclude_rule = _str_list(raw.get("exclude", []), f"source #{idx}.exclude")
        options = {
            k: v for k, v in raw.items() if k not in ("type", "include", "exclude")
        }
        sources.append(
            SourceRule(type=src_type, include=include, exclude=exclude_rule, options=options)
        )
    if not sources:
        raise ConfigError("в конфиге нет ни одного правила [[source]]")

    return Config(
        path=config_path,
        root=root,
        schema=schema,
        state_path=state_path,
        exports_dir=exports_dir,
        exclude=exclude,
        sources=tuple(sources),
    )


def discover_config(explicit: str | Path | None = None, cwd: Path | None = None) -> Path:
    if explicit is not None:
        p = Path(explicit).expanduser().resolve()
        if not p.is_file():
            raise ConfigError(f"конфиг не найден: {p}")
        return p
    base = (cwd or Path.cwd()).resolve()
    cand = base / DEFAULT_CONFIG_NAME
    if not cand.is_file():
        raise ConfigError(
            f"не найден {DEFAULT_CONFIG_NAME} в {base}; укажите путь через --config"
        )
    return cand
