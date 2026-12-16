"""Errors raised while reading dumps and TOC lists."""

from __future__ import annotations


class PgDumpStatError(Exception):
    exit_code = 2


class InputError(PgDumpStatError):
    """Bad arguments, missing files or unreadable input."""


class ParseError(PgDumpStatError):
    """Input is not a recognizable pg_dump or pg_restore list document."""
