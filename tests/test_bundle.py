from __future__ import annotations

import codecs
import json

import pytest

from doc_llm_cleaner.bundle import (
    decode_bundle_bytes,
    escape_content_line,
    parse_bundle,
    render_bundle,
    unescape_content_line,
)
from doc_llm_cleaner.models import ServiceError, Unit, make_unit_id


def make_unit(kind: str, file: str, anchor: str, text: str) -> Unit:
    return Unit(
        id=make_unit_id(kind, file, anchor),
        file=file,
        kind=kind,
        anchor=anchor,
        text=text,
        start_line=0,
        end_line=3,
    )


def test_escape_unescape_roundtrip():
    cases = [
        "обычная строка",
        "<<<MT-UNIT {\"id\":\"aaaaaaaaaaaa\"}>>>",
        "  <<<MT-UNIT-END aaaaaaaaaaaa>>>",
        "\t<<<MT-BUNDLE {}>>>",
        r"\<<<MT-что-то",
        r"\\<<<MT-что-то",
        "  \\<<<MT-END",
        "просто \\ обратный слэш",
        " <<<MT- но не маркер?",
    ]
    for line in cases:
        escaped = escape_content_line(line)
        assert unescape_content_line(escaped) == line
        if line.lstrip(" \t").startswith("<<<MT-") or "<<<MT-" in line:
            assert escaped != line or line.startswith(" ")


def test_render_parse_roundtrip_with_tricky_content():
    md_text = (
        "# Заголовок\n\n"
        "<<<MT-UNIT {\"id\":\"aaaaaaaaaaaa\"}>>>\n"
        "  <<<MT-UNIT-END aaaaaaaaaaaa>>>\n"
        "\\<<<MT-BUNDLE {}\n"
        "Обычный текст с ``` и --- и эмодзи 🙂"
    )
    jd_text = "Возвращает значение.\n\n@param x параметр"
    empty_md = ""
    units = [
        make_unit("markdown", "docs/a.md", "", md_text),
        make_unit("javadoc", "src/A.java", "A#m(int)", jd_text),
        make_unit("markdown", "docs/empty.md", "", empty_md),
    ]
    bundle = render_bundle(
        units,
        export_id="E-20261223-150405-a1b2",
        created_at="2026-12-23T15:04:05+03:00",
        commit="9" * 40,
    )
    parsed = parse_bundle(bundle)
    assert parsed.errors == []
    assert parsed.warnings == []
    assert parsed.header is not None
    assert parsed.header.export_id == "E-20261223-150405-a1b2"
    assert parsed.header.created_at == "2026-12-23T15:04:05+03:00"
    assert parsed.header.commit == "9" * 40
    assert parsed.header.units_count == 3
    assert [(u.id, u.kind, u.file, u.anchor, u.text) for u in parsed.units] == [
        (u.id, u.kind, u.file, u.anchor, u.text) for u in units
    ]


def test_parse_ignores_noise_and_code_fence():
    unit = make_unit("markdown", "a.md", "", "Текст")
    bundle = render_bundle(units=[unit], export_id="E-20261223-150405-a1b2", created_at="2026-12-23T15:04:05+03:00", commit=None)
    noisy = (
        "Вот исправленный файл:\n\n```markdown\n"
        + bundle
        + "```\n\nЕсли нужно что-то ещё — обращайтесь."
    )
    parsed = parse_bundle(noisy)
    assert parsed.errors == []
    assert len(parsed.units) == 1
    assert parsed.units[0].text == "Текст"
    assert parsed.header.commit is None


def test_parse_without_header_and_with_indented_markers():
    uid = "a" * 12
    text = (
        "  <<<MT-UNIT {\"id\":\"%s\",\"kind\":\"markdown\",\"file\":\"a.md\",\"anchor\":\"\"}>>>\n"
        "привет\n"
        "  <<<MT-UNIT-END %s>>>\n" % (uid, uid)
    )
    parsed = parse_bundle(text)
    assert parsed.errors == []
    assert parsed.header is None
    assert len(parsed.units) == 1
    assert parsed.units[0].text == "привет"


def test_parse_missing_end():
    uid = "a" * 12
    text = "<<<MT-UNIT %s>>>\nтекст\n" % json.dumps(
        {"id": uid, "kind": "markdown", "file": "a.md", "anchor": ""}, separators=(",", ":")
    )
    parsed = parse_bundle(text)
    assert parsed.units == []
    assert any("MT-UNIT-END" in e for e in parsed.errors)


def test_parse_mismatched_end_id():
    uid1 = "a" * 12
    uid2 = "b" * 12
    text = (
        "<<<MT-UNIT %s>>>\nтекст\n<<<MT-UNIT-END %s>>>\n"
        % (
            json.dumps({"id": uid1, "kind": "markdown", "file": "a.md", "anchor": ""}, separators=(",", ":")),
            uid2,
        )
    )
    parsed = parse_bundle(text)
    assert parsed.units == []
    assert any("не совпадает" in e for e in parsed.errors)


def test_parse_duplicate_id_keeps_first():
    uid = "a" * 12
    meta = json.dumps({"id": uid, "kind": "markdown", "file": "a.md", "anchor": ""}, separators=(",", ":"))
    text = (
        f"<<<MT-UNIT {meta}>>>\nпервый\n<<<MT-UNIT-END {uid}>>>\n"
        f"<<<MT-UNIT {meta}>>>\nвторой\n<<<MT-UNIT-END {uid}>>>\n"
    )
    parsed = parse_bundle(text)
    assert [u.text for u in parsed.units] == ["первый"]
    assert any("дублирующийся id" in e for e in parsed.errors)


def test_parse_invalid_start_json_and_recovery():
    uid = "a" * 12
    good_meta = json.dumps({"id": uid, "kind": "markdown", "file": "a.md", "anchor": ""}, separators=(",", ":"))
    text = (
        "<<<MT-UNIT {сломано}>>>\nмусор\n<<<MT-UNIT-END cccccccccccc>>>\n"
        f"<<<MT-UNIT {good_meta}>>>\nнорм\n<<<MT-UNIT-END {uid}>>>\n"
    )
    parsed = parse_bundle(text)
    assert [u.text for u in parsed.units] == ["норм"]
    assert any("некорректный JSON" in e for e in parsed.errors)


def test_parse_missing_end_before_next_unit():
    uid1 = "a" * 12
    uid2 = "b" * 12
    m1 = json.dumps({"id": uid1, "kind": "markdown", "file": "a.md", "anchor": ""}, separators=(",", ":"))
    m2 = json.dumps({"id": uid2, "kind": "markdown", "file": "b.md", "anchor": ""}, separators=(",", ":"))
    text = (
        f"<<<MT-UNIT {m1}>>>\nобрывок\n"
        f"<<<MT-UNIT {m2}>>>\nцелый\n<<<MT-UNIT-END {uid2}>>>\n"
    )
    parsed = parse_bundle(text)
    assert [u.id for u in parsed.units] == [uid2]
    assert any("не найден MT-UNIT-END" in e for e in parsed.errors)


def test_units_count_mismatch_warning():
    uid = "a" * 12
    meta = json.dumps({"id": uid, "kind": "markdown", "file": "a.md", "anchor": ""}, separators=(",", ":"))
    header = json.dumps({"v": 1, "export_id": "E-1", "units": 5}, separators=(",", ":"))
    text = f"<<<MT-BUNDLE {header}>>>\n<<<MT-UNIT {meta}>>>\nx\n<<<MT-UNIT-END {uid}>>>\n"
    parsed = parse_bundle(text)
    assert len(parsed.units) == 1
    assert any("указано 5" in w for w in parsed.warnings)


def test_decode_bundle_bytes():
    data = codecs.BOM_UTF8 + "a\r\nb\r\n".encode("utf-8")
    assert decode_bundle_bytes(data) == "a\nb\n"
    with pytest.raises(ServiceError):
        decode_bundle_bytes(b"\xff\xfe\x00")
