"""Parse and audit ``pg_restore -l`` table-of-contents listings."""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

from pgdumpstat.model import Issue, TocDocument, TocEntry

ENTRY_LINE = re.compile(r"^(\d+); (\d+) (\d+) (.+)$")
METADATA_LINE = re.compile(r"^;\s+([A-Za-z][A-Za-z0-9 _.-]*?):\s*(.*)$")

# Object descriptions printed by pg_restore in the TOC listing. Longest first so
# multi-word descriptions win over their prefixes.
TOC_TYPES: Tuple[str, ...] = tuple(
    sorted(
        {
            "ACCESS METHOD",
            "ACL",
            "AGGREGATE",
            "BLOB",
            "BLOB COMMENTS",
            "BLOBS",
            "CAST",
            "CHECK CONSTRAINT",
            "COLLATION",
            "COMMENT",
            "CONSTRAINT",
            "CONVERSION",
            "DATABASE",
            "DATABASE PROPERTIES",
            "DEFAULT",
            "DEFAULT ACL",
            "DOMAIN",
            "ENCODING",
            "EVENT TRIGGER",
            "EXTENSION",
            "FK CONSTRAINT",
            "FOREIGN DATA WRAPPER",
            "FOREIGN TABLE",
            "FUNCTION",
            "INDEX",
            "INDEX ATTACH",
            "MATERIALIZED VIEW",
            "OPERATOR",
            "OPERATOR CLASS",
            "OPERATOR FAMILY",
            "POLICY",
            "PROCEDURE",
            "PUBLICATION",
            "PUBLICATION TABLE",
            "RULE",
            "SCHEMA",
            "SEARCHPATH",
            "SEQUENCE",
            "SEQUENCE OWNED BY",
            "SEQUENCE SET",
            "SERVER",
            "STATISTICS",
            "STDSTRINGS",
            "SUBSCRIPTION",
            "TABLE",
            "TABLE ATTACH",
            "TABLE DATA",
            "TABLE DATA ATTACH",
            "TABLESPACE",
            "TEXT SEARCH CONFIGURATION",
            "TEXT SEARCH DICTIONARY",
            "TEXT SEARCH PARSER",
            "TEXT SEARCH TEMPLATE",
            "TRANSFORM",
            "TRIGGER",
            "TYPE",
            "USER MAPPING",
            "VIEW",
        },
        key=lambda item: (-len(item), item),
    )
)

KNOWN_FORMATS = {"CUSTOM", "DIRECTORY", "TAR"}
OWNER_REQUIRED = {
    "TABLE",
    "VIEW",
    "MATERIALIZED VIEW",
    "SEQUENCE",
    "FUNCTION",
    "PROCEDURE",
    "TYPE",
    "DOMAIN",
    "SCHEMA",
    "AGGREGATE",
    "FOREIGN TABLE",
    "STATISTICS",
}


def _parse_metadata(text: str) -> Dict[str, str]:
    metadata: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith(";"):
            continue
        if line.startswith("; Archive created at "):
            metadata["archive_created_at"] = line[len("; Archive created at ") :].strip()
            continue
        match = METADATA_LINE.match(line)
        if match is None:
            continue
        key = match.group(1).strip().lower().replace(" ", "_").replace("-", "_")
        metadata[key] = match.group(2).strip()
    return metadata


def _split_entry(rest: str) -> Optional[Tuple[str, str, str, str]]:
    """Split the text after the numeric TOC columns into type/namespace/tag/owner."""
    desc = ""
    for candidate in TOC_TYPES:
        if rest.startswith(candidate + " "):
            desc = candidate
            break
    if not desc:
        return None
    after_type = rest[len(desc) :].lstrip(" ")
    if not after_type:
        return None
    parts = after_type.split(" ", 1)
    namespace = parts[0]
    remainder = parts[1] if len(parts) > 1 else ""
    # pg_restore keeps a trailing space when the owner is empty.
    if remainder.endswith(" "):
        tag = remainder.rstrip(" ")
        owner = ""
    elif " " in remainder:
        tag, owner = remainder.rsplit(" ", 1)
    else:
        tag = remainder
        owner = ""
    tag = tag.strip()
    if not namespace or not tag:
        return None
    return desc, namespace, tag, owner.strip()


def parse_toc(text: str, source: str = "") -> TocDocument:
    """Parse ``pg_restore -l`` output into a :class:`TocDocument`."""
    document = TocDocument(source=source)
    document.metadata = _parse_metadata(text)
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith(";"):
            continue
        match = ENTRY_LINE.match(line)
        if match is None:
            document.issues.append(
                Issue(
                    code="toc-malformed-line",
                    severity="error",
                    line=number,
                    message="line is not a pg_restore TOC entry: {!r}".format(line[:80]),
                )
            )
            continue
        rest = match.group(4)
        parsed = _split_entry(rest)
        if parsed is None:
            document.issues.append(
                Issue(
                    code="toc-unknown-type",
                    severity="error",
                    line=number,
                    message="unrecognized TOC entry layout: {!r}".format(line[:80]),
                )
            )
            continue
        desc, namespace, tag, owner = parsed
        document.entries.append(
            TocEntry(
                dump_id=int(match.group(1)),
                catalog_oid=int(match.group(2)),
                object_oid=int(match.group(3)),
                desc=desc,
                namespace=namespace,
                tag=tag,
                owner=owner,
                line=number,
            )
        )

    declared = document.metadata.get("toc_entries")
    if declared is not None and declared.strip().isdigit():
        document.declared_entries = int(declared.strip())
    _check_document(document)
    document.issues.sort(key=lambda item: (item.line, item.code, item.message))
    return document


def _check_document(document: TocDocument) -> None:
    if not document.entries:
        if not any(issue.code == "toc-malformed-line" for issue in document.issues):
            document.issues.append(
                Issue(
                    code="toc-empty",
                    severity="error",
                    line=1,
                    message="no TOC entries found",
                )
            )
        return

    metadata = document.metadata
    fmt = metadata.get("format", "").upper()
    if not metadata:
        document.issues.append(
            Issue(
                code="toc-missing-header",
                severity="warning",
                line=1,
                message="TOC list has no pg_restore metadata header",
            )
        )
    elif fmt and fmt not in KNOWN_FORMATS:
        document.issues.append(
            Issue(
                code="toc-unknown-format",
                severity="warning",
                line=1,
                message="unrecognized archive format {!r}; expected CUSTOM, DIRECTORY or TAR".format(
                    metadata.get("format", "")
                ),
            )
        )

    seen_ids: Dict[int, TocEntry] = {}
    seen_objects: Dict[Tuple[str, str, str], TocEntry] = {}
    for entry in document.entries:
        if not entry.owner and entry.desc in OWNER_REQUIRED:
            document.issues.append(
                Issue(
                    code="toc-owner-missing",
                    severity="warning",
                    line=entry.line,
                    message="{} entry {}.{} has no owner".format(
                        entry.desc.title(), entry.namespace, entry.tag
                    ),
                )
            )
        previous = seen_ids.get(entry.dump_id)
        if previous is not None and entry.dump_id != 0:
            document.issues.append(
                Issue(
                    code="toc-duplicate-id",
                    severity="error",
                    line=entry.line,
                    message="dump ID {} is already used at line {} ({})".format(
                        entry.dump_id, previous.line, previous.desc
                    ),
                )
            )
        seen_ids[entry.dump_id] = entry
        key = (entry.desc, entry.namespace, entry.tag)
        prior_object = seen_objects.get(key)
        if prior_object is not None:
            document.issues.append(
                Issue(
                    code="toc-duplicate-object",
                    severity="error",
                    line=entry.line,
                    message="{} {}.{} already appears at line {}".format(
                        entry.desc, entry.namespace, entry.tag, prior_object.line
                    ),
                )
            )
        seen_objects[key] = entry

    _check_order(document)


def _check_order(document: TocDocument) -> None:
    tables: Dict[Tuple[str, str], TocEntry] = {}
    sequences: Dict[Tuple[str, str], TocEntry] = {}
    views: Dict[Tuple[str, str], TocEntry] = {}
    schemas: Dict[str, TocEntry] = {}
    extensions: Dict[str, TocEntry] = {}
    types: Dict[Tuple[str, str], TocEntry] = {}
    for entry in document.entries:
        if entry.desc == "TABLE":
            tables[(entry.namespace, entry.tag)] = entry
        elif entry.desc == "SEQUENCE":
            sequences[(entry.namespace, entry.tag)] = entry
        elif entry.desc in ("VIEW", "MATERIALIZED VIEW"):
            views[(entry.namespace, entry.tag)] = entry
        elif entry.desc == "SCHEMA":
            schemas[entry.tag] = entry
        elif entry.desc == "EXTENSION":
            extensions[entry.tag] = entry
        elif entry.desc in ("TYPE", "DOMAIN"):
            types[(entry.namespace, entry.tag)] = entry

    def expect_before(
        entry: TocEntry,
        target: Optional[TocEntry],
        description: str,
    ) -> None:
        if target is None:
            document.issues.append(
                Issue(
                    code="toc-target-missing",
                    severity="error",
                    line=entry.line,
                    message="{} {} is listed without its {} earlier in the TOC".format(
                        entry.desc, entry.tag, description
                    ),
                )
            )
        elif target.line > entry.line:
            document.issues.append(
                Issue(
                    code="toc-order",
                    severity="error",
                    line=entry.line,
                    message="{} {} appears before its {} (line {})".format(
                        entry.desc, entry.tag, description, target.line
                    ),
                )
            )

    for entry in document.entries:
        desc = entry.desc
        if desc == "TABLE DATA":
            expect_before(entry, tables.get((entry.namespace, entry.tag)), "table")
        elif desc in ("SEQUENCE SET", "SEQUENCE OWNED BY"):
            expect_before(entry, sequences.get((entry.namespace, entry.tag)), "sequence")
        elif desc in ("CONSTRAINT", "FK CONSTRAINT", "TRIGGER"):
            table = entry.tag.split(" ", 1)[0]
            expect_before(entry, tables.get((entry.namespace, table)), "table")
        elif desc == "DEFAULT":
            table = entry.tag.split(" ", 1)[0]
            expect_before(entry, tables.get((entry.namespace, table)), "table")
        elif desc in ("ACL", "COMMENT"):
            parts = entry.tag.split(" ", 1)
            if len(parts) != 2:
                continue
            kind = parts[0].strip().upper()
            name = parts[1].strip().split(" ", 1)[0]
            if kind == "SCHEMA" and entry.namespace == "-":
                expect_before(entry, schemas.get(name), "schema")
            elif kind == "EXTENSION" and entry.namespace == "-":
                expect_before(entry, extensions.get(name), "extension")
            elif kind == "TABLE" and entry.namespace != "-":
                expect_before(entry, tables.get((entry.namespace, name)), "table")
            elif kind in ("VIEW", "MATERIALIZED VIEW") and entry.namespace != "-":
                expect_before(entry, views.get((entry.namespace, name)), "view")
            elif kind == "SEQUENCE" and entry.namespace != "-":
                expect_before(entry, sequences.get((entry.namespace, name)), "sequence")
            elif kind in ("TYPE", "DOMAIN") and entry.namespace != "-":
                expect_before(entry, types.get((entry.namespace, name)), "type")
