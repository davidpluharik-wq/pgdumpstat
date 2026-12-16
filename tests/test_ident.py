"""Tests for SQL identifier, type and literal helpers."""

from __future__ import annotations

import unittest

from pgdumpstat.ident import (
    EXTENSION_TYPES,
    TYPE_PROVIDERS,
    is_ident_char,
    matching_paren,
    normalize_type,
    parse_qualified,
    qualified_text,
    read_identifier,
    read_qualified,
    split_top_level,
    unescape_literal,
    unquote_identifier,
)


class IdentifierTests(unittest.TestCase):
    def test_read_identifier_bare(self):
        self.assertEqual(read_identifier("shop_owner.rest", 0), ("shop_owner", 10))

    def test_read_identifier_skips_whitespace(self):
        self.assertEqual(read_identifier("   orders", 0), ("orders", 9))

    def test_read_identifier_quoted(self):
        self.assertEqual(read_identifier('"My Table".x', 0), ("My Table", 10))

    def test_read_identifier_quoted_escape(self):
        self.assertEqual(read_identifier('"a""b"', 0), ('a"b', 6))

    def test_read_identifier_allows_dollar(self):
        self.assertEqual(read_identifier("a$1 b", 0), ("a$1", 3))

    def test_read_identifier_errors(self):
        for text in ("", "   ", ".x", '"unterminated'):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    read_identifier(text, 0)

    def test_is_ident_char(self):
        self.assertTrue(is_ident_char("a"))
        self.assertTrue(is_ident_char("_"))
        self.assertTrue(is_ident_char("$"))
        self.assertFalse(is_ident_char("."))
        self.assertFalse(is_ident_char("-"))

    def test_read_qualified(self):
        self.assertEqual(read_qualified("shop.orders x", 0), ("shop", "orders", 11))
        self.assertEqual(read_qualified("orders x", 0, "audit"), ("audit", "orders", 6))
        self.assertEqual(read_qualified('"s"."t"', 0), ("s", "t", 7))
        self.assertEqual(read_qualified("shop . orders", 0), ("shop", "orders", 13))

    def test_parse_qualified(self):
        self.assertEqual(parse_qualified("public.orders"), ("public", "orders"))
        self.assertEqual(parse_qualified("orders"), ("public", "orders"))
        self.assertEqual(parse_qualified("orders", "shop"), ("shop", "orders"))
        self.assertEqual(parse_qualified('"Weird.Schema"."My.Table"'), ("Weird.Schema", "My.Table"))

    def test_parse_qualified_rejects_trailing_text(self):
        with self.assertRaises(ValueError) as caught:
            parse_qualified("public.orders extra")
        self.assertIn("unexpected text", str(caught.exception))

    def test_qualified_text(self):
        self.assertEqual(qualified_text("shop", "orders"), "shop.orders")

    def test_unquote_identifier(self):
        self.assertEqual(unquote_identifier("orders"), "orders")
        self.assertEqual(unquote_identifier('"orders"'), "orders")
        self.assertEqual(unquote_identifier('"a""b"'), 'a"b')
        self.assertEqual(unquote_identifier("  plain  "), "plain")
        self.assertEqual(unquote_identifier('"unclosed'), '"unclosed')


class SplittingTests(unittest.TestCase):
    def test_split_top_level_basic(self):
        self.assertEqual(split_top_level("a, b, c"), ["a", " b", " c"])

    def test_split_top_level_respects_parentheses(self):
        parts = split_top_level("a numeric(10,2), b text DEFAULT 'x,y', c integer[]")
        self.assertEqual(parts, ["a numeric(10,2)", " b text DEFAULT 'x,y'", " c integer[]"])

    def test_split_top_level_respects_quotes(self):
        parts = split_top_level("'a''b,c', \"d,e\", f")
        self.assertEqual(parts, ["'a''b,c'", ' "d,e"', " f"])

    def test_split_top_level_respects_dollar_quotes(self):
        parts = split_top_level("$$ a,b $$, c")
        self.assertEqual(parts, ["$$ a,b $$", " c"])

    def test_split_top_level_custom_separator(self):
        self.assertEqual(split_top_level("a + b", "+"), ["a ", " b"])

    def test_split_top_level_empty(self):
        self.assertEqual(split_top_level(""), [""])

    def test_split_top_level_unbalanced_open_paren(self):
        self.assertEqual(split_top_level("a (b, c"), ["a (b, c"])

    def test_matching_paren_simple(self):
        self.assertEqual(matching_paren("f(a, b)", 1), 6)

    def test_matching_paren_nested(self):
        text = "f(a, g(b, c), d)"
        self.assertEqual(matching_paren(text, 1), len(text) - 1)

    def test_matching_paren_strings_and_identifiers(self):
        text = "f(')', \"(\", x)"
        self.assertEqual(matching_paren(text, 1), len(text) - 1)

    def test_matching_paren_unbalanced(self):
        with self.assertRaises(ValueError):
            matching_paren("f(a, b", 1)


class LiteralAndTypeTests(unittest.TestCase):
    def test_unescape_literal(self):
        self.assertEqual(unescape_literal("'hello'"), "hello")
        self.assertEqual(unescape_literal("'it''s'"), "it's")
        self.assertIsNone(unescape_literal("NULL"))
        self.assertIsNone(unescape_literal(" null "))

    def test_unescape_literal_errors(self):
        for token in ("hello", "'unterminated", "'x' trailing", "''x"):
            with self.subTest(token=token):
                with self.assertRaises(ValueError):
                    unescape_literal(token)

    def test_normalize_type(self):
        self.assertEqual(normalize_type("integer"), "integer")
        self.assertEqual(normalize_type("CHARACTER VARYING(20)"), "character varying")
        self.assertEqual(normalize_type("timestamp(6) with time zone"), "timestamp")
        self.assertEqual(normalize_type("numeric(10,2)"), "numeric")
        self.assertEqual(normalize_type("public.citext"), "citext")
        self.assertEqual(normalize_type('"MySchema"."MyType"'), "mytype")
        self.assertEqual(normalize_type("text[]"), "text")
        self.assertEqual(normalize_type("integer[][]"), "integer")
        self.assertEqual(normalize_type("seg[]"), "seg")
        self.assertEqual(normalize_type('"Weird.Name"'), "weird.name")

    def test_normalize_type_leading_whitespace(self):
        self.assertEqual(normalize_type("  bigint  "), "bigint")

    def test_extension_type_map(self):
        self.assertEqual(TYPE_PROVIDERS["citext"], "citext")
        self.assertEqual(TYPE_PROVIDERS["hstore"], "hstore")
        self.assertEqual(TYPE_PROVIDERS["ltree"], "ltree")
        self.assertIn("lquery", EXTENSION_TYPES["ltree"])
        self.assertNotIn("seg[]", TYPE_PROVIDERS)
        for extension, names in EXTENSION_TYPES.items():
            for name in names:
                self.assertEqual(TYPE_PROVIDERS[name], extension)


if __name__ == "__main__":
    unittest.main()
