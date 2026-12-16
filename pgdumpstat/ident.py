"""Small helpers for reading SQL identifiers, lists and literals."""

from __future__ import annotations

from typing import List, Optional, Tuple

# Types documented as being provided by common contrib extensions. Used only to
# explain a restore-order hazard when a dump uses such a type before (or
# without) creating its extension.
EXTENSION_TYPES = {
    "citext": ("citext",),
    "hstore": ("hstore",),
    "ltree": ("ltree", "lquery", "ltxtquery"),
    "cube": ("cube",),
    "seg": ("seg",),
    "isn": ("ean13", "isbn", "ismn", "issn", "upc"),
    "intarray": ("int2vector",),
}

TYPE_PROVIDERS = {
    type_name: extension
    for extension, type_names in EXTENSION_TYPES.items()
    for type_name in type_names
}


def is_ident_char(char: str) -> bool:
    return char.isalnum() or char in "_$"


def read_identifier(text: str, pos: int) -> Tuple[str, int]:
    """Read one bare or double-quoted identifier starting at or after ``pos``."""
    length = len(text)
    while pos < length and text[pos].isspace():
        pos += 1
    if pos >= length:
        raise ValueError("expected identifier")
    if text[pos] == '"':
        pos += 1
        chars: List[str] = []
        while pos < length:
            if text[pos] == '"':
                if pos + 1 < length and text[pos + 1] == '"':
                    chars.append('"')
                    pos += 2
                    continue
                return "".join(chars), pos + 1
            chars.append(text[pos])
            pos += 1
        raise ValueError("unterminated quoted identifier")
    start = pos
    while pos < length and is_ident_char(text[pos]):
        pos += 1
    if pos == start:
        raise ValueError("expected identifier")
    return text[start:pos], pos


def read_qualified(text: str, pos: int, default_schema: str = "public") -> Tuple[str, str, int]:
    """Read ``name`` or ``schema.name`` and return ``(schema, name, next_pos)``."""
    first, pos = read_identifier(text, pos)
    look = pos
    while look < len(text) and text[look].isspace():
        look += 1
    if look < len(text) and text[look] == ".":
        second, pos = read_identifier(text, look + 1)
        return first, second, pos
    return default_schema, first, pos


def parse_qualified(text: str, default_schema: str = "public") -> Tuple[str, str]:
    """Parse a complete qualified name, rejecting trailing garbage."""
    schema, name, pos = read_qualified(text, 0, default_schema)
    if text[pos:].strip():
        raise ValueError("unexpected text after identifier: {!r}".format(text[pos:].strip()))
    return schema, name


def qualified_text(schema: str, name: str) -> str:
    return "{}.{}".format(schema, name)


def unquote_identifier(token: str) -> str:
    token = token.strip()
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1].replace('""', '"')
    return token


def split_top_level(text: str, separator: str = ",") -> List[str]:
    """Split on ``separator`` outside quotes, parentheses and dollar quotes."""
    parts: List[str] = []
    current: List[str] = []
    depth = 0
    pos = 0
    length = len(text)
    while pos < length:
        char = text[pos]
        if char == "'":
            cursor = pos + 1
            while cursor < length:
                if text[cursor] == "'":
                    if cursor + 1 < length and text[cursor + 1] == "'":
                        cursor += 2
                        continue
                    cursor += 1
                    break
                cursor += 1
            current.append(text[pos:cursor])
            pos = cursor
            continue
        if char == '"':
            cursor = pos + 1
            while cursor < length:
                if text[cursor] == '"':
                    if cursor + 1 < length and text[cursor + 1] == '"':
                        cursor += 2
                        continue
                    cursor += 1
                    break
                cursor += 1
            current.append(text[pos:cursor])
            pos = cursor
            continue
        if char == "$":
            tag_end = pos + 1
            while tag_end < length and (text[tag_end].isalnum() or text[tag_end] in "_"):
                tag_end += 1
            if tag_end < length and text[tag_end] == "$":
                tag = text[pos : tag_end + 1]
                end = text.find(tag, tag_end + 1)
                if end != -1:
                    current.append(text[pos : end + len(tag)])
                    pos = end + len(tag)
                    continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        if char == separator and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
        pos += 1
    parts.append("".join(current))
    return parts


def matching_paren(text: str, open_pos: int) -> int:
    """Return the index of the ``)`` matching ``text[open_pos] == '('``."""
    depth = 0
    pos = open_pos
    length = len(text)
    while pos < length:
        char = text[pos]
        if char in "'\"":
            quote = char
            pos += 1
            while pos < length:
                if text[pos] == quote:
                    if pos + 1 < length and text[pos + 1] == quote:
                        pos += 2
                        continue
                    pos += 1
                    break
                pos += 1
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return pos
        pos += 1
    raise ValueError("unbalanced parentheses")


def unescape_literal(token: str) -> Optional[str]:
    """Decode a single-quoted SQL string literal, or return ``None`` for NULL."""
    token = token.strip()
    if token.upper() == "NULL":
        return None
    if len(token) < 2 or token[0] != "'" or token[-1] != "'":
        raise ValueError("expected a string literal")
    return token[1:-1].replace("''", "'")


def normalize_type(type_text: str) -> str:
    """Reduce a SQL type expression to the unqualified base type name."""
    cleaned = type_text.strip()
    while cleaned.endswith("]"):
        bracket = cleaned.rfind("[")
        if bracket == -1:
            break
        cleaned = cleaned[:bracket].strip()
    if "(" in cleaned:
        cleaned = cleaned[: cleaned.find("(")].strip()
    if "." in cleaned and '"' not in cleaned:
        cleaned = cleaned.rsplit(".", 1)[1].strip()
    elif "." in cleaned:
        # quoted schema.type: drop everything up to the last dot outside quotes
        depth = False
        cut = 0
        for index, char in enumerate(cleaned):
            if char == '"':
                depth = not depth
            elif char == "." and not depth:
                cut = index + 1
        cleaned = cleaned[cut:].strip()
    return cleaned.strip('"').lower()
