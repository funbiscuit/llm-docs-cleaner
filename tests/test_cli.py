from __future__ import annotations

from pathlib import Path

from conftest import Workspace, replace_unit_text, unit_by_anchor
from doc_llm_cleaner.cli import main
from doc_llm_cleaner.service import build_units_payload
from doc_llm_cleaner.state import load_state


def test_cli_scan(sample_ws: Workspace, capsys):
    rc = main(["scan", "-c", str(sample_ws.root / "textedit.toml")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Найдено файлов: 3" in out
    assert "юнитов: 5" in out
    assert "новый" in out
    assert "README.md" in out
    assert "com.acme.Foo#bar(int)" in out


def test_cli_scan_missing_config(tmp_path: Path, capsys):
    rc = main(["scan", "-c", str(tmp_path / "nope.toml")])
    err = capsys.readouterr().err
    assert rc == 1
    assert "Ошибка" in err


def test_cli_export_and_import_apply(sample_ws: Workspace, tmp_path: Path, capsys):
    cfg_path = sample_ws.root / "textedit.toml"
    out_bundle = tmp_path / "bundle.md"
    rc = main(["export", "--all", "-c", str(cfg_path), "-o", str(out_bundle)])
    out = capsys.readouterr().out
    assert rc == 0
    assert out_bundle.is_file()
    assert "Экспортировано юнитов: 5" in out
    assert "Пакет:" in out

    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    edited = replace_unit_text(out_bundle.read_text(encoding="utf-8"), readme["id"], "Новый README")
    out_bundle.write_text(edited, encoding="utf-8")

    # без --apply ничего не меняется
    rc = main(["import", str(out_bundle), "-c", str(cfg_path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "изменён" in out
    assert "Чтобы применить изменения" in out
    assert sample_ws.read("README.md") == "# Проект\n\nПривет мир\n"

    rc = main(["import", str(out_bundle), "-c", str(cfg_path), "--apply"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Применено:" in out
    assert "Изменений не применено" not in out
    assert sample_ws.read("README.md") == "Новый README\n"
    state = load_state(cfg.state_path)
    assert len(state.units) == 1
    assert readme["id"] in state.units


def test_cli_export_requires_ids(sample_ws: Workspace, capsys):
    rc = main(["export", "-c", str(sample_ws.root / "textedit.toml")])
    assert rc == 2
    assert "Укажите id" in capsys.readouterr().err


def test_cli_export_specific_ids_and_import_accept(sample_ws: Workspace, tmp_path: Path, capsys):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    guide = unit_by_anchor(payload, "docs/guide.md", "")
    bundle_path = tmp_path / "b.md"
    rc = main(
        ["export", readme["id"], guide["id"], "-c", str(sample_ws.root / "textedit.toml"), "-o", str(bundle_path)]
    )
    capsys.readouterr()
    assert rc == 0
    text = replace_unit_text(bundle_path.read_text(encoding="utf-8"), readme["id"], "README из CLI")
    text = replace_unit_text(text, guide["id"], "Guide из CLI")
    bundle_path.write_text(text, encoding="utf-8")
    rc = main(
        [
            "import",
            str(bundle_path),
            "-c",
            str(sample_ws.root / "textedit.toml"),
            "--apply",
            "--accept",
            readme["id"],
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "Применено:" in out
    assert sample_ws.read("README.md") == "README из CLI\n"
    assert sample_ws.read("docs/guide.md") == "# Руководство\n\nТекст руководства.\n"


def test_cli_import_missing_bundle(sample_ws: Workspace, capsys):
    rc = main(["import", "/nonexistent/x.md", "-c", str(sample_ws.root / "textedit.toml")])
    assert rc == 2
    assert "не найден" in capsys.readouterr().err


def test_cli_import_reports_parse_errors(sample_ws: Workspace, tmp_path: Path, capsys):
    bad = tmp_path / "bad.md"
    bad.write_text('<<<MT-UNIT {"id":"aaaaaaaaaaaa","kind":"markdown","file":"a.md","anchor":""}>>>\nбез конца\n')
    rc = main(["import", str(bad), "-c", str(sample_ws.root / "textedit.toml")])
    captured = capsys.readouterr()
    assert rc == 0
    assert "Ошибка разбора" in captured.err
