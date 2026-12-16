"""Tests for the SQL dump scanner."""

from __future__ import annotations

import unittest

from pgdumpstat.sqlscan import ScanEvent, scan_sql


class ScanSqlTests(unittest.TestCase):
    def test_empty_input(self):
        self.assertEqual(scan_sql(""), [])

    def test_comments_and_blank_lines_are_skipped(self):
        events = scan_sql("-- leading\n\n/* block\ncomment */\nSELECT 1;\n-- trailing\n")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].kind, "sql")
        self.assertEqual(events[0].text, "SELECT 1;")

    def test_statement_line_numbers(self):
        events = scan_sql("SELECT 1;\n\nSELECT\n  2;\n")
        self.assertEqual(
            [(item.line, item.text) for item in events], [(1, "SELECT 1;"), (3, "SELECT\n  2;")]
        )

    def test_semicolon_in_single_quoted_string(self):
        events = scan_sql("SELECT 'a;b';\nSELECT 2;\n")
        self.assertEqual([item.text for item in events], ["SELECT 'a;b';", "SELECT 2;"])

    def test_doubled_quote_in_string(self):
        events = scan_sql("SELECT 'it''s; fine';\n")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].text, "SELECT 'it''s; fine';")

    def test_escaped_quote_in_e_string(self):
        events = scan_sql("SELECT E'it\\'s; ok';\nSELECT 2;\n")
        self.assertEqual([item.text for item in events], ["SELECT E'it\\'s; ok';", "SELECT 2;"])

    def test_backslash_is_not_escape_in_standard_string(self):
        events = scan_sql("SELECT 'a\\';\nSELECT 2;\n")
        # In a standard string the backslash is literal, so the quote closes the string.
        self.assertEqual([item.text for item in events], ["SELECT 'a\\';", "SELECT 2;"])

    def test_quoted_identifier_with_semicolon(self):
        events = scan_sql('CREATE TABLE "odd;name" (id int);\n')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].text, 'CREATE TABLE "odd;name" (id int);')

    def test_escaped_quote_in_identifier(self):
        events = scan_sql('CREATE TABLE "a""b" (id int);\n')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].text, 'CREATE TABLE "a""b" (id int);')

    def test_dollar_quoted_function_body(self):
        sql = "CREATE FUNCTION f() RETURNS int LANGUAGE sql AS $$ SELECT 1; $$;\nSELECT 2;\n"
        events = scan_sql(sql)
        self.assertEqual(len(events), 2)
        self.assertIn("SELECT 1;", events[0].text)
        self.assertEqual(events[1].text, "SELECT 2;")

    def test_tagged_dollar_quote(self):
        sql = "CREATE FUNCTION f() RETURNS text LANGUAGE sql AS $body$ SELECT '$$;'; $body$;\n"
        events = scan_sql(sql)
        self.assertEqual(len(events), 1)
        self.assertIn("$body$", events[0].text)

    def test_dollar_sign_inside_identifier_is_not_dollar_quote(self):
        events = scan_sql("SELECT a$b FROM t;\nSELECT 2;\n")
        self.assertEqual([item.text for item in events], ["SELECT a$b FROM t;", "SELECT 2;"])

    def test_meta_commands_at_line_start(self):
        events = scan_sql("\\restrict abc\nSET x = 1;\n\\unrestrict abc\n")
        self.assertEqual([item.kind for item in events], ["meta", "sql", "meta"])
        self.assertEqual(events[0].text, "\\restrict abc")
        self.assertEqual(events[2].text, "\\unrestrict abc")
        self.assertEqual([item.line for item in events], [1, 2, 3])

    def test_meta_command_with_leading_whitespace(self):
        events = scan_sql("  \\connect demo\n")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].text, "\\connect demo")

    def test_meta_command_crlf_stripped(self):
        events = scan_sql("\\connect demo\r\n")
        self.assertEqual(events[0].text, "\\connect demo")

    def test_meta_command_without_newline(self):
        events = scan_sql("\\connect demo")
        self.assertEqual(events[0].kind, "meta")
        self.assertEqual(events[0].text, "\\connect demo")

    def test_backslash_inside_sql_is_not_meta(self):
        events = scan_sql("SELECT 1 + 1;\n")
        self.assertEqual(events[0].kind, "sql")
        events = scan_sql("SELECT '\\x';\n")
        self.assertEqual(events[0].kind, "sql")
        self.assertEqual(events[0].text, "SELECT '\\x';")

    def test_copy_block(self):
        sql = "COPY shop.t (a, b) FROM stdin;\n1\tx\n2\ty\n\\.\nSELECT 1;\n"
        events = scan_sql(sql)
        self.assertEqual([item.kind for item in events], ["copy", "sql"])
        copy = events[0]
        self.assertEqual(copy.text, "COPY shop.t (a, b) FROM stdin;")
        self.assertEqual(copy.data, ["1\tx", "2\ty"])
        self.assertEqual(copy.line, 1)
        self.assertEqual(copy.data_line, 2)
        self.assertEqual(events[1].line, 5)

    def test_copy_block_variants(self):
        sql = "copy t from STDIN;\na\n\\.\n"
        events = scan_sql(sql)
        self.assertEqual(events[0].kind, "copy")
        self.assertEqual(events[0].data, ["a"])
        sql = "COPY t FROM stdin WITH (FORMAT text);\na\n\\.\n"
        events = scan_sql(sql)
        self.assertEqual(events[0].kind, "copy")
        self.assertEqual(events[0].data, ["a"])

    def test_copy_block_empty(self):
        events = scan_sql("COPY t (a) FROM stdin;\n\\.\n")
        self.assertEqual(events[0].kind, "copy")
        self.assertEqual(events[0].data, [])

    def test_copy_block_terminator_requires_exact_line(self):
        sql = "COPY t FROM stdin;\nrow\n\\. not-a-terminator\n\\.\n"
        events = scan_sql(sql)
        self.assertEqual(events[0].data, ["row", "\\. not-a-terminator"])

    def test_copy_block_strips_cr(self):
        events = scan_sql("COPY t FROM stdin;\r\n1\tx\r\n\\.\r\n")
        self.assertEqual(events[0].data, ["1\tx"])

    def test_copy_not_from_stdin_is_a_plain_statement(self):
        events = scan_sql("COPY t (a) FROM '/tmp/data.csv';\n")
        self.assertEqual(events[0].kind, "sql")
        self.assertIn("'/tmp/data.csv'", events[0].text)

    def test_copy_block_without_terminator_raises(self):
        with self.assertRaises(ValueError) as caught:
            scan_sql("COPY t FROM stdin;\n1\n2\n")
        self.assertIn("no \\. terminator", str(caught.exception))
        self.assertIn("line 2", str(caught.exception))

    def test_unterminated_string_raises(self):
        with self.assertRaises(ValueError) as caught:
            scan_sql("SELECT 'oops;\n")
        self.assertIn("unterminated string literal at line 1", str(caught.exception))

    def test_unterminated_quoted_identifier_raises(self):
        with self.assertRaises(ValueError) as caught:
            scan_sql('SELECT "oops;\n')
        self.assertIn("unterminated quoted identifier at line 1", str(caught.exception))

    def test_unterminated_dollar_quote_raises(self):
        with self.assertRaises(ValueError) as caught:
            scan_sql("SELECT $$ oops;\n")
        self.assertIn("unterminated dollar-quoted body at line 1", str(caught.exception))

    def test_unterminated_block_comment_raises(self):
        with self.assertRaises(ValueError) as caught:
            scan_sql("SELECT 1; /* oops\n")
        self.assertIn("unterminated block comment", str(caught.exception))

    def test_nested_block_comments(self):
        events = scan_sql("/* outer /* inner */ still */ SELECT 1;\n")
        self.assertEqual([item.text for item in events], ["SELECT 1;"])

    def test_trailing_comment_and_whitespace_after_statement_is_fine(self):
        events = scan_sql("SELECT 1;\n-- done\n")
        self.assertEqual(len(events), 1)

    def test_statement_missing_semicolon_raises(self):
        with self.assertRaises(ValueError) as caught:
            scan_sql("SELECT 1")
        self.assertIn("no terminating semicolon", str(caught.exception))
        self.assertIn("line 1", str(caught.exception))

    def test_statement_missing_semicolon_after_comment_raises(self):
        with self.assertRaises(ValueError):
            scan_sql("SELECT 1\n-- trailing comment\n")

    def test_empty_statement_is_emitted(self):
        events = scan_sql(";\nSELECT 1;\n")
        self.assertEqual(events[0].text, ";")
        self.assertEqual(events[1].text, "SELECT 1;")

    def test_scan_event_defaults(self):
        event = ScanEvent("sql", "SELECT 1;", 1)
        self.assertEqual(event.data, [])
        self.assertEqual(event.data_line, 0)


if __name__ == "__main__":
    unittest.main()
