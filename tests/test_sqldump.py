"""Tests for the plain SQL dump analyzer."""

from __future__ import annotations

import unittest

from pgdumpstat.errors import ParseError
from pgdumpstat.loader import analyze_file, analyze_sql
from pgdumpstat.model import Dump, RoleUse
from pgdumpstat.sqldump import type_reference
from tests.support import ROOT, dump_header


def analyze(body, header=None, **kwargs):
    prefix = dump_header() if header is None else header
    return analyze_sql(prefix + body, "test.sql", **kwargs)


def codes(dump):
    return sorted(issue.code for issue in dump.issues)


def lines_for(dump, code):
    return [issue.line for issue in dump.issues if issue.code == code]


class HeaderAndStatisticsTests(unittest.TestCase):
    def test_empty_dump(self):
        dump = analyze_sql("", "empty.sql")
        self.assertEqual(dump.source_format, "plain")
        self.assertEqual(dump.source, "empty.sql")
        self.assertEqual(dump.statements, 0)
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.tables, [])
        self.assertEqual(dump.total_rows, 0)

    def test_header_versions_with_and_without_colon(self):
        text = dump_header(server="18.7 (Debian 18.7-1)", dumped_by="18.7 (Debian 18.7-1)")
        dump = analyze_sql(text, "a.sql")
        self.assertEqual(dump.server_version, "18.7 (Debian 18.7-1)")
        self.assertEqual(dump.dumped_by, "18.7 (Debian 18.7-1)")
        self.assertEqual(dump.issues, [])
        text = "-- Dumped from database version: 16.2\n-- Dumped by pg_dump version: 16.2\n"
        dump = analyze_sql(text, "b.sql")
        self.assertEqual(dump.server_version, "16.2")
        self.assertEqual(dump.dumped_by, "16.2")

    def test_missing_header_versions(self):
        dump = analyze_sql("SET client_encoding = 'UTF8';\n", "a.sql")
        self.assertEqual(dump.server_version, "")
        self.assertEqual(dump.dumped_by, "")
        self.assertEqual(dump.issues, [])

    def test_old_pg_dump_warning(self):
        text = dump_header(server="18.7", dumped_by="16.4")
        dump = analyze_sql(text, "old.sql")
        self.assertEqual(codes(dump), ["old-pg-dump"])
        issue = dump.issues[0]
        self.assertEqual(issue.severity, "warning")
        self.assertIn("pg_dump 16.4 is older than source server 18.7", issue.message)
        self.assertEqual(issue.line, 8)

    def test_newer_pg_dump_is_fine(self):
        dump = analyze_sql(dump_header(server="16.4", dumped_by="18.7"), "new.sql")
        self.assertEqual(dump.issues, [])

    def test_unparsable_version_skips_old_dump_check(self):
        dump = analyze_sql(dump_header(server="devel", dumped_by="16.4"), "x.sql")
        self.assertEqual(dump.issues, [])

    def test_cluster_detection(self):
        dump = analyze_sql(dump_header(cluster=True), "cluster.sql")
        self.assertEqual(dump.source_format, "cluster")
        plain = analyze_sql(dump_header(), "plain.sql")
        self.assertEqual(plain.source_format, "plain")

    def test_plain_database_from_connect_after_create(self):
        dump = analyze("CREATE DATABASE shopdb;\n\\connect shopdb\nSET client_encoding = 'UTF8';\n")
        self.assertEqual(dump.source_format, "plain")
        self.assertEqual(dump.database, "shopdb")
        self.assertEqual(dump.issues, [])
        self.assertEqual(
            [(item.name, item.created, item.connects) for item in dump.databases],
            [("shopdb", True, 1)],
        )

    def test_statements_and_unknown_statements(self):
        dump = analyze_sql(
            "-- PostgreSQL database dump\n"
            "SET client_encoding = 'UTF8';\n"
            "SELECT pg_catalog.set_config('search_path', '', false);\n"
            "DROP TABLE IF EXISTS public.x;\n"
            "BEGIN;\nCOMMIT;\n"
            "FOO something;\n"
            "CREATE BYTECODE x;\n"
            "CREATE PUBLICATION pub FOR ALL TABLES;\n"
            "CREATE SERVER srv FOREIGN DATA WRAPPER fdw;\n"
            ";\n"
        )
        self.assertEqual(dump.statements, 10)
        self.assertEqual(dump.unknown_statements, 2)
        self.assertEqual(dump.issues, [])

    def test_metadata_commands_are_not_statements(self):
        dump = analyze_sql(
            "\\restrict abc\n\\unrestrict abc\nSET client_encoding = 'UTF8';\n", "x.sql"
        )
        self.assertEqual(dump.statements, 1)
        self.assertEqual(dump.issues, [])


class ObjectParsingTests(unittest.TestCase):
    def test_tables_views_sequences_and_functions(self):
        dump = analyze(
            "CREATE TABLE public.items (id integer PRIMARY KEY, name text NOT NULL);\n"
            "CREATE VIEW public.items_view AS SELECT id FROM public.items;\n"
            "CREATE MATERIALIZED VIEW public.items_mv AS SELECT id FROM public.items;\n"
            "CREATE SEQUENCE public.items_seq START WITH 5;\n"
            "CREATE FUNCTION public.item_count() RETURNS bigint LANGUAGE sql AS $$ SELECT 1 $$;\n"
            "CREATE PROCEDURE public.do_nothing() LANGUAGE sql AS $$ SELECT 1 $$;\n"
            "CREATE TRIGGER items_trg AFTER INSERT ON public.items FOR EACH ROW "
            "EXECUTE FUNCTION public.item_count();\n"
            "CREATE INDEX items_name_idx ON public.items USING btree (name);\n"
            "CREATE TYPE public.mood AS ENUM ('happy', 'sad');\n"
            "CREATE DOMAIN public.score AS integer;\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual([table.qualified for table in dump.tables], ["public.items"])
        self.assertEqual(dump.tables[0].primary_key, ["id"])
        self.assertEqual(dump.tables[0].indexes, ["items_name_idx"])
        self.assertEqual(
            [(item.kind, item.name) for item in dump.views],
            [("VIEW", "items_view"), ("MATERIALIZED VIEW", "items_mv")],
        )
        self.assertEqual([item.name for item in dump.sequences], ["items_seq"])
        self.assertEqual(
            [(item.kind, item.name) for item in dump.functions],
            [("FUNCTION", "item_count"), ("PROCEDURE", "do_nothing")],
        )
        self.assertEqual(
            [(item.name, item.target) for item in dump.triggers], [("items_trg", "public.items")]
        )
        self.assertEqual(
            [(item.kind, item.name) for item in dump.types], [("TYPE", "mood"), ("DOMAIN", "score")]
        )
        self.assertEqual(dump.tables[0].triggers, ["items_trg"])
        self.assertEqual(dump.tables[0].owner, None)

    def test_extension_and_comments(self):
        dump = analyze(
            "CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public;\n"
            "COMMENT ON EXTENSION citext IS 'Case-insensitive text.';\n"
            "CREATE TABLE public.items (id integer PRIMARY KEY, title citext);\n"
            "COMMENT ON TABLE public.items IS 'Item rows.';\n"
            "COMMENT ON COLUMN public.items.title IS 'Display title.';\n"
        )
        self.assertEqual(dump.issues, [])
        extension = dump.extensions[0]
        self.assertEqual((extension.name, extension.schema), ("citext", "public"))
        self.assertEqual(extension.comment, "Case-insensitive text.")
        self.assertEqual(dump.tables[0].comment, "Item rows.")

    def test_comment_without_matching_objects_is_ignored(self):
        dump = analyze(
            "COMMENT ON TABLE public.ghost IS 'x';\nCOMMENT ON EXTENSION ghost IS 'y';\n"
            "COMMENT ON DATABASE shopdb IS 'Main';\nCOMMENT ON INDEX public.i IS 'z';\n"
        )
        self.assertEqual(dump.issues, [])

    def test_extension_without_schema_warns(self):
        dump = analyze("CREATE EXTENSION pgcrypto;\n")
        self.assertEqual(codes(dump), ["extension-no-schema"])
        self.assertEqual(dump.issues[0].severity, "warning")
        self.assertIn("search_path", dump.issues[0].message)

    def test_duplicate_extension_is_ignored(self):
        dump = analyze(
            "CREATE EXTENSION citext WITH SCHEMA public;\n"
            "CREATE EXTENSION citext WITH SCHEMA public;\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(len(dump.extensions), 1)

    def test_duplicate_schema_is_ignored(self):
        dump = analyze(
            "CREATE SCHEMA shop;\nCREATE SCHEMA shop;\n"
            "CREATE TABLE shop.items (id integer PRIMARY KEY);\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(len(dump.schemas), 1)

    def test_create_schema_authorization_owner(self):
        dump = analyze("CREATE SCHEMA shop AUTHORIZATION alice;\n")
        self.assertEqual(dump.issues, [])
        info = dump.schemas[0]
        self.assertEqual((info.name, info.owner, info.explicit), ("shop", "alice", True))
        self.assertEqual(
            [(role.name, role.owner_refs, role.declared) for role in dump.roles],
            [("alice", 1, False)],
        )

    def test_quoted_identifiers(self):
        dump = analyze(
            'CREATE SCHEMA "My Schema";\n'
            'CREATE TABLE "My Schema"."My Table" ("Id" integer PRIMARY KEY, "Note" text);\n'
            'COPY "My Schema"."My Table" ("Id", "Note") FROM stdin;\n1\tx\n\\.\n'
            'ALTER TABLE "My Schema"."My Table" OWNER TO "Role One";\n'
        )
        self.assertEqual(dump.issues, [])
        table = dump.tables[0]
        self.assertEqual(table.qualified, "My Schema.My Table")
        self.assertEqual(table.column_names(), ["Id", "Note"])
        self.assertEqual(table.owner, "Role One")
        self.assertEqual((table.rows, table.data_bytes), (1, 4))

    def test_alter_table_add_constraints(self):
        dump = analyze(
            "CREATE TABLE public.customers (id integer NOT NULL, email text NOT NULL);\n"
            "CREATE TABLE public.orders (id integer NOT NULL, customer_id integer NOT NULL, "
            "note text);\n"
            "ALTER TABLE ONLY public.customers ADD CONSTRAINT customers_pkey PRIMARY KEY (id);\n"
            "ALTER TABLE ONLY public.customers ADD CONSTRAINT customers_email_key UNIQUE (email);\n"
            "ALTER TABLE ONLY public.orders ADD CONSTRAINT orders_pkey PRIMARY KEY (id);\n"
            "ALTER TABLE ONLY public.orders ADD CONSTRAINT orders_customer_fkey FOREIGN KEY "
            "(customer_id) REFERENCES public.customers(id);\n"
            "ALTER TABLE ONLY public.orders ADD CONSTRAINT orders_note_check CHECK (note <> '');\n"
        )
        self.assertEqual(dump.issues, [])
        customers, orders = dump.tables
        self.assertEqual(customers.primary_key, ["id"])
        self.assertEqual(customers.uniques, [["email"]])
        self.assertEqual(orders.primary_key, ["id"])
        self.assertEqual(len(orders.foreign_keys), 1)
        fk = orders.foreign_keys[0]
        self.assertEqual(
            (fk.name, fk.columns, fk.target, fk.target_columns),
            ("orders_customer_fkey", ["customer_id"], "public.customers", ["id"]),
        )

    def test_unique_index_covers_foreign_key(self):
        dump = analyze(
            "CREATE TABLE public.customers (id integer PRIMARY KEY, email text NOT NULL);\n"
            "CREATE UNIQUE INDEX customers_email_idx ON public.customers USING btree (email);\n"
            "CREATE TABLE public.orders (id integer PRIMARY KEY, email text, "
            "CONSTRAINT orders_email_fkey FOREIGN KEY (email) REFERENCES public.customers(email));\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.tables[0].uniques, [["email"]])
        self.assertEqual(dump.tables[0].indexes, ["customers_email_idx"])

    def test_partial_or_expression_unique_index_does_not_cover(self):
        dump = analyze(
            "CREATE TABLE public.customers (id integer PRIMARY KEY, email text);\n"
            "CREATE UNIQUE INDEX customers_email_idx ON public.customers (email) WHERE email IS NOT NULL;\n"
            "CREATE UNIQUE INDEX customers_lower_idx ON public.customers (lower(email));\n"
            "CREATE TABLE public.orders (id integer PRIMARY KEY, email text, "
            "CONSTRAINT orders_email_fkey FOREIGN KEY (email) REFERENCES public.customers(email));\n"
        )
        self.assertEqual(codes(dump), ["fk-target-not-unique"])
        self.assertEqual(dump.tables[0].uniques, [])

    def test_table_level_unnamed_constraints(self):
        dump = analyze(
            "CREATE TABLE public.a (x integer, y integer, PRIMARY KEY (x, y), UNIQUE (y));\n"
        )
        self.assertEqual(dump.issues, [])
        table = dump.tables[0]
        self.assertEqual(table.primary_key, ["x", "y"])
        self.assertEqual(table.uniques, [["y"]])

    def test_inline_primary_key_and_unique(self):
        dump = analyze(
            "CREATE TABLE public.a (id bigint PRIMARY KEY, email text UNIQUE, note text);\n"
        )
        self.assertEqual(dump.issues, [])
        table = dump.tables[0]
        self.assertEqual(table.primary_key, ["id"])
        self.assertEqual(table.uniques, [["email"]])
        self.assertTrue(table.columns[0].not_null)

    def test_table_comment_null_value(self):
        dump = analyze(
            "CREATE TABLE public.a (id integer PRIMARY KEY);\nCOMMENT ON TABLE public.a IS NULL;\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertIsNone(dump.tables[0].comment)


class TypeReferenceTests(unittest.TestCase):
    def test_type_reference(self):
        self.assertEqual(type_reference("public.citext"), ("public", "citext"))
        self.assertEqual(type_reference("citext"), (None, "citext"))
        self.assertEqual(type_reference("text[]"), (None, "text"))
        self.assertEqual(type_reference("integer[][]"), (None, "integer"))
        self.assertEqual(type_reference("numeric(10,2)"), (None, "numeric"))
        self.assertEqual(type_reference('"MySchema"."MyType"'), ("MySchema", "mytype"))
        self.assertEqual(type_reference("timestamp with time zone"), (None, "timestamp"))
        self.assertEqual(type_reference(""), (None, ""))
        self.assertEqual(type_reference("@"), (None, ""))

    def test_type_reference_broken_qualification(self):
        self.assertEqual(type_reference('public."'), ("public", ""))


class MetaCommandTests(unittest.TestCase):
    def test_safe_meta_commands(self):
        dump = analyze(
            "\\connect template1\n"
            "\\restrict abc\n"
            "\\unrestrict abc\n"
            "\\set ON_ERROR_STOP on\n"
            "\\echo restoring\n"
            "\\connect\n"
            "\\\n"
        )
        self.assertEqual(dump.issues, [])

    def test_unsafe_meta_commands(self):
        cases = [
            ("\\! rm -rf /", "!"),
            ("\\i other.sql", "i"),
            ("\\ir other.sql", "ir"),
            ("\\o out.txt", "o"),
            ("\\copy t from 'f.csv'", "copy"),
            ("\\w out.sql", "w"),
            ("\\write out.sql", "write"),
            ("\\lo_import /etc/passwd", "lo_import"),
            ("\\lo_export 1234 /tmp/x", "lo_export"),
        ]
        for meta, command in cases:
            with self.subTest(meta=meta):
                dump = analyze(meta + "\n")
                self.assertEqual(codes(dump), ["unsafe-meta-command"])
                issue = dump.issues[0]
                self.assertEqual(issue.severity, "error")
                self.assertEqual(issue.line, 13)
                self.assertIn("\\" + command, issue.message)
                self.assertIn("remove it before restoring", issue.message)

    def test_unknown_meta_command_warns(self):
        dump = analyze("\\foo bar\n")
        self.assertEqual(codes(dump), ["unknown-meta-command"])
        issue = dump.issues[0]
        self.assertEqual(issue.severity, "warning")
        self.assertIn("\\foo", issue.message)

    def test_dangerous_command_is_case_insensitive(self):
        dump = analyze("\\LO_IMPORT /etc/passwd\n")
        self.assertEqual(codes(dump), ["unsafe-meta-command"])
        self.assertIn("\\LO_IMPORT", dump.issues[0].message)

    def test_meta_text_inside_sql_is_not_a_command(self):
        dump = analyze("SELECT '\\! not a command';\n")
        self.assertEqual(dump.issues, [])


class SchemaAndTypeTests(unittest.TestCase):
    def test_schema_not_created(self):
        dump = analyze("CREATE TABLE shop.items (id integer PRIMARY KEY);\n")
        self.assertEqual(codes(dump), ["schema-not-created"])
        issue = dump.issues[0]
        self.assertEqual(issue.severity, "error")
        self.assertEqual(issue.line, 13)
        self.assertIn('schema "shop"', issue.message)
        self.assertIn("table shop.items", issue.message)
        self.assertIn("CREATE SCHEMA shop", issue.message)

    def test_schema_created_after_use(self):
        dump = analyze("CREATE TABLE shop.items (id integer PRIMARY KEY);\nCREATE SCHEMA shop;\n")
        self.assertEqual(codes(dump), ["schema-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn("before CREATE SCHEMA shop (line 14)", issue.message)

    def test_schema_uses_are_reported_once_at_first_line(self):
        dump = analyze(
            "CREATE TABLE shop.items (id integer PRIMARY KEY);\n"
            "CREATE SEQUENCE shop.s;\n"
            "CREATE SCHEMA shop;\n"
        )
        self.assertEqual(codes(dump), ["schema-order"])
        self.assertEqual(len(dump.issues), 1)
        self.assertIn("table shop.items", dump.issues[0].message)

    def test_builtin_schemas_need_no_create(self):
        dump = analyze(
            "CREATE TABLE public.a (id integer PRIMARY KEY);\n"
            "CREATE TABLE pg_catalog.b (id integer);\n"
            "CREATE TABLE information_schema.c (id integer);\n"
            "CREATE TABLE pg_temp_2.d (id integer);\n"
        )
        self.assertEqual(dump.issues, [])

    def test_public_table_without_primary_key_warns(self):
        dump = analyze("CREATE TABLE public.notes (id integer);\n")
        self.assertEqual(codes(dump), ["table-no-primary-key"])
        issue = dump.issues[0]
        self.assertEqual(issue.severity, "warning")
        self.assertIn("table public.notes has no PRIMARY KEY", issue.message)

    def test_extension_type_missing(self):
        dump = analyze(
            "CREATE SCHEMA shop;\n"
            "CREATE TABLE shop.customers (id integer PRIMARY KEY, email citext);\n"
        )
        self.assertEqual(codes(dump), ["extension-type-missing"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn('column "email" of table shop.customers', issue.message)
        self.assertIn("type citext", issue.message)
        self.assertIn('extension "citext"', issue.message)

    def test_extension_type_order(self):
        dump = analyze(
            "CREATE SCHEMA shop;\n"
            "CREATE TABLE shop.customers (id integer PRIMARY KEY, email citext);\n"
            "CREATE EXTENSION citext WITH SCHEMA public;\n"
        )
        self.assertEqual(codes(dump), ["extension-type-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn("before CREATE EXTENSION citext (line 15)", issue.message)

    def test_extension_before_use_is_clean(self):
        dump = analyze(
            "CREATE EXTENSION citext WITH SCHEMA public;\n"
            "CREATE TABLE public.customers (id integer PRIMARY KEY, email citext);\n"
        )
        self.assertEqual(dump.issues, [])

    def test_extension_in_custom_schema(self):
        dump = analyze(
            "CREATE SCHEMA ext;\n"
            "CREATE EXTENSION hstore WITH SCHEMA ext;\n"
            "CREATE TABLE public.t (id integer PRIMARY KEY, data hstore);\n"
        )
        self.assertEqual(dump.issues, [])
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY, data hstore);\n"
            "CREATE SCHEMA ext;\n"
            "CREATE EXTENSION hstore WITH SCHEMA ext;\n"
        )
        self.assertEqual(codes(dump), ["extension-type-order"])

    def test_qualified_type_outside_extension_schema_is_not_flagged(self):
        dump = analyze(
            "CREATE SCHEMA ext;\n"
            "CREATE EXTENSION hstore WITH SCHEMA ext;\n"
            "CREATE TABLE public.t (id integer PRIMARY KEY, data public.hstore);\n"
        )
        self.assertEqual(dump.issues, [])

    def test_domain_using_extension_type(self):
        dump = analyze("CREATE SCHEMA shop;\nCREATE DOMAIN shop.email AS citext;\n")
        self.assertEqual(codes(dump), ["extension-type-missing"])
        self.assertIn("domain shop.email", dump.issues[0].message)
        dump = analyze(
            "CREATE SCHEMA shop;\n"
            "CREATE EXTENSION citext WITH SCHEMA public;\n"
            "CREATE DOMAIN shop.email AS citext;\n"
        )
        self.assertEqual(dump.issues, [])

    def test_builtin_column_types_are_not_flagged(self):
        dump = analyze(
            "CREATE TABLE public.t (id uuid PRIMARY KEY, data jsonb, amount numeric(10,2), "
            "created_at timestamp with time zone, tags text[], flag boolean, raw bytea);\n"
        )
        self.assertEqual(dump.issues, [])


class DuplicateAndOrderTests(unittest.TestCase):
    def test_duplicate_table_keeps_first_definition(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "CREATE TABLE public.t (id integer PRIMARY KEY, extra text);\n"
        )
        self.assertEqual(codes(dump), ["duplicate-table"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn("first created at line 13", issue.message)
        self.assertEqual(len(dump.tables), 1)
        self.assertEqual(dump.tables[0].column_names(), ["id"])

    def test_same_table_name_in_different_schemas_is_fine(self):
        dump = analyze(
            "CREATE SCHEMA a;\nCREATE SCHEMA b;\n"
            "CREATE TABLE a.t (id integer PRIMARY KEY);\n"
            "CREATE TABLE b.t (id integer PRIMARY KEY);\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual([table.qualified for table in dump.tables], ["a.t", "b.t"])

    def test_constraint_on_unknown_table(self):
        dump = analyze(
            "ALTER TABLE ONLY public.ghost ADD CONSTRAINT ghost_pkey PRIMARY KEY (id);\n"
        )
        self.assertEqual(codes(dump), ["table-unknown"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn("primary key constraint references table public.ghost", issue.message)

    def test_constraint_before_create_table(self):
        dump = analyze(
            "ALTER TABLE ONLY public.t ADD CONSTRAINT t_pkey PRIMARY KEY (id);\n"
            "CREATE TABLE public.t (id integer NOT NULL);\n"
        )
        self.assertEqual(codes(dump), ["table-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn("before CREATE TABLE (line 14)", issue.message)
        self.assertEqual(dump.tables[0].primary_key, ["id"])

    def test_index_on_unknown_table(self):
        dump = analyze("CREATE INDEX ghost_idx ON public.ghost (a);\n")
        self.assertEqual(codes(dump), ["table-unknown"])
        issue = dump.issues[0]
        self.assertIn("index ghost_idx is on table public.ghost", issue.message)

    def test_index_before_create_table(self):
        dump = analyze(
            "CREATE INDEX t_a_idx ON public.t (a);\n"
            "CREATE TABLE public.t (id integer PRIMARY KEY, a integer);\n"
        )
        self.assertEqual(codes(dump), ["table-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn("index t_a_idx on table public.t", issue.message)
        self.assertEqual(dump.tables[0].indexes, ["t_a_idx"])

    def test_trigger_on_unknown_table(self):
        dump = analyze(
            "CREATE TRIGGER trg AFTER INSERT ON public.ghost FOR EACH ROW "
            "EXECUTE FUNCTION public.f();\n"
        )
        self.assertEqual(codes(dump), ["table-unknown"])
        self.assertIn("trigger trg is on table public.ghost", dump.issues[0].message)

    def test_trigger_before_create_table(self):
        dump = analyze(
            "CREATE TRIGGER trg AFTER INSERT ON public.t FOR EACH ROW EXECUTE FUNCTION f();\n"
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
        )
        self.assertEqual(codes(dump), ["table-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn("trigger trg on table public.t", issue.message)
        self.assertEqual(dump.tables[0].triggers, ["trg"])

    def test_view_and_sequence_schema_context(self):
        dump = analyze("CREATE VIEW shop.v AS SELECT 1;\n")
        self.assertEqual(codes(dump), ["schema-not-created"])
        self.assertIn("view shop.v", dump.issues[0].message)
        dump = analyze("CREATE SEQUENCE shop.s;\n")
        self.assertEqual(codes(dump), ["schema-not-created"])
        self.assertIn("sequence shop.s", dump.issues[0].message)


class DataTests(unittest.TestCase):
    TABLE = "CREATE TABLE public.t (id integer PRIMARY KEY, name text NOT NULL, note text);\n"

    def test_copy_counts_rows_and_bytes(self):
        dump = analyze(
            self.TABLE
            + "COPY public.t (id, name, note) FROM stdin;\n1\talpha\t\n2\tbeta\tlong note\n\\.\n"
        )
        self.assertEqual(dump.issues, [])
        table = dump.tables[0]
        self.assertEqual((table.rows, table.copy_blocks, table.inserts), (2, 1, 0))
        self.assertEqual(table.data_bytes, len("1\talpha\t") + 1 + len("2\tbeta\tlong note") + 1)
        self.assertEqual(dump.total_rows, 2)
        self.assertEqual(dump.total_bytes, table.data_bytes)

    def test_copy_unknown_column(self):
        dump = analyze(self.TABLE + "COPY public.t (id, name, nope) FROM stdin;\n\\.\n")
        self.assertEqual(codes(dump), ["data-unknown-column"])
        issue = dump.issues[0]
        self.assertIn('names column "nope"', issue.message)
        self.assertEqual(dump.tables[0].rows, 0)

    def test_copy_missing_not_null_column(self):
        dump = analyze(self.TABLE + "COPY public.t (id, note) FROM stdin;\n1\tx\n\\.\n")
        self.assertEqual(codes(dump), ["data-missing-column"])
        issue = dump.issues[0]
        self.assertIn('omits NOT NULL column "name" with no default', issue.message)

    def test_copy_missing_column_with_default_is_fine(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY, name text NOT NULL DEFAULT 'x');\n"
            "COPY public.t (id) FROM stdin;\n1\n\\.\n"
        )
        self.assertEqual(dump.issues, [])

    def test_copy_missing_nullable_column_is_fine(self):
        dump = analyze(self.TABLE + "COPY public.t (id, name) FROM stdin;\n1\tx\n\\.\n")
        self.assertEqual(dump.issues, [])

    def test_copy_without_column_list_is_fine(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY, note text);\n"
            "COPY public.t FROM stdin;\n1\tx\n\\.\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.tables[0].rows, 1)

    def test_copy_unknown_table(self):
        dump = analyze("COPY public.ghost (id) FROM stdin;\n1\n\\.\n")
        self.assertEqual(codes(dump), ["table-unknown"])
        self.assertIn("COPY targets table public.ghost", dump.issues[0].message)

    def test_copy_before_create_table(self):
        dump = analyze("COPY public.t (id, name) FROM stdin;\n1\tx\n\\.\n" + self.TABLE)
        self.assertEqual(codes(dump), ["table-order"])
        issue = dump.issues[0]
        self.assertIn("COPY for table public.t", issue.message)
        self.assertEqual(dump.tables[0].rows, 1)

    def test_insert_rows_and_bytes(self):
        dump = analyze(
            self.TABLE
            + "INSERT INTO public.t (id, name, note) VALUES (1, 'a', NULL), (2, 'b', 'c');\n"
        )
        self.assertEqual(dump.issues, [])
        table = dump.tables[0]
        payload = "(1, 'a', NULL), (2, 'b', 'c')"
        self.assertEqual((table.rows, table.inserts, table.copy_blocks), (2, 2, 0))
        self.assertEqual(table.data_bytes, len(payload))

    def test_insert_without_column_list(self):
        dump = analyze(self.TABLE + "INSERT INTO public.t VALUES (1, 'a', 'c');\n")
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.tables[0].rows, 1)
        dump = analyze(self.TABLE + "INSERT INTO public.t VALUES (1);\n")
        self.assertEqual(codes(dump), ["insert-column-count"])
        self.assertIn("row 1 has 1 value(s), expected 3", dump.issues[0].message)

    def test_insert_column_count_mismatch(self):
        dump = analyze(
            self.TABLE + "INSERT INTO public.t (id, name, note) VALUES (1, 'a', 'x'), (2);\n"
        )
        self.assertEqual(codes(dump), ["insert-column-count"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn("row 2 has 1 value(s), expected 3", issue.message)

    def test_insert_unknown_column(self):
        dump = analyze(self.TABLE + "INSERT INTO public.t (id, name, nope) VALUES (1, 'a', 2);\n")
        self.assertEqual(codes(dump), ["data-unknown-column"])

    def test_insert_missing_not_null_column(self):
        dump = analyze(self.TABLE + "INSERT INTO public.t (id, note) VALUES (1, 'x');\n")
        self.assertEqual(codes(dump), ["data-missing-column"])

    def test_insert_unknown_table(self):
        dump = analyze("INSERT INTO public.ghost (id) VALUES (1);\n")
        self.assertEqual(codes(dump), ["table-unknown"])
        self.assertIn("INSERT targets table public.ghost", dump.issues[0].message)

    def test_table_without_primary_key_is_only_warned_once(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer);\nCOPY public.t (id) FROM stdin;\n1\n\\.\n"
        )
        self.assertEqual(codes(dump), ["table-no-primary-key"])


class SequenceDefaultTests(unittest.TestCase):
    def test_inline_default_after_sequence_is_clean(self):
        dump = analyze(
            "CREATE SEQUENCE public.t_id_seq;\n"
            "CREATE TABLE public.t (id bigint DEFAULT nextval('public.t_id_seq'::regclass) "
            "PRIMARY KEY);\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.tables[0].columns[0].default, "nextval('public.t_id_seq'::regclass)")

    def test_inline_default_before_sequence(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint DEFAULT nextval('public.t_id_seq'::regclass) "
            "PRIMARY KEY);\n"
            "CREATE SEQUENCE public.t_id_seq;\n"
        )
        self.assertEqual(codes(dump), ["default-sequence-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn(
            'default for column "id" of public.t uses nextval(public.t_id_seq)', issue.message
        )
        self.assertIn("before CREATE SEQUENCE (line 14)", issue.message)

    def test_inline_default_missing_sequence(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint DEFAULT nextval('public.missing_seq'::regclass) "
            "PRIMARY KEY);\n"
        )
        self.assertEqual(codes(dump), ["default-sequence-missing"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn(
            'default for column "id" of public.t uses nextval(public.missing_seq)', issue.message
        )
        self.assertIn("sequence is not created in this dump", issue.message)

    def test_alter_table_set_default_after_sequence_is_clean(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint NOT NULL, PRIMARY KEY (id));\n"
            "CREATE SEQUENCE public.t_id_seq;\n"
            "ALTER TABLE ONLY public.t ALTER COLUMN id SET DEFAULT "
            "nextval('public.t_id_seq'::regclass);\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.tables[0].columns[0].default, "nextval('public.t_id_seq'::regclass)")

    def test_alter_table_set_default_before_sequence(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint NOT NULL, PRIMARY KEY (id));\n"
            "ALTER TABLE ONLY public.t ALTER COLUMN id SET DEFAULT "
            "nextval('public.t_id_seq'::regclass);\n"
            "CREATE SEQUENCE public.t_id_seq;\n"
        )
        self.assertEqual(codes(dump), ["default-sequence-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn("before CREATE SEQUENCE (line 15)", issue.message)

    def test_alter_table_set_default_missing_sequence(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint NOT NULL, PRIMARY KEY (id));\n"
            "ALTER TABLE ONLY public.t ALTER COLUMN id SET DEFAULT "
            "nextval('public.t_id_seq'::regclass);\n"
        )
        self.assertEqual(codes(dump), ["default-sequence-missing"])

    def test_alter_table_set_default_unknown_table(self):
        dump = analyze(
            "ALTER TABLE ONLY public.ghost ALTER COLUMN id SET DEFAULT "
            "nextval('public.t_id_seq'::regclass);\n"
        )
        self.assertEqual(codes(dump), ["table-unknown"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn('default for column "id" names table public.ghost', issue.message)

    def test_alter_table_set_default_before_table(self):
        dump = analyze(
            "CREATE SEQUENCE public.t_id_seq;\n"
            "ALTER TABLE ONLY public.t ALTER COLUMN id SET DEFAULT "
            "nextval('public.t_id_seq'::regclass);\n"
            "CREATE TABLE public.t (id bigint NOT NULL, PRIMARY KEY (id));\n"
        )
        self.assertEqual(codes(dump), ["table-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn("appears before CREATE TABLE (line 15)", issue.message)

    def test_set_default_with_unquoted_regclass(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint NOT NULL, PRIMARY KEY (id));\n"
            "CREATE SEQUENCE public.t_id_seq;\n"
            "ALTER TABLE ONLY public.t ALTER COLUMN id SET DEFAULT "
            "nextval('t_id_seq'::regclass);\n"
        )
        self.assertEqual(dump.issues, [])

    def test_sequence_owned_by_clean(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint PRIMARY KEY);\n"
            "CREATE SEQUENCE public.t_id_seq;\n"
            "ALTER SEQUENCE public.t_id_seq OWNED BY public.t.id;\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.sequences[0].target, "public.t.id")

    def test_sequence_owned_by_unqualified_table(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint PRIMARY KEY);\n"
            "CREATE SEQUENCE public.t_id_seq;\n"
            "ALTER SEQUENCE public.t_id_seq OWNED BY t.id;\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.sequences[0].target, "public.t.id")

    def test_sequence_owned_by_missing_sequence(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint PRIMARY KEY);\n"
            "ALTER SEQUENCE public.t_id_seq OWNED BY public.t.id;\n"
        )
        self.assertEqual(codes(dump), ["sequence-owned-missing"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn("references sequence public.t_id_seq", issue.message)

    def test_sequence_owned_by_missing_table(self):
        dump = analyze(
            "CREATE SEQUENCE public.t_id_seq;\n"
            "ALTER SEQUENCE public.t_id_seq OWNED BY public.ghost.id;\n"
        )
        self.assertEqual(codes(dump), ["sequence-owned-missing"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn("sequence public.t_id_seq is OWNED BY table public.ghost", issue.message)

    def test_sequence_owned_by_missing_column(self):
        dump = analyze(
            "CREATE TABLE public.t (id bigint PRIMARY KEY);\n"
            "CREATE SEQUENCE public.t_id_seq;\n"
            "ALTER SEQUENCE public.t_id_seq OWNED BY public.t.nope;\n"
        )
        self.assertEqual(codes(dump), ["sequence-owned-missing"])
        issue = dump.issues[0]
        self.assertIn('column "nope", which does not exist', issue.message)

    def test_sequence_owned_by_before_table(self):
        dump = analyze(
            "CREATE SEQUENCE public.t_id_seq;\n"
            "ALTER SEQUENCE public.t_id_seq OWNED BY public.t.id;\n"
            "CREATE TABLE public.t (id bigint PRIMARY KEY);\n"
        )
        self.assertEqual(codes(dump), ["sequence-owned-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn(
            "sequence public.t_id_seq is made OWNED BY public.t before CREATE TABLE (line 15)",
            issue.message,
        )

    def test_quoted_sequence_owned_by(self):
        dump = analyze(
            'CREATE SCHEMA "My Schema";\n'
            'CREATE TABLE "My Schema"."T" ("Id" bigint PRIMARY KEY);\n'
            'CREATE SEQUENCE "My Schema"."s";\n'
            'ALTER SEQUENCE "My Schema"."s" OWNED BY "My Schema"."T"."Id";\n'
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.sequences[0].target, "My Schema.T.Id")

    def test_setval_clean(self):
        dump = analyze(
            "CREATE SEQUENCE public.s;\nSELECT pg_catalog.setval('public.s', 4, true);\n"
        )
        self.assertEqual(dump.issues, [])

    def test_setval_unknown_sequence(self):
        dump = analyze("SELECT pg_catalog.setval('public.ghost', 7, true);\n")
        self.assertEqual(codes(dump), ["setval-unknown-sequence"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn("setval targets sequence public.ghost", issue.message)

    def test_setval_before_sequence(self):
        dump = analyze(
            "SELECT pg_catalog.setval('public.s', 4, true);\nCREATE SEQUENCE public.s;\n"
        )
        self.assertEqual(codes(dump), ["setval-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn(
            "setval for sequence public.s appears before CREATE SEQUENCE (line 14)", issue.message
        )

    def test_setval_in_created_schema(self):
        dump = analyze(
            "CREATE SCHEMA shop;\nCREATE SEQUENCE shop.s;\n"
            "SELECT pg_catalog.setval('shop.s', 10, false);\n"
        )
        self.assertEqual(dump.issues, [])


class ForeignKeyTests(unittest.TestCase):
    CUSTOMERS = "CREATE TABLE public.customers (id integer PRIMARY KEY);\n"

    def test_valid_foreign_key(self):
        dump = analyze(
            self.CUSTOMERS
            + "CREATE TABLE public.orders (id integer PRIMARY KEY, customer_id integer, "
            "CONSTRAINT orders_customer_fkey FOREIGN KEY (customer_id) "
            "REFERENCES public.customers(id));\n"
        )
        self.assertEqual(dump.issues, [])

    def test_inline_foreign_key(self):
        dump = analyze(
            self.CUSTOMERS + "CREATE TABLE public.orders (id integer PRIMARY KEY, "
            "customer_id integer REFERENCES public.customers(id));\n"
        )
        self.assertEqual(dump.issues, [])
        fk = dump.tables[1].foreign_keys[0]
        self.assertEqual(
            (fk.columns, fk.target, fk.target_columns),
            (["customer_id"], "public.customers", ["id"]),
        )

    def test_inline_foreign_key_without_target_columns_uses_primary_key(self):
        dump = analyze(
            self.CUSTOMERS + "CREATE TABLE public.orders (id integer PRIMARY KEY, "
            "customer_id integer REFERENCES public.customers);\n"
        )
        self.assertEqual(dump.issues, [])
        fk = dump.tables[1].foreign_keys[0]
        self.assertEqual(fk.target_columns, ["id"])

    def test_self_referencing_foreign_key(self):
        dump = analyze(
            "CREATE TABLE public.nodes (id integer PRIMARY KEY, parent_id integer "
            "REFERENCES public.nodes(id));\n"
        )
        self.assertEqual(dump.issues, [])

    def test_composite_foreign_key(self):
        dump = analyze(
            "CREATE TABLE public.a (x integer, y integer, PRIMARY KEY (x, y));\n"
            "CREATE TABLE public.b (id integer PRIMARY KEY, ax integer, ay integer, "
            "FOREIGN KEY (ax, ay) REFERENCES public.a(x, y));\n"
        )
        self.assertEqual(dump.issues, [])

    def test_fk_unknown_local_column(self):
        dump = analyze(
            self.CUSTOMERS
            + "CREATE TABLE public.orders (id integer PRIMARY KEY, customer_id integer, "
            "CONSTRAINT orders_customer_fkey FOREIGN KEY (nope) "
            "REFERENCES public.customers(id));\n"
        )
        self.assertEqual(codes(dump), ["fk-unknown-column"])
        issue = dump.issues[0]
        self.assertIn(
            "foreign key orders_customer_fkey on public.orders names local column", issue.message
        )
        self.assertIn('"nope"', issue.message)

    def test_fk_target_missing(self):
        dump = analyze(
            "CREATE TABLE public.orders (id integer PRIMARY KEY, customer_id integer, "
            "CONSTRAINT orders_customer_fkey FOREIGN KEY (customer_id) "
            "REFERENCES public.ghost(id));\n"
        )
        self.assertEqual(codes(dump), ["fk-target-missing"])
        issue = dump.issues[0]
        self.assertIn("references public.ghost, which is not created in this dump", issue.message)

    def test_fk_order(self):
        dump = analyze(
            "CREATE TABLE public.orders (id integer PRIMARY KEY, customer_id integer, "
            "CONSTRAINT orders_customer_fkey FOREIGN KEY (customer_id) "
            "REFERENCES public.customers(id));\n" + self.CUSTOMERS
        )
        self.assertEqual(codes(dump), ["fk-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn(
            "appears before referenced table public.customers is created (line 14)", issue.message
        )

    def test_alter_table_fk_order(self):
        dump = analyze(
            "CREATE TABLE public.orders (id integer PRIMARY KEY, customer_id integer);\n"
            "ALTER TABLE ONLY public.orders ADD CONSTRAINT orders_customer_fkey FOREIGN KEY "
            "(customer_id) REFERENCES public.customers(id);\n" + self.CUSTOMERS
        )
        self.assertEqual(codes(dump), ["fk-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn(
            "appears before referenced table public.customers is created (line 15)", issue.message
        )

    def test_fk_target_not_unique(self):
        dump = analyze(
            "CREATE TABLE public.customers (id integer PRIMARY KEY, email text);\n"
            "CREATE TABLE public.orders (id integer PRIMARY KEY, email text, "
            "CONSTRAINT orders_email_fkey FOREIGN KEY (email) REFERENCES public.customers(email));\n"
        )
        self.assertEqual(codes(dump), ["fk-target-not-unique"])
        issue = dump.issues[0]
        self.assertIn("references public.customers(email)", issue.message)
        self.assertIn("no PRIMARY KEY or UNIQUE constraint", issue.message)

    def test_fk_composite_target_partially_covered(self):
        dump = analyze(
            "CREATE TABLE public.a (x integer, y integer, PRIMARY KEY (x, y));\n"
            "CREATE TABLE public.b (id integer PRIMARY KEY, ax integer, "
            "FOREIGN KEY (ax) REFERENCES public.a(x));\n"
        )
        self.assertEqual(codes(dump), ["fk-target-not-unique"])

    def test_fk_unknown_target_column(self):
        dump = analyze(
            self.CUSTOMERS
            + "CREATE TABLE public.orders (id integer PRIMARY KEY, customer_id integer, "
            "CONSTRAINT orders_customer_fkey FOREIGN KEY (customer_id) "
            "REFERENCES public.customers(nope));\n"
        )
        self.assertEqual(codes(dump), ["fk-unknown-column"])
        issue = dump.issues[0]
        self.assertIn(
            'references column "nope" that does not exist on public.customers', issue.message
        )

    def test_fk_target_covered_by_unique_constraint(self):
        dump = analyze(
            "CREATE TABLE public.customers (id integer PRIMARY KEY, email text NOT NULL, "
            "CONSTRAINT customers_email_key UNIQUE (email));\n"
            "CREATE TABLE public.orders (id integer PRIMARY KEY, email text, "
            "FOREIGN KEY (email) REFERENCES public.customers(email));\n"
        )
        self.assertEqual(dump.issues, [])


class PartitionTests(unittest.TestCase):
    PARENT = (
        "CREATE TABLE public.events (id bigint NOT NULL, happened date NOT NULL, "
        "PRIMARY KEY (id, happened));\n"
    )

    def test_partition_attachment_is_clean(self):
        dump = analyze(
            self.PARENT
            + "CREATE TABLE public.events_2026 (id bigint NOT NULL, happened date NOT NULL);\n"
            "ALTER TABLE ONLY public.events ATTACH PARTITION public.events_2026 "
            "FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertTrue(dump.tables[1].is_partition)

    def test_attach_unknown_parent(self):
        dump = analyze(
            "CREATE TABLE public.child (id bigint NOT NULL);\n"
            "ALTER TABLE public.ghost ATTACH PARTITION public.child FOR VALUES IN (1);\n"
        )
        self.assertEqual(codes(dump), ["table-unknown"])
        issue = dump.issues[0]
        self.assertIn("ATTACH PARTITION names parent table public.ghost", issue.message)

    def test_attach_unknown_child(self):
        dump = analyze(
            self.PARENT
            + "ALTER TABLE public.events ATTACH PARTITION public.ghost FOR VALUES IN (1);\n"
        )
        self.assertEqual(codes(dump), ["table-unknown"])
        issue = dump.issues[0]
        self.assertIn("ATTACH PARTITION names child table public.ghost", issue.message)

    def test_attach_before_tables(self):
        dump = analyze(
            "ALTER TABLE public.events ATTACH PARTITION public.events_2026 FOR VALUES IN (1);\n"
            + self.PARENT
            + "CREATE TABLE public.events_2026 (id bigint NOT NULL, happened date NOT NULL);\n"
        )
        self.assertEqual(codes(dump), ["table-order"])
        issue = dump.issues[0]
        self.assertIn(
            "ATTACH PARTITION for public.events_2026 appears before its tables are created",
            issue.message,
        )


class ConnectAndDatabaseTests(unittest.TestCase):
    def test_plain_connect_unknown_database_warns(self):
        dump = analyze("\\connect otherdb\nSET client_encoding = 'UTF8';\n")
        self.assertEqual(codes(dump), ["connect-unknown-database"])
        issue = dump.issues[0]
        self.assertEqual(issue.severity, "warning")
        self.assertEqual(issue.line, 13)
        self.assertIn("\\connect otherdb names a database that is not created", issue.message)
        self.assertEqual(dump.database, "otherdb")
        self.assertEqual(
            [(item.name, item.created, item.connects) for item in dump.databases],
            [("otherdb", False, 1)],
        )

    def test_cluster_connect_before_create(self):
        dump = analyze(
            "\\connect shopdb\nCREATE DATABASE shopdb;\n", header=dump_header(cluster=True)
        )
        self.assertEqual(codes(dump), ["connect-before-create"])
        issue = dump.issues[0]
        self.assertEqual(issue.severity, "error")
        self.assertEqual(issue.line, 13)
        self.assertIn(
            "\\connect shopdb appears before CREATE DATABASE shopdb (line 14)", issue.message
        )
        self.assertEqual(
            [(item.name, item.created, item.line, item.connects) for item in dump.databases],
            [("shopdb", True, 14, 1)],
        )

    def test_cluster_connect_unknown_database_warns(self):
        dump = analyze("\\connect ghost\n", header=dump_header(cluster=True))
        self.assertEqual(codes(dump), ["connect-unknown-database"])
        self.assertIn("\\connect ghost names a database", dump.issues[0].message)

    def test_cluster_connect_counts_are_tracked(self):
        dump = analyze(
            "CREATE DATABASE shopdb;\n\\connect shopdb\n\\connect shopdb\n",
            header=dump_header(cluster=True),
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual([(item.name, item.connects) for item in dump.databases], [("shopdb", 2)])
        self.assertEqual(dump.database, "")

    def test_cluster_builtin_databases_are_ignored(self):
        dump = analyze(
            "\\connect template1\n\\connect postgres\n\\connect postgres\n",
            header=dump_header(cluster=True),
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.databases, [])

    def test_connect_quoted_database_name(self):
        dump = analyze(
            '\\connect "My DB"\nCREATE DATABASE "My DB";\n', header=dump_header(cluster=True)
        )
        self.assertEqual(codes(dump), ["connect-before-create"])
        self.assertIn(
            "\\connect My DB appears before CREATE DATABASE My DB", dump.issues[0].message
        )

    def test_database_owner_after_create(self):
        dump = analyze("CREATE DATABASE db1;\nALTER DATABASE db1 OWNER TO bob;\n")
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.databases[0].owner, "bob")
        self.assertEqual([(role.name, role.owner_refs) for role in dump.roles], [("bob", 1)])

    def test_database_owner_before_create(self):
        dump = analyze("ALTER DATABASE db1 OWNER TO bob;\nCREATE DATABASE db1;\n")
        self.assertEqual(codes(dump), ["owner-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn(
            "owner bob is assigned to database db1 before it is created (line 14)", issue.message
        )

    def test_database_owner_unknown_database(self):
        dump = analyze("ALTER DATABASE ghost OWNER TO bob;\n")
        self.assertEqual(codes(dump), ["owner-unknown-object"])
        self.assertIn("owner bob is assigned to database ghost", dump.issues[0].message)

    def test_database_owner_builtin_database_is_ignored(self):
        dump = analyze("ALTER DATABASE template1 OWNER TO bob;\n")
        self.assertEqual(dump.issues, [])


class RoleReferenceTests(unittest.TestCase):
    def test_roles_are_tracked_without_checks_in_plain_dumps(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "ALTER TABLE public.t OWNER TO alice;\n"
            "GRANT SELECT ON TABLE public.t TO reporting;\n"
            "GRANT SELECT ON TABLE public.t TO PUBLIC;\n"
        )
        self.assertEqual(dump.issues, [])
        roles = {role.name: role for role in dump.roles}
        self.assertEqual(sorted(roles), ["alice", "reporting"])
        self.assertEqual((roles["alice"].owner_refs, roles["alice"].grant_refs), (1, 0))
        self.assertEqual((roles["reporting"].owner_refs, roles["reporting"].grant_refs), (0, 1))
        self.assertFalse(roles["alice"].declared)

    def test_external_roles_enable_role_checks_for_plain_dumps(self):
        external = {"alice": RoleUse(name="alice", declared_line=1)}
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "ALTER TABLE public.t OWNER TO alice;\n"
            "GRANT SELECT ON TABLE public.t TO bob;\n",
            roles=external,
        )
        self.assertEqual(codes(dump), ["role-not-declared"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 15)
        self.assertIn('role "bob" is used by grant at line 15', issue.message)
        self.assertNotIn("alice", issue.message)

    def test_external_role_name_is_enough(self):
        external = {"alice": RoleUse(name="alice")}
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "ALTER TABLE public.t OWNER TO alice;\n",
            roles=external,
        )
        self.assertEqual(dump.issues, [])

    def test_util_roles_are_ignored(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "GRANT SELECT ON TABLE public.t TO PUBLIC;\n"
            "ALTER TABLE public.t OWNER TO CURRENT_USER;\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.roles, [])

    def test_grant_multiple_roles(self):
        dump = analyze(
            'GRANT SELECT, INSERT ON TABLE public.t TO alice, "Bob" WITH GRANT OPTION;\n'
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(
            [(role.name, role.grant_refs) for role in dump.roles], [("Bob", 1), ("alice", 1)]
        )

    def test_cluster_declared_role_before_use(self):
        dump = analyze(
            "CREATE ROLE alice;\n"
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "ALTER TABLE public.t OWNER TO alice;\n",
            header=dump_header(cluster=True),
        )
        self.assertEqual(dump.issues, [])
        self.assertTrue(dump.roles[0].declared)
        self.assertEqual(dump.roles[0].declared_line, 13)

    def test_cluster_undeclared_role(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "ALTER TABLE public.t OWNER TO ghost;\n",
            header=dump_header(cluster=True),
        )
        self.assertEqual(codes(dump), ["role-not-declared"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn('role "ghost" is used by owner of table public.t', issue.message)
        self.assertIn("no CREATE ROLE ghost", issue.message)

    def test_cluster_role_used_before_declared(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "ALTER TABLE public.t OWNER TO alice;\n"
            "CREATE ROLE alice;\n",
            header=dump_header(cluster=True),
        )
        self.assertEqual(codes(dump), ["role-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 14)
        self.assertIn(
            'role "alice" is created at line 15 after it is used by owner of table public.t',
            issue.message,
        )

    def test_cluster_declared_unused_role_is_clean(self):
        dump = analyze("CREATE ROLE alice;\n", header=dump_header(cluster=True))
        self.assertEqual(dump.issues, [])
        self.assertEqual(
            [(role.name, role.declared, role.declared_line) for role in dump.roles],
            [("alice", True, 13)],
        )

    def test_cluster_grant_to_undeclared_role(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "GRANT SELECT ON TABLE public.t TO reporting;\n",
            header=dump_header(cluster=True),
        )
        self.assertEqual(codes(dump), ["role-not-declared"])
        self.assertIn('role "reporting" is used by grant at line 14', dump.issues[0].message)


class OwnerTests(unittest.TestCase):
    def test_owner_assigned_after_create(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
            "ALTER TABLE ONLY public.t OWNER TO alice;\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.tables[0].owner, "alice")

    def test_owner_before_create(self):
        dump = analyze(
            "ALTER TABLE ONLY public.t OWNER TO alice;\n"
            "CREATE TABLE public.t (id integer PRIMARY KEY);\n"
        )
        self.assertEqual(codes(dump), ["owner-order"])
        issue = dump.issues[0]
        self.assertEqual(issue.line, 13)
        self.assertIn(
            "owner alice is assigned to table public.t before it is created (line 14)",
            issue.message,
        )
        self.assertEqual(dump.tables[0].owner, "alice")

    def test_owner_of_unknown_object(self):
        dump = analyze("ALTER TABLE public.ghost OWNER TO alice;\n")
        self.assertEqual(codes(dump), ["owner-unknown-object"])
        issue = dump.issues[0]
        self.assertIn("owner alice is assigned to table public.ghost", issue.message)

    def test_owners_for_schema_sequence_view_and_function(self):
        dump = analyze(
            "CREATE SCHEMA shop;\n"
            "ALTER SCHEMA shop OWNER TO alice;\n"
            "CREATE SEQUENCE public.s;\n"
            "ALTER SEQUENCE public.s OWNER TO alice;\n"
            "CREATE VIEW public.v AS SELECT 1;\n"
            "ALTER VIEW public.v OWNER TO alice;\n"
            "CREATE FUNCTION public.f(x integer) RETURNS integer LANGUAGE sql AS $$ SELECT x $$;\n"
            "ALTER FUNCTION public.f(integer) OWNER TO alice;\n"
            "CREATE TYPE public.mood AS ENUM ('a');\n"
            "ALTER TYPE public.mood OWNER TO alice;\n"
            "ALTER EXTENSION citext OWNER TO alice;\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.schemas[0].owner, "alice")
        self.assertEqual(dump.sequences[0].owner, "alice")
        self.assertEqual(dump.views[0].owner, "alice")
        self.assertEqual(dump.functions[0].owner, "alice")
        self.assertEqual(dump.types[0].owner, "alice")
        roles = {role.name: role for role in dump.roles}
        self.assertEqual(roles["alice"].owner_refs, 6)

    def test_index_inherits_table_owner(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY, a integer);\n"
            "ALTER TABLE public.t OWNER TO alice;\n"
            "CREATE INDEX t_a_idx ON public.t (a);\n"
        )
        self.assertEqual(dump.issues, [])
        self.assertEqual(dump.indexes[0].owner, "alice")

    def test_owner_wrong_kind_reports_unknown(self):
        dump = analyze(
            "CREATE TABLE public.t (id integer PRIMARY KEY);\nALTER VIEW public.t OWNER TO alice;\n"
        )
        self.assertEqual(codes(dump), ["owner-unknown-object"])
        self.assertIn("owner alice is assigned to view public.t", dump.issues[0].message)


class ParseErrorTests(unittest.TestCase):
    def test_unterminated_string(self):
        with self.assertRaises(ParseError) as caught:
            analyze_sql("SELECT 'oops;\n", "bad.sql")
        self.assertIn("bad.sql: unterminated string literal at line 1", str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_empty_source_is_named(self):
        with self.assertRaises(ParseError) as caught:
            analyze_sql("SELECT 1", "")
        self.assertTrue(str(caught.exception).startswith("<input>:"))

    def test_unterminated_copy_block(self):
        with self.assertRaises(ParseError) as caught:
            analyze_sql("COPY t FROM stdin;\n1\n", "copy.sql")
        self.assertIn("copy.sql:", str(caught.exception))
        self.assertIn("no \\. terminator", str(caught.exception))

    def test_unbalanced_create_table(self):
        with self.assertRaises(ParseError) as caught:
            analyze_sql("CREATE TABLE public.t (id integer;\n", "table.sql")
        self.assertIn("table.sql:", str(caught.exception))
        self.assertIn("at line 1", str(caught.exception))


class ShippedExampleTests(unittest.TestCase):
    def test_shopdb_example_is_clean(self):
        dump = analyze_file(ROOT / "examples" / "shopdb.sql")
        self.assertIsInstance(dump, Dump)
        self.assertEqual(dump.issues, [])
        self.assertEqual(len(dump.tables), 4)
        self.assertEqual(dump.total_rows, 14)
        self.assertEqual(dump.total_bytes, 461)
        self.assertEqual(len(dump.schemas), 2)
        self.assertEqual(len(dump.extensions), 2)
        self.assertEqual([role.name for role in dump.roles], ["etl", "reporting", "shop_owner"])

    def test_issues_example_reports_expected_codes(self):
        dump = analyze_file(ROOT / "examples" / "issues.sql")
        self.assertEqual(
            codes(dump),
            sorted(
                [
                    "unsafe-meta-command",
                    "extension-type-missing",
                    "schema-not-created",
                    "table-no-primary-key",
                    "duplicate-table",
                    "default-sequence-order",
                    "fk-target-not-unique",
                    "setval-unknown-sequence",
                    "old-pg-dump",
                ]
            ),
        )
        self.assertEqual((dump.errors, dump.warnings), (7, 2))

    def test_issues_example_with_roles_file(self):
        dump = analyze_file(ROOT / "examples" / "issues.sql", ROOT / "examples" / "roles.txt")
        self.assertEqual((dump.errors, dump.warnings), (8, 2))
        self.assertIn("role-not-declared", codes(dump))
        self.assertEqual(dump.roles_file, str(ROOT / "examples" / "roles.txt"))

    def test_shopdb_with_roles_file_is_clean(self):
        dump = analyze_file(ROOT / "examples" / "shopdb.sql", ROOT / "examples" / "roles.txt")
        self.assertEqual(dump.issues, [])


if __name__ == "__main__":
    unittest.main()
