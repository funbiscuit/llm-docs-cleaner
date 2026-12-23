"""Сопоставление путей с glob-паттернами (поддержка `**`)."""

from __future__ import annotations

import re
from functools import lru_cache


@lru_cache(maxsize=512)
def compile_glob(pattern: str) -> re.Pattern[str]:
    """Переводит glob с `**` в регулярное выражение для путей через `/`."""
    i = 0
    res: list[str] = []
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if pattern[i : i + 2] == "**":
                if pattern[i : i + 3] == "**/":
                    res.append("(?:.*/)?")
                    i += 3
                else:
                    res.append(".*")
                    i += 2
            else:
                res.append("[^/]*")
                i += 1
        elif c == "?":
            res.append("[^/]")
            i += 1
        elif c == "[":
            j = pattern.find("]", i + 1)
            if j == -1:
                res.append(r"\[")
                i += 1
            else:
                stuff = pattern[i + 1 : j]
                if stuff.startswith("!"):
                    stuff = "^" + stuff[1:]
                res.append("[" + stuff + "]")
                i = j + 1
        else:
            res.append(re.escape(c))
            i += 1
    return re.compile("^" + "".join(res) + "$")


def match_glob(path: str, pattern: str) -> bool:
    return bool(compile_glob(pattern).match(path))


def match_any(path: str, patterns: tuple[str, ...] | list[str]) -> bool:
    return any(match_glob(path, p) for p in patterns)


def dir_can_be_pruned(rel_dir: str, patterns: tuple[str, ...] | list[str]) -> bool:
    """Грубая проверка, можно ли не заходить в каталог при обходе.

    Паттерн вида `**/generated/**` отсекает каталог `src/generated`, если
    сматчить его как `src/generated/_` (виртуальный файл внутри).
    """
    probe = rel_dir + "/_"
    return any(match_glob(probe, p) for p in patterns)
