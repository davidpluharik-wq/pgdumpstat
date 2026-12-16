"""Text and JSON rendering for SQL dump and TOC list analysis results."""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Union

from pgdumpstat.model import Dump, Issue, TocDocument


def plural(count: int, word: str) -> str:
    if count == 1:
        return "1 {}".format(word)
    if len(word) > 1 and word.endswith("y") and word[-2].lower() not in "aeiou":
        return "{} {}ies".format(count, word[:-1])
    return "{} {}s".format(count, word)


def finding_line(issue: Issue) -> str:
    return "{} [{}] line {}: {}".format(issue.severity, issue.code, issue.line, issue.message)


def _findings_summary(issues: Sequence[Issue]) -> str:
    if not issues:
        return "no findings"
    errors = sum(1 for issue in issues if issue.severity == "error")
    warnings = sum(1 for issue in issues if issue.severity == "warning")
    return "{}: {}, {}".format(
        plural(len(issues), "finding"),
        plural(errors, "error"),
        plural(warnings, "warning"),
    )


def _source(name: str) -> str:
    return name or "(input)"


def render_check(document: Union[Dump, TocDocument]) -> str:
    lines = []
    if document.issues:
        errors = sum(1 for issue in document.issues if issue.severity == "error")
        warnings = sum(1 for issue in document.issues if issue.severity == "warning")
        lines.append(
            "{}: {}, {}".format(
                _source(document.source), plural(errors, "error"), plural(warnings, "warning")
            )
        )
        for issue in document.issues:
            lines.append(finding_line(issue))
    else:
        lines.append("{}: no findings".format(_source(document.source)))
    return "\n".join(lines) + "\n"


def _table_lines(tables: Sequence[Any]) -> List[str]:
    headers = ["TABLE", "ROWS", "BYTES", "OWNER", "PRIMARY KEY"]
    rows: List[List[str]] = []
    for table in sorted(tables, key=lambda item: (item.database, item.schema, item.name)):
        rows.append(
            [
                table.qualified,
                str(table.rows),
                str(table.data_bytes),
                table.owner or "-",
                ", ".join(table.primary_key) or "-",
            ]
        )
    if not rows:
        return ["tables: none"]
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def format_row(cells: Sequence[str]) -> str:
        return (
            "  "
            + "  ".join(
                [
                    cells[0].ljust(widths[0]),
                    cells[1].rjust(widths[1]),
                    cells[2].rjust(widths[2]),
                    cells[3].ljust(widths[3]),
                    cells[4].ljust(widths[4]),
                ]
            ).rstrip()
        )

    lines = ["tables:", format_row(headers)]
    lines.extend(format_row(row) for row in rows)
    return lines


def render_sql(dump: Dump) -> str:
    if dump.source_format == "cluster":
        kind = "PostgreSQL cluster dump, plain SQL"
    else:
        kind = "PostgreSQL dump, plain SQL"
    lines = ["{} ({})".format(_source(dump.source), kind)]
    versions = []
    if dump.server_version:
        versions.append("server {}".format(dump.server_version))
    if dump.dumped_by:
        versions.append("pg_dump {}".format(dump.dumped_by))
    if versions:
        lines.append(", ".join(versions))
    summary = "{} of data; {}, {}, {}".format(
        ", ".join(
            [
                plural(len(dump.tables), "table"),
                plural(dump.total_rows, "row"),
                plural(dump.total_bytes, "byte"),
            ]
        ),
        plural(len(dump.schemas), "schema"),
        plural(len(dump.extensions), "extension"),
        plural(len(dump.roles), "role"),
    )
    lines.append(summary)
    if dump.databases:
        lines.append(
            "databases: {}".format(", ".join(database.name for database in dump.databases))
        )
    elif dump.database:
        lines.append("database: {}".format(dump.database))
    lines.extend(_table_lines(dump.tables))
    if dump.extensions:
        lines.append(
            "extensions: {}".format(
                ", ".join(
                    "{} ({})".format(extension.name, extension.schema or "-")
                    for extension in sorted(dump.extensions, key=lambda item: item.name)
                )
            )
        )
    if dump.schemas:
        lines.append(
            "schemas: {}".format(
                ", ".join(
                    "{} ({})".format(info.name, info.owner or "-")
                    for info in sorted(dump.schemas, key=lambda item: (item.database, item.name))
                )
            )
        )
    if dump.roles:
        lines.append("roles: {}".format(", ".join(role.name for role in dump.roles)))
    for issue in dump.issues:
        lines.append(finding_line(issue))
    lines.append(_findings_summary(dump.issues))
    return "\n".join(lines) + "\n"


def render_toc(document: TocDocument) -> str:
    metadata = document.metadata
    fmt = metadata.get("format", "")
    database = metadata.get("dbname", "")
    heading = "pg_restore TOC list"
    if fmt:
        heading += ", {}".format(fmt)
    if database:
        heading += ", database {}".format(database)
    lines = ["{} ({})".format(_source(document.source), heading)]
    details = []
    if metadata.get("dumped_by_pg_dump_version"):
        details.append("pg_dump {}".format(metadata["dumped_by_pg_dump_version"]))
    if metadata.get("dump_version"):
        details.append("dump version {}".format(metadata["dump_version"]))
    if metadata.get("compression"):
        details.append("compression {}".format(metadata["compression"]))
    if details:
        lines.append(", ".join(details))
    entry_text = plural(len(document.entries), "entry")
    if document.declared_entries is not None and document.declared_entries != len(document.entries):
        entry_text += " (header declares {})".format(document.declared_entries)
    type_counts = document.type_counts()
    owner_counts = document.owner_counts()
    lines.append(
        "{}; {}, {}".format(
            entry_text,
            plural(len(type_counts), "object type"),
            plural(len(owner_counts), "owner"),
        )
    )
    if type_counts:
        lines.append("types:")
        ordered = sorted(type_counts.items(), key=lambda item: (-item[1], item[0]))
        width = max(len(name) for name, _ in ordered)
        for name, count in ordered:
            lines.append("  {}  {}".format(name.ljust(width), count))
    if owner_counts:
        lines.append("owners:")
        ordered = sorted(owner_counts.items(), key=lambda item: (-item[1], item[0]))
        width = max(len(name) for name, _ in ordered)
        for name, count in ordered:
            lines.append("  {}  {}".format(name.ljust(width), count))
    for issue in document.issues:
        lines.append(finding_line(issue))
    lines.append(_findings_summary(document.issues))
    return "\n".join(lines) + "\n"


def sql_to_dict(dump: Dump) -> Dict[str, Any]:
    tables = sorted(dump.tables, key=lambda item: (item.database, item.schema, item.name))
    return {
        "ok": dump.ok,
        "file": dump.source,
        "kind": "sql",
        "format": dump.source_format,
        "database": dump.database,
        "databases": [database.to_dict() for database in dump.databases],
        "server_version": dump.server_version,
        "pg_dump_version": dump.dumped_by,
        "roles_file": dump.roles_file,
        "errors": dump.errors,
        "warnings": dump.warnings,
        "findings": [issue.to_dict() for issue in dump.issues],
        "stats": {
            "tables": len(dump.tables),
            "rows": dump.total_rows,
            "data_bytes": dump.total_bytes,
            "schemas": len(dump.schemas),
            "extensions": len(dump.extensions),
            "roles": len(dump.roles),
            "databases": len(dump.databases),
            "views": len(dump.views),
            "indexes": len(dump.indexes),
            "sequences": len(dump.sequences),
            "functions": len(dump.functions),
            "triggers": len(dump.triggers),
            "types": len(dump.types),
            "statements": dump.statements,
            "unknown_statements": dump.unknown_statements,
        },
        "tables": [table.to_dict() for table in tables],
        "extensions": [
            extension.to_dict() for extension in sorted(dump.extensions, key=lambda item: item.name)
        ],
        "schemas": [
            info.to_dict()
            for info in sorted(dump.schemas, key=lambda item: (item.database, item.name))
        ],
        "roles": [role.to_dict() for role in dump.roles],
    }


def toc_to_dict(document: TocDocument) -> Dict[str, Any]:
    metadata = dict(document.metadata)
    type_counts = document.type_counts()
    owner_counts = document.owner_counts()
    return {
        "ok": document.ok,
        "file": document.source,
        "kind": "toc",
        "format": metadata.get("format", ""),
        "database": metadata.get("dbname", ""),
        "metadata": metadata,
        "declared_entries": document.declared_entries,
        "errors": document.errors,
        "warnings": document.warnings,
        "findings": [issue.to_dict() for issue in document.issues],
        "stats": {
            "entries": len(document.entries),
            "object_types": len(type_counts),
            "owners": len(owner_counts),
            "max_dump_id": max((entry.dump_id for entry in document.entries), default=0),
        },
        "types": type_counts,
        "owners": owner_counts,
        "entries": [entry.to_dict() for entry in document.entries],
    }


def to_dict(document: Union[Dump, TocDocument]) -> Dict[str, Any]:
    if isinstance(document, Dump):
        return sql_to_dict(document)
    return toc_to_dict(document)
