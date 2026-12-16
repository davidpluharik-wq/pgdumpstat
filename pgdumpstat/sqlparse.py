"""Statement patterns and small parsers for plain pg_dump SQL scripts."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from pgdumpstat.ident import matching_paren, parse_qualified, split_top_level, unquote_identifier
from pgdumpstat.model import Column, ForeignKey

IDENT = r'(?:"(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_$]*)'
QUALIFIED = r"(?:{0}\.)?{0}".format(IDENT)

CREATE_TABLE = re.compile(
    r"^CREATE\s+(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({})\s*\(".format(QUALIFIED),
    re.IGNORECASE | re.DOTALL,
)
CREATE_VIEW = re.compile(
    r"^CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?(MATERIALIZED\s+)?VIEW\s+({})\s+AS\b".format(
        QUALIFIED
    ),
    re.IGNORECASE | re.DOTALL,
)
CREATE_SEQUENCE = re.compile(
    r"^CREATE\s+(?:TEMP(?:ORARY)?\s+)?SEQUENCE\s+(?:IF\s+NOT\s+EXISTS\s+)?({})".format(QUALIFIED),
    re.IGNORECASE,
)
CREATE_INDEX = re.compile(
    r"^CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?({})\s+ON\s+({})".format(
        IDENT, QUALIFIED
    ),
    re.IGNORECASE | re.DOTALL,
)
CREATE_FUNCTION = re.compile(
    r"^CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\s+({})\s*\(".format(QUALIFIED),
    re.IGNORECASE,
)
CREATE_TRIGGER = re.compile(
    r"^CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+({})\s+.*?\s+ON\s+({})".format(
        IDENT, QUALIFIED
    ),
    re.IGNORECASE | re.DOTALL,
)
CREATE_TRIGGER_FUNCTION = re.compile(
    r"^CREATE\s+(?:OR\s+REPLACE\s+)?TRIGGER\s+{}.*?\s+EXECUTE\s+(?:FUNCTION|PROCEDURE)\s+({})\s*\(".format(
        IDENT, QUALIFIED
    ),
    re.IGNORECASE | re.DOTALL,
)
CREATE_TYPE = re.compile(
    r"^CREATE\s+(TYPE|DOMAIN)\s+({})\b".format(QUALIFIED),
    re.IGNORECASE,
)
CREATE_DOMAIN_BASE = re.compile(
    r"^CREATE\s+DOMAIN\s+{}\s+AS\s+(\S+)".format(QUALIFIED),
    re.IGNORECASE | re.DOTALL,
)
CREATE_SCHEMA = re.compile(
    r"^CREATE\s+SCHEMA\s+(?:IF\s+NOT\s+EXISTS\s+)?({})(?:\s+AUTHORIZATION\s+({}))?".format(
        IDENT, IDENT
    ),
    re.IGNORECASE,
)
CREATE_EXTENSION = re.compile(
    r"^CREATE\s+EXTENSION\s+(?:IF\s+NOT\s+EXISTS\s+)?({})(?:\s+WITH\s+SCHEMA\s+({}))?".format(
        IDENT, IDENT
    ),
    re.IGNORECASE,
)
CREATE_DATABASE = re.compile(r"^CREATE\s+DATABASE\s+({})".format(IDENT), re.IGNORECASE)
CREATE_ROLE = re.compile(r"^CREATE\s+(?:USER|ROLE|GROUP)\s+({})".format(IDENT), re.IGNORECASE)
ALTER_ROLE = re.compile(r"^ALTER\s+(?:USER|ROLE|GROUP)\s+({})\b".format(IDENT), re.IGNORECASE)
CREATE_TABLESPACE = re.compile(r"^CREATE\s+TABLESPACE\s+({})".format(IDENT), re.IGNORECASE)

OWNER_TO = re.compile(
    r"^ALTER\s+(TABLE|VIEW|MATERIALIZED\s+VIEW|SEQUENCE|SCHEMA|FUNCTION|PROCEDURE|TYPE|DOMAIN"
    r"|INDEX|FOREIGN\s+TABLE|COLLATION|STATISTICS)\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?(.+?)"
    r"\s+OWNER\s+TO\s+({})\s*;?\s*$".format(IDENT),
    re.IGNORECASE | re.DOTALL,
)
OWNER_TO_EXTENSION = re.compile(
    r"^ALTER\s+EXTENSION\s+({})\s+OWNER\s+TO\s+({})\s*;?\s*$".format(IDENT, IDENT),
    re.IGNORECASE,
)
ALTER_DATABASE_OWNER = re.compile(
    r"^ALTER\s+DATABASE\s+({})\s+OWNER\s+TO\s+({})\s*;?\s*$".format(IDENT, IDENT),
    re.IGNORECASE,
)
ALTER_TABLE = re.compile(
    r"^ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?({})\s+(.*)$".format(QUALIFIED),
    re.IGNORECASE | re.DOTALL,
)
ALTER_TABLE_DEFAULT = re.compile(
    r"^ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?({})\s+ALTER\s+COLUMN\s+({})\s+SET\s+DEFAULT\s+(.+)$".format(
        QUALIFIED, IDENT
    ),
    re.IGNORECASE | re.DOTALL,
)
ALTER_TABLE_ATTACH = re.compile(
    r"^ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?({})\s+ATTACH\s+PARTITION\s+({})".format(
        QUALIFIED, QUALIFIED
    ),
    re.IGNORECASE | re.DOTALL,
)
TABLE_CONSTRAINT = re.compile(
    r"^CONSTRAINT\s+({})\s+(PRIMARY\s+KEY|UNIQUE|FOREIGN\s+KEY|CHECK|EXCLUDE)\s*(.*)$".format(
        IDENT
    ),
    re.IGNORECASE | re.DOTALL,
)
ADD_CONSTRAINT = re.compile(
    r"^ADD\s+CONSTRAINT\s+({})\s+(PRIMARY\s+KEY|UNIQUE|FOREIGN\s+KEY|CHECK|EXCLUDE)\s*(.*)$".format(
        IDENT
    ),
    re.IGNORECASE | re.DOTALL,
)
ALTER_SEQUENCE_OWNER = re.compile(
    r"^ALTER\s+SEQUENCE\s+({})\s+OWNER\s+TO\s+({})\s*;?\s*$".format(QUALIFIED, IDENT),
    re.IGNORECASE,
)
ALTER_SEQUENCE_OWNED_BY = re.compile(
    r"^ALTER\s+SEQUENCE\s+({})\s+OWNED\s+BY\s+(.+)$".format(QUALIFIED),
    re.IGNORECASE | re.DOTALL,
)
GRANT = re.compile(
    r"^GRANT\s+.+?\s+ON\s+.+?\s+TO\s+(.+?)(?:\s+WITH\s+GRANT\s+OPTION)?\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
COPY = re.compile(
    r"^COPY\s+({})\s*(?:\(([^)]*)\))?\s+FROM\s+stdin(?:\s+WITH\s*\(.*\))?\s*;?\s*$".format(
        QUALIFIED
    ),
    re.IGNORECASE | re.DOTALL,
)
INSERT = re.compile(
    r"^INSERT\s+INTO\s+({})\s*(?:\(([^)]*)\))?\s+VALUES\s*(.+?)\s*;?\s*$".format(QUALIFIED),
    re.IGNORECASE | re.DOTALL,
)
SETVAL = re.compile(
    r"^SELECT\s+pg_catalog\.setval\s*\(\s*'(.+?)'\s*,\s*(-?\d+)\s*,\s*(true|false)\s*\)",
    re.IGNORECASE,
)
COMMENT = re.compile(r"^COMMENT\s+ON\s+(.+)$", re.IGNORECASE | re.DOTALL)
COMMENT_KINDS = (
    "MATERIALIZED VIEW",
    "FOREIGN TABLE",
    "TEXT SEARCH CONFIGURATION",
    "TEXT SEARCH DICTIONARY",
    "TEXT SEARCH PARSER",
    "TEXT SEARCH TEMPLATE",
    "TABLE",
    "VIEW",
    "SCHEMA",
    "EXTENSION",
    "FUNCTION",
    "PROCEDURE",
    "TYPE",
    "DOMAIN",
    "INDEX",
    "COLUMN",
    "SEQUENCE",
    "DATABASE",
    "TRIGGER",
    "RULE",
    "POLICY",
)
CONSTRAINT_KEYWORDS = {"constraint", "primary", "unique", "check", "foreign", "exclude", "like"}
COLUMN_ATTRIBUTE_KEYWORDS = {
    "not",
    "null",
    "default",
    "primary",
    "unique",
    "check",
    "references",
    "constraint",
    "collate",
    "generated",
    "deferrable",
    "initially",
}
DATA_STATEMENTS = {
    "SET",
    "SELECT",
    "CREATE",
    "ALTER",
    "COMMENT",
    "GRANT",
    "REVOKE",
    "INSERT",
    "DROP",
    "LOCK",
    "UPDATE",
    "DELETE",
    "BEGIN",
    "COMMIT",
    "ANALYZE",
    "VACUUM",
    "REINDEX",
    "CLUSTER",
    "SECURITY",
    "REFRESH",
    "DO",
    "RESET",
    "START",
    "SAVEPOINT",
    "RELEASE",
    "ROLLBACK",
}
NEXTVAL = re.compile(r"nextval\s*\(\s*'((?:[^']|'')+)'\s*::\s*regclass\s*\)", re.IGNORECASE)
BUILTIN_SCHEMAS = {"public", "pg_catalog", "information_schema"}


def is_builtin_schema(name: str) -> bool:
    return name in BUILTIN_SCHEMAS or name.startswith("pg_")


def keyword_word(text: str, pos: int) -> Tuple[str, int]:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    start = pos
    while pos < len(text) and (text[pos].isalpha() or text[pos] == "_"):
        pos += 1
    return text[start:pos].lower(), pos


def first_word(statement: str) -> str:
    word, _ = keyword_word(statement, 0)
    return word.upper()


def read_column_list(text: str) -> List[str]:
    return [unquote_identifier(item) for item in split_top_level(text) if item.strip()]


def read_identifier_list(text: str) -> List[str]:
    return [unquote_identifier(item) for item in split_top_level(text) if item.strip()]


def split_column_definition(definition: str) -> Tuple[str, str, List[str]]:
    """Split ``name type [attributes]`` at top-level attribute keywords."""
    from pgdumpstat.ident import read_identifier

    text = definition.strip()
    name, pos = read_identifier(text, 0)
    type_start = pos
    while type_start < len(text) and text[type_start].isspace():
        type_start += 1
    pos = type_start
    depth = 0
    length = len(text)
    boundary: Optional[int] = None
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
            depth = max(0, depth - 1)
        elif depth == 0 and (char.isalpha() or char == "_"):
            word, after = keyword_word(text, pos)
            previous = text[pos - 1] if pos > 0 else " "
            if word in COLUMN_ATTRIBUTE_KEYWORDS and not (previous.isalnum() or previous == "_"):
                boundary = pos
                break
            pos = after
            continue
        pos += 1
    if boundary is None:
        return name, " ".join(text[type_start:].split()).rstrip(","), []
    return name, " ".join(text[type_start:boundary].split()), [text[boundary:].strip()]


def parse_foreign_key(clause: str, name: str, line: int) -> Optional[ForeignKey]:
    match = re.search(
        r"FOREIGN\s+KEY\s*\(([^)]*)\)\s*REFERENCES\s+({})\s*(?:\(([^)]*)\))?".format(QUALIFIED),
        clause,
        re.IGNORECASE | re.DOTALL,
    )
    if match is not None:
        target_schema, target_name = parse_qualified(match.group(2))
        return ForeignKey(
            name=name.strip('"'),
            columns=read_identifier_list(match.group(1)),
            target="{}.{}".format(target_schema, target_name),
            target_columns=read_identifier_list(match.group(3) or ""),
            line=line,
        )
    # Inline column constraint: "customer_id bigint REFERENCES shop.customers(id)".
    inline = re.search(
        r"REFERENCES\s+({})\s*(?:\(([^)]*)\))?".format(QUALIFIED),
        clause,
        re.IGNORECASE | re.DOTALL,
    )
    if inline is None:
        return None
    target_schema, target_name = parse_qualified(inline.group(1))
    return ForeignKey(
        name=name.strip('"'),
        columns=[],
        target="{}.{}".format(target_schema, target_name),
        target_columns=read_identifier_list(inline.group(2) or ""),
        line=line,
    )


def extract_constraint(rest: str, line: int) -> Tuple[str, List[str], Optional[ForeignKey]]:
    """Return ``(kind, columns, foreign_key)`` for an ADD CONSTRAINT clause."""
    match = ADD_CONSTRAINT.match(rest.strip())
    if match is None:
        return "", [], None
    name = match.group(1).strip('"')
    kind = " ".join(match.group(2).upper().split())
    body = match.group(3)
    if kind == "PRIMARY KEY":
        open_pos = body.find("(")
        if open_pos == -1:
            return kind, [], None
        return kind, read_column_list(body[open_pos + 1 : matching_paren(body, open_pos)]), None
    if kind == "UNIQUE":
        open_pos = body.find("(")
        if open_pos == -1:
            return kind, [], None
        return kind, read_column_list(body[open_pos + 1 : matching_paren(body, open_pos)]), None
    if kind == "FOREIGN KEY":
        return kind, [], parse_foreign_key(rest, name, line)
    return kind, [], None


def parse_columns(
    body: str, line: int
) -> Tuple[List[Column], List[str], List[ForeignKey], List[List[str]]]:
    """Parse a CREATE TABLE column list into columns, inline PK, FKs and UNIQUE sets."""
    columns: List[Column] = []
    primary_key: List[str] = []
    foreign_keys: List[ForeignKey] = []
    uniques: List[List[str]] = []
    for raw in split_top_level(body):
        definition = raw.strip()
        if not definition:
            continue
        word, _ = keyword_word(definition, 0)
        if word in CONSTRAINT_KEYWORDS:
            if word == "constraint":
                match = TABLE_CONSTRAINT.match(definition)
                if match:
                    constraint_name = match.group(1).strip('"')
                    kind = " ".join(match.group(2).upper().split())
                    rest = match.group(3)
                    open_pos = rest.find("(")
                    if kind in ("PRIMARY KEY", "UNIQUE") and open_pos != -1:
                        cols = read_column_list(rest[open_pos + 1 : matching_paren(rest, open_pos)])
                        if kind == "PRIMARY KEY" and not primary_key:
                            primary_key = cols
                        elif kind == "UNIQUE" and cols:
                            uniques.append(cols)
                    elif kind == "FOREIGN KEY":
                        fk = parse_foreign_key(definition, constraint_name, line)
                        if fk is not None:
                            foreign_keys.append(fk)
            else:
                pk = re.match(r"PRIMARY\s+KEY\s*\(([^)]*)\)", definition, re.IGNORECASE | re.DOTALL)
                if pk:
                    primary_key = read_column_list(pk.group(1))
                unique = re.match(r"UNIQUE\s*\(([^)]*)\)", definition, re.IGNORECASE | re.DOTALL)
                if unique:
                    cols = read_column_list(unique.group(1))
                    if cols:
                        uniques.append(cols)
                fk = parse_foreign_key(definition, "", line)
                if fk is not None:
                    foreign_keys.append(fk)
            continue
        column_name, column_type, attributes = split_column_definition(definition)
        joined = " ".join(attributes)
        not_null = bool(re.search(r"\bNOT\s+NULL\b", joined, re.IGNORECASE)) or bool(
            re.search(r"\bPRIMARY\s+KEY\b", joined, re.IGNORECASE)
        )
        default_match = re.search(
            r"\bDEFAULT\s+(.+?)(?=\s+(?:NOT\s+NULL|NULL|CHECK|REFERENCES|UNIQUE|PRIMARY|COLLATE"
            r"|GENERATED|CONSTRAINT|DEFERRABLE|INITIALLY)\b|$)",
            joined,
            re.IGNORECASE | re.DOTALL,
        )
        default = default_match.group(1).strip() if default_match else None
        columns.append(
            Column(name=column_name, type=column_type, not_null=not_null, default=default)
        )
        if re.search(r"\bPRIMARY\s+KEY\b", joined, re.IGNORECASE) and not primary_key:
            primary_key = [column_name]
        if re.search(r"\bUNIQUE\b", joined, re.IGNORECASE):
            uniques.append([column_name])
        if re.search(r"\bREFERENCES\b", joined, re.IGNORECASE):
            fk = parse_foreign_key(joined, "", line)
            if fk is not None:
                if not fk.columns:
                    fk.columns = [column_name]
                foreign_keys.append(fk)
    return columns, primary_key, foreign_keys, uniques


def parse_comment(statement: str) -> Optional[Tuple[str, List[str], Optional[str]]]:
    """Return ``(kind, identifiers, value)`` for a COMMENT ON statement."""
    from pgdumpstat.ident import read_identifier, unescape_literal

    match = COMMENT.match(statement.strip())
    if match is None:
        return None
    body = match.group(1).strip()
    kind = ""
    for candidate in COMMENT_KINDS:
        if body.upper().startswith(candidate + " "):
            kind = candidate
            body = body[len(candidate) :].lstrip()
            break
    if not kind:
        return None
    is_index = body.upper().rfind(" IS ")
    if is_index == -1:
        return None
    target = body[:is_index].strip()
    value = body[is_index + 4 :].strip().rstrip(";").strip()
    try:
        parsed = unescape_literal(value)
    except ValueError:
        return None
    try:
        if kind in ("EXTENSION", "DATABASE"):
            name, pos = read_identifier(target, 0)
            return kind, [name], parsed
        schema, name, pos = parse_qualified_with_rest(target)
        if kind == "COLUMN":
            dot = pos
            while dot < len(target) and target[dot].isspace():
                dot += 1
            if dot < len(target) and target[dot] == ".":
                column, _ = read_identifier(target, dot + 1)
                return kind, [schema, name, column], parsed
            return None
        if kind in ("FUNCTION", "PROCEDURE"):
            return kind, [schema, name], parsed
        return kind, [schema, name], parsed
    except ValueError:
        return None


def parse_qualified_with_rest(text: str) -> Tuple[str, str, int]:
    from pgdumpstat.ident import read_identifier

    first, pos = read_identifier(text, 0)
    look = pos
    while look < len(text) and text[look].isspace():
        look += 1
    if look < len(text) and text[look] == ".":
        second, end = read_identifier(text, look + 1)
        return first, second, end
    return "public", first, pos


def read_regclass(value: str) -> Tuple[str, str]:
    """Parse a relation name from a regclass literal like ``'shop.orders'``."""
    text = value.replace("''", "'").strip()
    # Strip nothing: regclass text is a possibly-quoted qualified identifier.
    schema, name, pos = parse_qualified_with_rest(text)
    if text[pos:].strip():
        raise ValueError("unexpected text in regclass value: {!r}".format(text))
    return schema, name
