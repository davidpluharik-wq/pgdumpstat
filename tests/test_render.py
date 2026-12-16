"""Tests for text and JSON rendering."""

from __future__ import annotations

import json
import unittest

from pgdumpstat.loader import analyze_sql, analyze_toc, load_roles
from pgdumpstat.model import (
    Column,
    DatabaseInfo,
    Dump,
    Extension,
    ForeignKey,
    Issue,
    RoleUse,
    SchemaInfo,
    Table,
    TocDocument,
    TocEntry,
)
from pgdumpstat.render import (
    finding_line,
    plural,
    render_check,
    render_sql,
    render_toc,
    sql_to_dict,
    to_dict,
    toc_to_dict,
)
from tests.support import ROOT

EXAMPLES = ROOT / "examples"


def example_sql(name, roles_file=None):
    text = (EXAMPLES / name).read_text(encoding="utf-8")
    roles = load_roles(EXAMPLES / roles_file) if roles_file is not None else None
    return analyze_sql(text, name, roles=roles, roles_file=roles_file)


def example_toc(name):
    text = (EXAMPLES / name).read_text(encoding="utf-8")
    return analyze_toc(text, name)


class PluralTests(unittest.TestCase):
    def test_plural(self):
        self.assertEqual(plural(0, "finding"), "0 findings")
        self.assertEqual(plural(1, "finding"), "1 finding")
        self.assertEqual(plural(2, "entry"), "2 entries")
        self.assertEqual(plural(1, "entry"), "1 entry")
        self.assertEqual(plural(2, "key"), "2 keys")
        self.assertEqual(plural(2, "day"), "2 days")
        self.assertEqual(plural(2, "schema"), "2 schemas")
        self.assertEqual(plural(2, "y"), "2 ys")
        self.assertEqual(plural(3, "byte"), "3 bytes")
        self.assertEqual(plural(0, "entry"), "0 entries")


class FindingLineTests(unittest.TestCase):
    def test_finding_line(self):
        issue = Issue(code="fk-order", severity="error", line=42, message="too early")
        self.assertEqual(finding_line(issue), "error [fk-order] line 42: too early")


class RenderCheckTests(unittest.TestCase):
    def test_clean_source(self):
        dump = Dump(source="dump.sql")
        self.assertEqual(render_check(dump), "dump.sql: no findings\n")

    def test_clean_document_without_source(self):
        self.assertEqual(render_check(TocDocument()), "(input): no findings\n")

    def test_findings_and_counts(self):
        dump = Dump(source="dump.sql")
        dump.issues = [
            Issue(code="a", severity="error", line=3, message="first"),
            Issue(code="b", severity="warning", line=4, message="second"),
            Issue(code="c", severity="error", line=5, message="third"),
        ]
        lines = render_check(dump).splitlines()
        self.assertEqual(lines[0], "dump.sql: 2 errors, 1 warning")
        self.assertEqual(lines[1], "error [a] line 3: first")
        self.assertEqual(lines[2], "warning [b] line 4: second")
        self.assertEqual(lines[3], "error [c] line 5: third")
        self.assertEqual(len(lines), 4)

    def test_single_error_uses_singular(self):
        dump = Dump(source="x.sql")
        dump.issues = [Issue(code="a", severity="error", line=1, message="bad")]
        self.assertEqual(render_check(dump), "x.sql: 1 error, 0 warnings\nerror [a] line 1: bad\n")

    def test_issue_example_uses_sorted_issues(self):
        text = render_check(example_sql("issues.sql"))
        lines = text.splitlines()
        self.assertEqual(lines[0], "issues.sql: 7 errors, 2 warnings")
        self.assertEqual(lines[1].split(" [")[1].split("]")[0], "old-pg-dump")
        self.assertIn("line 6:", lines[1])

    def test_issue_example_with_roles(self):
        text = render_check(example_sql("issues.sql", roles_file="roles.txt"))
        self.assertIn("error [role-not-declared] line 59:", text)
        self.assertTrue(text.startswith("issues.sql: 8 errors, 2 warnings\n"))


class RenderSqlTests(unittest.TestCase):
    def test_empty_dump(self):
        output = render_sql(Dump())
        self.assertEqual(
            output,
            "(input) (PostgreSQL dump, plain SQL)\n"
            "0 tables, 0 rows, 0 bytes of data; 0 schemas, 0 extensions, 0 roles\n"
            "tables: none\n"
            "no findings\n",
        )

    def test_full_dump_layout(self):
        dump = Dump(source="dump.sql", server_version="18.7", dumped_by="18.6", database="shopdb")
        dump.tables = [
            Table(
                schema="shop",
                name="orders",
                line=1,
                rows=12,
                data_bytes=345,
                owner="alice",
                primary_key=["id", "region"],
            ),
            Table(schema="audit", name="log", line=2),
        ]
        dump.extensions = [Extension("pgcrypto", None, 3), Extension("citext", "public", 4)]
        dump.schemas = [SchemaInfo("shop", 5, owner="alice"), SchemaInfo("audit", 6)]
        dump.roles = [RoleUse("alice"), RoleUse("bob")]
        dump.issues = [
            Issue(code="x-code", severity="warning", line=7, message="something"),
            Issue(code="e-code", severity="error", line=8, message="bad"),
        ]
        expected = (
            "dump.sql (PostgreSQL dump, plain SQL)\n"
            "server 18.7, pg_dump 18.6\n"
            "2 tables, 12 rows, 345 bytes of data; 2 schemas, 2 extensions, 2 roles\n"
            "database: shopdb\n"
            "tables:\n"
            "  TABLE        ROWS  BYTES  OWNER  PRIMARY KEY\n"
            "  audit.log       0      0  -      -\n"
            "  shop.orders    12    345  alice  id, region\n"
            "extensions: citext (public), pgcrypto (-)\n"
            "schemas: audit (-), shop (alice)\n"
            "roles: alice, bob\n"
            "warning [x-code] line 7: something\n"
            "error [e-code] line 8: bad\n"
            "2 findings: 1 error, 1 warning\n"
        )
        self.assertEqual(render_sql(dump), expected)

    def test_cluster_heading_and_databases(self):
        dump = Dump(source="cluster.sql", source_format="cluster")
        dump.databases = [
            DatabaseInfo("analytics", 10, created=True),
            DatabaseInfo("shopdb", 20, created=True),
        ]
        lines = render_sql(dump).splitlines()
        self.assertEqual(lines[0], "cluster.sql (PostgreSQL cluster dump, plain SQL)")
        self.assertEqual(
            lines[1], "0 tables, 0 rows, 0 bytes of data; 0 schemas, 0 extensions, 0 roles"
        )
        self.assertEqual(lines[2], "databases: analytics, shopdb")
        self.assertNotIn("database:", "\n".join(lines))

    def test_cluster_format_databases_take_precedence(self):
        dump = Dump(source="x.sql", source_format="cluster", database="ignored")
        dump.databases = [DatabaseInfo("a", 1, created=True)]
        text = render_sql(dump)
        self.assertIn("databases: a", text)
        self.assertNotIn("database: ignored", text)

    def test_only_dumped_by_version(self):
        dump = Dump(source="x.sql", dumped_by="18.7")
        self.assertEqual(render_sql(dump).splitlines()[1], "pg_dump 18.7")

    def test_only_server_version(self):
        dump = Dump(source="x.sql", server_version="18.7")
        self.assertEqual(render_sql(dump).splitlines()[1], "server 18.7")

    def test_tables_sorted_by_schema_and_name(self):
        dump = Dump(source="x.sql")
        dump.tables = [
            Table(schema="shop", name="b", line=1),
            Table(schema="audit", name="z", line=2),
            Table(schema="shop", name="a", line=3),
        ]
        rows = [line for line in render_sql(dump).splitlines() if line.startswith("  ")][1:]
        self.assertEqual([line.split()[0] for line in rows], ["audit.z", "shop.a", "shop.b"])

    def test_shopdb_example_text(self):
        output = render_sql(example_sql("shopdb.sql"))
        self.assertTrue(output.startswith("shopdb.sql (PostgreSQL dump, plain SQL)\n"))
        self.assertIn(
            "4 tables, 14 rows, 461 bytes of data; 2 schemas, 2 extensions, 3 roles\n", output
        )
        self.assertIn("  audit.order_log      2     54  etl         id\n", output)
        self.assertIn("  shop.order_items     5     85  shop_owner  order_id, sku\n", output)
        self.assertIn("extensions: citext (public), pgcrypto (public)\n", output)
        self.assertIn("schemas: audit (etl), shop (shop_owner)\n", output)
        self.assertIn("roles: etl, reporting, shop_owner\n", output)
        self.assertTrue(output.endswith("no findings\n"))

    def test_issues_example_text(self):
        output = render_sql(example_sql("issues.sql"))
        self.assertIn("server 18.7 (Debian 18.7-1), pg_dump 16.4\n", output)
        self.assertIn(
            "2 tables, 1 row, 21 bytes of data; 0 schemas, 0 extensions, 1 role\n", output
        )
        lines = output.splitlines()
        self.assertEqual(lines[-1], "9 findings: 7 errors, 2 warnings")
        warning = [line for line in lines if line.startswith("warning [old-pg-dump]")]
        self.assertEqual(len(warning), 1)
        self.assertIn("line 6:", warning[0])
        self.assertLess(
            lines.index(warning[0]),
            next(
                index
                for index, line in enumerate(lines)
                if line.startswith("error [unsafe-meta-command]")
            ),
        )
        self.assertEqual(sum(1 for line in lines if line.startswith("error [")), 7)
        self.assertEqual(sum(1 for line in lines if line.startswith("warning [")), 2)


class RenderTocTests(unittest.TestCase):
    def test_empty_document(self):
        self.assertEqual(
            render_toc(TocDocument()),
            "(input) (pg_restore TOC list)\n0 entries; 0 object types, 0 owners\nno findings\n",
        )

    def test_full_document(self):
        document = TocDocument(
            source="t.list",
            metadata={
                "format": "CUSTOM",
                "dbname": "shopdb",
                "dumped_by_pg_dump_version": "18.7",
                "dump_version": "1.16-0",
                "compression": "gzip",
            },
            declared_entries=5,
        )
        document.entries = [
            TocEntry(1, 2615, 10, "SCHEMA", "-", "shop", "alice", 1),
            TocEntry(2, 1259, 11, "TABLE", "shop", "orders", "alice", 2),
            TocEntry(3, 1259, 12, "VIEW", "shop", "totals", "bob", 3),
        ]
        document.issues = [
            Issue(code="toc-order", severity="error", line=3, message="bad order"),
            Issue(code="toc-owner-missing", severity="warning", line=4, message="no owner"),
        ]
        expected = (
            "t.list (pg_restore TOC list, CUSTOM, database shopdb)\n"
            "pg_dump 18.7, dump version 1.16-0, compression gzip\n"
            "3 entries (header declares 5); 3 object types, 2 owners\n"
            "types:\n"
            "  SCHEMA  1\n"
            "  TABLE   1\n"
            "  VIEW    1\n"
            "owners:\n"
            "  alice  2\n"
            "  bob    1\n"
            "error [toc-order] line 3: bad order\n"
            "warning [toc-owner-missing] line 4: no owner\n"
            "2 findings: 1 error, 1 warning\n"
        )
        self.assertEqual(render_toc(document), expected)

    def test_matching_declared_count_has_no_suffix(self):
        document = TocDocument(metadata={"format": "TAR"}, declared_entries=1)
        document.entries = [TocEntry(1, 2615, 10, "SCHEMA", "-", "shop", "alice", 1)]
        lines = render_toc(document).splitlines()
        self.assertEqual(lines[0], "(input) (pg_restore TOC list, TAR)")
        self.assertEqual(lines[1], "1 entry; 1 object type, 1 owner")
        self.assertNotIn("header declares", render_toc(document))

    def test_no_declared_count(self):
        document = TocDocument()
        document.entries = [TocEntry(1, 2615, 10, "SCHEMA", "-", "shop", "", 1)]
        self.assertIn("1 entry; 1 object type, 0 owners", render_toc(document))

    def test_owner_counts_exclude_empty(self):
        document = TocDocument()
        document.entries = [
            TocEntry(1, 3079, 10, "EXTENSION", "-", "citext", "", 1),
            TocEntry(2, 2615, 11, "SCHEMA", "-", "shop", "alice", 2),
        ]
        text = render_toc(document)
        self.assertIn("2 entries; 2 object types, 1 owner", text)
        self.assertIn("owners:\n  alice  1\n", text)

    def test_type_counts_sorted_by_count_then_name(self):
        document = TocDocument()
        document.entries = [
            TocEntry(1, 1259, 10, "TABLE", "shop", "a", "alice", 1),
            TocEntry(2, 1259, 11, "TABLE", "shop", "b", "alice", 2),
            TocEntry(3, 1259, 12, "VIEW", "shop", "v", "alice", 3),
            TocEntry(4, 3079, 13, "EXTENSION", "-", "citext", "", 4),
            TocEntry(5, 3079, 14, "EXTENSION", "-", "pgcrypto", "", 5),
        ]
        lines = render_toc(document).splitlines()
        types_start = lines.index("types:") + 1
        rows = lines[types_start : types_start + 3]
        self.assertEqual(rows, ["  EXTENSION  2", "  TABLE      2", "  VIEW       1"])

    def test_shopdb_list_example(self):
        output = render_toc(example_toc("shopdb.list"))
        lines = output.splitlines()
        self.assertEqual(lines[0], "shopdb.list (pg_restore TOC list, CUSTOM, database shopdb)")
        self.assertEqual(
            lines[1], "pg_dump 18.7 (Debian 18.7-1), dump version 1.16-0, compression gzip"
        )
        self.assertEqual(lines[2], "43 entries; 18 object types, 3 owners")
        self.assertIn("  CONSTRAINT         5", output)
        self.assertIn("owners:\n  shop_owner  30\n  etl         9\n  reporting   1\n", output)
        self.assertTrue(output.endswith("no findings\n"))

    def test_issues_list_example(self):
        output = render_toc(example_toc("issues.list"))
        self.assertTrue(
            output.startswith("issues.list (pg_restore TOC list, CUSTOM, database shopdb)\n")
        )
        self.assertIn("6 entries (header declares 7); 4 object types, 1 owner", output)
        lines = output.splitlines()
        self.assertEqual(lines[-1], "5 findings: 4 errors, 1 warning")
        self.assertEqual(
            lines[-6],
            "error [toc-order] line 17: TABLE DATA orders appears before its table (line 18)",
        )


class SqlJsonTests(unittest.TestCase):
    def test_top_level_keys(self):
        data = sql_to_dict(example_sql("shopdb.sql"))
        self.assertEqual(
            list(data),
            [
                "ok",
                "file",
                "kind",
                "format",
                "database",
                "databases",
                "server_version",
                "pg_dump_version",
                "roles_file",
                "errors",
                "warnings",
                "findings",
                "stats",
                "tables",
                "extensions",
                "schemas",
                "roles",
            ],
        )
        self.assertEqual(
            list(data["stats"]),
            [
                "tables",
                "rows",
                "data_bytes",
                "schemas",
                "extensions",
                "roles",
                "databases",
                "views",
                "indexes",
                "sequences",
                "functions",
                "triggers",
                "types",
                "statements",
                "unknown_statements",
            ],
        )

    def test_shopdb_values(self):
        data = sql_to_dict(example_sql("shopdb.sql"))
        self.assertEqual(
            data,
            dict(
                data,
                **{
                    "ok": True,
                    "file": "shopdb.sql",
                    "kind": "sql",
                    "format": "plain",
                    "database": "",
                    "databases": [],
                    "server_version": "18.7 (Debian 18.7-1)",
                    "pg_dump_version": "18.7 (Debian 18.7-1)",
                    "roles_file": None,
                    "errors": 0,
                    "warnings": 0,
                    "findings": [],
                },
            ),
        )
        self.assertIn(
            data["stats"],
            [
                {
                    "tables": 4,
                    "rows": 14,
                    "data_bytes": 461,
                    "schemas": 2,
                    "extensions": 2,
                    "roles": 3,
                    "databases": 0,
                    "views": 1,
                    "indexes": 2,
                    "sequences": 3,
                    "functions": 2,
                    "triggers": 1,
                    "types": 3,
                    "statements": 70,
                    "unknown_statements": 0,
                }
            ],
        )
        self.assertEqual(
            [table["qualified"] for table in data["tables"]],
            ["audit.order_log", "shop.customers", "shop.order_items", "shop.orders"],
        )
        first = data["tables"][0]
        self.assertEqual(
            list(first),
            [
                "name",
                "schema",
                "qualified",
                "database",
                "owner",
                "columns",
                "column_count",
                "primary_key",
                "unique_constraints",
                "foreign_keys",
                "rows",
                "data_bytes",
                "avg_row_bytes",
                "copy_blocks",
                "inserts",
                "indexes",
                "triggers",
            ],
        )
        self.assertEqual(
            (
                first["name"],
                first["schema"],
                first["owner"],
                first["rows"],
                first["data_bytes"],
                first["avg_row_bytes"],
                first["column_count"],
            ),
            ("order_log", "audit", "etl", 2, 54, 27, 3),
        )
        self.assertEqual(list(first["columns"][0]), ["name", "type", "not_null", "default"])
        self.assertEqual(first["columns"][0]["name"], "id")
        self.assertIsNotNone(first["columns"][0]["default"])
        self.assertEqual(first["primary_key"], ["id"])
        self.assertEqual([ext["name"] for ext in data["extensions"]], ["citext", "pgcrypto"])
        self.assertEqual(
            list(data["extensions"][0]), ["name", "schema", "line", "database", "comment"]
        )
        self.assertEqual(
            [(item["name"], item["owner"]) for item in data["schemas"]],
            [("audit", "etl"), ("shop", "shop_owner")],
        )
        self.assertEqual(
            list(data["schemas"][0]), ["name", "owner", "line", "database", "explicit"]
        )
        self.assertEqual(
            [role["name"] for role in data["roles"]], ["etl", "reporting", "shop_owner"]
        )
        self.assertEqual(
            list(data["roles"][0]),
            [
                "name",
                "declared",
                "declared_line",
                "owner_refs",
                "grant_refs",
                "first_line",
                "first_context",
            ],
        )
        self.assertEqual(data["roles"][0]["owner_refs"], 4)
        self.assertFalse(data["roles"][0]["declared"])

    def test_issues_values(self):
        data = sql_to_dict(example_sql("issues.sql"))
        self.assertFalse(data["ok"])
        self.assertEqual((data["errors"], data["warnings"]), (7, 2))
        self.assertEqual(
            [item["code"] for item in data["findings"][:3]],
            ["old-pg-dump", "unsafe-meta-command", "extension-type-missing"],
        )
        self.assertEqual(list(data["findings"][0]), ["code", "severity", "line", "message"])
        self.assertEqual(data["pg_dump_version"], "16.4")
        self.assertEqual(data["stats"]["unknown_statements"], 0)

    def test_roles_file_recorded(self):
        data = sql_to_dict(example_sql("issues.sql", roles_file="roles.txt"))
        self.assertEqual(data["roles_file"], "roles.txt")
        self.assertEqual((data["errors"], data["warnings"]), (8, 2))
        self.assertIn("role-not-declared", [item["code"] for item in data["findings"]])

    def test_foreign_key_dict(self):
        dump = Dump(source="x.sql")
        table = Table(schema="public", name="orders", line=1, primary_key=["id"])
        table.columns = [Column("id", "integer", not_null=True)]
        table.foreign_keys = [ForeignKey("fk", ["customer_id"], "public.customers", ["id"], 5)]
        dump.tables = [table]
        data = sql_to_dict(dump)
        self.assertEqual(
            data["tables"][0]["foreign_keys"],
            [
                {
                    "name": "fk",
                    "columns": ["customer_id"],
                    "target": "public.customers",
                    "target_columns": ["id"],
                    "line": 5,
                }
            ],
        )

    def test_tables_sorted_by_database_too(self):
        dump = Dump(source="cluster.sql", source_format="cluster")
        dump.tables = [
            Table(schema="shop", name="t", line=1, database="b"),
            Table(schema="audit", name="t", line=2, database="a"),
            Table(schema="shop", name="a", line=3, database="a"),
        ]
        data = sql_to_dict(dump)
        self.assertEqual(
            [(item["database"], item["qualified"]) for item in data["tables"]],
            [("a", "audit.t"), ("a", "shop.a"), ("b", "shop.t")],
        )

    def test_json_roundtrip(self):
        for document in (example_sql("issues.sql"), example_toc("issues.list")):
            data = to_dict(document)
            self.assertEqual(json.loads(json.dumps(data)), data)


class TocJsonTests(unittest.TestCase):
    def test_top_level_keys(self):
        data = toc_to_dict(example_toc("shopdb.list"))
        self.assertEqual(
            list(data),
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
        self.assertEqual(list(data["stats"]), ["entries", "object_types", "owners", "max_dump_id"])
        self.assertEqual(
            list(data["entries"][0]),
            ["dump_id", "catalog_oid", "object_oid", "type", "namespace", "name", "owner", "line"],
        )

    def test_shopdb_values(self):
        data = toc_to_dict(example_toc("shopdb.list"))
        self.assertTrue(data["ok"])
        self.assertEqual(data["file"], "shopdb.list")
        self.assertEqual(data["kind"], "toc")
        self.assertEqual(data["format"], "CUSTOM")
        self.assertEqual(data["database"], "shopdb")
        self.assertEqual(data["declared_entries"], 43)
        self.assertEqual((data["errors"], data["warnings"], data["findings"]), (0, 0, []))
        self.assertEqual(
            data["stats"],
            {"entries": 43, "object_types": 18, "owners": 3, "max_dump_id": 3683},
        )
        self.assertEqual(data["types"]["TABLE"], 4)
        self.assertEqual(data["owners"], {"etl": 9, "reporting": 1, "shop_owner": 30})
        self.assertEqual(data["metadata"]["dbname"], "shopdb")
        self.assertEqual(len(data["metadata"]), 11)
        self.assertEqual(
            data["entries"][0],
            {
                "dump_id": 8,
                "catalog_oid": 2615,
                "object_oid": 16533,
                "type": "SCHEMA",
                "namespace": "-",
                "name": "audit",
                "owner": "etl",
                "line": 16,
            },
        )

    def test_issues_values(self):
        data = toc_to_dict(example_toc("issues.list"))
        self.assertFalse(data["ok"])
        self.assertEqual((data["errors"], data["warnings"]), (4, 1))
        self.assertEqual(len(data["findings"]), 5)
        self.assertEqual(
            [item["code"] for item in data["findings"]],
            [
                "toc-order",
                "toc-owner-missing",
                "toc-duplicate-id",
                "toc-duplicate-object",
                "toc-target-missing",
            ],
        )
        self.assertEqual(data["declared_entries"], 7)
        self.assertEqual(data["stats"]["entries"], 6)
        self.assertEqual(data["stats"]["max_dump_id"], 3681)
        self.assertEqual(
            data["types"], {"SCHEMA": 1, "SEQUENCE SET": 1, "TABLE": 3, "TABLE DATA": 1}
        )
        self.assertEqual(data["owners"], {"shop_owner": 5})

    def test_empty_document_dict(self):
        data = toc_to_dict(TocDocument())
        self.assertTrue(data["ok"])
        self.assertEqual(data["format"], "")
        self.assertEqual(data["database"], "")
        self.assertIsNone(data["declared_entries"])
        self.assertEqual(
            data["stats"], {"entries": 0, "object_types": 0, "owners": 0, "max_dump_id": 0}
        )
        self.assertEqual(data["types"], {})
        self.assertEqual(data["owners"], {})
        self.assertEqual(data["entries"], [])

    def test_metadata_is_copied(self):
        document = TocDocument(metadata={"format": "CUSTOM"})
        data = toc_to_dict(document)
        data["metadata"]["format"] = "changed"
        self.assertEqual(document.metadata["format"], "CUSTOM")


class ToDictTests(unittest.TestCase):
    def test_dispatch_by_type(self):
        dump = Dump(source="x.sql")
        document = TocDocument(source="x.list")
        self.assertEqual(to_dict(dump)["kind"], "sql")
        self.assertEqual(to_dict(document)["kind"], "toc")
        self.assertEqual(to_dict(dump), sql_to_dict(dump))
        self.assertEqual(to_dict(document), toc_to_dict(document))


if __name__ == "__main__":
    unittest.main()
