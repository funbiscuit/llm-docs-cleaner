from __future__ import annotations

import pytest

from doc_llm_cleaner.sources.javadoc import (
    canonicalize_javadoc_text,
    extract_javadoc_blocks,
    extract_javadoc_units,
    rebuild_javadoc_block,
    validate_javadoc_text,
)


def blocks_by_anchor(text: str, include_private: bool = True) -> dict[str, object]:
    return {b.anchor: b for b in extract_javadoc_blocks(text, include_private=include_private)}


BASIC = '''package com.acme;

/**
 * Документация класса.
 */
public class Foo<T extends Bar> {
    /** Поле. */
    private int x = 1, y = 2;

    /**
     * Метод.
     *
     * @param a параметр
     */
    @Override
    public <S> List<S> bar(final Map<String, S> a, int... nums) throws Exception {
        return null;
    }

    /**
     * Конструктор.
     */
    public Foo() {}

    /** Вложенный класс. */
    static class Inner {
        /** Метод внутри. */
        void m() {}
    }
}
'''


def test_basic_extraction_anchors_texts_and_lines():
    units = extract_javadoc_units("src/main/java/com/acme/Foo.java", BASIC)
    got = [(u.anchor, u.text) for u in units]
    assert got == [
        ("com.acme.Foo", "Документация класса."),
        ("com.acme.Foo#x", "Поле."),
        ("com.acme.Foo#bar(Map,int...)", "Метод.\n\n@param a параметр"),
        ("com.acme.Foo#<init>()", "Конструктор."),
        ("com.acme.Foo.Inner", "Вложенный класс."),
        ("com.acme.Foo.Inner#m()", "Метод внутри."),
    ]
    by_anchor = {u.anchor: u for u in units}
    assert (by_anchor["com.acme.Foo"].start_line, by_anchor["com.acme.Foo"].end_line) == (2, 4)
    assert (by_anchor["com.acme.Foo#x"].start_line, by_anchor["com.acme.Foo#x"].end_line) == (6, 6)
    assert (by_anchor["com.acme.Foo#bar(Map,int...)"].start_line, by_anchor["com.acme.Foo#bar(Map,int...)"].end_line) == (9, 13)
    assert all(u.id and len(u.id) == 12 for u in units)


ENUM = '''package p;
/** Перечисление. */
public enum Color {
    /** Красный. */
    RED,
    /** Зелёный. */
    GREEN(1) {
        /** Внутри константы — не javadoc. */
        @Override void x() {}
    },
    /** Синий. */
    BLUE;

    /** Поле. */
    int code;

    /** Метод. */
    int get() { return code; }
}
'''


def test_enum_constants_and_members():
    blocks = blocks_by_anchor(ENUM)
    assert list(blocks) == [
        "p.Color",
        "p.Color#RED",
        "p.Color#GREEN",
        "p.Color#BLUE",
        "p.Color#code",
        "p.Color#get()",
    ]
    assert blocks["p.Color"].text == "Перечисление."
    assert blocks["p.Color#GREEN"].text == "Зелёный."
    assert blocks["p.Color#get()"].text == "Метод."


def test_annotation_type_and_record():
    src = '''package com.acme;

/** Аннотация. */
public @interface MyAnno {
    /** Значение. */
    String value() default "";
}

/** Точка. */
public record Point(int x, int y) {
    /** Норма. */
    public int norm() { return x + y; }
}
'''
    blocks = blocks_by_anchor(src)
    assert blocks["com.acme.MyAnno"].text == "Аннотация."
    assert blocks["com.acme.MyAnno#value()"].text == "Значение."
    assert blocks["com.acme.Point"].text == "Точка."
    assert blocks["com.acme.Point#norm()"].text == "Норма."


def test_package_info_anchor():
    src = "/** Документация пакета. */\npackage com.acme;\n"
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["package com.acme"]
    assert blocks["package com.acme"].text == "Документация пакета."


def test_ignores_comments_in_strings_textblocks_and_regular_comments():
    src = '''class A {
    /** Настоящий. */
    void m() {
        String a = "/** фейк */";
        String b = """
            /** фейк в text block */
            """;
        // /** фейк в строчном комментарии */
        /* /** фейк в блочном комментарии */
        int x = 1;
        /** фейк внутри метода */
    }

    /** Второй. */
    void n() {
        char c = '*';
    }
}
'''
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["A#m()", "A#n()"]
    assert blocks["A#m()"].text == "Настоящий."
    assert blocks["A#n()"].text == "Второй."


def test_inline_doc_comment_is_skipped():
    src = (
        "class A {\n"
        "    int x; /** не на своей строке */\n"
        "    /** Норм. */\n"
        "    void m() {}\n"
        "    /** тоже не отдельная строка */ int y;\n"
        "}\n"
    )
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["A#m()"]
    assert blocks["A#m()"].text == "Норм."


def test_annotations_between_javadoc_and_declaration():
    src = '''class A {
    /** Док. */
    @Deprecated(since = "1")
    @SuppressWarnings({"a", "b"})
    public void m() {}
}
'''
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["A#m()"]
    assert blocks["A#m()"].text == "Док."


def test_field_initializer_with_anonymous_class():
    src = '''class A {
    /** Поле с анонимом. */
    private final Runnable r = new Runnable() {
        /** Внутри анонима — не javadoc. */
        @Override public void run() {}
    };

    /** После. */
    void m() {}
}
'''
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["A#r", "A#m()"]
    assert blocks["A#r"].text == "Поле с анонимом."
    assert blocks["A#m()"].text == "После."


def test_include_private_option():
    src = '''class A {
    /** Открытый. */
    public void a() {}
    /** Закрытый. */
    private void b() {}
    /** Закрытое поле. */
    private int x;
}
'''
    assert list(blocks_by_anchor(src, include_private=True)) == ["A#a()", "A#b()", "A#x"]
    assert list(blocks_by_anchor(src, include_private=False)) == ["A#a()"]


def test_method_overloads_and_varargs_and_arrays():
    src = '''class A {
    /** Один. */
    void f(int a) {}
    /** Два. */
    void f(String a, int... b) {}
    /** Три. */
    void f(String[] a) {}
    /** Четыре. */
    void f() {}
}
'''
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["A#f(int)", "A#f(String,int...)", "A#f(String[])", "A#f()"]


def test_erasure_collision_gets_suffix():
    src = '''class A {
    /** Первый. */
    void f(java.util.List<String> x) {}
    /** Второй. */
    void f(java.util.List<Integer> x) {}
}
'''
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["A#f(java.util.List)", "A#f(java.util.List)~2"]
    assert blocks["A#f(java.util.List)"].text == "Первый."
    assert blocks["A#f(java.util.List)~2"].text == "Второй."


def test_canonicalization_preserves_inner_blank_lines_and_rstrips():
    src = (
        "class A {\n"
        "    /**\n"
        "     *\n"
        "     * Первая.   \n"
        "     *   отступ\n"
        "     *\n"
        "     */\n"
        "    void m() {}\n"
        "}\n"
    )
    blocks = blocks_by_anchor(src)
    block = blocks["A#m()"]
    assert block.text == "\nПервая.\n  отступ\n"
    assert block.layout.logical_lines == ("", "Первая.", "  отступ", "")
    assert block.layout.raw_by_logical == (
        "     *",
        "     * Первая.   ",
        "     *   отступ",
        "     *",
    )
    # без изменений блок собирается байт в байт
    lines = src.split("\n")
    assert rebuild_javadoc_block(block.layout, block.text) == lines[block.start_line : block.end_line + 1]


def test_rebuild_minimal_diff_preserves_untouched_raw_lines():
    src = (
        "class A {\n"
        "    /**\n"
        "     * Строка один.\n"
        "     *   Строка два.   \n"
        "     * Строка три.\n"
        "     */\n"
        "    void m() {}\n"
        "}\n"
    )
    block = blocks_by_anchor(src)["A#m()"]
    assert block.text == "Строка один.\n  Строка два.\nСтрока три."
    new_text = "Строка один.\n  Строка два.\nСтрока три изменена."
    rebuilt = rebuild_javadoc_block(block.layout, new_text)
    assert rebuilt == [
        "    /**",
        "     * Строка один.",
        "     *   Строка два.   ",
        "     * Строка три изменена.",
        "     */",
    ]
    modified = "\n".join(src.split("\n")[: block.start_line] + rebuilt + src.split("\n")[block.end_line + 1 :])
    assert blocks_by_anchor(modified)["A#m()"].text == new_text


def test_rebuild_insert_and_delete_lines():
    src = (
        "    /**\n"
        "     * Один.\n"
        "     * Два.\n"
        "     */\n"
    )
    block = blocks_by_anchor("class A {\n" + src + "    void m() {}\n}\n")["A#m()"]
    rebuilt = rebuild_javadoc_block(block.layout, "Один.\nВставка.\nДва.\nТри.")
    assert rebuilt == [
        "    /**",
        "     * Один.",
        "     * Вставка.",
        "     * Два.",
        "     * Три.",
        "     */",
    ]
    rebuilt_del = rebuild_javadoc_block(block.layout, "Два.")
    assert rebuilt_del == ["    /**", "     * Два.", "     */"]


def test_single_line_javadoc():
    src = "class A {\n    /** Коротко. */\n    void m() {}\n}\n"
    block = blocks_by_anchor(src)["A#m()"]
    assert block.text == "Коротко."
    assert block.layout.single_line is True
    assert rebuild_javadoc_block(block.layout, "Коротко.") == ["    /** Коротко. */"]
    multi = rebuild_javadoc_block(block.layout, "Первая.\nВторая.")
    assert multi == ["    /**", "     * Первая.", "     * Вторая.", "     */"]
    modified = "\n".join(src.split("\n")[: block.start_line] + multi + src.split("\n")[block.end_line + 1 :])
    assert blocks_by_anchor(modified)["A#m()"].text == "Первая.\nВторая."


def test_opener_and_closer_text():
    src = '''class A {
    /** Первая строка.
     * Вторая строка.
     * Третья на закрытии */
    void m() {}
}
'''
    block = blocks_by_anchor(src)["A#m()"]
    assert block.text == "Первая строка.\nВторая строка.\nТретья на закрытии"
    rebuilt = rebuild_javadoc_block(block.layout, block.text)
    assert rebuilt[0] == "    /**"
    assert rebuilt[-1] == "     */"
    assert "     * Вторая строка." in rebuilt
    modified = "\n".join(src.split("\n")[: block.start_line] + rebuilt + src.split("\n")[block.end_line + 1 :])
    assert blocks_by_anchor(modified)["A#m()"].text == block.text


def test_canonicalize_and_validate():
    assert canonicalize_javadoc_text("a  \n b \n") == "a\n b\n"
    assert canonicalize_javadoc_text("одна строка ") == "одна строка"
    assert validate_javadoc_text("Нормальный текст") is None
    assert validate_javadoc_text("") is not None
    assert validate_javadoc_text("   \n\t ") is not None
    assert validate_javadoc_text("текст */ ломает") is not None


@pytest.mark.parametrize(
    "src",
    [
        "",
        "class A {}",
        "/* обычный комментарий */\nclass A {}\n",
        "// /** строчный */\nclass A {}\n",
        "class A { /**/ void m() {} }\n",
    ],
)
def test_no_javadoc_cases(src: str):
    assert extract_javadoc_blocks(src) == []
