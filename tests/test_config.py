from __future__ import annotations

from pathlib import Path

import pytest

from doc_llm_cleaner.config import ConfigError, discover_config, load_config


def test_load_valid_config(tmp_path: Path):
    (tmp_path / "textedit.toml").write_text(
        '''schema = 1
state = "custom/state.toml"
exports_dir = "out"
exclude = ["**/.git/**"]

[[source]]
type = "markdown"
include = ["docs/**/*.md"]
exclude = ["docs/draft/**"]

[[source]]
type = "javadoc"
include = ["src/**/*.java"]
include_private = false
''',
        encoding="utf-8",
    )
    cfg = load_config(tmp_path / "textedit.toml")
    assert cfg.root == tmp_path.resolve()
    assert cfg.state_path == (tmp_path / "custom/state.toml").resolve()
    assert cfg.exports_dir == (tmp_path / "out").resolve()
    assert cfg.exclude == ("**/.git/**",)
    assert len(cfg.sources) == 2
    md = cfg.sources[0]
    assert md.type == "markdown"
    assert md.include == ("docs/**/*.md",)
    assert md.exclude == ("docs/draft/**",)
    assert md.options == {}
    jd = cfg.sources[1]
    assert jd.options == {"include_private": False}


def test_defaults(tmp_path: Path):
    cfg_path = tmp_path / "textedit.toml"
    cfg_path.write_text(
        '[[source]]\ntype = "markdown"\ninclude = ["*.md"]\n', encoding="utf-8"
    )
    cfg = load_config(cfg_path)
    assert cfg.schema == 1
    assert cfg.state_path == (tmp_path / ".textedit/state.toml").resolve()
    assert cfg.exports_dir == (tmp_path / ".textedit/exports").resolve()
    assert cfg.exclude == ()


def test_missing_config():
    with pytest.raises(ConfigError, match="не найден"):
        load_config("/nonexistent/textedit.toml")


def test_bad_schema(tmp_path: Path):
    p = tmp_path / "textedit.toml"
    p.write_text('schema = 2\n[[source]]\ntype = "markdown"\ninclude = ["*.md"]\n')
    with pytest.raises(ConfigError, match="схем"):
        load_config(p)


def test_unknown_source_type(tmp_path: Path):
    p = tmp_path / "textedit.toml"
    p.write_text('[[source]]\ntype = "rst"\ninclude = ["*.rst"]\n')
    with pytest.raises(ConfigError, match="неизвестный тип"):
        load_config(p)


def test_empty_include(tmp_path: Path):
    p = tmp_path / "textedit.toml"
    p.write_text('[[source]]\ntype = "markdown"\ninclude = []\n')
    with pytest.raises(ConfigError, match="include"):
        load_config(p)


def test_no_sources(tmp_path: Path):
    p = tmp_path / "textedit.toml"
    p.write_text("schema = 1\n")
    with pytest.raises(ConfigError, match="source"):
        load_config(p)


def test_docstring_type_and_python_alias(tmp_path: Path):
    p = tmp_path / "textedit.toml"
    p.write_text(
        '[[source]]\ntype = "docstring"\ninclude = ["src/**/*.py"]\n'
        '[[source]]\ntype = "python"\ninclude = ["tools/**/*.py"]\n'
    )
    cfg = load_config(p)
    assert [s.type for s in cfg.sources] == ["docstring", "docstring"]


def test_bad_toml(tmp_path: Path):
    p = tmp_path / "textedit.toml"
    p.write_text("schema = [")
    with pytest.raises(ConfigError, match="TOML"):
        load_config(p)


def test_discover_config_explicit_and_cwd(tmp_path: Path):
    cfg_path = tmp_path / "textedit.toml"
    cfg_path.write_text('[[source]]\ntype = "markdown"\ninclude = ["*.md"]\n')
    assert discover_config(cfg_path) == cfg_path.resolve()
    assert discover_config(None, cwd=tmp_path) == cfg_path.resolve()
    with pytest.raises(ConfigError, match="не найден"):
        discover_config(None, cwd=tmp_path / "sub")
    with pytest.raises(ConfigError):
        discover_config(tmp_path / "nope.toml")
