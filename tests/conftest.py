from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from doc_llm_cleaner.config import load_config

DEFAULT_CONFIG = '''schema = 1
state = ".textedit/state.toml"
exports_dir = ".textedit/exports"
exclude = [".git/**", ".textedit/**"]

[[source]]
type = "markdown"
include = ["README.md", "docs/**/*.md"]

[[source]]
type = "javadoc"
include = ["src/**/*.java"]
'''

SAMPLE_JAVA = '''package com.acme;

/**
 * Класс Foo.
 */
public class Foo {
    /**
     * Поле x.
     */
    private int x;

    /**
     * Метод bar.
     *
     * @param a значение
     * @return строка
     */
    public String bar(int a) {
        return "x";
    }
}
'''


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root

    def write(
        self,
        rel: str,
        content: str | bytes,
        *,
        encoding: str = "utf-8",
        newline: str | None = None,
    ) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding=encoding, newline=newline or "")
        return path

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def read_bytes(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()

    def setup_default(self) -> "Workspace":
        self.write("textedit.toml", DEFAULT_CONFIG)
        self.write("README.md", "# Проект\n\nПривет мир\n")
        self.write("docs/guide.md", "# Руководство\n\nТекст руководства.\n")
        self.write("src/main/java/com/acme/Foo.java", SAMPLE_JAVA)
        return self

    def _git(self, *args: str) -> str:
        res = subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True
        )
        return res.stdout

    def init_git(self, message: str = "init") -> str:
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "user.name", "Test User")
        self._git("add", "-A")
        self._git("commit", "-q", "-m", message)
        return self._git("rev-parse", "HEAD").strip()

    def git(self, *args: str) -> str:
        return self._git(*args)

    def config(self):
        return load_config(self.root / "textedit.toml")


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    ws = Workspace(tmp_path / "ws")
    ws.root.mkdir()
    return ws


@pytest.fixture
def sample_ws(workspace: Workspace) -> Workspace:
    return workspace.setup_default()


def replace_unit_text(bundle_text: str, unit_id: str, new_text: str) -> str:
    """Заменяет содержимое блока юнита, имитируя ответ LLM."""
    lines = bundle_text.split("\n")
    out: list[str] = []
    i = 0
    done = False
    while i < len(lines):
        line = lines[i]
        out.append(line)
        if line.lstrip().startswith("<<<MT-UNIT ") and f'"id":"{unit_id}"' in line:
            j = i + 1
            end_prefix = f"<<<MT-UNIT-END {unit_id}"
            while j < len(lines) and not lines[j].lstrip().startswith(end_prefix):
                j += 1
            assert j < len(lines), f"не найден END для {unit_id}"
            out.extend(new_text.split("\n"))
            out.append(lines[j])
            i = j + 1
            done = True
            continue
        i += 1
    assert done, f"не найден блок {unit_id}"
    return "\n".join(out)


def remove_unit_from_bundle(bundle_text: str, unit_id: str) -> str:
    lines = bundle_text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("<<<MT-UNIT ") and f'"id":"{unit_id}"' in line:
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith(f"<<<MT-UNIT-END {unit_id}"):
                j += 1
            i = j + 1 if j < len(lines) else j
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def unit_by_anchor(payload: dict, file: str, anchor: str) -> dict:
    for u in payload["units"]:
        if u["file"] == file and u["anchor"] == anchor:
            return u
    raise AssertionError(f"юнит не найден: {file} · {anchor!r}")
