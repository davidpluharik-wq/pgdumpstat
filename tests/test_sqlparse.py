"""Tests for SQL statement patterns and small parsers."""

from __future__ import annotations

import unittest

from pgdumpstat.sqlparse import (
    extract_constraint,
    first_word,
    is_builtin_schema,
    keyword_word,
    parse_columns,
    parse_comment,
    parse_foreign_key,
    parse_qualified_with_rest,
    read_column_list,
    read_regclass,
    split_column_definition,
)


class ColumnDefinitionTests(unittest.TestCase):
    def test_simple_column(self):
        self.assertEqual(split_column_definition("id integer"), ("id", "integer", []))

    def test_quoted_column_name(self):
        self.assertEqual(split_column_definition('"Order Id" bigint'), ("Order Id", "bigint", []))

    def test_type_with_parentheses_and_comma(self):
        name, column_type, attributes = split_column_definition("total numeric(10,2)")
        self.assertEqual((name, column_type, attributes), ("total", "numeric(10,2)", []))

    def test_type_with_spaces(self):
        name, column_type, _ = split_column_definition("created_at timestamp with time zone")
        self.assertEqual(name, "created_at")
        self.assertEqual(column_type, "timestamp with time zone")

    def test_constraints_split_from_type(self):
        name, column_type, attributes = split_column_definition(
            "created_at timestamp with time zone DEFAULT '2026-01-01 00:00:00+00'::timestamp NOT NULL"
        )
        self.assertEqual(name, "created_at")
        self.assertEqual(column_type, "timestamp with time zone")
        self.assertEqual(len(attributes), 1)
        self.assertIn("DEFAULT", attributes[0])
        self.assertIn("NOT NULL", attributes[0])

    def test_attribute_keyword_inside_parens_is_not_boundary(self):
        name, column_type, attributes = split_column_definition(
            "x numeric DEFAULT (coalesce(nullif(1, 0), 0))"
        )
        self.assertEqual((name, column_type), ("x", "numeric"))
        self.assertEqual(len(attributes), 1)
        self.assertTrue(attributes[0].startswith("DEFAULT"))

    def test_attribute_keyword_inside_string_is_not_boundary(self):
        name, column_type, attributes = split_column_definition(
            "label text DEFAULT 'not null' NOT NULL"
        )
        self.assertEqual(column_type, "text")
        self.assertEqual(len(attributes), 1)
        self.assertIn("'not null'", attributes[0])

    def test_type_name_starting_with_keyword_prefix(self):
        name, column_type, _ = split_column_definition("note notes_column")
        self.assertEqual((name, column_type), ("note", "notes_column"))


class ForeignKeyTests(unittest.TestCase):
    def test_named_table_constraint(self):
        fk = parse_foreign_key(
            "FOREIGN KEY (customer_id) REFERENCES shop.customers(id)", "orders_customer_fkey", 12
        )
        self.assertIsNotNone(fk)
        self.assertEqual(fk.name, "orders_customer_fkey")
        self.assertEqual(fk.columns, ["customer_id"])
        self.assertEqual(fk.target, "shop.customers")
        self.assertEqual(fk.target_columns, ["id"])
        self.assertEqual(fk.line, 12)

    def test_composite_columns_and_unqualified_target(self):
        fk = parse_foreign_key('FOREIGN KEY (a, "B") REFERENCES items (x, y)', '"fk"', 4)
        self.assertEqual(fk.columns, ["a", "B"])
        self.assertEqual(fk.target, "public.items")
        self.assertEqual(fk.target_columns, ["x", "y"])

    def test_target_without_columns(self):
        fk = parse_foreign_key("FOREIGN KEY (a) REFERENCES t", "fk", 1)
        self.assertEqual(fk.target_columns, [])

    def test_inline_references(self):
        fk = parse_foreign_key("NOT NULL REFERENCES shop.orders(id)", "", 9)
        self.assertIsNotNone(fk)
        self.assertEqual(fk.columns, [])
        self.assertEqual(fk.target, "shop.orders")
        self.assertEqual(fk.target_columns, ["id"])

    def test_non_foreign_key(self):
        self.assertIsNone(parse_foreign_key("CHECK (x > 0)", "c", 1))


class ParseColumnsTests(unittest.TestCase):
    def test_basic_columns(self):
        columns, primary_key, foreign_keys, uniques = parse_columns(
            "id integer NOT NULL, name text, created_at timestamptz DEFAULT now() NOT NULL", 7
        )
        self.assertEqual([column.name for column in columns], ["id", "name", "created_at"])
        self.assertEqual([column.type for column in columns], ["integer", "text", "timestamptz"])
        self.assertEqual([column.not_null for column in columns], [True, False, True])
        self.assertEqual(columns[2].default, "now()")
        self.assertEqual(primary_key, [])
        self.assertEqual(foreign_keys, [])
        self.assertEqual(uniques, [])

    def test_inline_primary_key(self):
        columns, primary_key, _, uniques = parse_columns("id bigserial PRIMARY KEY, body text", 3)
        self.assertEqual(primary_key, ["id"])
        self.assertTrue(columns[0].not_null)
        self.assertEqual(columns[0].type, "bigserial")
        self.assertEqual(uniques, [])

    def test_inline_unique(self):
        _, _, _, uniques = parse_columns("email citext NOT NULL UNIQUE", 3)
        self.assertEqual(uniques, [["email"]])

    def test_inline_references(self):
        _, _, foreign_keys, _ = parse_columns(
            "order_id bigint NOT NULL REFERENCES shop.orders(id) ON DELETE CASCADE", 3
        )
        self.assertEqual(len(foreign_keys), 1)
        self.assertEqual(foreign_keys[0].columns, ["order_id"])
        self.assertEqual(foreign_keys[0].target, "shop.orders")
        self.assertEqual(foreign_keys[0].target_columns, ["id"])

    def test_table_level_primary_key(self):
        _, primary_key, _, _ = parse_columns("a integer, b integer, PRIMARY KEY (a, b)", 3)
        self.assertEqual(primary_key, ["a", "b"])

    def test_named_table_constraints(self):
        body = (
            'a integer, b integer, "c" text, '
            "CONSTRAINT pk PRIMARY KEY (a), "
            "CONSTRAINT uq UNIQUE (b, c), "
            "CONSTRAINT fk FOREIGN KEY (b) REFERENCES other(id), "
            "CONSTRAINT chk CHECK ((a > 0))"
        )
        _, primary_key, foreign_keys, uniques = parse_columns(body, 8)
        self.assertEqual(primary_key, ["a"])
        self.assertEqual(uniques, [["b", "c"]])
        self.assertEqual(len(foreign_keys), 1)
        self.assertEqual(foreign_keys[0].name, "fk")
        self.assertEqual(foreign_keys[0].target, "public.other")
        self.assertEqual(foreign_keys[0].line, 8)

    def test_unnamed_table_constraints(self):
        body = (
            "a integer, b integer, UNIQUE (a), "
            "PRIMARY KEY (b), FOREIGN KEY (a) REFERENCES other(id)"
        )
        _, primary_key, foreign_keys, uniques = parse_columns(body, 8)
        self.assertEqual(primary_key, ["b"])
        self.assertEqual(uniques, [["a"]])
        self.assertEqual(foreign_keys[0].columns, ["a"])

    def test_defaults_with_casts_and_spaces(self):
        columns, _, _, _ = parse_columns(
            "status shop.order_status DEFAULT 'new'::shop.order_status NOT NULL, "
            "placed_at timestamptz DEFAULT '2026-01-01 00:00:00+00'::timestamptz NOT NULL",
            4,
        )
        self.assertEqual(columns[0].default, "'new'::shop.order_status")
        self.assertEqual(columns[1].default, "'2026-01-01 00:00:00+00'::timestamptz")

    def test_serial_default_with_nextval(self):
        columns, _, _, _ = parse_columns(
            "id bigint DEFAULT nextval('shop.id_seq'::regclass) NOT NULL", 2
        )
        self.assertEqual(columns[0].default, "nextval('shop.id_seq'::regclass)")

    def test_empty_body(self):
        self.assertEqual(parse_columns("", 1), ([], [], [], []))


class ConstraintTests(unittest.TestCase):
    def test_primary_key_constraint(self):
        self.assertEqual(
            extract_constraint("ADD CONSTRAINT pk PRIMARY KEY (a, b)", 5),
            ("PRIMARY KEY", ["a", "b"], None),
        )

    def test_unique_constraint(self):
        self.assertEqual(
            extract_constraint("ADD CONSTRAINT uq UNIQUE (email)", 5),
            ("UNIQUE", ["email"], None),
        )

    def test_foreign_key_constraint(self):
        kind, columns, fk = extract_constraint(
            "ADD CONSTRAINT fk FOREIGN KEY (customer_id) REFERENCES shop.customers(id)", 5
        )
        self.assertEqual(kind, "FOREIGN KEY")
        self.assertEqual(columns, [])
        self.assertIsNotNone(fk)
        self.assertEqual(fk.name, "fk")
        self.assertEqual(fk.target, "shop.customers")

    def test_check_constraint(self):
        kind, columns, fk = extract_constraint(
            "ADD CONSTRAINT total_check CHECK ((total_cents >= 0))", 5
        )
        self.assertEqual((kind, columns, fk), ("CHECK", [], None))

    def test_non_constraint_text(self):
        self.assertEqual(extract_constraint("ADD PRIMARY KEY (id)", 5), ("", [], None))
        self.assertEqual(extract_constraint("SET DEFAULT 1", 5), ("", [], None))

    def test_primary_key_without_column_list(self):
        self.assertEqual(
            extract_constraint("ADD CONSTRAINT pk PRIMARY KEY", 5), ("PRIMARY KEY", [], None)
        )


class CommentTests(unittest.TestCase):
    def test_table_comment(self):
        self.assertEqual(
            parse_comment("COMMENT ON TABLE shop.orders IS 'Customer orders.';"),
            ("TABLE", ["shop", "orders"], "Customer orders."),
        )

    def test_table_comment_without_semicolon(self):
        self.assertEqual(
            parse_comment("COMMENT ON TABLE public.notes IS 'it''s noted'"),
            ("TABLE", ["public", "notes"], "it's noted"),
        )

    def test_extension_comment(self):
        self.assertEqual(
            parse_comment("COMMENT ON EXTENSION citext IS 'Case-insensitive text.';"),
            ("EXTENSION", ["citext"], "Case-insensitive text."),
        )

    def test_column_comment(self):
        self.assertEqual(
            parse_comment("COMMENT ON COLUMN shop.orders.\"total_cents\" IS 'Cents';"),
            ("COLUMN", ["shop", "orders", "total_cents"], "Cents"),
        )

    def test_function_comment_discards_arguments(self):
        self.assertEqual(
            parse_comment("COMMENT ON FUNCTION shop.order_total(bigint) IS 'Total.';"),
            ("FUNCTION", ["shop", "order_total"], "Total."),
        )

    def test_materialized_view_comment(self):
        self.assertEqual(
            parse_comment("COMMENT ON MATERIALIZED VIEW shop.totals IS 'Cached totals.';"),
            ("MATERIALIZED VIEW", ["shop", "totals"], "Cached totals."),
        )

    def test_null_comment(self):
        self.assertEqual(
            parse_comment("COMMENT ON TABLE shop.orders IS NULL;"),
            ("TABLE", ["shop", "orders"], None),
        )

    def test_unrecognized_comments(self):
        for statement in (
            "COMMENT ON TABLESPACE fast IS 'Fast.';",
            "COMMENT ON COLLATION c IS 'Collation.';",
            "SELECT 1;",
            "COMMENT ON TABLE shop.orders IS not-a-literal;",
            "COMMENT ON CONSTRAINT orders_pkey ON shop.orders IS 'Key';",
        ):
            with self.subTest(statement=statement):
                self.assertIsNone(parse_comment(statement))

    def test_database_and_index_comments(self):
        self.assertEqual(
            parse_comment("COMMENT ON DATABASE shopdb IS 'Main database.';"),
            ("DATABASE", ["shopdb"], "Main database."),
        )
        self.assertEqual(
            parse_comment("COMMENT ON INDEX shop.orders_idx IS 'Index.';"),
            ("INDEX", ["shop", "orders_idx"], "Index."),
        )


class HelperTests(unittest.TestCase):
    def test_parse_qualified_with_rest(self):
        self.assertEqual(parse_qualified_with_rest("shop.orders rest"), ("shop", "orders", 11))
        self.assertEqual(parse_qualified_with_rest("orders rest"), ("public", "orders", 6))
        self.assertEqual(parse_qualified_with_rest('"s"."t"'), ("s", "t", 7))

    def test_read_regclass(self):
        self.assertEqual(read_regclass("audit.order_log_id_seq"), ("audit", "order_log_id_seq"))
        self.assertEqual(read_regclass("id_seq"), ("public", "id_seq"))
        self.assertEqual(read_regclass('"My Schema"."Seq"'), ("My Schema", "Seq"))

    def test_read_regclass_rejects_trailing_text(self):
        with self.assertRaises(ValueError):
            read_regclass("audit.seq extra")

    def test_is_builtin_schema(self):
        self.assertTrue(is_builtin_schema("public"))
        self.assertTrue(is_builtin_schema("pg_catalog"))
        self.assertTrue(is_builtin_schema("information_schema"))
        self.assertTrue(is_builtin_schema("pg_toast"))
        self.assertTrue(is_builtin_schema("pg_temp_3"))
        self.assertFalse(is_builtin_schema("shop"))
        self.assertFalse(is_builtin_schema("audit"))

    def test_first_word(self):
        self.assertEqual(first_word("CREATE TABLE t (id int)"), "CREATE")
        self.assertEqual(first_word("  select 1"), "SELECT")
        self.assertEqual(first_word(""), "")

    def test_keyword_word(self):
        self.assertEqual(keyword_word("  DEFAULT 5", 0), ("default", 9))
        self.assertEqual(keyword_word("abc", 3), ("", 3))

    def test_read_column_list(self):
        self.assertEqual(
            read_column_list(' id, "Order Id" , total_cents '),
            ["id", "Order Id", "total_cents"],
        )


if __name__ == "__main__":
    unittest.main()
