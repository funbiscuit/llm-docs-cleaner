"""Javadoc: лексер Java, привязка комментариев к объявлениям, перезапись.

Собственный лёгкий лексер нужен, чтобы не принимать за javadoc `/**` внутри
строк, text blocks, char-литералов и обычных комментариев, а также чтобы
отслеживать контекст (тело метода vs тело типа). Полноценный Java-парсер не
требуется: нам нужны только javadoc-блоки и стабильные имена объявлений (anchor).
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

from ..models import JavadocLayout, Unit, make_unit_id

MODIFIERS = {
    "public",
    "protected",
    "private",
    "static",
    "abstract",
    "final",
    "sealed",
    "strictfp",
    "default",
    "synchronized",
    "native",
    "transient",
    "volatile",
}
TYPE_KEYWORDS = {"class", "interface", "enum", "record"}

# ----------------------------------------------------------------------------
# Лексер
# ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    kind: str  # ident | number | string | char | textblock | symbol | javadoc
    value: str
    start: int
    end: int


def _scan_text_block(text: str, start: int) -> int:
    n = len(text)
    j = start + 3
    while True:
        k = text.find('"""', j)
        if k == -1:
            return n
        backslashes = 0
        t = k - 1
        while t >= start and text[t] == "\\":
            backslashes += 1
            t -= 1
        if backslashes % 2 == 0:
            return k + 3
        j = k + 3


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i + 2)
            i = n if j == -1 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            end = n if j == -1 else j + 2
            if text.startswith("/**", i) and end > i + 4:
                tokens.append(Token("javadoc", text[i:end], i, end))
            i = end
            continue
        if text.startswith('"""', i):
            end = _scan_text_block(text, i)
            tokens.append(Token("textblock", text[i:end], i, end))
            i = end
            continue
        if c == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                if text[j] == "\n":
                    break
                j += 1
            end = min(j, n)
            tokens.append(Token("string", text[i:end], i, end))
            i = end
            continue
        if c == "'":
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "'":
                    j += 1
                    break
                if text[j] == "\n":
                    break
                j += 1
            end = min(j, n)
            tokens.append(Token("char", text[i:end], i, end))
            i = end
            continue
        if c.isalpha() or c in "_$":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            tokens.append(Token("ident", text[i:j], i, j))
            i = j
            continue
        if c.isdigit():
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "_."):
                j += 1
            tokens.append(Token("number", text[i:j], i, j))
            i = j
            continue
        tokens.append(Token("symbol", c, i, i + 1))
        i += 1
    return tokens


# ----------------------------------------------------------------------------
# Разбор заголовков объявлений
# ----------------------------------------------------------------------------


def _paren_depth(tokens: list[Token]) -> int:
    depth = 0
    for t in tokens:
        if t.kind == "symbol":
            if t.value == "(":
                depth += 1
            elif t.value == ")" and depth > 0:
                depth -= 1
    return depth


def _skip_balanced(tokens: list[Token], i: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    n = len(tokens)
    while i < n:
        t = tokens[i]
        if t.kind == "symbol":
            if t.value == open_ch:
                depth += 1
            elif t.value == close_ch:
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return n


def _find_matching(tokens: list[Token], open_idx: int, open_ch: str, close_ch: str) -> int | None:
    depth = 0
    for idx in range(open_idx, len(tokens)):
        t = tokens[idx]
        if t.kind == "symbol":
            if t.value == open_ch:
                depth += 1
            elif t.value == close_ch:
                depth -= 1
                if depth == 0:
                    return idx
    return None


def _strip_prefix(tokens: list[Token]) -> tuple[list[Token], list[Token], set[str]]:
    """Отделяет ведущие аннотации и модификаторы от остатка заголовка."""
    i = 0
    n = len(tokens)
    mods: set[str] = set()
    while i < n:
        t = tokens[i]
        if t.kind == "symbol" and t.value == "@":
            if i + 1 < n and tokens[i + 1].kind == "ident" and tokens[i + 1].value == "interface":
                break
            i += 1
            if i < n and tokens[i].kind == "ident":
                i += 1
                while i + 1 < n and tokens[i].value == "." and tokens[i + 1].kind == "ident":
                    i += 2
            if i < n and tokens[i].kind == "symbol" and tokens[i].value == "(":
                i = _skip_balanced(tokens, i, "(", ")")
            continue
        if t.kind == "ident" and t.value in MODIFIERS:
            mods.add(t.value)
            i += 1
            continue
        if (
            i + 2 < n
            and t.kind == "ident"
            and t.value == "non"
            and tokens[i + 1].value == "-"
            and tokens[i + 2].kind == "ident"
            and tokens[i + 2].value == "sealed"
        ):
            i += 3
            continue
        break
    return tokens[:i], tokens[i:], mods


def _has_top_level_equals(tokens: list[Token]) -> bool:
    paren = bracket = angle = 0
    for t in tokens:
        if t.kind != "symbol":
            continue
        v = t.value
        if v == "(":
            paren += 1
        elif v == ")" and paren > 0:
            paren -= 1
        elif v == "[":
            bracket += 1
        elif v == "]" and bracket > 0:
            bracket -= 1
        elif v == "<":
            angle += 1
        elif v == ">" and angle > 0:
            angle -= 1
        elif v == "=" and paren == 0 and bracket == 0 and angle == 0:
            return True
    return False


def _type_decl_info(header: list[Token]) -> tuple[str, str] | None:
    if not header:
        return None
    _, rest, _ = _strip_prefix(header)
    if not rest:
        return None
    i = 0
    if rest[0].kind == "symbol" and rest[0].value == "@":
        if len(rest) > 1 and rest[1].kind == "ident" and rest[1].value == "interface":
            kind = "annotation"
            i = 2
        else:
            return None
    elif rest[0].kind == "ident" and rest[0].value in TYPE_KEYWORDS:
        kind = rest[0].value
        i = 1
    else:
        return None
    if i < len(rest) and rest[i].kind == "ident":
        return rest[i].value, kind
    return None


def _is_enum_constant_header(header: list[Token]) -> bool:
    _, rest, mods = _strip_prefix(header)
    if mods or not rest or rest[0].kind != "ident":
        return False
    name = rest[0].value
    if name in TYPE_KEYWORDS or name in MODIFIERS or name in ("package", "import", "new"):
        return False
    if len(rest) == 1:
        return True
    return rest[1].kind == "symbol" and rest[1].value == "("


def _enum_constant_name(header: list[Token]) -> str:
    _, rest, _ = _strip_prefix(header)
    return rest[0].value


def _split_top_level(tokens: list[Token], sep: str) -> list[list[Token]]:
    parts: list[list[Token]] = []
    cur: list[Token] = []
    angle = paren = bracket = 0
    for t in tokens:
        if t.kind == "symbol":
            v = t.value
            if v == "<":
                angle += 1
            elif v == ">" and angle > 0:
                angle -= 1
            elif v == "(":
                paren += 1
            elif v == ")" and paren > 0:
                paren -= 1
            elif v == "[":
                bracket += 1
            elif v == "]" and bracket > 0:
                bracket -= 1
            elif v == sep and angle == 0 and paren == 0 and bracket == 0:
                parts.append(cur)
                cur = []
                continue
        cur.append(t)
    parts.append(cur)
    return parts


def _strip_param_prefix(seg: list[Token]) -> list[Token]:
    i = 0
    n = len(seg)
    while i < n:
        t = seg[i]
        if t.kind == "symbol" and t.value == "@":
            i += 1
            if i < n and seg[i].kind == "ident":
                i += 1
                while i + 1 < n and seg[i].value == "." and seg[i + 1].kind == "ident":
                    i += 2
            if i < n and seg[i].kind == "symbol" and seg[i].value == "(":
                i = _skip_balanced(seg, i, "(", ")")
            continue
        if t.kind == "ident" and t.value == "final":
            i += 1
            continue
        break
    return seg[i:]


def _param_type(seg: list[Token]) -> str | None:
    seg = _strip_param_prefix(seg)
    if not seg:
        return None
    if len(seg) >= 2 and seg[-1].kind == "ident":
        type_tokens = seg[:-1]
    else:
        type_tokens = seg
    out: list[str] = []
    angle = 0
    for t in type_tokens:
        if t.kind == "ident":
            if angle == 0:
                out.append(t.value)
        elif t.kind == "symbol":
            v = t.value
            if v == "<":
                angle += 1
            elif v == ">" and angle > 0:
                angle -= 1
            elif angle == 0 and v in (".", "[", "]", "?"):
                out.append(v)
    return "".join(out) or None


def _method_anchor(rest: list[Token], owner_fqn: str, owner_simple: str) -> str | None:
    if not rest:
        return None
    angle = 0
    paren_idx: int | None = None
    for idx, t in enumerate(rest):
        if t.kind == "symbol":
            v = t.value
            if v == "<":
                angle += 1
            elif v == ">" and angle > 0:
                angle -= 1
            elif angle == 0:
                if v == "=":
                    return None
                if v == "(":
                    paren_idx = idx
                    break
    if paren_idx is None:
        return None
    for t in rest[:paren_idx]:
        if t.kind == "ident" and t.value == "new":
            return None
    name: str | None = None
    for t in reversed(rest[:paren_idx]):
        if t.kind == "ident":
            name = t.value
            break
    if name is None:
        return None
    close_idx = _find_matching(rest, paren_idx, "(", ")")
    if close_idx is None:
        return None
    params = _split_top_level(rest[paren_idx + 1 : close_idx], ",")
    types: list[str] = []
    for seg in params:
        if not seg:
            continue
        ptype = _param_type(seg)
        if ptype is not None:
            types.append(ptype)
    method_name = "<init>" if name == owner_simple else name
    return f"{owner_fqn}#{method_name}({','.join(types)})"


def _field_name(rest: list[Token]) -> str | None:
    angle = paren = bracket = 0
    idents: list[str] = []
    for t in rest:
        if t.kind == "symbol":
            v = t.value
            if v == "<":
                angle += 1
            elif v == ">" and angle > 0:
                angle -= 1
            elif v == "(":
                paren += 1
            elif v == ")" and paren > 0:
                paren -= 1
            elif v == "[":
                bracket += 1
            elif v == "]" and bracket > 0:
                bracket -= 1
            elif v in ("=", ",", ";") and angle == 0 and paren == 0 and bracket == 0:
                break
        elif t.kind == "ident" and angle == 0 and paren == 0:
            idents.append(t.value)
    return idents[-1] if idents else None


# ----------------------------------------------------------------------------
# Извлечение логического текста javadoc
# ----------------------------------------------------------------------------


@dataclass
class JavadocBlock:
    anchor: str
    text: str
    start_line: int
    end_line: int
    layout: JavadocLayout


@dataclass
class _Scope:
    kind: str  # top | type | other
    type_fqn: str | None = None
    type_simple: str | None = None
    is_enum: bool = False
    enum_constants: bool = False
    preserve_header: bool = False


def _line_starts(text: str) -> list[int]:
    starts = [0]
    pos = 0
    while True:
        idx = text.find("\n", pos)
        if idx == -1:
            break
        starts.append(idx + 1)
        pos = idx + 1
    return starts


def _logical_from_line(line: str) -> str:
    s = line.lstrip()
    if s.startswith("*"):
        s = s[1:]
        if s.startswith(" "):
            s = s[1:]
        return s.rstrip()
    return line.strip()


def _build_block(
    doc_tok: Token,
    anchor: str,
    text: str,
    line_starts: list[int],
    lines: list[str],
) -> JavadocBlock | None:
    start_line = bisect.bisect_right(line_starts, doc_tok.start) - 1
    end_line = bisect.bisect_right(line_starts, doc_tok.end - 1) - 1
    line_start_offset = line_starts[start_line]
    prefix = text[line_start_offset : doc_tok.start]
    if prefix.strip() != "":
        return None  # комментарий не на своей строке
    line_end_offset = line_starts[end_line + 1] - 1 if end_line + 1 < len(line_starts) else len(text)
    suffix = text[doc_tok.end : line_end_offset]
    if suffix.strip() != "":
        return None  # после */ на той же строке есть код
    indent = prefix
    full_lines = lines[start_line : end_line + 1]
    if not full_lines:
        return None

    if start_line == end_line:
        stripped = full_lines[0].strip()
        if not stripped.startswith("/**") or not stripped.endswith("*/") or len(stripped) < 5:
            return None
        content = stripped[3:-2].strip()
        if not content:
            return None
        layout = JavadocLayout(
            indent=indent,
            single_line=True,
            logical_lines=(content,),
            raw_by_logical=(None,),
        )
        return JavadocBlock(anchor=anchor, text=content, start_line=start_line, end_line=end_line, layout=layout)

    entries: list[tuple[str, str | None]] = []
    opener_tail = full_lines[0][len(indent) + 3 :]
    opener_has_tail = bool(opener_tail.strip())
    if opener_has_tail:
        entries.append((opener_tail.strip(), None))
    for raw in full_lines[1:-1]:
        entries.append((_logical_from_line(raw), raw))
    closer_line = full_lines[-1]
    closer_idx = closer_line.rfind("*/")
    if closer_idx == -1:
        return None
    closer_pre = closer_line[:closer_idx]
    closer_has_text = bool(closer_pre.strip())
    if closer_has_text:
        entries.append((_logical_from_line(closer_pre), None))
    if not entries:
        return None
    logical_lines = tuple(item[0] for item in entries)
    raw_by = tuple(item[1] for item in entries)
    layout = JavadocLayout(
        indent=indent,
        single_line=False,
        logical_lines=logical_lines,
        raw_by_logical=raw_by,
        opener_raw=None if opener_has_tail else full_lines[0],
        closer_raw=None if closer_has_text else full_lines[-1],
    )
    return JavadocBlock(
        anchor=anchor,
        text="\n".join(logical_lines),
        start_line=start_line,
        end_line=end_line,
        layout=layout,
    )


class _Scanner:
    def __init__(self, text: str, include_private: bool) -> None:
        self.text = text
        self.include_private = include_private
        self.lines = text.split("\n")
        self.line_starts = _line_starts(text)
        self.scopes: list[_Scope] = [_Scope("top")]
        self.header: list[Token] = []
        self.pending: Token | None = None
        self.package = ""
        self.blocks: list[JavadocBlock] = []

    def reset(self) -> None:
        self.header.clear()
        self.pending = None

    def find_package(self, tokens: list[Token]) -> None:
        for i, t in enumerate(tokens):
            if t.kind == "ident" and t.value == "package":
                parts: list[str] = []
                j = i + 1
                while j < len(tokens) and not (tokens[j].kind == "symbol" and tokens[j].value == ";"):
                    if tokens[j].kind == "ident" or (tokens[j].kind == "symbol" and tokens[j].value == "."):
                        parts.append(tokens[j].value)
                    j += 1
                self.package = "".join(parts)
                return

    def emit(self, anchor: str, mods: set[str]) -> None:
        doc_tok = self.pending
        self.pending = None
        if doc_tok is None:
            return
        if not self.include_private and "private" in mods:
            return
        block = _build_block(doc_tok, anchor, self.text, self.line_starts, self.lines)
        if block is not None:
            self.blocks.append(block)

    def handle(self, tok: Token) -> None:
        scope = self.scopes[-1]
        if tok.kind == "javadoc":
            if scope.kind in ("top", "type") and not self.header:
                self.pending = tok
            return
        if scope.kind == "other":
            if tok.kind == "symbol":
                v = tok.value
                if v == "{":
                    self.scopes.append(_Scope("other"))
                elif v == "}" and len(self.scopes) > 1:
                    popped = self.scopes.pop()
                    parent = self.scopes[-1]
                    if parent.kind in ("top", "type") and not popped.preserve_header:
                        self.reset()
            return

        if tok.kind == "symbol":
            v = tok.value
            if v in ("{", "}") and _paren_depth(self.header) > 0:
                self.header.append(tok)
                return
            if v == "{":
                self.open_brace(scope)
                return
            if v == "}":
                self.close_brace(scope)
                return
            if v == ";":
                self.semicolon(scope)
                return
            if (
                v == ","
                and scope.kind == "type"
                and scope.is_enum
                and scope.enum_constants
                and _paren_depth(self.header) == 0
            ):
                if self.header and _is_enum_constant_header(self.header):
                    name = _enum_constant_name(self.header)
                    self.emit(f"{scope.type_fqn}#{name}", set())
                self.reset()
                return
        self.header.append(tok)

    def open_brace(self, scope: _Scope) -> None:
        header = self.header
        if scope.kind == "type" and scope.is_enum and scope.enum_constants and _is_enum_constant_header(header):
            name = _enum_constant_name(header)
            self.emit(f"{scope.type_fqn}#{name}", set())
            self.scopes.append(_Scope("other"))
            self.reset()
            return
        info = _type_decl_info(header)
        if info is not None:
            name, kind = info
            _, _, mods = _strip_prefix(header)
            parent_fqn: str | None = None
            for sc in reversed(self.scopes):
                if sc.kind == "type":
                    parent_fqn = sc.type_fqn
                    break
            if parent_fqn is None:
                parent_fqn = self.package
            fqn = f"{parent_fqn}.{name}" if parent_fqn else name
            self.emit(fqn, mods)
            self.scopes.append(
                _Scope(
                    "type",
                    type_fqn=fqn,
                    type_simple=name,
                    is_enum=(kind == "enum"),
                    enum_constants=(kind == "enum"),
                )
            )
            self.reset()
            return
        _, rest, mods = _strip_prefix(header)
        if scope.kind == "type":
            if scope.is_enum and scope.enum_constants:
                scope.enum_constants = False
            if _has_top_level_equals(header):
                self.scopes.append(_Scope("other", preserve_header=True))
                return
            anchor = _method_anchor(rest, scope.type_fqn or "", scope.type_simple or "")
            if anchor is not None:
                self.emit(anchor, mods)
                self.scopes.append(_Scope("other"))
                self.reset()
                return
            self.scopes.append(_Scope("other"))
            self.reset()
            return
        self.scopes.append(_Scope("other"))
        self.reset()

    def close_brace(self, scope: _Scope) -> None:
        if (
            scope.kind == "type"
            and scope.is_enum
            and scope.enum_constants
            and self.header
            and _is_enum_constant_header(self.header)
        ):
            name = _enum_constant_name(self.header)
            self.emit(f"{scope.type_fqn}#{name}", set())
        if len(self.scopes) > 1:
            self.scopes.pop()
        self.reset()

    def semicolon(self, scope: _Scope) -> None:
        header = self.header
        if scope.kind == "type" and scope.is_enum and scope.enum_constants:
            if header and _is_enum_constant_header(header):
                name = _enum_constant_name(header)
                self.emit(f"{scope.type_fqn}#{name}", set())
                scope.enum_constants = False
                self.reset()
                return
            scope.enum_constants = False
        if header:
            _, rest, mods = _strip_prefix(header)
            if rest:
                anchor: str | None = None
                if scope.kind == "type":
                    anchor = _method_anchor(rest, scope.type_fqn or "", scope.type_simple or "")
                    if anchor is None:
                        fname = _field_name(rest)
                        if fname:
                            anchor = f"{scope.type_fqn}#{fname}"
                elif scope.kind == "top":
                    if rest[0].kind == "ident" and rest[0].value == "package":
                        name = "".join(
                            t.value
                            for t in rest[1:]
                            if t.kind == "ident" or (t.kind == "symbol" and t.value == ".")
                        )
                        if name:
                            anchor = f"package {name}"
                if anchor is not None:
                    self.emit(anchor, mods)
        self.reset()

    def run(self, tokens: list[Token]) -> list[JavadocBlock]:
        self.find_package(tokens)
        for tok in tokens:
            self.handle(tok)
        self.disambiguate()
        return self.blocks

    def disambiguate(self) -> None:
        counts: dict[str, int] = {}
        for idx, block in enumerate(self.blocks):
            base = block.anchor
            n = counts.get(base, 0) + 1
            counts[base] = n
            if n > 1:
                self.blocks[idx] = replace(block, anchor=f"{base}~{n}")


def extract_javadoc_blocks(text: str, *, include_private: bool = True) -> list[JavadocBlock]:
    tokens = tokenize(text)
    return _Scanner(text, include_private).run(tokens)


def extract_javadoc_units(
    rel_file: str, text: str, *, include_private: bool = True
) -> list[Unit]:
    units: list[Unit] = []
    for block in extract_javadoc_blocks(text, include_private=include_private):
        uid = make_unit_id("javadoc", rel_file, block.anchor)
        units.append(
            Unit(
                id=uid,
                file=rel_file,
                kind="javadoc",
                anchor=block.anchor,
                text=block.text,
                start_line=block.start_line,
                end_line=block.end_line,
                layout=block.layout,
            )
        )
    return units


# ----------------------------------------------------------------------------
# Канонизация, валидация и обратная сборка
# ----------------------------------------------------------------------------


def canonicalize_javadoc_text(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.split("\n"))


def validate_javadoc_text(text: str) -> str | None:
    if not text.strip():
        return "пустой текст javadoc"
    if "*/" in text:
        return "текст содержит */ и закроет комментарий"
    return None


def _synthesize_line(indent: str, line: str) -> str:
    if line == "":
        return indent + " *"
    return indent + " * " + line


def rebuild_javadoc_block(layout: JavadocLayout, new_text: str) -> list[str]:
    new_lines = new_text.split("\n")
    indent = layout.indent
    if layout.single_line and len(new_lines) == 1:
        return [f"{indent}/** {new_lines[0]} */"]

    out: list[str] = [layout.opener_raw if layout.opener_raw is not None else indent + "/**"]
    matcher = SequenceMatcher(a=list(layout.logical_lines), b=new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i1, i2):
                raw = layout.raw_by_logical[k]
                line = new_lines[j1 + (k - i1)]
                out.append(raw if raw is not None else _synthesize_line(indent, line))
        else:
            for line in new_lines[j1:j2]:
                out.append(_synthesize_line(indent, line))
    out.append(layout.closer_raw if layout.closer_raw is not None else indent + " */")
    return out
