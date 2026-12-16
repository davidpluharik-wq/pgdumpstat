"""End-to-end tests for the pgdumpstat command line interface."""

from __future__ import annotations

import json
import unittest

from pgdumpstat import __version__
from pgdumpstat.loader import analyze_file
from pgdumpstat.render import render_check, render_sql, render_toc
from tests.support import ROOT, TempDirTestCase, invoke_cli, run_cli

EXAMPLES = ROOT / "examples"


class VersionAndUsageTests(unittest.TestCase):
    def test_version(self):
        proc = run_cli("--version")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "pgdumpstat {}\n".format(__version__))
        self.assertEqual(proc.stderr, "")

    def test_version_matches_expected(self):
        self.assertEqual(__version__, "0.1.0")

    def test_top_level_help(self):
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stderr, "")
        for phrase in (
            "usage: pgdumpstat",
            "Offline analyzer for plain pg_dump/pg_dumpall SQL scripts",
            "sql       analyze a plain pg_dump or pg_dumpall SQL script",
            "toc       analyze the output of pg_restore -l",
            "check     auto-detect SQL dump or TOC list and print findings only",
            "--json",
            "--version",
        ):
            self.assertIn(phrase, proc.stdout)

    def test_subcommand_help(self):
        expectations = {
            "sql": [
                "usage: pgdumpstat sql",
                "FILE",
                "--roles FILE",
                "--json",
                "one role name per line",
            ],
            "toc": ["usage: pgdumpstat toc", "FILE", "--json", "pg_restore -l"],
            "check": ["usage: pgdumpstat check", "FILE", "--roles FILE", "--json", "auto-detect"],
        }
        for command, phrases in expectations.items():
            with self.subTest(command=command):
                proc = run_cli(command, "--help")
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, "")
                for phrase in phrases:
                    self.assertIn(phrase, proc.stdout)
        toc_help = run_cli("toc", "--help").stdout
        self.assertNotIn("--roles", toc_help)

    def test_no_command(self):
        proc = run_cli()
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "pgdumpstat: a command is required (sql, toc, check)\n")

    def test_unknown_command(self):
        proc = run_cli("explain")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(
            proc.stderr.startswith("pgdumpstat: argument COMMAND: invalid choice: 'explain'")
        )

    def test_missing_file_argument(self):
        for args in (("sql",), ("toc",), ("check",), ("sql", "--json")):
            with self.subTest(args=args):
                proc = run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
                self.assertIn("the following arguments are required: FILE", proc.stderr)
                self.assertTrue(proc.stderr.startswith("pgdumpstat: "))

    def test_unknown_option(self):
        proc = run_cli("sql", "examples/shopdb.sql", "--bogus")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("unrecognized arguments: --bogus", proc.stderr)

    def test_toc_rejects_roles_option(self):
        proc = run_cli("toc", "examples/shopdb.list", "--roles", "examples/roles.txt")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("unrecognized arguments: --roles", proc.stderr)


class SqlCommandTests(unittest.TestCase):
    def test_clean_sql(self):
        proc = run_cli("sql", "examples/shopdb.sql")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertTrue(
            proc.stdout.startswith("examples/shopdb.sql (PostgreSQL dump, plain SQL)\n")
        )
        self.assertIn(
            "4 tables, 14 rows, 461 bytes of data; 2 schemas, 2 extensions, 3 roles\n", proc.stdout
        )
        self.assertTrue(proc.stdout.endswith("no findings\n"))

    def test_clean_sql_with_roles(self):
        proc = run_cli("sql", "examples/shopdb.sql", "--roles", "examples/roles.txt")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("roles: etl, reporting, shop_owner", proc.stdout)
        self.assertTrue(proc.stdout.endswith("no findings\n"))

    def test_issue_sql_exits_one(self):
        proc = run_cli("sql", "examples/issues.sql")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertTrue(
            proc.stdout.startswith("examples/issues.sql (PostgreSQL dump, plain SQL)\n")
        )
        self.assertIn("  public.notes     1     21  ghost_owner  id\n", proc.stdout)
        self.assertIn("9 findings: 7 errors, 2 warnings\n", proc.stdout)
        self.assertIn("error [unsafe-meta-command] line 19:", proc.stdout)
        self.assertIn("warning [old-pg-dump] line 6:", proc.stdout)

    def test_issue_sql_with_roles(self):
        proc = run_cli("sql", "examples/issues.sql", "--roles", "examples/roles.txt")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("10 findings: 8 errors, 2 warnings\n", proc.stdout)
        self.assertIn("error [role-not-declared] line 59:", proc.stdout)

    def test_missing_file(self):
        proc = run_cli("sql", "examples/missing.sql")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(
            proc.stderr, "pgdumpstat: cannot read examples/missing.sql: no such file\n"
        )

    def test_directory_input(self):
        proc = run_cli("sql", "examples")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "pgdumpstat: cannot read examples: is a directory\n")

    def test_missing_roles_file(self):
        proc = run_cli("sql", "examples/shopdb.sql", "--roles", "examples/nope.txt")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(
            proc.stderr,
            "pgdumpstat: cannot read roles file examples/nope.txt: No such file or directory\n",
        )

    def test_toc_list_given_to_sql(self):
        proc = run_cli("sql", "examples/shopdb.list")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(
            proc.stderr.startswith("pgdumpstat: examples/shopdb.list: statement starting at line")
        )

    def test_json_before_and_after_subcommand(self):
        before = run_cli("--json", "sql", "examples/shopdb.sql")
        after = run_cli("sql", "examples/shopdb.sql", "--json")
        self.assertEqual(before.returncode, 0, before.stderr)
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertEqual(before.stderr, "")
        self.assertEqual(before.stdout, after.stdout)
        self.assertTrue(before.stdout.endswith("\n"))
        data = json.loads(before.stdout)
        self.assertEqual(data["ok"], True)
        self.assertEqual(data["kind"], "sql")
        self.assertEqual(data["file"], "examples/shopdb.sql")
        self.assertEqual(data["stats"]["tables"], 4)
        self.assertEqual(len(data["tables"]), 4)
        self.assertEqual(data["tables"][0]["qualified"], "audit.order_log")

    def test_json_issues_exit_one(self):
        proc = run_cli("--json", "sql", "examples/issues.sql")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stderr, "")
        data = json.loads(proc.stdout)
        self.assertEqual(data["ok"], False)
        self.assertEqual((data["errors"], data["warnings"]), (7, 2))
        self.assertEqual(data["findings"][0]["code"], "old-pg-dump")
        self.assertEqual(data["pg_dump_version"], "16.4")

    def test_json_with_roles(self):
        proc = run_cli("sql", "examples/issues.sql", "--json", "--roles", "examples/roles.txt")
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertEqual(data["roles_file"], "examples/roles.txt")
        self.assertEqual((data["errors"], data["warnings"]), (8, 2))
        self.assertIn("role-not-declared", [item["code"] for item in data["findings"]])

    def test_json_equals_renderer_data(self):
        proc = run_cli("--json", "sql", "examples/shopdb.sql")
        document = analyze_file(EXAMPLES / "shopdb.sql")
        # The CLI reports the path as given; the renderer is fed the same label.
        from pgdumpstat.render import sql_to_dict

        expected = sql_to_dict(document)
        expected["file"] = "examples/shopdb.sql"
        self.assertEqual(json.loads(proc.stdout), expected)

    def test_text_output_matches_renderer(self):
        proc = run_cli("sql", "examples/issue" + "s.sql")
        self.assertEqual(proc.returncode, 1)
        document = analyze_file(EXAMPLES / "issues.sql")
        document.source = "examples/issues.sql"
        self.assertEqual(proc.stdout, render_sql(document))


class TocCommandTests(unittest.TestCase):
    def test_clean_toc(self):
        proc = run_cli("toc", "examples/shopdb.list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertTrue(
            proc.stdout.startswith(
                "examples/shopdb.list (pg_restore TOC list, CUSTOM, database shopdb)\n"
            )
        )
        self.assertIn("43 entries; 18 object types, 3 owners\n", proc.stdout)
        self.assertTrue(proc.stdout.endswith("no findings\n"))

    def test_issue_toc_exits_one(self):
        proc = run_cli("toc", "examples/issues.list")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertIn("5 findings: 4 errors, 1 warning\n", proc.stdout)
        self.assertIn("error [toc-order] line 17:", proc.stdout)

    def test_json_toc(self):
        proc = run_cli("toc", "examples/shopdb.list", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        data = json.loads(proc.stdout)
        self.assertEqual(data["ok"], True)
        self.assertEqual(data["kind"], "toc")
        self.assertEqual(data["file"], "examples/shopdb.list")
        self.assertEqual(data["format"], "CUSTOM")
        self.assertEqual(data["database"], "shopdb")
        self.assertEqual(data["declared_entries"], 43)
        self.assertEqual(data["stats"]["entries"], 43)
        self.assertEqual(len(data["entries"]), 43)
        self.assertEqual(data["entries"][0]["type"], "SCHEMA")

    def test_json_before_subcommand_with_findings(self):
        proc = run_cli("--json", "toc", "examples/issues.list")
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertEqual(data["ok"], False)
        self.assertEqual((data["errors"], data["warnings"]), (4, 1))
        self.assertEqual(len(data["findings"]), 5)

    def test_sql_file_given_to_toc(self):
        proc = run_cli("toc", "examples/shopdb.sql")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(
            proc.stderr, "pgdumpstat: examples/shopdb.sql: not a pg_restore TOC list\n"
        )

    def test_text_output_matches_renderer(self):
        proc = run_cli("toc", "examples/issues.list")
        document = analyze_file(EXAMPLES / "issues.list")
        document.source = "examples/issues.list"
        self.assertEqual(proc.stdout, render_toc(document))


class CheckCommandTests(unittest.TestCase):
    def test_clean_sql(self):
        proc = run_cli("check", "examples/shopdb.sql")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "examples/shopdb.sql: no findings\n")
        self.assertEqual(proc.stderr, "")

    def test_clean_toc(self):
        proc = run_cli("check", "examples/shopdb.list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "examples/shopdb.list: no findings\n")
        self.assertEqual(proc.stderr, "")

    def test_issue_sql(self):
        proc = run_cli("check", "examples/issues.sql")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stderr, "")
        lines = proc.stdout.splitlines()
        self.assertEqual(lines[0], "examples/issues.sql: 7 errors, 2 warnings")
        self.assertTrue(lines[1].startswith("warning [old-pg-dump] "))
        self.assertTrue(any(line.startswith("error [unsafe-meta-command] ") for line in lines))
        self.assertEqual(sum(1 for line in lines if line.startswith("error ")), 7)
        self.assertEqual(len(lines), 10)

    def test_issue_toc(self):
        proc = run_cli("check", "examples/issues.list")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stderr, "")
        lines = proc.stdout.splitlines()
        self.assertEqual(lines[0], "examples/issues.list: 4 errors, 1 warning")
        self.assertEqual(len(lines), 6)
        self.assertIn("[toc-order]", proc.stdout)

    def test_roles_with_sql(self):
        proc = run_cli("check", "examples/issues.sql", "--roles", "examples/roles.txt")
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stdout.startswith("examples/issues.sql: 8 errors, 2 warnings\n"))
        self.assertIn("error [role-not-declared] line 59:", proc.stdout)

    def test_roles_rejected_for_detected_toc(self):
        proc = run_cli("check", "examples/shopdb.list", "--roles", "examples/roles.txt")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "pgdumpstat: --roles applies only to SQL dumps\n")

    def test_missing_roles_file(self):
        proc = run_cli("check", "examples/shopdb.sql", "--roles", "examples/nope.txt")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("pgdumpstat: cannot read roles file examples/nope.txt", proc.stderr)

    def test_json_kind_follows_detection(self):
        sql_proc = run_cli("check", "examples/shopdb.sql", "--json")
        toc_proc = run_cli("--json", "check", "examples/shopdb.list")
        self.assertEqual(sql_proc.returncode, 0, sql_proc.stderr)
        self.assertEqual(toc_proc.returncode, 0, toc_proc.stderr)
        self.assertEqual(json.loads(sql_proc.stdout)["kind"], "sql")
        self.assertEqual(json.loads(toc_proc.stdout)["kind"], "toc")
        self.assertEqual(json.loads(toc_proc.stdout)["stats"]["entries"], 43)

    def test_json_findings_and_roles(self):
        proc = run_cli("check", "examples/issues.sql", "--json", "--roles", "examples/roles.txt")
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertEqual(data["kind"], "sql")
        self.assertEqual((data["errors"], data["warnings"]), (8, 2))
        self.assertEqual(data["roles_file"], "examples/roles.txt")

    def test_json_toc_findings(self):
        proc = run_cli("--json", "check", "examples/issues.list")
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertEqual(data["kind"], "toc")
        self.assertEqual(data["errors"], 4)
        self.assertEqual(len(data["findings"]), 5)

    def test_text_matches_render_check(self):
        proc = run_cli("check", "examples/issues.list")
        document = analyze_file(EXAMPLES / "issues.list")
        document.source = "examples/issues.list"
        self.assertEqual(proc.stdout, render_check(document))


class ErrorHandlingTests(TempDirTestCase):
    def test_parse_error_file_in_message(self):
        path = self.write("bad.sql", "SELECT 'oops;\n")
        proc = run_cli("sql", str(path))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(
            proc.stderr, "pgdumpstat: {}: unterminated string literal at line 1\n".format(path)
        )

    def test_invalid_utf8(self):
        path = self.write_bytes("bad.sql", b"\xff\xfe\x00bad")
        proc = run_cli("sql", str(path))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("pgdumpstat: {}: not valid UTF-8 text".format(path), proc.stderr)

    def test_roles_parse_error(self):
        roles = self.write("roles.txt", "ok\nbad name\n")
        proc = run_cli("sql", "examples/shopdb.sql", "--roles", str(roles))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(
            proc.stderr,
            "pgdumpstat: {}:2: unexpected text after role name\n".format(roles),
        )

    def test_comment_only_toc_is_a_parse_error(self):
        path = self.write("empty.list", ";\n; nothing here\n")
        proc = run_cli("toc", str(path))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "pgdumpstat: {}: not a pg_restore TOC list\n".format(path))

    def test_empty_sql_file_is_clean(self):
        path = self.write("empty.sql", "")
        proc = run_cli("sql", str(path))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("{} (PostgreSQL dump, plain SQL)\n".format(path), proc.stdout)
        self.assertIn(
            "0 tables, 0 rows, 0 bytes of data; 0 schemas, 0 extensions, 0 roles\n", proc.stdout
        )
        self.assertIn("tables: none\n", proc.stdout)
        self.assertTrue(proc.stdout.endswith("no findings\n"))

    def test_json_errors_write_nothing_to_stdout(self):
        proc = run_cli("--json", "sql", "examples/missing.sql")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(
            proc.stderr, "pgdumpstat: cannot read examples/missing.sql: no such file\n"
        )

    def test_main_returns_exit_codes(self):
        code, stdout, stderr = invoke_cli("sql", str(EXAMPLES / "shopdb.sql"))
        self.assertEqual((code, stderr), (0, ""))
        self.assertTrue(stdout.startswith("{} (".format(EXAMPLES / "shopdb.sql")))
        code, stdout, stderr = invoke_cli("sql", str(EXAMPLES / "issues.sql"))
        self.assertEqual(code, 1)
        self.assertEqual(stderr, "")
        code, stdout, stderr = invoke_cli("sql", str(EXAMPLES / "missing.sql"))
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("cannot read", stderr)

    def test_main_returns_two_without_command(self):
        code, stdout, stderr = invoke_cli()
        self.assertEqual((code, stdout), (2, ""))
        self.assertEqual(stderr, "pgdumpstat: a command is required (sql, toc, check)\n")

    def test_main_version_exits_zero(self):
        code, stdout, stderr = invoke_cli("--version")
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(stdout, "pgdumpstat 0.1.0\n")

    def test_absolute_path_is_shown(self):
        proc = run_cli("check", str(EXAMPLES / "shopdb.list"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "{}: no findings\n".format(EXAMPLES / "shopdb.list"))


if __name__ == "__main__":
    unittest.main()
