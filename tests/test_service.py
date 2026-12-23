from __future__ import annotations

import codecs
from pathlib import Path

import pytest

from conftest import (
    SAMPLE_JAVA,
    Workspace,
    remove_unit_from_bundle,
    replace_unit_text,
    unit_by_anchor,
)
from doc_llm_cleaner.models import ServiceError, text_sha256
from doc_llm_cleaner.service import (
    analyze_import,
    apply_import,
    build_diff_chunks,
    build_units_payload,
    create_export,
    get_export_path,
    get_unit_detail,
)
from doc_llm_cleaner.state import load_state


def test_scan_payload_statuses_and_meta(sample_ws: Workspace):
    payload = build_units_payload(sample_ws.config())
    assert payload["root"] == str(sample_ws.root.resolve())
    assert payload["files"] == {"seen": 3, "with_units": 3}
    assert len(payload["units"]) == 5  # README, guide, class, field, method
    assert payload["stale"] == []
    assert all(u["status"] == "new" for u in payload["units"])
    readme = unit_by_anchor(payload, "README.md", "")
    assert readme["text"] == "# Проект\n\nПривет мир"
    assert readme["kind"] == "markdown"
    method = unit_by_anchor(payload, "src/main/java/com/acme/Foo.java", "com.acme.Foo#bar(int)")
    assert method["kind"] == "javadoc"
    assert "@param a значение" in method["text"]
    detail = get_unit_detail(sample_ws.config(), readme["id"])
    assert detail is not None and detail["id"] == readme["id"]
    assert get_unit_detail(sample_ws.config(), "000000000000") is None
    assert payload["git"]["is_repo"] is False
    assert payload["commits"] == []


def test_commit_history_marks_changed_units_and_order(workspace: Workspace):
    ws = workspace.setup_default()
    init_commit = ws.init_git("init")
    cfg = ws.config()
    payload1 = build_units_payload(cfg)
    readme = unit_by_anchor(payload1, "README.md", "")
    method = unit_by_anchor(payload1, "src/main/java/com/acme/Foo.java", "com.acme.Foo#bar(int)")
    assert [c["hash"] for c in payload1["commits"]] == [init_commit]
    assert set(payload1["commits"][0]["changed_unit_ids"]) == {u["id"] for u in payload1["units"]}

    ws.write("README.md", "# Проект\n\nПривет, изменённый мир\n")
    java = ws.read("src/main/java/com/acme/Foo.java")
    ws.write(
        "src/main/java/com/acme/Foo.java",
        java.replace("     * Метод bar.\n", "     * Метод bar изменён.\n"),
    )
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "doc update")
    doc_commit = ws.git("rev-parse", "HEAD").strip()

    java2 = ws.read("src/main/java/com/acme/Foo.java").replace('return "x";', 'return "y";')
    ws.write("src/main/java/com/acme/Foo.java", java2)
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "code only")
    code_commit = ws.git("rev-parse", "HEAD").strip()

    ws.git("checkout", "-q", "-b", "feature")
    ws.write("docs/guide.md", "# Руководство\n\nТекст руководства (ветка).\n")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "feature doc")
    feature_commit = ws.git("rev-parse", "HEAD").strip()
    ws.git("checkout", "-q", "main")

    payload2 = build_units_payload(cfg)
    commits = payload2["commits"]
    assert [c["hash"] for c in commits] == [code_commit, doc_commit, init_commit]
    assert all(c["hash"] != feature_commit for c in commits)
    assert commits[0]["changed_unit_ids"] == []
    assert set(commits[1]["changed_unit_ids"]) == {readme["id"], method["id"]}
    assert commits[1]["subject"] == "doc update"
    assert commits[1]["hash"].startswith(commits[1]["short"])
    assert commits[1]["short"]


def test_export_creates_bundle_and_state(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    ids = [u["id"] for u in payload["units"]]
    res = create_export(cfg, ids)
    assert res.export_id.startswith("E-")
    path = Path(res.path)
    assert path.is_file()
    assert path.parent == cfg.exports_dir.resolve()
    text = path.read_text(encoding="utf-8")
    assert "<<<MT-BUNDLE " in text and "<<<MT-BUNDLE-END>>>" in text
    marker_lines = [line for line in text.split("\n") if line.startswith("<<<MT-UNIT ")]
    end_lines = [line for line in text.split("\n") if line.startswith("<<<MT-UNIT-END ")]
    assert len(marker_lines) == len(ids)
    assert len(end_lines) == len(ids)
    assert "Привет мир" in text
    assert "Метод bar." in text
    assert "@param a значение" in text
    state = load_state(cfg.state_path)
    rec = state.exports[res.export_id]
    assert rec.status == "pending"
    assert set(rec.units) == set(ids)
    assert rec.file == res.filename
    assert get_export_path(cfg, res.export_id) == str(path)
    assert get_export_path(cfg, "../etc/passwd") is None
    assert get_export_path(cfg, "E-20260101-000000-ffff") is None


def test_export_unknown_or_empty_ids(sample_ws: Workspace):
    cfg = sample_ws.config()
    with pytest.raises(ServiceError, match="не выбрано"):
        create_export(cfg, [])
    with pytest.raises(ServiceError, match="неизвестные id"):
        create_export(cfg, ["000000000000"])


def test_full_roundtrip_apply_changes_files_and_state(sample_ws: Workspace):
    commit = sample_ws.init_git()
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    method = unit_by_anchor(payload, "src/main/java/com/acme/Foo.java", "com.acme.Foo#bar(int)")
    field = unit_by_anchor(payload, "src/main/java/com/acme/Foo.java", "com.acme.Foo#x")
    res = create_export(cfg, [readme["id"], method["id"], field["id"]])

    bundle = replace_unit_text(res.bundle_text, readme["id"], "# Проект\n\nПривет, обновлённый мир!")
    new_method_text = "Метод bar (обновлён).\n\n@param a значение\n@return строка"
    bundle = replace_unit_text(bundle, method["id"], new_method_text)

    analysis = analyze_import(cfg, bundle)
    assert analysis.errors == []
    assert analysis.export_id == res.export_id
    assert analysis.export_known is True
    by_id = {u.id: u for u in analysis.units}
    assert by_id[readme["id"]].status == "changed"
    assert by_id[readme["id"]].default_accept is True
    assert "+Привет, обновлённый мир!" in by_id[readme["id"]].diff
    assert by_id[method["id"]].status == "changed"
    assert by_id[field["id"]].status == "unchanged"

    report = apply_import(cfg, bundle)
    assert report.errors == []
    assert report.commit == commit
    assert report.branch == "main"
    assert {a.id for a in report.applied} == {readme["id"], method["id"]}
    assert set(report.files_written) == {"README.md", "src/main/java/com/acme/Foo.java"}
    assert report.state_updated is True

    assert sample_ws.read("README.md") == "# Проект\n\nПривет, обновлённый мир!\n"
    java = sample_ws.read("src/main/java/com/acme/Foo.java")
    assert "     * Метод bar (обновлён).\n" in java
    assert "     * @param a значение\n" in java
    assert "     * @return строка\n" in java
    assert "     * Поле x.\n" in java
    assert " * Класс Foo.\n" in java

    state = load_state(cfg.state_path)
    st = state.units[method["id"]]
    assert st.sha256 == text_sha256(new_method_text)
    assert st.edited_commit == commit
    assert st.branch == "main"
    assert st.dirty is False
    assert len(st.history) == 1
    hist = st.history[0]
    assert hist.prev_sha256 == method["sha256"]
    assert hist.export_id == res.export_id
    assert hist.commit == commit
    assert state.exports[res.export_id].status == "imported"
    assert state.exports[res.export_id].imported_at

    payload2 = build_units_payload(cfg)
    by_id2 = {u["id"]: u for u in payload2["units"]}
    assert by_id2[readme["id"]]["status"] == "edited"
    assert by_id2[method["id"]]["status"] == "edited"
    assert by_id2[method["id"]]["edited_commit"] == commit
    assert by_id2[field["id"]]["status"] == "new"


def test_unchanged_import_is_noop(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    ids = [u["id"] for u in payload["units"]]
    res = create_export(cfg, ids)
    analysis = analyze_import(cfg, res.bundle_text)
    assert all(u.status == "unchanged" for u in analysis.units)
    before_readme = sample_ws.read("README.md")
    before_java = sample_ws.read("src/main/java/com/acme/Foo.java")
    report = apply_import(cfg, res.bundle_text)
    assert report.applied == []
    assert report.files_written == []
    assert report.state_updated is False
    assert sample_ws.read("README.md") == before_readme
    assert sample_ws.read("src/main/java/com/acme/Foo.java") == before_java
    state = load_state(cfg.state_path)
    assert state.units == {}
    assert state.exports[res.export_id].status == "pending"


def test_second_import_of_applied_bundle_is_idempotent(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    res = create_export(cfg, [readme["id"]])
    bundle = replace_unit_text(res.bundle_text, readme["id"], "# Новый заголовок\n\nТекст")
    report1 = apply_import(cfg, bundle)
    assert len(report1.applied) == 1
    state1 = load_state(cfg.state_path)
    assert len(state1.units[readme["id"]].history) == 1

    analysis2 = analyze_import(cfg, bundle)
    assert analysis2.units[0].status == "unchanged"
    report2 = apply_import(cfg, bundle)
    assert report2.applied == []
    state2 = load_state(cfg.state_path)
    assert len(state2.units[readme["id"]].history) == 1
    assert sample_ws.read("README.md") == "# Новый заголовок\n\nТекст\n"


def test_conflict_when_file_changed_after_export(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    guide = unit_by_anchor(payload, "docs/guide.md", "")
    res = create_export(cfg, [readme["id"], guide["id"]])

    # файл изменили вручную после экспорта
    sample_ws.write("README.md", "# Проект\n\nРучная правка\n")

    bundle = replace_unit_text(res.bundle_text, readme["id"], "# Проект\n\nИз ответа LLM")
    bundle = replace_unit_text(bundle, guide["id"], "# Руководство\n\nИз ответа LLM")
    analysis = analyze_import(cfg, bundle)
    by_id = {u.id: u for u in analysis.units}
    assert by_id[readme["id"]].status == "conflict"
    assert "изменился после экспорта" in by_id[readme["id"]].message
    assert by_id[readme["id"]].default_accept is False
    assert by_id[guide["id"]].status == "changed"

    report = apply_import(cfg, bundle)
    assert [a.id for a in report.applied] == [guide["id"]]
    assert any(s.id == readme["id"] and s.status == "conflict" for s in report.skipped)
    assert sample_ws.read("README.md") == "# Проект\n\nРучная правка\n"
    assert sample_ws.read("docs/guide.md") == "# Руководство\n\nИз ответа LLM\n"


def test_missing_and_invalid_units(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    method = unit_by_anchor(payload, "src/main/java/com/acme/Foo.java", "com.acme.Foo#bar(int)")
    res = create_export(cfg, [readme["id"], method["id"]])

    # README пропал из ответа, javadoc сломан */
    bundle = remove_unit_from_bundle(res.bundle_text, readme["id"])
    bundle = replace_unit_text(bundle, method["id"], "Текст с */ внутри")
    analysis = analyze_import(cfg, bundle)
    assert analysis.missing_ids == [readme["id"]]
    invalid = [u for u in analysis.units if u.id == method["id"]][0]
    assert invalid.status == "invalid"
    assert "*/" in invalid.message
    report = apply_import(cfg, bundle)
    assert report.applied == []
    assert sample_ws.read("src/main/java/com/acme/Foo.java") == SAMPLE_JAVA

    # пустой javadoc тоже отклоняется
    empty_bundle = replace_unit_text(res.bundle_text, method["id"], "   \n\t ")
    analysis_empty = analyze_import(cfg, empty_bundle)
    empty_res = [u for u in analysis_empty.units if u.id == method["id"]][0]
    assert empty_res.status == "invalid"
    assert "пуст" in empty_res.message


def test_accept_only_selected_ids(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    guide = unit_by_anchor(payload, "docs/guide.md", "")
    res = create_export(cfg, [readme["id"], guide["id"]])
    bundle = replace_unit_text(res.bundle_text, readme["id"], "Новый README")
    bundle = replace_unit_text(bundle, guide["id"], "Новое руководство")
    report = apply_import(cfg, bundle, accept_ids=[readme["id"]])
    assert [a.id for a in report.applied] == [readme["id"]]
    assert sample_ws.read("README.md") == "Новый README\n"
    assert sample_ws.read("docs/guide.md") == "# Руководство\n\nТекст руководства.\n"
    state = load_state(cfg.state_path)
    assert set(state.units) == {readme["id"]}
    assert state.exports[res.export_id].status == "imported"


def test_unknown_and_mismatch_units(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    res = create_export(cfg, [readme["id"]])
    pack = res.bundle_text

    # неизвестный id
    unknown_id = "f" * 12
    bad = pack.replace(f'"id":"{readme["id"]}"', f'"id":"{unknown_id}"').replace(
        f"<<<MT-UNIT-END {readme['id']}>>>", f"<<<MT-UNIT-END {unknown_id}>>>"
    )
    analysis = analyze_import(cfg, bad)
    assert analysis.units[0].status == "unknown"
    report = apply_import(cfg, bad)
    assert report.applied == [] and report.skipped[0].status == "unknown"

    # несовпадение метаданных
    mismatch = pack.replace('"file":"README.md"', '"file":"docs/guide.md"')
    analysis2 = analyze_import(cfg, mismatch)
    assert analysis2.units[0].status == "mismatch"


def test_dirty_flag_true_when_file_had_uncommitted_changes(sample_ws: Workspace):
    sample_ws.init_git()
    # меняем код вне javadoc, не коммитим
    java_path = sample_ws.root / "src/main/java/com/acme/Foo.java"
    java_path.write_text(SAMPLE_JAVA.replace('return "x";', 'return "y";'), encoding="utf-8")
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    method = unit_by_anchor(payload, "src/main/java/com/acme/Foo.java", "com.acme.Foo#bar(int)")
    res = create_export(cfg, [method["id"]])
    bundle = replace_unit_text(res.bundle_text, method["id"], "Новый текст метода.")
    report = apply_import(cfg, bundle)
    assert len(report.applied) == 1
    assert report.applied[0].dirty is True
    state = load_state(cfg.state_path)
    st = state.units[method["id"]]
    assert st.dirty is True
    assert st.edited_commit == sample_ws.git("rev-parse", "HEAD").strip()


def test_apply_in_non_git_workspace(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    res = create_export(cfg, [readme["id"]])
    bundle = replace_unit_text(res.bundle_text, readme["id"], "Текст без git")
    report = apply_import(cfg, bundle)
    assert len(report.applied) == 1
    assert report.commit is None
    assert report.branch is None
    state = load_state(cfg.state_path)
    st = state.units[readme["id"]]
    assert st.edited_commit is None
    assert st.branch is None
    assert st.dirty is False


def test_markdown_crlf_bom_preserved(workspace: Workspace):
    workspace.write("textedit.toml", '''schema = 1
exclude = [".git/**", ".textedit/**"]

[[source]]
type = "markdown"
include = ["README.md"]
''')
    raw = codecs.BOM_UTF8 + "# Заголовок\r\n\r\nСтарый текст\r\n".encode("utf-8")
    workspace.write("README.md", raw)
    cfg = workspace.config()
    payload = build_units_payload(cfg)
    unit = payload["units"][0]
    assert unit["text"] == "# Заголовок\n\nСтарый текст"
    res = create_export(cfg, [unit["id"]])
    bundle = replace_unit_text(res.bundle_text, unit["id"], "# Заголовок\n\nНовый текст")
    report = apply_import(cfg, bundle)
    assert len(report.applied) == 1
    assert workspace.read_bytes("README.md") == codecs.BOM_UTF8 + "# Заголовок\r\n\r\nНовый текст\r\n".encode("utf-8")
    # повторный скан видит отредактированный юнит
    payload2 = build_units_payload(cfg)
    assert payload2["units"][0]["status"] == "edited"
    assert payload2["units"][0]["text"] == "# Заголовок\n\nНовый текст"


def test_markdown_without_final_newline_preserved(workspace: Workspace):
    workspace.write("textedit.toml", '''schema = 1
[[source]]
type = "markdown"
include = ["README.md"]
''')
    workspace.write("README.md", "строка 1\nстрока 2")
    cfg = workspace.config()
    unit = build_units_payload(cfg)["units"][0]
    assert unit["text"] == "строка 1\nстрока 2"
    res = create_export(cfg, [unit["id"]])
    bundle = replace_unit_text(res.bundle_text, unit["id"], "строка 1\nстрока 2 изменена")
    report = apply_import(cfg, bundle)
    assert len(report.applied) == 1
    assert workspace.read_bytes("README.md") == "строка 1\nстрока 2 изменена".encode("utf-8")


def test_javadoc_minimal_diff_in_file(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    method = unit_by_anchor(payload, "src/main/java/com/acme/Foo.java", "com.acme.Foo#bar(int)")
    res = create_export(cfg, [method["id"]])
    new_text = "Метод bar.\n\n@param a новое описание\n@return строка"
    bundle = replace_unit_text(res.bundle_text, method["id"], new_text)
    report = apply_import(cfg, bundle)
    assert len(report.applied) == 1
    java = sample_ws.read("src/main/java/com/acme/Foo.java")
    # неизменившиеся строки javadoc остались как были
    assert "     * Метод bar.\n" in java
    assert "     * @param a новое описание\n" in java
    assert "     * @return строка\n" in java
    # код вне блока не тронут
    assert '        return "x";' in java
    assert java.count(" * Класс Foo.") == 1


def test_build_diff_chunks_structure():
    chunks = build_diff_chunks("один\nдва\nтри\nчетыре", "один\nДВА\nтри\nчетыре\nпять")
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk["header"].startswith("@@ -1,")
    kinds = [line["kind"] for line in chunk["lines"]]
    assert "del" in kinds and "add" in kinds and "equal" in kinds
    add_lines = [line for line in chunk["lines"] if line["kind"] == "add"]
    assert [(line["new_line"], line["text"]) for line in add_lines] == [
        (2, "ДВА"),
        (5, "пять"),
    ]
    del_lines = [line for line in chunk["lines"] if line["kind"] == "del"]
    assert [(line["old_line"], line["text"]) for line in del_lines] == [(2, "два")]
    equal_lines = [line for line in chunk["lines"] if line["kind"] == "equal"]
    assert equal_lines[0]["old_line"] == 1 and equal_lines[0]["new_line"] == 1
    assert build_diff_chunks("то же", "то же") == []


def test_analysis_contains_diff_chunks(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    guide = unit_by_anchor(payload, "docs/guide.md", "")
    res = create_export(cfg, [readme["id"], guide["id"]])
    bundle = replace_unit_text(res.bundle_text, readme["id"], "# Проект\n\nНовый текст")
    analysis = analyze_import(cfg, bundle)
    by_id = {u.id: u for u in analysis.units}
    chunks = by_id[readme["id"]].diff_chunks
    assert chunks
    assert any(line["kind"] == "add" and "Новый текст" in line["text"] for c in chunks for line in c["lines"])
    assert by_id[guide["id"]].diff_chunks == []
    # в JSON-представлении чанки тоже есть
    data = analysis.to_dict()
    unit_data = [u for u in data["units"] if u["id"] == readme["id"]][0]
    assert unit_data["diff_chunks"]


def test_stale_state_entry_shown_in_payload(sample_ws: Workspace):
    cfg = sample_ws.config()
    payload = build_units_payload(cfg)
    readme = unit_by_anchor(payload, "README.md", "")
    res = create_export(cfg, [readme["id"]])
    bundle = replace_unit_text(res.bundle_text, readme["id"], "Обновлено")
    apply_import(cfg, bundle)
    (sample_ws.root / "README.md").unlink()
    payload2 = build_units_payload(cfg)
    assert all(u["id"] != readme["id"] for u in payload2["units"])
    assert len(payload2["stale"]) == 1
    stale = payload2["stale"][0]
    assert stale["id"] == readme["id"]
    assert stale["status"] == "stale"
    assert stale["file"] == "README.md"
