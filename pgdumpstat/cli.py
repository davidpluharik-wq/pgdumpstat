"""Command line interface for pgdumpstat."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Sequence

from pgdumpstat import __version__
from pgdumpstat.errors import InputError, PgDumpStatError
from pgdumpstat.loader import analyze_file
from pgdumpstat.model import Dump
from pgdumpstat.render import (
    render_check,
    render_sql,
    render_toc,
    sql_to_dict,
    to_dict,
    toc_to_dict,
)


class CliParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        sys.stderr.write("pgdumpstat: {}\n".format(message))
        raise SystemExit(2)


def dump_json(data: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, indent=2) + "\n")


def build_parser() -> CliParser:
    parser = CliParser(
        prog="pgdumpstat",
        description=(
            "Offline analyzer for plain pg_dump/pg_dumpall SQL scripts and pg_restore -l "
            "TOC lists: table sizes, ownership, extensions, restore-order hazards and "
            "missing targets."
        ),
    )
    parser.add_argument("--version", action="version", version="pgdumpstat {}".format(__version__))
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="emit JSON instead of text (accepted before or after the subcommand)",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    common = CliParser(add_help=False)
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="emit JSON instead of text",
    )

    sql = subparsers.add_parser(
        "sql",
        parents=[common],
        help="analyze a plain pg_dump or pg_dumpall SQL script",
        description=(
            "Parse a plain SQL dump and report tables, ownership, extensions, roles and "
            "restore-order hazards. Exits 1 when any finding is reported."
        ),
    )
    sql.add_argument("file", metavar="FILE", help="plain SQL dump file")
    sql.add_argument(
        "--roles",
        metavar="FILE",
        help="file with one role name per line (or a globals SQL dump) known to exist on target",
    )
    sql.set_defaults(func=cmd_sql)

    toc = subparsers.add_parser(
        "toc",
        parents=[common],
        help="analyze the output of pg_restore -l",
        description=(
            "Parse a pg_restore -l table-of-contents listing and report object counts, "
            "owners and restore-order hazards. Exits 1 when any finding is reported."
        ),
    )
    toc.add_argument("file", metavar="FILE", help="pg_restore -l listing")
    toc.set_defaults(func=cmd_toc)

    check = subparsers.add_parser(
        "check",
        parents=[common],
        help="auto-detect SQL dump or TOC list and print findings only",
        description=(
            "Read FILE, auto-detect whether it is a plain SQL dump or a pg_restore TOC "
            "list, and print only its findings. Exits 1 when any finding is reported."
        ),
    )
    check.add_argument("file", metavar="FILE", help="SQL dump or TOC list")
    check.add_argument(
        "--roles",
        metavar="FILE",
        help="roles file for SQL dumps (ignored for TOC lists)",
    )
    check.set_defaults(func=cmd_check)

    return parser


def _analyze(args: argparse.Namespace, kind: str) -> Any:
    path = Path(args.file)
    if not path.exists():
        raise InputError("cannot read {}: no such file".format(path))
    if path.is_dir():
        raise InputError("cannot read {}: is a directory".format(path))
    roles_path = Path(args.roles) if getattr(args, "roles", None) else None
    if kind == "toc" and roles_path is not None:
        raise InputError("--roles applies only to SQL dumps")
    document = analyze_file(path, roles_path, kind)
    if kind == "sql" and not isinstance(document, Dump):
        raise InputError("{} is not an SQL dump".format(path))
    return document


def cmd_sql(args: argparse.Namespace) -> int:
    dump = _analyze(args, "sql")
    if args.json:
        dump_json(sql_to_dict(dump))
    else:
        sys.stdout.write(render_sql(dump))
    return 0 if dump.ok else 1


def cmd_toc(args: argparse.Namespace) -> int:
    document = _analyze(args, "toc")
    if args.json:
        dump_json(toc_to_dict(document))
    else:
        sys.stdout.write(render_toc(document))
    return 0 if document.ok else 1


def cmd_check(args: argparse.Namespace) -> int:
    document = _analyze(args, "auto")
    if args.json:
        dump_json(to_dict(document))
    else:
        sys.stdout.write(render_check(document))
    return 0 if document.ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "command", None):
        parser.error("a command is required (sql, toc, check)")
    try:
        return int(args.func(args))
    except PgDumpStatError as exc:
        sys.stderr.write("pgdumpstat: {}\n".format(exc))
        return exc.exit_code
