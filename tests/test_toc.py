"""Tests for the pg_restore TOC list parser and checks."""

from __future__ import annotations

import unittest

from pgdumpstat.loader import analyze_file
from pgdumpstat.model import TocDocument
from pgdumpstat.toc import parse_toc
from tests.support import ROOT

HEADER = (
    ";\n"
    "; Archive created at 2026-01-15 09:30:00 UTC\n"
    ";     dbname: shopdb\n"
    ";     TOC Entries: {entries}\n"
    ";     Compression: gzip\n"
    ";     Dump Version: 1.16-0\n"
    ";     Format: CUSTOM\n"
    ";     Integer: 4 bytes\n"
    ";     Offset: 8 bytes\n"
    ";     Dumped from database version: 18.7 (Debian 18.7-1)\n"
    ";     Dumped by pg_dump version: 18.7 (Debian 18.7-1)\n"
    ";\n"
    ";\n"
    "; Selected TOC Entries:\n"
    ";\n"
)


def header(entries: int = 0) -> str:
    return HEADER.format(entries=entries)


def doc(body: str, entries: int = None, with_header: bool = True) -> TocDocument:
    if entries is None:
        entries = sum(
            1 for line in body.splitlines() if line.strip() and not line.lstrip().startswith(";")
        )
    prefix = header(entries) if with_header else ""
    return parse_toc(prefix + body, "t.list")


def codes(document: TocDocument):
    return sorted(issue.code for issue in document.issues)


VALID_BODY = (
    "1; 2615 10 SCHEMA - shop shop_owner\n"
    "2; 3079 11 EXTENSION - citext \n"
    "3; 1247 12 TYPE shop mood shop_owner\n"
    "4; 1247 13 DOMAIN shop email shop_owner\n"
    "5; 1255 14 FUNCTION shop total(bigint) shop_owner\n"
    "6; 1255 15 PROCEDURE shop do_it() shop_owner\n"
    "7; 1259 16 TABLE shop orders shop_owner\n"
    "8; 1259 17 SEQUENCE shop orders_id_seq shop_owner\n"
    "9; 1259 18 VIEW shop totals reporting\n"
    "10; 1259 19 MATERIALIZED VIEW shop cached shop_owner\n"
    "11; 0 20 TABLE DATA shop orders shop_owner\n"
    "12; 0 0 SEQUENCE OWNED BY shop orders_id_seq shop_owner\n"
    "13; 0 0 SEQUENCE SET shop orders_id_seq shop_owner\n"
    "14; 2604 21 DEFAULT shop orders id shop_owner\n"
    "15; 2606 22 CONSTRAINT shop orders orders_pkey shop_owner\n"
    "16; 2606 23 FK CONSTRAINT shop orders orders_customer_fkey shop_owner\n"
    "17; 1259 24 INDEX shop orders_idx shop_owner\n"
    "18; 2620 25 TRIGGER shop orders orders_audit shop_owner\n"
    "19; 0 0 ACL - SCHEMA shop shop_owner\n"
    "20; 0 0 COMMENT shop TABLE orders shop_owner\n"
    "21; 0 0 COMMENT - EXTENSION citext \n"
)


class MetadataTests(unittest.TestCase):
    def test_valid_list_is_clean(self):
        document = doc(VALID_BODY, entries=21)
        self.assertEqual(document.issues, [])
        self.assertEqual(len(document.entries), 21)
        self.assertEqual(document.declared_entries, 21)
        self.assertEqual(document.source, "t.list")

    def test_metadata_keys(self):
        document = doc(
            "1; 2615 10 SCHEMA - shop alice\n"
            "2; 1259 16 TABLE shop orders alice\n"
            "3; 0 0 TABLE DATA shop orders alice\n"
            "4; 0 0 ACL - SCHEMA shop alice\n",
            entries=4,
        )
        self.assertEqual(document.issues, [])
        metadata = document.metadata
        self.assertEqual(metadata["archive_created_at"], "2026-01-15 09:30:00 UTC")
        self.assertEqual(metadata["dbname"], "shopdb")
        self.assertEqual(metadata["toc_entries"], "4")
        self.assertEqual(metadata["compression"], "gzip")
        self.assertEqual(metadata["dump_version"], "1.16-0")
        self.assertEqual(metadata["format"], "CUSTOM")
        self.assertEqual(metadata["integer"], "4 bytes")
        self.assertEqual(metadata["offset"], "8 bytes")
        self.assertEqual(metadata["dumped_from_database_version"], "18.7 (Debian 18.7-1)")
        self.assertEqual(metadata["dumped_by_pg_dump_version"], "18.7 (Debian 18.7-1)")
        self.assertEqual(metadata["selected_toc_entries"], "")

    def test_declared_entries_mismatch_is_not_a_finding(self):
        document = doc(VALID_BODY, entries=50)
        self.assertEqual(document.issues, [])
        self.assertEqual(document.declared_entries, 50)

    def test_declared_entries_must_be_numeric(self):
        text = header(0).replace("TOC Entries: 0", "TOC Entries: many") + VALID_BODY
        document = parse_toc(text, "t.list")
        self.assertIsNone(document.declared_entries)
        self.assertEqual(document.issues, [])

    def test_missing_header_warns(self):
        document = doc("1; 2615 10 SCHEMA - shop alice\n", with_header=False)
        self.assertEqual(codes(document), ["toc-missing-header"])
        issue = document.issues[0]
        self.assertEqual(issue.severity, "warning")
        self.assertEqual(issue.line, 1)
        self.assertIn("no pg_restore metadata header", issue.message)

    def test_unknown_format_warns(self):
        text = ";     Format: WEIRD\n1; 2615 10 SCHEMA - shop alice\n"
        document = parse_toc(text, "t.list")
        self.assertEqual(codes(document), ["toc-unknown-format"])
        issue = document.issues[0]
        self.assertEqual(issue.severity, "warning")
        self.assertIn("unrecognized archive format 'WEIRD'", issue.message)

    def test_known_formats_are_accepted(self):
        for fmt in ("CUSTOM", "DIRECTORY", "TAR", "custom", "directory", "tar"):
            with self.subTest(fmt=fmt):
                text = ";     Format: {}\n".format(fmt) + "1; 2615 10 SCHEMA - shop alice\n"
                self.assertEqual(parse_toc(text, "t.list").issues, [])

    def test_metadata_without_format_is_fine(self):
        text = ";     dbname: shopdb\n1; 2615 10 SCHEMA - shop alice\n"
        document = parse_toc(text, "t.list")
        self.assertEqual(document.issues, [])
        self.assertEqual(document.metadata, {"dbname": "shopdb"})


class EntryParsingTests(unittest.TestCase):
    def test_entry_fields(self):
        document = doc(VALID_BODY, entries=21)
        by_desc = {}
        for entry in document.entries:
            by_desc.setdefault(entry.desc, []).append(entry)
        schema = by_desc["SCHEMA"][0]
        self.assertEqual(
            (
                schema.dump_id,
                schema.catalog_oid,
                schema.object_oid,
                schema.namespace,
                schema.tag,
                schema.owner,
                schema.line,
            ),
            (1, 2615, 10, "-", "shop", "shop_owner", 16),
        )
        self.assertEqual(schema.name, "shop")
        extension = by_desc["EXTENSION"][0]
        self.assertEqual((extension.namespace, extension.tag, extension.owner), ("-", "citext", ""))
        function = by_desc["FUNCTION"][0]
        self.assertEqual(
            (function.namespace, function.tag, function.owner),
            ("shop", "total(bigint)", "shop_owner"),
        )
        materialized = by_desc["MATERIALIZED VIEW"][0]
        self.assertEqual((materialized.namespace, materialized.tag), ("shop", "cached"))
        owned = by_desc["SEQUENCE OWNED BY"][0]
        self.assertEqual(
            (owned.namespace, owned.tag, owned.owner), ("shop", "orders_id_seq", "shop_owner")
        )
        constraint = by_desc["CONSTRAINT"][0]
        self.assertEqual(constraint.tag, "orders orders_pkey")
        acl = by_desc["ACL"][0]
        self.assertEqual((acl.namespace, acl.tag, acl.owner), ("-", "SCHEMA shop", "shop_owner"))
        comment = [item for item in by_desc["COMMENT"] if item.tag == "TABLE orders"][0]
        self.assertEqual((comment.namespace, comment.owner), ("shop", "shop_owner"))
        extension_comment = [item for item in by_desc["COMMENT"] if item.tag == "EXTENSION citext"][
            0
        ]
        self.assertEqual((extension_comment.namespace, extension_comment.owner), ("-", ""))

    def test_type_and_owner_counts(self):
        document = doc(VALID_BODY, entries=21)
        counts = document.type_counts()
        self.assertEqual(counts["TABLE"], 1)
        self.assertEqual(counts["COMMENT"], 2)
        self.assertEqual(sum(counts.values()), 21)
        self.assertEqual(list(counts), sorted(counts))
        owners = document.owner_counts()
        self.assertEqual(owners["shop_owner"], 18)
        self.assertEqual(owners["reporting"], 1)
        self.assertNotIn("", owners)
        self.assertEqual(list(owners), sorted(owners))

    def test_crlf_line_endings(self):
        text = (header(1) + "1; 2615 10 SCHEMA - shop alice\n").replace("\n", "\r\n")
        document = parse_toc(text, "t.list")
        self.assertEqual(document.issues, [])
        self.assertEqual(document.entries[0].line, 16)
        self.assertEqual(document.entries[0].tag, "shop")

    def test_blank_lines_are_ignored(self):
        document = doc("\n1; 2615 10 SCHEMA - shop alice\n\n", entries=1)
        self.assertEqual(document.issues, [])
        self.assertEqual(len(document.entries), 1)
        self.assertEqual(document.entries[0].line, 17)

    def test_type_names_with_shared_prefixes(self):
        body = (
            "1; 2615 10 SCHEMA - shop alice\n"
            "2; 0 11 ACL - SCHEMA shop alice\n"
            "3; 0 12 DEFAULT ACL - SCHEMA shop alice\n"
            "4; 2615 13 SCHEMA - audit alice\n"
            "5; 1259 14 TABLE shop orders alice\n"
            "6; 0 15 TABLE DATA shop orders alice\n"
            "7; 1259 16 TABLE DATA ATTACH shop orders alice\n"
            "8; 1259 17 TABLE ATTACH shop orders alice\n"
            "9; 2615 18 BLOB COMMENTS - 1234 alice\n"
            "10; 2615 19 BLOBS - 1234 alice\n"
            "11; 2615 20 INDEX ATTACH shop orders_idx alice\n"
        )
        document = doc(body, entries=11)
        self.assertEqual(document.issues, [])
        descs = [entry.desc for entry in document.entries]
        self.assertEqual(
            descs,
            [
                "SCHEMA",
                "ACL",
                "DEFAULT ACL",
                "SCHEMA",
                "TABLE",
                "TABLE DATA",
                "TABLE DATA ATTACH",
                "TABLE ATTACH",
                "BLOB COMMENTS",
                "BLOBS",
                "INDEX ATTACH",
            ],
        )


class MalformedEntryTests(unittest.TestCase):
    def test_malformed_lines(self):
        document = doc(
            "not a toc entry\n8; 2615 16533\n1; x y TABLE shop t alice\n", with_header=False
        )
        self.assertEqual(codes(document), ["toc-malformed-line"] * 3)
        self.assertEqual([issue.line for issue in document.issues], [1, 2, 3])
        self.assertEqual(document.errors, 3)
        self.assertIn("line is not a pg_restore TOC entry", document.issues[0].message)
        self.assertEqual(document.entries, [])

    def test_malformed_line_without_header_and_with_valid_entry(self):
        document = doc("garbage\n1; 2615 10 SCHEMA - shop alice\n")
        self.assertEqual(codes(document), ["toc-malformed-line"])
        self.assertEqual(document.issues[0].line, 16)
        self.assertEqual(len(document.entries), 1)

    def test_unknown_types(self):
        lines = [
            "1; 0 0 BOGUS public t alice",
            "2; 0 0 TABLE",
            "3; 0 0 TABLE public",
            "4; 0 0 SCHEMA -",
        ]
        document = doc("\n".join(lines) + "\n", with_header=False)
        self.assertEqual(codes(document), ["toc-empty"] + ["toc-unknown-type"] * 4)
        self.assertEqual(document.entries, [])
        self.assertTrue(
            any("unrecognized TOC entry layout" in issue.message for issue in document.issues)
        )

    def test_unknown_type_line_is_skipped_and_rest_parsed(self):
        body = "1; 0 0 BOGUS public t alice\n2; 2615 10 SCHEMA - shop alice\n"
        document = doc(body, entries=2)
        self.assertEqual(codes(document), ["toc-unknown-type"])
        self.assertEqual(document.issues[0].line, 16)
        self.assertEqual([entry.desc for entry in document.entries], ["SCHEMA"])

    def test_empty_document(self):
        for text in ("", "\n\n", ";\n; just a comment\n"):
            with self.subTest(text=text):
                document = parse_toc(text, "t.list")
                self.assertEqual(codes(document), ["toc-empty"])
                self.assertEqual(document.entries, [])
                issue = document.issues[0]
                self.assertEqual((issue.severity, issue.line), ("error", 1))
                self.assertIn("no TOC entries found", issue.message)

    def test_empty_document_with_metadata_has_only_empty_finding(self):
        document = parse_toc(header(5), "t.list")
        self.assertEqual(codes(document), ["toc-empty"])
        self.assertEqual(document.declared_entries, 5)


class DuplicateTests(unittest.TestCase):
    def test_duplicate_dump_id(self):
        document = doc("1; 2615 10 SCHEMA - shop alice\n1; 2615 11 SCHEMA - audit alice\n")
        self.assertEqual(codes(document), ["toc-duplicate-id"])
        issue = document.issues[0]
        self.assertEqual(issue.severity, "error")
        self.assertEqual(issue.line, 17)
        self.assertIn("dump ID 1 is already used at line 16 (SCHEMA)", issue.message)

    def test_duplicate_dump_id_zero_is_allowed(self):
        document = doc(
            "1; 2615 10 SCHEMA - shop alice\n"
            "2; 1259 11 TABLE shop a alice\n"
            "3; 1259 12 TABLE shop b alice\n"
            "0; 0 13 TABLE DATA shop a alice\n"
            "0; 0 14 TABLE DATA shop b alice\n"
        )
        self.assertEqual(document.issues, [])

    def test_duplicate_object(self):
        document = doc("1; 1259 10 TABLE shop a alice\n2; 1259 11 TABLE shop a alice\n")
        self.assertEqual(codes(document), ["toc-duplicate-object"])
        issue = document.issues[0]
        self.assertEqual(issue.line, 17)
        self.assertIn("TABLE shop.a already appears at line 16", issue.message)

    def test_duplicate_table_data(self):
        document = doc(
            "1; 1259 10 TABLE shop a alice\n"
            "2; 0 11 TABLE DATA shop a alice\n"
            "3; 0 12 TABLE DATA shop a alice\n"
        )
        self.assertEqual(codes(document), ["toc-duplicate-object"])
        self.assertIn("TABLE DATA shop.a already appears at line 17", document.issues[0].message)

    def test_duplicate_id_and_object_both_reported(self):
        document = doc("1; 1259 10 TABLE shop a alice\n1; 1259 11 TABLE shop a alice\n")
        self.assertEqual(codes(document), ["toc-duplicate-id", "toc-duplicate-object"])
        self.assertEqual([issue.line for issue in document.issues], [17, 17])


class OwnerAndOrderTests(unittest.TestCase):
    def test_owner_missing_warns_for_objects_that_need_one(self):
        body = (
            "1; 2615 10 SCHEMA - shop\n"
            "2; 1259 11 TABLE shop orders\n"
            "3; 1259 12 SEQUENCE shop orders_seq\n"
            "4; 1259 13 VIEW shop totals\n"
            "5; 1259 14 MATERIALIZED VIEW shop cached\n"
            "6; 1255 15 FUNCTION shop total()\n"
            "7; 1247 16 TYPE shop mood\n"
        )
        document = doc(body)
        self.assertEqual(codes(document), ["toc-owner-missing"] * 7)
        self.assertTrue(all(issue.severity == "warning" for issue in document.issues))
        self.assertEqual([issue.line for issue in document.issues], [16, 17, 18, 19, 20, 21, 22])
        self.assertIn("Schema entry -.shop has no owner", document.issues[0].message)
        self.assertIn("Table entry shop.orders has no owner", document.issues[1].message)
        self.assertIn(
            "Materialized View entry shop.cached has no owner", document.issues[4].message
        )

    def test_owner_not_required_for_other_types(self):
        body = (
            "1; 2615 10 SCHEMA - shop alice\n"
            "2; 3079 11 EXTENSION - citext \n"
            "3; 1259 12 TABLE shop orders alice\n"
            "4; 0 13 TABLE DATA shop orders alice\n"
            "5; 1259 14 INDEX shop orders_idx \n"
            "6; 0 15 ACL - SCHEMA shop alice\n"
            "7; 0 16 COMMENT shop TABLE orders alice\n"
        )
        document = doc(body, entries=7)
        self.assertEqual(document.issues, [])

    def test_table_data_before_table(self):
        document = doc("1; 0 10 TABLE DATA shop orders alice\n2; 1259 11 TABLE shop orders alice\n")
        self.assertEqual(codes(document), ["toc-order"])
        issue = document.issues[0]
        self.assertEqual(issue.line, 16)
        self.assertIn("TABLE DATA orders appears before its table (line 17)", issue.message)

    def test_table_data_without_table(self):
        document = doc("1; 0 10 TABLE DATA shop orders alice\n")
        self.assertEqual(codes(document), ["toc-target-missing"])
        issue = document.issues[0]
        self.assertEqual(issue.line, 16)
        self.assertIn(
            "TABLE DATA orders is listed without its table earlier in the TOC", issue.message
        )

    def test_sequence_entries(self):
        for desc in ("SEQUENCE SET", "SEQUENCE OWNED BY"):
            with self.subTest(desc=desc):
                document = doc("1; 0 10 {} shop orders_seq alice\n".format(desc))
                self.assertEqual(codes(document), ["toc-target-missing"])
                self.assertIn(
                    "is listed without its sequence earlier in the TOC", document.issues[0].message
                )
                document = doc(
                    "1; 0 10 {} shop orders_seq alice\n".format(desc)
                    + "2; 1259 11 SEQUENCE shop orders_seq alice\n"
                )
                self.assertEqual(codes(document), ["toc-order"])
                self.assertIn("appears before its sequence (line 17)", document.issues[0].message)

    def test_sequence_entries_after_sequence_are_clean(self):
        document = doc(
            "1; 1259 10 SEQUENCE shop orders_seq alice\n"
            "2; 0 11 SEQUENCE OWNED BY shop orders_seq alice\n"
            "3; 0 12 SEQUENCE SET shop orders_seq alice\n"
        )
        self.assertEqual(document.issues, [])

    def test_table_scoped_entries_before_table(self):
        for desc, tag in (
            ("CONSTRAINT", "orders orders_pkey"),
            ("FK CONSTRAINT", "orders orders_customer_fkey"),
            ("TRIGGER", "orders orders_audit"),
            ("DEFAULT", "orders id"),
        ):
            with self.subTest(desc=desc):
                document = doc("1; 2606 10 {} shop {} alice\n".format(desc, tag))
                self.assertEqual(codes(document), ["toc-target-missing"])
                self.assertIn(
                    "is listed without its table earlier in the TOC", document.issues[0].message
                )
                document = doc(
                    "1; 2606 10 {} shop {} alice\n".format(desc, tag)
                    + "2; 1259 11 TABLE shop orders alice\n"
                )
                self.assertEqual(codes(document), ["toc-order"])
                issue = document.issues[0]
                self.assertEqual(issue.line, 16)
                self.assertIn("appears before its table (line 17)", issue.message)

    def test_table_scoped_entries_after_table_are_clean(self):
        document = doc(
            "1; 1259 10 TABLE shop orders alice\n"
            "2; 2604 11 DEFAULT shop orders id alice\n"
            "3; 2606 12 CONSTRAINT shop orders orders_pkey alice\n"
            "4; 2606 13 FK CONSTRAINT shop orders orders_fkey alice\n"
            "5; 2620 14 TRIGGER shop orders orders_audit alice\n"
        )
        self.assertEqual(document.issues, [])

    def test_acl_and_comment_schema_order(self):
        document = doc(
            "1; 0 10 ACL - SCHEMA shop alice\n"
            "2; 2615 11 SCHEMA - shop alice\n"
            "3; 0 12 COMMENT - SCHEMA shop alice\n"
        )
        self.assertEqual(codes(document), ["toc-order"])
        issue = document.issues[0]
        self.assertEqual(issue.line, 16)
        self.assertIn("ACL SCHEMA shop appears before its schema (line 17)", issue.message)

    def test_acl_and_comment_extension_order(self):
        document = doc("1; 0 10 COMMENT - EXTENSION citext \n2; 3079 11 EXTENSION - citext \n")
        self.assertEqual(codes(document), ["toc-order"])
        issue = document.issues[0]
        self.assertEqual(issue.line, 16)
        self.assertIn(
            "COMMENT EXTENSION citext appears before its extension (line 17)", issue.message
        )

    def test_acl_and_comment_missing_targets(self):
        document = doc(
            "1; 0 10 ACL - SCHEMA ghost alice\n"
            "2; 0 11 COMMENT - EXTENSION ghost \n"
            "3; 0 12 COMMENT shop TABLE orders alice\n"
            "4; 0 13 ACL shop SEQUENCE orders_seq alice\n"
            "5; 0 14 COMMENT shop TYPE mood alice\n"
            "6; 0 15 ACL shop VIEW totals alice\n"
        )
        self.assertEqual(codes(document), ["toc-target-missing"] * 6)
        messages = [issue.message for issue in document.issues]
        self.assertTrue(
            any("ACL SCHEMA ghost is listed without its schema" in item for item in messages)
        )
        self.assertTrue(
            any(
                "COMMENT EXTENSION ghost is listed without its extension" in item
                for item in messages
            )
        )
        self.assertTrue(
            any("COMMENT TABLE orders is listed without its table" in item for item in messages)
        )
        self.assertTrue(
            any(
                "ACL SEQUENCE orders_seq is listed without its sequence" in item
                for item in messages
            )
        )
        self.assertTrue(
            any("COMMENT TYPE mood is listed without its type" in item for item in messages)
        )
        self.assertTrue(
            any("ACL VIEW totals is listed without its view" in item for item in messages)
        )

    def test_acl_and_comment_after_targets_are_clean(self):
        document = doc(
            "1; 2615 10 SCHEMA - shop alice\n"
            "2; 1259 11 TABLE shop orders alice\n"
            "3; 1259 12 VIEW shop totals alice\n"
            "4; 1259 13 SEQUENCE shop orders_seq alice\n"
            "5; 1247 14 TYPE shop mood alice\n"
            "6; 0 15 ACL - SCHEMA shop alice\n"
            "7; 0 16 COMMENT - SCHEMA shop alice\n"
            "8; 0 17 COMMENT shop TABLE orders alice\n"
            "9; 0 18 ACL shop VIEW totals alice\n"
            "10; 0 19 COMMENT shop SEQUENCE orders_seq alice\n"
            "11; 0 20 ACL shop TYPE mood alice\n"
        )
        self.assertEqual(document.issues, [])

    def test_comment_with_unknown_target_kind_is_ignored(self):
        document = doc("1; 0 10 COMMENT shop COLUMN orders.id alice\n")
        self.assertEqual(document.issues, [])

    def test_acl_tag_without_target_is_ignored(self):
        document = doc("1; 0 10 ACL - FOO alice\n")
        self.assertEqual(document.issues, [])

    def test_issues_are_sorted(self):
        document = doc(
            "garbage line\n1; 0 10 TABLE DATA shop orders alice\n2; 1259 11 TABLE shop orders\n"
        )
        reported = [(issue.line, issue.code) for issue in document.issues]
        self.assertEqual(reported, sorted(reported))
        self.assertEqual(codes(document), ["toc-malformed-line", "toc-order", "toc-owner-missing"])


class ShippedTocExampleTests(unittest.TestCase):
    def test_shopdb_list_is_clean(self):
        document = analyze_file(ROOT / "examples" / "shopdb.list")
        self.assertIsInstance(document, TocDocument)
        self.assertEqual(document.issues, [])
        self.assertEqual(len(document.entries), 43)
        self.assertEqual(document.declared_entries, 43)
        self.assertEqual(len(document.metadata), 11)
        self.assertEqual(document.metadata["dbname"], "shopdb")
        self.assertEqual(document.metadata["format"], "CUSTOM")
        counts = document.type_counts()
        self.assertEqual(counts["TABLE"], 4)
        self.assertEqual(counts["TABLE DATA"], 4)
        self.assertEqual(counts["SEQUENCE"], 3)
        self.assertEqual(document.owner_counts(), {"etl": 9, "reporting": 1, "shop_owner": 30})
        self.assertEqual(document.entries[0].desc, "SCHEMA")
        self.assertEqual(document.entries[0].tag, "audit")

    def test_issues_list_reports_expected_findings(self):
        document = analyze_file(ROOT / "examples" / "issues.list")
        self.assertEqual(
            codes(document),
            [
                "toc-duplicate-id",
                "toc-duplicate-object",
                "toc-order",
                "toc-owner-missing",
                "toc-target-missing",
            ],
        )
        self.assertEqual((document.errors, document.warnings), (4, 1))
        self.assertEqual(len(document.entries), 6)
        self.assertEqual(document.declared_entries, 7)


if __name__ == "__main__":
    unittest.main()
