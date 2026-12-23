from __future__ import annotations

from conftest import Workspace, replace_unit_text, unit_by_anchor
from doc_llm_cleaner.service import analyze_import, apply_import, build_units_payload, create_export
from doc_llm_cleaner.state import load_state

PY_CONFIG = '''schema = 1
state = ".textedit/state.toml"
exports_dir = ".textedit/exports"
exclude = [".git/**", ".textedit/**"]

[[source]]
type = "docstring"
include = ["src/**/*.py"]
'''

SAMPLE_PY = '''"""Модуль утилит."""

VALUE = 1


class Worker:
    """Работник."""

    def run(self, task):
        """Запускает задачу.

        Args:
            task: задача
        """
        return task


def helper():
    """Вспомогательная функция."""
    return 42
'''


def make_py_ws(workspace: Workspace) -> Workspace:
    workspace.write("textedit.toml", PY_CONFIG)
    workspace.write("src/pkg/worker.py", SAMPLE_PY)
    return workspace


def test_docstring_scan_payload(workspace: Workspace):
    ws = make_py_ws(workspace)
    payload = build_units_payload(ws.config())
    anchors = [(u["anchor"], u["kind"], u["file"]) for u in payload["units"]]
    assert anchors == [
        ("<module>", "docstring", "src/pkg/worker.py"),
        ("Worker", "docstring", "src/pkg/worker.py"),
        ("Worker.run", "docstring", "src/pkg/worker.py"),
        ("helper", "docstring", "src/pkg/worker.py"),
    ]
    run = unit_by_anchor(payload, "src/pkg/worker.py", "Worker.run")
    assert run["text"] == "Запускает задачу.\n\nArgs:\n    task: задача"


def test_python_alias_in_config(workspace: Workspace):
    workspace.write(
        "textedit.toml",
        'schema = 1\n[[source]]\ntype = "python"\ninclude = ["src/**/*.py"]\n',
    )
    workspace.write("src/a.py", '"""Модуль."""\n')
    cfg = workspace.config()
    assert cfg.sources[0].type == "docstring"
    payload = build_units_payload(cfg)
    assert [u["anchor"] for u in payload["units"]] == ["<module>"]


def test_docstring_export_analyze_apply(workspace: Workspace):
    ws = make_py_ws(workspace)
    commit = ws.init_git()
    cfg = ws.config()
    payload = build_units_payload(cfg)
    run = unit_by_anchor(payload, "src/pkg/worker.py", "Worker.run")
    mod = unit_by_anchor(payload, "src/pkg/worker.py", "<module>")
    res = create_export(cfg, [mod["id"], run["id"]])

    bundle = replace_unit_text(res.bundle_text, mod["id"], "Модуль утилит (обновлён).")
    new_run = "Запускает задачу.\n\nArgs:\n    task: новая задача\n\nReturns:\n    результат"
    bundle = replace_unit_text(bundle, run["id"], new_run)

    analysis = analyze_import(cfg, bundle)
    assert analysis.errors == []
    by_id = {u.id: u for u in analysis.units}
    assert by_id[run["id"]].status == "changed"
    assert by_id[run["id"]].diff_chunks
    assert any(line["kind"] == "add" for chunk in by_id[run["id"]].diff_chunks for line in chunk["lines"])
    assert by_id[mod["id"]].status == "changed"

    report = apply_import(cfg, bundle)
    assert report.errors == []
    assert {a.id for a in report.applied} == {mod["id"], run["id"]}
    assert report.commit == commit

    text = ws.read("src/pkg/worker.py")
    assert '"""Модуль утилит (обновлён)."""' in text
    assert '        """Запускает задачу.\n' in text
    assert "            task: новая задача\n" in text
    assert "        Returns:\n" in text
    assert "            результат\n" in text
    # неизменённые строки и код на месте
    assert "        Args:\n" in text
    assert 'class Worker:\n    """Работник."""' in text
    assert "def helper():\n    \"\"\"Вспомогательная функция.\"\"\"" in text

    # файл остаётся валидным Python и повторный скан видит статус edited
    compile(text, "worker.py", "exec")
    payload2 = build_units_payload(cfg)
    statuses = {u["id"]: u["status"] for u in payload2["units"]}
    assert statuses[run["id"]] == "edited"
    assert statuses[mod["id"]] == "edited"
    state = load_state(cfg.state_path)
    assert state.units[run["id"]].sha256 != run["sha256"]
    assert len(state.units[run["id"]].history) == 1
    assert state.units[run["id"]].edited_commit == commit


def test_docstring_invalid_quote_rejected(workspace: Workspace):
    ws = make_py_ws(workspace)
    cfg = ws.config()
    payload = build_units_payload(cfg)
    helper = unit_by_anchor(payload, "src/pkg/worker.py", "helper")
    res = create_export(cfg, [helper["id"]])
    bundle = replace_unit_text(res.bundle_text, helper["id"], 'Текст с """ внутри')
    analysis = analyze_import(cfg, bundle)
    unit = analysis.units[0]
    assert unit.status == "invalid"
    assert '"""' in unit.message
    report = apply_import(cfg, bundle)
    assert report.applied == []
    assert ws.read("src/pkg/worker.py") == SAMPLE_PY


def test_docstring_crlf_preserved(workspace: Workspace):
    workspace.write("textedit.toml", PY_CONFIG)
    raw = 'def f():\r\n    """Старый текст."""\r\n    pass\r\n'.encode("utf-8")
    workspace.write("src/a.py", raw)
    cfg = workspace.config()
    unit = build_units_payload(cfg)["units"][0]
    assert unit["anchor"] == "f"
    res = create_export(cfg, [unit["id"]])
    bundle = replace_unit_text(res.bundle_text, unit["id"], "Новый текст.")
    report = apply_import(cfg, bundle)
    assert len(report.applied) == 1
    assert workspace.read_bytes("src/a.py") == 'def f():\r\n    """Новый текст."""\r\n    pass\r\n'.encode("utf-8")


def test_python_syntax_error_is_warning(workspace: Workspace):
    workspace.write("textedit.toml", PY_CONFIG)
    workspace.write("src/bad.py", "def f(:\n    pass\n")
    payload = build_units_payload(workspace.config())
    assert payload["units"] == []
    assert any("bad.py" in w and "синтаксис" in w for w in payload["warnings"])
