"""Data model shared by the SQL dump, TOC list and rendering modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Issue:
    code: str
    severity: str
    message: str
    line: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "line": self.line,
            "message": self.message,
        }


@dataclass
class Column:
    name: str
    type: str
    not_null: bool = False
    default: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "not_null": self.not_null,
            "default": self.default,
        }


@dataclass
class ForeignKey:
    name: str
    columns: List[str]
    target: str
    target_columns: List[str]
    line: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "columns": list(self.columns),
            "target": self.target,
            "target_columns": list(self.target_columns),
            "line": self.line,
        }


@dataclass
class Table:
    schema: str
    name: str
    line: int
    database: str = ""
    columns: List[Column] = field(default_factory=list)
    owner: Optional[str] = None
    primary_key: List[str] = field(default_factory=list)
    uniques: List[List[str]] = field(default_factory=list)
    foreign_keys: List[ForeignKey] = field(default_factory=list)
    is_partition: bool = False
    rows: int = 0
    data_bytes: int = 0
    copy_blocks: int = 0
    inserts: int = 0
    indexes: List[str] = field(default_factory=list)
    triggers: List[str] = field(default_factory=list)
    comment: Optional[str] = None

    @property
    def qualified(self) -> str:
        return "{}.{}".format(self.schema, self.name)

    @property
    def avg_row_bytes(self) -> int:
        return int(round(self.data_bytes / self.rows)) if self.rows else 0

    def column_names(self) -> List[str]:
        return [column.name for column in self.columns]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "schema": self.schema,
            "qualified": self.qualified,
            "database": self.database,
            "owner": self.owner,
            "columns": [column.to_dict() for column in self.columns],
            "column_count": len(self.columns),
            "primary_key": list(self.primary_key),
            "unique_constraints": [list(item) for item in self.uniques],
            "foreign_keys": [fk.to_dict() for fk in self.foreign_keys],
            "rows": self.rows,
            "data_bytes": self.data_bytes,
            "avg_row_bytes": self.avg_row_bytes,
            "copy_blocks": self.copy_blocks,
            "inserts": self.inserts,
            "indexes": list(self.indexes),
            "triggers": list(self.triggers),
        }


@dataclass
class Extension:
    name: str
    schema: Optional[str]
    line: int
    database: str = ""
    comment: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "schema": self.schema,
            "line": self.line,
            "database": self.database,
            "comment": self.comment,
        }


@dataclass
class SchemaInfo:
    name: str
    line: int
    database: str = ""
    owner: Optional[str] = None
    explicit: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "owner": self.owner,
            "line": self.line,
            "database": self.database,
            "explicit": self.explicit,
        }


@dataclass
class ObjectInfo:
    kind: str
    schema: str
    name: str
    line: int
    database: str = ""
    owner: Optional[str] = None
    target: Optional[str] = None

    @property
    def qualified(self) -> str:
        return "{}.{}".format(self.schema, self.name)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "schema": self.schema,
            "name": self.name,
            "qualified": self.qualified,
            "line": self.line,
            "database": self.database,
            "owner": self.owner,
            "target": self.target,
        }


@dataclass
class DatabaseInfo:
    name: str
    line: int
    created: bool = False
    owner: Optional[str] = None
    connects: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "line": self.line,
            "created": self.created,
            "owner": self.owner,
            "connects": self.connects,
        }


@dataclass
class RoleUse:
    name: str
    declared_line: Optional[int] = None
    owner_refs: int = 0
    grant_refs: int = 0
    first_line: int = 0
    first_context: str = ""

    @property
    def declared(self) -> bool:
        return self.declared_line is not None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "declared": self.declared,
            "declared_line": self.declared_line,
            "owner_refs": self.owner_refs,
            "grant_refs": self.grant_refs,
            "first_line": self.first_line,
            "first_context": self.first_context,
        }


@dataclass
class Dump:
    source: str = ""
    source_format: str = "plain"
    server_version: str = ""
    dumped_by: str = ""
    database: str = ""
    tables: List[Table] = field(default_factory=list)
    schemas: List[SchemaInfo] = field(default_factory=list)
    extensions: List[Extension] = field(default_factory=list)
    views: List[ObjectInfo] = field(default_factory=list)
    indexes: List[ObjectInfo] = field(default_factory=list)
    sequences: List[ObjectInfo] = field(default_factory=list)
    functions: List[ObjectInfo] = field(default_factory=list)
    triggers: List[ObjectInfo] = field(default_factory=list)
    types: List[ObjectInfo] = field(default_factory=list)
    databases: List[DatabaseInfo] = field(default_factory=list)
    roles: List[RoleUse] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)
    roles_file: Optional[str] = None
    statements: int = 0
    unknown_statements: int = 0
    data_bytes: int = 0

    @property
    def errors(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "warning")

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def total_rows(self) -> int:
        return sum(table.rows for table in self.tables)

    @property
    def total_bytes(self) -> int:
        return sum(table.data_bytes for table in self.tables)

    @property
    def databases_seen(self) -> List[str]:
        return [database.name for database in self.databases]


@dataclass
class TocEntry:
    dump_id: int
    catalog_oid: int
    object_oid: int
    desc: str
    namespace: str
    tag: str
    owner: str
    line: int

    @property
    def name(self) -> str:
        return self.tag

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dump_id": self.dump_id,
            "catalog_oid": self.catalog_oid,
            "object_oid": self.object_oid,
            "type": self.desc,
            "namespace": self.namespace,
            "name": self.tag,
            "owner": self.owner,
            "line": self.line,
        }


@dataclass
class TocDocument:
    source: str = ""
    metadata: Dict[str, str] = field(default_factory=dict)
    entries: List[TocEntry] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)
    declared_entries: Optional[int] = None

    @property
    def errors(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "warning")

    @property
    def ok(self) -> bool:
        return not self.issues

    def type_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for entry in self.entries:
            counts[entry.desc] = counts.get(entry.desc, 0) + 1
        return dict(sorted(counts.items()))

    def owner_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for entry in self.entries:
            if entry.owner:
                counts[entry.owner] = counts.get(entry.owner, 0) + 1
        return dict(sorted(counts.items()))
