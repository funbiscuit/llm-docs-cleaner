from __future__ import annotations

import pytest

from doc_llm_cleaner.models import DocstringLayout, SourceError
from doc_llm_cleaner.sources.docstring import (
    canonicalize_docstring_text,
    extract_docstring_blocks,
    extract_docstring_units,
    rebuild_docstring_block,
    validate_docstring_text,
)


def blocks_by_anchor(src: str) -> dict[str, object]:
    return {b.anchor: b for b in extract_docstring_blocks(src)}


BASIC = '''"""Модуль.

Подробности модуля.
"""
import os


class Foo:
    """Класс Foo."""

    def bar(self, x):
        """Метод bar.

        Args:
            x: параметр
        """
        return x

    async def baz(self):
        r"""Async-метод."""
        pass


def outer():
    def inner():
        """Вложенная функция."""
        pass
    return inner
'''


def test_basic_anchors_and_texts():
    units = extract_docstring_units("pkg/mod.py", BASIC)
    got = [(u.anchor, u.text) for u in units]
    assert got == [
        ("<module>", "Модуль.\n\nПодробности модуля."),
        ("Foo", "Класс Foo."),
        ("Foo.bar", "Метод bar.\n\nArgs:\n    x: параметр"),
        ("Foo.baz", "Async-метод."),
        ("outer.inner", "Вложенная функция."),
    ]
    assert all(u.kind == "docstring" for u in units)
    assert all(isinstance(u.layout, DocstringLayout) for u in units)
    by_anchor = {u.anchor: u for u in units}
    assert (by_anchor["<module>"].start_line, by_anchor["<module>"].end_line) == (0, 3)
    assert (by_anchor["Foo.bar"].start_line, by_anchor["Foo.bar"].end_line) == (11, 15)
    bar_layout = by_anchor["Foo.bar"].layout
    assert bar_layout.single_line is False
    assert bar_layout.first_on_opener is True
    assert bar_layout.quote == '"""'
    assert bar_layout.indent == "        "


def test_decorated_method_and_class_in_function():
    src = '''class A:
    @staticmethod
    def f():
        """Статический метод."""
        pass

def outer():
    class Inner:
        """Вложенный класс."""

        def m(self):
            """Метод вложенного класса."""
            pass
    return Inner
'''
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["A.f", "outer.Inner", "outer.Inner.m"]
    assert blocks["A.f"].text == "Статический метод."


def test_ignores_non_docstrings_and_attribute_docstrings():
    src = '''"""
"""
x = 1

def f():
    x = 1
    """Это не docstring: не первая инструкция."""
    return x

class A:
    """Класс A."""
    attr = 1
    """Атрибут (PEP 258) — не извлекаем."""
    value = """Обычная строка в присваивании."""
'''
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["A"]
    assert blocks["A"].text == "Класс A."


def test_prefixes_and_quotes():
    src = "'''Одинарные тройные.'''\n\nr'''Сырая строка.'''\n\nu\"\"\"Юникод-префикс.\"\"\"\n"
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["<module>~2", "<module>~3", "<module>~4"] or len(blocks) == 1
    # модульный docstring может быть только один; это отдельные выражения без объявлений,
    # поэтому извлекается только первый как docstring модуля
    assert [b.text for b in blocks.values()] == ["Одинарные тройные."]


def test_prefix_inside_function():
    src = '''def f():
    r"""Путь C:\\temp\\file."""
    return 1

def g():
    \'\'\'Одинарные тройные.\'\'\'

def h():
    u"""Юникод-префикс."""
'''
    blocks = blocks_by_anchor(src)
    assert blocks["f"].text == "Путь C:\\temp\\file."
    assert blocks["f"].layout.prefix == "r"
    assert blocks["f"].layout.quote == '"""'
    assert blocks["g"].text == "Одинарные тройные."
    assert blocks["g"].layout.quote == "'''"
    assert blocks["h"].text == "Юникод-префикс."
    assert blocks["h"].layout.prefix == "u"


def test_single_line_with_cyrillic_and_rebuild():
    src = 'def f():\n    """Привет, мир!"""\n    pass\n'
    block = blocks_by_anchor(src)["f"]
    assert block.text == "Привет, мир!"
    assert block.layout.single_line is True
    assert rebuild_docstring_block(block.layout, block.text) == ['    """Привет, мир!"""']
    multi = rebuild_docstring_block(block.layout, "Первая строка.\nВторая строка.")
    assert multi == ['    """', "    Первая строка.", "    Вторая строка.", '    """']
    modified = "\n".join(src.split("\n")[:1] + multi + src.split("\n")[3:])
    assert blocks_by_anchor(modified)["f"].text == "Первая строка.\nВторая строка."


def test_multiline_roundtrip_and_minimal_diff():
    src = (
        "def f():\n"
        '    """Summary.\n'
        "\n"
        "    Detail line.   \n"
        "      indented\n"
        '    """\n'
        "    pass\n"
    )
    block = blocks_by_anchor(src)["f"]
    assert block.text == "Summary.\n\nDetail line.\n  indented"
    lines = src.split("\n")
    assert rebuild_docstring_block(block.layout, block.text) == lines[1:6]

    new_text = "Summary new.\n\nDetail line.\n  indented"
    rebuilt = rebuild_docstring_block(block.layout, new_text)
    assert rebuilt == [
        '    """Summary new.',
        "",
        "    Detail line.   ",
        "      indented",
        '    """',
    ]
    modified = "\n".join(lines[:1] + rebuilt + lines[6:])
    assert blocks_by_anchor(modified)["f"].text == new_text


def test_bare_opener_roundtrip_and_edit():
    src = (
        "def f():\n"
        '    """\n'
        "    Summary.\n"
        "\n"
        "    Details.\n"
        '    """\n'
        "    pass\n"
    )
    block = blocks_by_anchor(src)["f"]
    assert block.text == "Summary.\n\nDetails."
    assert block.layout.first_on_opener is False
    assert block.layout.opener_raw == '    """'
    lines = src.split("\n")
    assert rebuild_docstring_block(block.layout, block.text) == lines[1:6]
    rebuilt = rebuild_docstring_block(block.layout, "Summary new.\n\nDetails.")
    assert rebuilt == ['    """', "    Summary new.", "", "    Details.", '    """']


def test_closer_on_content_line_and_opener_style():
    src = 'def f():\n    """One\n    Two"""\n    pass\n'
    block = blocks_by_anchor(src)["f"]
    assert block.text == "One\nTwo"
    rebuilt = rebuild_docstring_block(block.layout, block.text)
    assert rebuilt == ['    """One', "    Two", '    """']
    modified = "\n".join(src.split("\n")[:1] + rebuilt + src.split("\n")[3:])
    assert blocks_by_anchor(modified)["f"].text == "One\nTwo"


def test_insert_and_delete_lines():
    src = 'def f():\n    """\n    One.\n    Two.\n    """\n'
    block = blocks_by_anchor(src)["f"]
    rebuilt = rebuild_docstring_block(block.layout, "One.\nВставка.\nTwo.\nТри.")
    assert rebuilt == ['    """', "    One.", "    Вставка.", "    Two.", "    Три.", '    """']
    deleted = rebuild_docstring_block(block.layout, "Two.")
    assert deleted == ['    """', "    Two.", '    """']


def test_duplicate_anchors_get_suffix():
    src = '''if True:
    def f():
        """Первый."""
else:
    def f():
        """Второй."""
'''
    blocks = blocks_by_anchor(src)
    assert list(blocks) == ["f", "f~2"]
    assert [b.text for b in blocks.values()] == ["Первый.", "Второй."]


def test_canonicalize_and_validate():
    assert canonicalize_docstring_text("  Summary.  \n\n      code\n") == "Summary.\n\ncode"
    assert canonicalize_docstring_text("Summary.\n\n    code") == "Summary.\n\ncode"
    assert canonicalize_docstring_text("\n\n  Doc.\n\n") == "Doc."
    assert validate_docstring_text("Обычный текст") is None
    assert validate_docstring_text("") is not None
    assert validate_docstring_text("   \n ") is not None
    assert validate_docstring_text('текст """ внутри') is not None
    assert validate_docstring_text("текст ''' внутри", "'''") is not None
    assert validate_docstring_text("одна ' кавычка", "'") is not None
    assert validate_docstring_text("строка\nвторая", "'") is not None
    assert validate_docstring_text("заканчивается \\", '"""') is not None
    assert validate_docstring_text("двойной \\\\", '"""') is None


def test_syntax_error_reported_with_file():
    with pytest.raises(SourceError, match="bad.py"):
        extract_docstring_units("bad.py", "def f(:\n    pass\n")


def test_no_docstrings():
    src = "x = 1\nclass A:\n    y = 2\n"
    assert extract_docstring_blocks(src) == []
