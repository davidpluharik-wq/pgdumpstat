"""Shared helpers for pgdumpstat tests: CLI runners and temporary inputs."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent


def run_tool(*args: str, timeout: float = 25.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return run_tool("-m", "pgdumpstat", *args)


def invoke_cli(*args: str) -> Tuple[int, str, str]:
    from pgdumpstat.cli import main

    stdout = io.StringIO()
    stderr = io.StringIO()
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(list(args))
    except SystemExit as exc:
        code = int(exc.code or 0)
    return code, stdout.getvalue(), stderr.getvalue()


class TempDirTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="pgdumpstat-test-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)

    def write(self, name: str, content: str) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def write_bytes(self, name: str, content: bytes) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path


def dump_header(
    server: str = "18.7 (Debian 18.7-1)",
    dumped_by: str = "18.7 (Debian 18.7-1)",
    cluster: bool = False,
    restrict: bool = True,
) -> str:
    lines: List[str] = []
    if cluster:
        lines.extend(["--", "-- PostgreSQL database cluster dump", "--", ""])
    else:
        lines.extend(["--", "-- PostgreSQL database dump", "--", ""])
    if restrict:
        lines.extend(["\\restrict 0123456789abcdef", ""])
    if server:
        lines.append("-- Dumped from database version {}".format(server))
    if dumped_by:
        lines.append("-- Dumped by pg_dump version {}".format(dumped_by))
    lines.extend(
        [
            "",
            "SET client_encoding = 'UTF8';",
            "SELECT pg_catalog.set_config('search_path', '', false);",
            "",
        ]
    )
    return "\n".join(lines) + "\n"
