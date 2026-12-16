"""Examples, README output and packaging documentation stay in sync."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Dict

from pgdumpstat import __version__
from tests.support import ROOT, run_tool

EXAMPLES = ROOT / "examples"
EXPECTED_UNIT_TESTS = 426
EXAMPLE_FILES = [
    "issues.list",
    "issues.sql",
    "roles.txt",
    "shopdb.list",
    "shopdb.sql",
]

MIT_TEXT = (
    "MIT License\n"
    "\n"
    "Copyright (c) 2026 David Pluhařík\n"
    "\n"
    "Permission is hereby granted, free of charge, to any person obtaining a copy\n"
    'of this software and associated documentation files (the "Software"), to deal\n'
    "in the Software without restriction, including without limitation the rights\n"
    "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell\n"
    "copies of the Software, and to permit persons to whom the Software is\n"
    "furnished to do so, subject to the following conditions:\n"
    "\n"
    "The above copyright notice and this permission notice shall be included in all\n"
    "copies or substantial portions of the Software.\n"
    "\n"
    'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR\n'
    "IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,\n"
    "FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE\n"
    "AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER\n"
    "LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,\n"
    "OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE\n"
    "SOFTWARE.\n"
)


def normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def example_bytes(directory: Path) -> Dict[str, bytes]:
    return {name: (directory / name).read_bytes() for name in EXAMPLE_FILES}


class DemoGeneratorTests(unittest.TestCase):
    def test_make_demo_check_passes(self):
        proc = run_tool("tools/make_demo.py", "--check")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertEqual(proc.stdout, "examples/ is up to date (5 files)\n")
        self.assertEqual(proc.stderr, "")

    def test_example_directory_shape(self):
        names = sorted(path.name for path in EXAMPLES.iterdir())
        self.assertEqual(names, EXAMPLE_FILES)
        self.assertTrue(all((EXAMPLES / name).is_file() for name in EXAMPLE_FILES))
        roles = (EXAMPLES / "roles.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(roles[0], "# Roles that already exist on the target cluster.")
        self.assertEqual(roles[1:], ["shop_owner", "etl", "reporting"])
        self.assertIn("\\restrict ", (EXAMPLES / "shopdb.sql").read_text(encoding="utf-8"))
        self.assertIn("\\!", (EXAMPLES / "issues.sql").read_text(encoding="utf-8"))
        self.assertIn("TOC Entries: 43", (EXAMPLES / "shopdb.list").read_text(encoding="utf-8"))
        self.assertIn("TOC Entries: 7", (EXAMPLES / "issues.list").read_text(encoding="utf-8"))

    def test_generator_writes_and_checks_temporary_directory(self):
        with tempfile.TemporaryDirectory(prefix="pgdumpstat-demo-test-") as tmp:
            out = Path(tmp) / "examples"
            proc = run_tool("tools/make_demo.py", "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertEqual(proc.stdout, "wrote 5 files to {}\n".format(out))
            self.assertEqual(proc.stderr, "")
            self.assertEqual(example_bytes(out), example_bytes(EXAMPLES))
            check = run_tool("tools/make_demo.py", "--out", str(out), "--check")
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertEqual(check.stdout, "examples/ is up to date (5 files)\n")

    def test_generator_is_deterministic(self):
        with tempfile.TemporaryDirectory(prefix="pgdumpstat-demo-a-") as first:
            with tempfile.TemporaryDirectory(prefix="pgdumpstat-demo-b-") as second:
                for directory in (first, second):
                    proc = run_tool("tools/make_demo.py", "--out", directory)
                    self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                    self.assertEqual(proc.stderr, "")
                self.assertEqual(example_bytes(Path(first)), example_bytes(Path(second)))

    def test_check_detects_missing_or_changed_files(self):
        for case in ("missing_file", "changed_file", "empty_directory"):
            with self.subTest(case=case):
                with tempfile.TemporaryDirectory(prefix="pgdumpstat-demo-stale-") as tmp:
                    copy = Path(tmp) / "examples"
                    if case != "empty_directory":
                        copy.mkdir()
                        for name in EXAMPLE_FILES:
                            shutil.copy2(str(EXAMPLES / name), str(copy / name))
                    if case == "missing_file":
                        (copy / "roles.txt").unlink()
                        wanted = "roles.txt"
                    elif case == "changed_file":
                        path = copy / "shopdb.list"
                        path.write_text(
                            path.read_text(encoding="utf-8") + "; extra\n", encoding="utf-8"
                        )
                        wanted = "shopdb.list"
                    else:
                        wanted = None
                    proc = run_tool("tools/make_demo.py", "--out", str(copy), "--check")
                    self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                    self.assertEqual(proc.stderr, "")
                    self.assertTrue(proc.stdout.startswith("examples/ is out of date: "))
                    if wanted is None:
                        self.assertIn("shopdb.sql", proc.stdout)
                    else:
                        self.assertIn(wanted, proc.stdout)

    def test_check_missing_directory_or_regular_file(self):
        with tempfile.TemporaryDirectory(prefix="pgdumpstat-demo-missing-") as tmp:
            missing = Path(tmp) / "examples-not-here"
            proc = run_tool("tools/make_demo.py", "--out", str(missing), "--check")
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "")
            self.assertTrue(proc.stdout.startswith("examples/ is out of date: "))
            regular = Path(tmp) / "file"
            regular.write_text("x", encoding="utf-8")
            proc = run_tool("tools/make_demo.py", "--out", str(regular), "--check")
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "")
            self.assertTrue(proc.stdout.startswith("examples/ is out of date: "))


class DocumentationTests(unittest.TestCase):
    def readme(self) -> str:
        return (ROOT / "README.md").read_text(encoding="utf-8")

    def test_check_readme_script_matches_current_output(self):
        proc = run_tool("scripts/check_readme.py")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "6 of 6 documented command blocks match real output\n")
        self.assertEqual(proc.stderr, "")

    def test_readme_documents_sections_and_behavior(self):
        text = normalized(self.readme())
        for phrase in (
            "# pgdumpstat",
            "## Purpose",
            "## Problem",
            "## Features",
            "## How it works",
            "## Requirements",
            "## Installation",
            "## Quick start",
            "## CLI reference",
            "## JSON output",
            "## Configuration",
            "## Security notes",
            "## Limitations",
            "## Development",
            "## License",
            "pgdumpstat sql [--json] [--roles FILE] FILE",
            "pgdumpstat toc [--json] FILE",
            "pgdumpstat check [--json] [--roles FILE] FILE",
            "pgdumpstat sql examples/shopdb.sql",
            "pgdumpstat sql examples/issues.sql --roles examples/roles.txt",
            "pgdumpstat toc examples/shopdb.list",
            "pgdumpstat toc examples/issues.list",
            "pgdumpstat check examples/shopdb.sql",
            "--json",
            "--roles",
            "--version",
            "Python 3.9",
            "no third-party packages",
            "MIT",
            "0.1.0",
            "read-only",
            "offline",
            "deterministic",
            "COPY",
            "dollar-quoted",
            "Exit codes",
            "unsafe-meta-command",
            "fk-target-not-unique",
            "role-not-declared",
            "toc-duplicate-id",
            "toc-target-missing",
            "examples/shopdb.sql",
            "examples/roles.txt",
            "31 stable SQL finding codes",
            "10 finding codes",
            "pg_restore -l",
            "declared_entries",
            "unknown_statements",
            "The checked-in test suite has {} tests.".format(EXPECTED_UNIT_TESTS),
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("@@" + "media", text)
        self.assertNotIn("TO" + "DO", text)

    def test_readme_console_blocks_are_only_the_checked_ones(self):
        text = self.readme()
        blocks = text.split("```console\n")[1:]
        self.assertEqual(len(blocks), 6)
        commands = [block.splitlines()[0] for block in blocks]
        self.assertEqual(
            commands,
            [
                "$ pgdumpstat sql examples/shopdb.sql",
                "$ pgdumpstat sql examples/issues.sql",
                "$ pgdumpstat sql examples/issues.sql --roles examples/roles.txt",
                "$ pgdumpstat toc examples/shopdb.list",
                "$ pgdumpstat toc examples/issues.list",
                "$ pgdumpstat check examples/shopdb.sql",
            ],
        )

    def test_readme_json_example_matches_cli(self):
        text = self.readme()
        parts = text.split("```json\n")
        blocks = [part.split("```")[0] for part in parts[1:]]
        self.assertEqual(len(blocks), 1)
        documented = json.loads(blocks[0])
        proc = run_tool("-m", "pgdumpstat", "--json", "check", "examples/issues.list")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(json.loads(proc.stdout), documented)
        self.assertEqual(
            list(documented),
            [
                "ok",
                "file",
                "kind",
                "format",
                "database",
                "metadata",
                "declared_entries",
                "errors",
                "warnings",
                "findings",
                "stats",
                "types",
                "owners",
                "entries",
            ],
        )
        self.assertFalse(documented["ok"])
        self.assertEqual(documented["kind"], "toc")
        self.assertEqual(documented["errors"], 4)
        self.assertEqual(documented["warnings"], 1)
        self.assertEqual(len(documented["entries"]), 6)
        self.assertEqual(
            documented["stats"], {"entries": 6, "object_types": 4, "owners": 1, "max_dump_id": 3681}
        )

    def test_changelog_is_current(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(
            text.startswith("# Changelog\n\n## 0.1.0 — 2026-12-16\n\nInitial release.\n")
        )
        flat = normalized(text)
        for phrase in (
            "`pgdumpstat sql FILE [--roles FILE]`",
            "`pgdumpstat toc FILE`",
            "`pgdumpstat check FILE [--roles FILE]`",
            "31 stable SQL finding codes",
            "10 stable TOC finding codes",
            "COPY ... FROM stdin",
            "dollar-quoted bodies",
            "psql meta-commands",
            "globals SQL script",
            "`--json` is accepted before or after the subcommand",
            "matrix for Python 3.9, 3.11, 3.13 and 3.14",
            "Python 3.9+, zero runtime dependencies",
        ):
            self.assertIn(phrase, flat, phrase)
        self.assertEqual(
            text.rstrip("\n").splitlines()[-1],
            "- Python 3.9+, zero runtime dependencies, {} unit tests; MIT licensed.".format(
                EXPECTED_UNIT_TESTS
            ),
        )

    def test_ci_workflow_shape(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for phrase in (
            'python-version: ["3.9", "3.11", "3.13", "3.14"]',
            "actions/checkout@v7",
            "actions/setup-python@v7",
            "python -m pip install -e .",
            "python -m unittest discover -s tests -t . -v",
            "pgdumpstat --version",
            "pgdumpstat sql examples/shopdb.sql",
            "pgdumpstat --json sql examples/shopdb.sql",
            "pgdumpstat toc examples/shopdb.list",
            "pgdumpstat check examples/shopdb.sql",
            "pgdumpstat check examples/shopdb.list",
            "pgdumpstat sql examples/issues.sql",
            "pgdumpstat check examples/issues.sql --roles examples/roles.txt",
            "pgdumpstat toc examples/issues.list",
            "pgdumpstat check examples/missing.sql",
            "pgdumpstat check examples/shopdb.list --roles examples/roles.txt",
            "test $? -eq 1",
            "test $? -eq 2",
            'python-version: "3.12"',
            "python tools/make_demo.py --check",
            "python scripts/check_readme.py",
            "ruff==0.17.7",
            "ruff check .",
            "ruff format --check .",
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("license-does-not-exist", text)
        self.assertNotIn("pip install pytest", text)

    def test_publish_script_metadata(self):
        path = ROOT / "publish.sh"
        text = path.read_text(encoding="utf-8")
        for phrase in (
            'REPO="davidpluharik-wq/pgdumpstat"',
            "v0.1.0",
            "Offline analyzer for plain pg_dump SQL scripts and pg_restore TOC lists: table sizes, ownership, extensions and restore-order hazards.",
            '"postgresql","pg-dump","pg-restore","backup","restore","sql","cli","database"',
            "8 topics",
            "repository exists",
            "already exists",
            "set -euo pipefail",
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("git push --force", text)
        self.assertEqual(text.count('"names":'), 1)
        self.assertTrue(path.stat().st_mode & 0o111)
        proc = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class PackagingTests(unittest.TestCase):
    def pyproject(self) -> str:
        return (ROOT / "pyproject.toml").read_text(encoding="utf-8")

    def test_readme_is_shipped_as_project_readme(self):
        pyproject = self.pyproject()
        self.assertIn('readme = "README.md"', pyproject)
        self.assertIn('pgdumpstat = "pgdumpstat.cli:main"', pyproject)
        self.assertIn('license-files = ["LICENSE"]', pyproject)
        manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for phrase in (
            "include LICENSE",
            "include README.md",
            "include CHANGELOG.md",
            "include pgdumpstat/py.typed",
            "include examples/shopdb.sql",
            "include examples/shopdb.list",
            "include examples/issues.sql",
            "include examples/issues.list",
            "include examples/roles.txt",
            "recursive-include tests *.py",
            "recursive-include scripts *.py",
            "recursive-include tools *.py",
        ):
            self.assertIn(phrase, manifest, phrase)
        self.assertNotIn("recursive-include examples", manifest)

    def test_pyproject_metadata(self):
        pyproject = self.pyproject()
        for phrase in (
            'name = "pgdumpstat"',
            'version = "0.1.0"',
            'requires-python = ">=3.9"',
            'license = "MIT"',
            "David Pluhařík",
            "https://github.com/davidpluharik-wq/pgdumpstat",
            "Offline analyzer for plain pg_dump SQL scripts",
            "line-length = 100",
            'target-version = "py39"',
            'select = ["E", "F", "I", "B"]',
            'ignore = ["E501"]',
            'known-first-party = ["pgdumpstat"]',
            'pgdumpstat = ["py.typed"]',
            'packages = ["pgdumpstat"]',
            '"postgresql"',
            '"pg-dump"',
            '"backup"',
            '"restore"',
            '"sql"',
            '"cli"',
        ):
            self.assertIn(phrase, pyproject, phrase)

    def test_no_runtime_dependencies_declared(self):
        pyproject = self.pyproject()
        self.assertNotIn("dependencies =", pyproject)
        self.assertNotIn("[project.optional-dependencies]", pyproject)

    def test_package_imports_only_stdlib(self):
        allowed = {
            "__future__",
            "argparse",
            "dataclasses",
            "json",
            "pathlib",
            "re",
            "sys",
            "typing",
            "pgdumpstat",
        }
        for path in sorted((ROOT / "pgdumpstat").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module.split(".")[0]]
                for name in names:
                    self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_package_module_list(self):
        names = sorted(path.name for path in (ROOT / "pgdumpstat").glob("*.py"))
        self.assertEqual(
            names,
            [
                "__init__.py",
                "__main__.py",
                "cli.py",
                "errors.py",
                "ident.py",
                "loader.py",
                "model.py",
                "render.py",
                "sqldump.py",
                "sqlparse.py",
                "sqlscan.py",
                "toc.py",
            ],
        )

    def test_tools_and_scripts_import_only_stdlib(self):
        allowed = {"__future__", "argparse", "pathlib", "subprocess", "sys", "typing"}
        for directory in ("tools", "scripts"):
            for path in sorted((ROOT / directory).glob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    names = []
                    if isinstance(node, ast.Import):
                        names = [alias.name.split(".")[0] for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        names = [node.module.split(".")[0]]
                    for name in names:
                        self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_tests_import_only_stdlib_or_package(self):
        allowed = {
            "__future__",
            "ast",
            "contextlib",
            "io",
            "json",
            "os",
            "pathlib",
            "re",
            "shutil",
            "subprocess",
            "sys",
            "tempfile",
            "typing",
            "unittest",
            "pgdumpstat",
            "tests",
        }
        for path in sorted((ROOT / "tests").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module.split(".")[0]]
                for name in names:
                    self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_version_is_consistent(self):
        self.assertEqual(__version__, "0.1.0")
        init = (ROOT / "pgdumpstat" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('__version__ = "0.1.0"', init)
        self.assertTrue((ROOT / "pgdumpstat" / "py.typed").is_file())
        self.assertEqual((ROOT / "pgdumpstat" / "py.typed").read_bytes(), b"")
        self.assertEqual((ROOT / "LICENSE").read_text(encoding="utf-8"), MIT_TEXT)


if __name__ == "__main__":
    unittest.main()
