from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from doc_llm_cleaner.models import StateError
from doc_llm_cleaner.state import (
    ExportRecord,
    HistoryEntry,
    State,
    UnitState,
    load_state,
    prune_exports,
    save_state,
    serialize_state,
)

NOW = "2026-12-23T15:04:05+03:00"
COMMIT = "9ab3f1c2d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9"


def make_state() -> State:
    state = State()
    state.units["7c1a9f02d4e1"] = UnitState(
        file="src/main/java/com/acme/Foo.java",
        kind="javadoc",
        anchor="com.acme.Foo#bar(String,int)",
        sha256="b4c1" + "0" * 60,
        edited_at=NOW,
        edited_commit=COMMIT,
        branch="main",
        dirty=True,
        history=[
            HistoryEntry(
                at=NOW,
                commit=COMMIT,
                sha256="b4c1" + "0" * 60,
                prev_sha256="1f2e" + "0" * 60,
                export_id="E-20261223-150405-a1b2",
            )
        ],
    )
    state.units["aaaa11112222"] = UnitState(
        file="README.md",
        kind="markdown",
        anchor="",
        sha256="ffff" + "0" * 60,
        edited_at=NOW,
    )
    state.exports["E-20261223-150405-a1b2"] = ExportRecord(
        export_id="E-20261223-150405-a1b2",
        created_at=NOW,
        commit=COMMIT,
        status="imported",
        imported_at=NOW,
        file="E-20261223-150405-a1b2.md",
        units={"7c1a9f02d4e1": "1f2e" + "0" * 60},
    )
    return state


def test_save_load_roundtrip(tmp_path: Path):
    state = make_state()
    path = tmp_path / ".textedit" / "state.toml"
    save_state(path, state)
    loaded = load_state(path)
    assert loaded == state


def test_serialized_is_valid_toml_with_native_datetimes(tmp_path: Path):
    text = serialize_state(make_state())
    data = tomllib.loads(text)
    assert data["schema"] == 1
    unit = data["units"]["7c1a9f02d4e1"]
    assert unit["file"] == "src/main/java/com/acme/Foo.java"
    assert isinstance(unit["edited_at"], __import__("datetime").datetime)
    assert unit["edited_at"].utcoffset().total_seconds() == 3 * 3600
    assert unit["history"][0]["export_id"] == "E-20261223-150405-a1b2"
    exp = data["exports"]["E-20261223-150405-a1b2"]
    assert exp["units"] == {"7c1a9f02d4e1": "1f2e" + "0" * 60}
    assert exp["status"] == "imported"


def test_canonical_order_units_by_file_then_anchor():
    text = serialize_state(make_state())
    assert text.index('[units."aaaa11112222"]') < text.index('[units."7c1a9f02d4e1"]')
    assert text.index("[units.") < text.index("[exports.")


def test_load_missing_returns_empty(tmp_path: Path):
    assert load_state(tmp_path / "nope.toml") == State()


def test_load_invalid_schema(tmp_path: Path):
    p = tmp_path / "state.toml"
    p.write_text("schema = 2\n")
    with pytest.raises(StateError, match="схем"):
        load_state(p)


def test_load_bad_toml(tmp_path: Path):
    p = tmp_path / "state.toml"
    p.write_text("schema = [")
    with pytest.raises(StateError, match="TOML"):
        load_state(p)


def test_load_handwritten_with_string_dates(tmp_path: Path):
    p = tmp_path / "state.toml"
    p.write_text(
        '''schema = 1

[units."abc123abc123"]
file = "a.md"
kind = "markdown"
anchor = ""
sha256 = "abc"
edited_at = "2026-12-23T10:00:00+03:00"
dirty = false

[exports."E-1"]
created_at = "2026-12-23T10:00:00+03:00"
status = "pending"
units = {}
'''
    )
    st = load_state(p)
    assert st.units["abc123abc123"].edited_at == "2026-12-23T10:00:00+03:00"
    assert st.units["abc123abc123"].edited_commit is None
    assert st.exports["E-1"].units == {}
    assert st.exports["E-1"].imported_at is None


def test_prune_exports_keeps_newest_imported_and_pending():
    state = State()
    for i in range(55):
        eid = f"E-20260101-000000-{i:04x}"
        state.exports[eid] = ExportRecord(
            export_id=eid,
            created_at=f"2026-01-01T00:00:{i % 60:02d}+03:00",
            status="imported",
            imported_at=f"2026-01-01T00:00:{i % 60:02d}+03:00",
        )
    state.exports["E-20270101-000000-ffff"] = ExportRecord(
        export_id="E-20270101-000000-ffff", created_at=NOW, status="pending"
    )
    prune_exports(state, keep_imported=3)
    imported = [e for e in state.exports.values() if e.status == "imported"]
    assert len(imported) == 3
    assert "E-20270101-000000-ffff" in state.exports
