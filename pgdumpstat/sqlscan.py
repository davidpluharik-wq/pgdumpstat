"""Split pg_dump plain SQL text into statements, meta commands and COPY data."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
COPY_FROM_STDIN = re.compile(
    r"^COPY\s+.+\s+FROM\s+stdin(?:\s+WITH\s*\(.*\))?\s*;?$", re.IGNORECASE | re.DOTALL
)


@dataclass
class ScanEvent:
    """One statement, psql meta command or COPY block found in the input."""

    kind: str
    text: str
    line: int
    data: List[str] = field(default_factory=list)
    data_line: int = 0


def _is_ident_char(char: str) -> bool:
    return char.isalnum() or char in "_$"


def _matches_dollar_quote(text: str, pos: int) -> Optional[str]:
    match = DOLLAR_TAG.match(text, pos)
    if match is None:
        return None
    return match.group(0)


def _is_copy_statement(text: str) -> bool:
    compact = " ".join(text.split())
    return bool(COPY_FROM_STDIN.match(compact))


def _skip_comment(text: str, pos: int) -> int:
    """Return the position after a comment starting at ``pos``, or ``pos`` if none."""
    if text.startswith("--", pos):
        end = text.find("\n", pos)
        return len(text) if end == -1 else end + 1
    if text.startswith("/*", pos):
        depth = 1
        cursor = pos + 2
        length = len(text)
        while cursor < length and depth:
            if text.startswith("/*", cursor):
                depth += 1
                cursor += 2
            elif text.startswith("*/", cursor):
                depth -= 1
                cursor += 2
            else:
                cursor += 1
        if depth:
            raise ValueError("unterminated block comment")
        return cursor
    return pos


def scan_sql(text: str) -> List[ScanEvent]:
    """Scan pg_dump text into ordered events.

    Single-quoted literals, double-quoted identifiers, dollar-quoted bodies and
    comments are respected so semicolons inside them never split a statement.
    psql backslash commands are returned as ``meta`` events. ``COPY ... FROM
    stdin;`` statements are returned as ``copy`` events with the raw data lines
    that follow, or raise ``ValueError`` if the ``\\.`` terminator is missing.
    """
    events: List[ScanEvent] = []
    length = len(text)
    pos = 0
    line = 1
    start: Optional[int] = None
    start_line = 1
    at_line_start = True

    def consume(count: int) -> None:
        nonlocal pos, line, at_line_start
        chunk = text[pos : pos + count]
        line += chunk.count("\n")
        pos += count
        if count and chunk:
            newline = chunk.rfind("\n")
            if newline != -1:
                at_line_start = chunk[newline + 1 :].strip() == ""
            else:
                at_line_start = at_line_start and chunk.strip() == ""

    while pos < length:
        char = text[pos]

        if start is None:
            if char == "\n":
                consume(1)
                at_line_start = True
                continue
            if char in " \t\r\f\v":
                consume(1)
                continue
            if at_line_start and char == "\\":
                end = text.find("\n", pos)
                if end == -1:
                    end = length
                meta = text[pos:end].rstrip("\r")
                events.append(ScanEvent("meta", meta, line))
                consume(end - pos)
                continue
            comment_end = _skip_comment(text, pos)
            if comment_end != pos:
                consume(comment_end - pos)
                continue
            start = pos
            start_line = line

        char = text[pos]
        if char == "'":
            cursor = pos + 1
            escaped = (
                pos > 0 and text[pos - 1] in "Ee" and (pos < 2 or not _is_ident_char(text[pos - 2]))
            )
            while cursor < length:
                current = text[cursor]
                if escaped and current == "\\":
                    cursor += 2
                    continue
                if current == "'":
                    if cursor + 1 < length and text[cursor + 1] == "'":
                        cursor += 2
                        continue
                    cursor += 1
                    break
                cursor += 1
            else:
                raise ValueError("unterminated string literal at line {}".format(start_line))
            consume(cursor - pos)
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
            else:
                raise ValueError("unterminated quoted identifier at line {}".format(start_line))
            consume(cursor - pos)
            continue
        if char == "$":
            tag = _matches_dollar_quote(text, pos)
            if tag is not None:
                end = text.find(tag, pos + len(tag))
                if end == -1:
                    raise ValueError(
                        "unterminated dollar-quoted body at line {}".format(start_line)
                    )
                consume(end + len(tag) - pos)
                continue
        comment_end = _skip_comment(text, pos)
        if comment_end != pos:
            consume(comment_end - pos)
            continue
        if char == ";":
            statement = text[start : pos + 1].strip()
            consume(1)
            if _is_copy_statement(statement):
                newline = text.find("\n", pos)
                if newline == -1:
                    newline = length
                consume(newline - pos)
                if pos < length:
                    consume(1)
                data_start = line
                rows: List[str] = []
                terminated = False
                while pos < length:
                    newline = text.find("\n", pos)
                    if newline == -1:
                        raw = text[pos:]
                        next_pos = length
                    else:
                        raw = text[pos:newline]
                        next_pos = newline + 1
                    row = raw[:-1] if raw.endswith("\r") else raw
                    consume(next_pos - pos)
                    if row == "\\.":
                        terminated = True
                        break
                    rows.append(row)
                if not terminated:
                    raise ValueError(
                        "COPY data starting at line {} has no \\. terminator".format(data_start)
                    )
                events.append(ScanEvent("copy", statement, start_line, rows, data_start))
            else:
                events.append(ScanEvent("sql", statement, start_line))
            start = None
            continue
        consume(1)

    if start is not None:
        tail = text[start:].strip()
        if tail and not all(
            line.strip().startswith("--") or not line.strip() for line in tail.splitlines()
        ):
            raise ValueError(
                "statement starting at line {} has no terminating semicolon".format(start_line)
            )
    return events
