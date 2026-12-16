"""Public entry points: analyze SQL dumps and TOC lists from text or files."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional, Union

from pgdumpstat.errors import InputError, ParseError
from pgdumpstat.ident import read_identifier, unquote_identifier
from pgdumpstat.model import Dump, RoleUse, TocDocument
from pgdumpstat.sqldump import _Builder
from pgdumpstat.sqlparse import CREATE_ROLE
from pgdumpstat.toc import parse_toc

SQL_STATEMENT_KEYWORDS = {
    "ALTER",
    "BEGIN",
    "COMMENT",
    "COMMIT",
    "DROP",
    "GRANT",
    "RESET",
    "REVOKE",
    "SELECT",
    "SET",
}


def load_roles(path: Union[str, Path]) -> Dict[str, RoleUse]:
    """Read role names from a text file (one per line) or a globals SQL dump."""
    role_path = Path(path)
    try:
        text = role_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(
            "cannot read roles file {}: {}".format(role_path, exc.strerror or exc)
        ) from exc
    roles: Dict[str, RoleUse] = {}
    continued_statement = False
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("--"):
            continue
        if continued_statement:
            if ";" in stripped:
                continued_statement = False
            continue
        line = stripped.rstrip(";").strip()
        if not line:
            continue
        if line.startswith("\\") or line.startswith("(") or line.startswith(")"):
            continue
        match = CREATE_ROLE.match(line)
        if match is not None:
            name = unquote_identifier(match.group(1))
            if ";" not in stripped:
                continued_statement = True
        elif line.upper().startswith("CREATE ") or line.split(None, 1)[0].upper() in (
            SQL_STATEMENT_KEYWORDS
        ):
            if ";" not in stripped:
                continued_statement = True
            continue
        else:
            try:
                name, pos = read_identifier(line, 0)
            except ValueError as exc:
                raise ParseError(
                    "{}:{}: expected a role name, got {!r}".format(role_path, number, line)
                ) from exc
            if line[pos:].strip():
                raise ParseError("{}:{}: unexpected text after role name".format(role_path, number))
        roles[name] = RoleUse(name=name, declared_line=number, first_context="roles file")
    return roles


def analyze_sql(
    text: str,
    source: str = "",
    roles: Optional[Dict[str, RoleUse]] = None,
    roles_file: Optional[str] = None,
) -> Dump:
    """Analyze the text of a plain ``pg_dump`` or ``pg_dumpall`` script."""
    builder = _Builder(text, source, roles)
    dump = builder.build()
    dump.roles_file = roles_file
    return dump


def analyze_toc(text: str, source: str = "") -> TocDocument:
    """Analyze the output of ``pg_restore -l``."""
    return parse_toc(text, source)


def read_text(path: Union[str, Path]) -> str:
    source = Path(path)
    try:
        return source.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError("cannot read {}: {}".format(source, exc.strerror or exc)) from exc
    except UnicodeDecodeError as exc:
        raise ParseError("{}: not valid UTF-8 text ({})".format(source, exc)) from exc


def analyze_file(
    path: Union[str, Path],
    roles_path: Optional[Union[str, Path]] = None,
    kind: str = "auto",
) -> Union[Dump, TocDocument]:
    """Analyze a dump script or TOC list from a file.

    ``kind`` may be ``sql``, ``toc`` or ``auto``. Auto detection treats a file
    that begins with ``;`` header comments and contains ``TOC Entries`` or
    ``;     dbname:`` metadata as a TOC list and everything else as SQL.
    """
    source = Path(path)
    text = read_text(source)
    if kind == "auto":
        head = text.lstrip()[:200]
        looks_like_toc = head.startswith(";") and (
            "Archive created at" in text[:1200] or "TOC Entries:" in text[:1200]
        )
        kind = "toc" if looks_like_toc else "sql"
    if kind == "toc":
        if roles_path is not None:
            raise InputError("--roles applies only to SQL dumps")
        document = analyze_toc(text, str(source))
        if not document.entries and not document.metadata:
            raise ParseError("{}: not a pg_restore TOC list".format(source))
        return document
    if kind != "sql":
        raise InputError("unknown input kind {!r}".format(kind))
    roles = load_roles(roles_path) if roles_path is not None else None
    return analyze_sql(
        text,
        str(source),
        roles,
        str(roles_path) if roles_path is not None else None,
    )
