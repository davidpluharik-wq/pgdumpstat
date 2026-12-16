"""Tests for loader entry points, auto-detection and role files."""

from __future__ import annotations

import unittest
from pathlib import Path

from pgdumpstat.errors import InputError, ParseError
from pgdumpstat.loader import analyze_file, load_roles, read_text
from pgdumpstat.model import Dump, TocDocument
from tests.support import ROOT, TempDirTestCase

EXAMPLES = ROOT / "examples"


class RoleFileTests(TempDirTestCase):
    def test_text_roles_file(self):
        path = self.write(
            "roles.txt",
            '# roles that exist\n-- another comment\n\nshop_owner\n"Role One"\nreporting\n',
        )
        roles = load_roles(path)
        self.assertEqual(sorted(roles), ["Role One", "reporting", "shop_owner"])
        self.assertEqual(roles["shop_owner"].declared_line, 4)
        self.assertEqual(roles["shop_owner"].first_context, "roles file")
        self.assertEqual(roles["Role One"].declared_line, 5)
        self.assertTrue(all(role.declared for role in roles.values()))

    def test_roles_file_without_trailing_newline(self):
        roles = load_roles(self.write("roles.txt", "alice"))
        self.assertEqual(sorted(roles), ["alice"])
        self.assertEqual(roles["alice"].declared_line, 1)

    def test_roles_file_semicolon_is_stripped(self):
        roles = load_roles(self.write("roles.txt", "alice;\nbob;\n"))
        self.assertEqual(sorted(roles), ["alice", "bob"])

    def test_globals_sql_roles_file(self):
        path = self.write(
            "globals.sql",
            "--\n-- PostgreSQL database cluster dump\n--\n\n"
            "\\restrict abc\n\n"
            "SET default_transaction_read_only = off;\n"
            "SET client_encoding = 'UTF8';\n\n"
            "CREATE ROLE etl;\n"
            "ALTER ROLE etl WITH NOSUPERUSER INHERIT NOLOGIN;\n"
            'CREATE ROLE "Shop Owner";\n'
            'ALTER ROLE "Shop Owner" WITH LOGIN;\n'
            "COMMENT ON ROLE etl IS 'loads data';\n"
            "GRANT reporting TO etl;\n"
            "CREATE DATABASE shopdb;\n"
            "\\unrestrict abc\n",
        )
        roles = load_roles(path)
        self.assertEqual(sorted(roles), ["Shop Owner", "etl"])
        self.assertEqual(roles["etl"].declared_line, 10)
        self.assertEqual(roles["Shop Owner"].declared_line, 12)
        self.assertTrue(all(role.declared for role in roles.values()))

    def test_role_line_with_trailing_text_is_rejected(self):
        path = self.write("roles.txt", "alice\nbob extra\n")
        with self.assertRaises(ParseError) as caught:
            load_roles(path)
        self.assertIn("{}:2: unexpected text after role name".format(path), str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_invalid_role_identifier_is_rejected(self):
        path = self.write("roles.txt", '"unterminated\n')
        with self.assertRaises(ParseError) as caught:
            load_roles(path)
        self.assertIn("{}:1: expected a role name".format(path), str(caught.exception))

    def test_missing_roles_file(self):
        path = self.tmp / "missing.txt"
        with self.assertRaises(InputError) as caught:
            load_roles(path)
        self.assertIn("cannot read roles file", str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_roles_file_continuation_lines_are_skipped(self):
        roles = load_roles(self.write("globals.sql", "CREATE ROLE alice WITH (\n    LOGIN\n);\n"))
        self.assertEqual(sorted(roles), ["alice"])
        roles = load_roles(
            self.write("more.sql", "ALTER ROLE bob WITH (\n    NOLOGIN\n);\nCREATE ROLE carol;\n")
        )
        self.assertEqual(sorted(roles), ["carol"])

    def test_empty_roles_file(self):
        self.assertEqual(load_roles(self.write("roles.txt", "\n# nothing\n")), {})


class AnalyzeFileTests(TempDirTestCase):
    def test_auto_detects_sql_example(self):
        document = analyze_file(EXAMPLES / "shopdb.sql")
        self.assertIsInstance(document, Dump)
        self.assertEqual(document.issues, [])

    def test_auto_detects_toc_example(self):
        document = analyze_file(EXAMPLES / "shopdb.list")
        self.assertIsInstance(document, TocDocument)
        self.assertEqual(document.issues, [])

    def test_explicit_kinds(self):
        self.assertIsInstance(analyze_file(EXAMPLES / "shopdb.sql", kind="sql"), Dump)
        self.assertIsInstance(analyze_file(EXAMPLES / "shopdb.list", kind="toc"), TocDocument)

    def test_auto_detects_partial_toc_header(self):
        path = self.write(
            "partial.list", ";\n;     TOC Entries: 1\n;\n1; 2615 10 SCHEMA - shop alice\n"
        )
        document = analyze_file(path)
        self.assertIsInstance(document, TocDocument)
        self.assertEqual(document.issues, [])

    def test_leading_semicolon_sql_is_not_a_toc(self):
        path = self.write("odd.sql", "; SELECT 1;\nSELECT 2;\n")
        document = analyze_file(path)
        self.assertIsInstance(document, Dump)
        self.assertEqual(document.issues, [])

    def test_toc_detection_requires_semicolon_first_line(self):
        path = self.write(
            "late.list",
            "garbage\n; Archive created at 2026-01-01\n;\n1; 2615 10 SCHEMA - shop alice\n",
        )
        document = analyze_file(path, kind="toc")
        self.assertIsInstance(document, TocDocument)
        self.assertEqual([issue.code for issue in document.issues], ["toc-malformed-line"])

    def test_roles_file_applied_to_sql(self):
        document = analyze_file(EXAMPLES / "issues.sql", EXAMPLES / "roles.txt")
        self.assertIsInstance(document, Dump)
        self.assertEqual(document.roles_file, str(EXAMPLES / "roles.txt"))
        self.assertIn("role-not-declared", [issue.code for issue in document.issues])

    def test_roles_rejected_for_toc(self):
        with self.assertRaises(InputError) as caught:
            analyze_file(EXAMPLES / "shopdb.list", EXAMPLES / "roles.txt")
        self.assertIn("--roles applies only to SQL dumps", str(caught.exception))

    def test_forced_toc_roles_rejected(self):
        with self.assertRaises(InputError):
            analyze_file(EXAMPLES / "shopdb.sql", "roles.txt", kind="toc")

    def test_unknown_kind(self):
        with self.assertRaises(InputError) as caught:
            analyze_file(EXAMPLES / "shopdb.sql", kind="bogus")
        self.assertIn("unknown input kind 'bogus'", str(caught.exception))

    def test_toc_that_is_only_comments_is_a_parse_error(self):
        path = self.write("empty.list", ";\n; nothing else\n")
        with self.assertRaises(ParseError) as caught:
            analyze_file(path, kind="toc")
        self.assertIn("not a pg_restore TOC list", str(caught.exception))

    def test_missing_file(self):
        path = self.tmp / "nope.sql"
        with self.assertRaises(InputError) as caught:
            analyze_file(path)
        self.assertIn("cannot read {}".format(path), str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_directory_is_an_input_error(self):
        with self.assertRaises(InputError) as caught:
            analyze_file(self.tmp)
        self.assertIn("cannot read", str(caught.exception))

    def test_invalid_utf8(self):
        path = self.write_bytes("bad.sql", b"\xff\xfe\x00bad")
        with self.assertRaises(ParseError) as caught:
            analyze_file(path)
        self.assertIn("{}: not valid UTF-8 text".format(path), str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_invalid_utf8_in_roles_file(self):
        roles = self.write_bytes("roles.bin", b"\xff\xfe")
        good = self.write("good.sql", "SELECT 1;\n")
        with self.assertRaises(UnicodeDecodeError):
            analyze_file(good, roles)

    def test_parse_error_mentions_path(self):
        path = self.write("broken.sql", "SELECT 'unterminated\n")
        with self.assertRaises(ParseError) as caught:
            analyze_file(path)
        self.assertIn(
            "{}: unterminated string literal at line 1".format(path), str(caught.exception)
        )

    def test_read_text_returns_source(self):
        path = self.write("plain.sql", "SELECT 1;\n")
        self.assertEqual(read_text(path), "SELECT 1;\n")
        self.assertEqual(read_text(Path(path)), "SELECT 1;\n")


if __name__ == "__main__":
    unittest.main()
