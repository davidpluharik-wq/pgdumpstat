"""Analyze plain pg_dump and pg_dumpall SQL scripts."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from pgdumpstat.errors import ParseError
from pgdumpstat.ident import (
    TYPE_PROVIDERS,
    matching_paren,
    parse_qualified,
    read_identifier,
    split_top_level,
    unquote_identifier,
)
from pgdumpstat.model import (
    DatabaseInfo,
    Dump,
    Extension,
    ForeignKey,
    Issue,
    ObjectInfo,
    RoleUse,
    SchemaInfo,
    Table,
)
from pgdumpstat.sqlparse import (
    ALTER_DATABASE_OWNER,
    ALTER_SEQUENCE_OWNED_BY,
    ALTER_TABLE,
    ALTER_TABLE_ATTACH,
    ALTER_TABLE_DEFAULT,
    COPY,
    CREATE_DATABASE,
    CREATE_DOMAIN_BASE,
    CREATE_EXTENSION,
    CREATE_FUNCTION,
    CREATE_INDEX,
    CREATE_ROLE,
    CREATE_SCHEMA,
    CREATE_SEQUENCE,
    CREATE_TABLE,
    CREATE_TRIGGER,
    CREATE_TYPE,
    CREATE_VIEW,
    DATA_STATEMENTS,
    GRANT,
    INSERT,
    NEXTVAL,
    OWNER_TO,
    OWNER_TO_EXTENSION,
    SETVAL,
    extract_constraint,
    first_word,
    is_builtin_schema,
    parse_columns,
    parse_comment,
    read_column_list,
    read_identifier_list,
    read_regclass,
)
from pgdumpstat.sqlscan import scan_sql

BUILTIN_DATABASES = {"template0", "template1", "postgres"}
DANGEROUS_META = {"!", "i", "ir", "o", "copy", "w", "write", "lo_import", "lo_export"}
SAFE_META = {"connect", "restrict", "unrestrict", "set", "echo"}
SIMPLE_INDEX_COLUMN = re.compile(
    r'^(?:"(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_$]*)(?:\s+(?:ASC|DESC))?$', re.IGNORECASE
)
QUALIFIED_NAME = re.compile(r"^(?:[^\s\"]+\.[^\s\"]+)$")


def _header_value(text: str, marker: str) -> Tuple[str, int]:
    for number, line in enumerate(text.splitlines(), 1):
        if marker in line:
            return line.split(marker, 1)[1].lstrip(":").strip(), number
    return "", 0


def _major(version: str) -> Optional[int]:
    match = re.match(r"\s*(\d+)", version or "")
    return int(match.group(1)) if match else None


def type_reference(type_text: str) -> Tuple[Optional[str], str]:
    """Return ``(schema_or_none, lowercased_base_name)`` for a SQL type expression."""
    text = type_text.strip()
    while text.endswith("]"):
        bracket = text.rfind("[")
        if bracket == -1:
            break
        text = text[:bracket].strip()
    if "(" in text:
        text = text[: text.find("(")].strip()
    try:
        first, pos = read_identifier(text, 0)
    except ValueError:
        return None, ""
    look = pos
    while look < len(text) and text[look].isspace():
        look += 1
    if look < len(text) and text[look] == ".":
        try:
            second, _ = read_identifier(text, look + 1)
        except ValueError:
            return first, ""
        return first, second.lower()
    return None, first.lower()


class _Builder:
    def __init__(self, text: str, source: str, external_roles: Optional[Dict[str, RoleUse]] = None):
        self.text = text
        self.source = source
        self.dump = Dump(source=source, source_format="plain")
        self.cluster = "PostgreSQL database cluster dump" in text[:800]
        if self.cluster:
            self.dump.source_format = "cluster"
        self.current_db = ""
        self.single_connected = ""
        self.tables: Dict[Tuple[str, str, str], Table] = {}
        self.schemas: Dict[Tuple[str, str], SchemaInfo] = {}
        self.extensions: Dict[Tuple[str, str], Extension] = {}
        self.sequences: Dict[Tuple[str, str, str], ObjectInfo] = {}
        self.databases: Dict[str, DatabaseInfo] = {}
        self.roles: Dict[str, RoleUse] = {}
        self.external_roles = external_roles or {}
        self.schema_uses: Dict[Tuple[str, str], Tuple[int, str]] = {}
        self.type_uses: List[Tuple[str, Optional[str], str, int, str]] = []
        self.pending_data: List[Dict[str, Any]] = []
        self.pending_constraints: List[
            Tuple[str, str, str, str, List[str], Optional[ForeignKey], int]
        ] = []
        self.pending_indexes: List[Tuple[str, str, str, str, str, int, List[str], bool]] = []
        self.pending_triggers: List[Tuple[str, str, str, str, str, int]] = []
        self.pending_partitions: List[Tuple[str, str, str, str, str, int]] = []
        self.pending_owners: List[Tuple[str, str, str, str, str, int, str]] = []
        self.pending_owned: List[Tuple[str, str, str, str, str, str, int]] = []
        self.pending_defaults: List[Tuple[str, str, str, str, str, int]] = []
        self.pending_setvals: List[Tuple[str, str, int]] = []
        self.pending_database_owners: List[Tuple[str, str, int]] = []
        self.declared_role_lines: Dict[str, int] = {}

    # ------------------------------------------------------------------ issues

    def issue(self, code: str, severity: str, line: int, message: str) -> None:
        self.dump.issues.append(Issue(code=code, severity=severity, line=line, message=message))

    def ref_role(self, name: str, line: int, context: str, kind: str) -> None:
        clean = unquote_identifier(name)
        if not clean or clean.upper() in {
            "PUBLIC",
            "CURRENT_USER",
            "SESSION_USER",
            "CURRENT_ROLE",
            "NONE",
        }:
            return
        role = self.roles.get(clean)
        if role is None:
            role = RoleUse(name=clean, declared_line=None, first_line=line, first_context=context)
            self.roles[clean] = role
        if role.first_line == 0 or line < role.first_line:
            role.first_line = line
            role.first_context = context
        if kind == "owner":
            role.owner_refs += 1
        else:
            role.grant_refs += 1

    def record_schema_use(self, schema: str, line: int, context: str) -> None:
        if is_builtin_schema(schema):
            return
        key = (self.current_db, schema)
        existing = self.schema_uses.get(key)
        if existing is None or line < existing[0]:
            self.schema_uses[key] = (line, context)

    def record_type_use(self, type_text: str, line: int, context: str) -> None:
        schema, name = type_reference(type_text)
        if not name:
            return
        self.type_uses.append((self.current_db, schema, name, line, context))

    # ------------------------------------------------------------------ helpers

    def _find_object(
        self, kind: str, schema: str, name: str, db: Optional[str] = None
    ) -> Optional[ObjectInfo]:
        database = self.current_db if db is None else db
        if kind == "TABLE":
            table = self.tables.get((database, schema, name))
            if table is None:
                return None
            return ObjectInfo("TABLE", schema, name, table.line, database, table.owner)
        lists = {
            "VIEW": self.dump.views,
            "MATERIALIZED VIEW": self.dump.views,
            "SEQUENCE": self.dump.sequences,
            "FUNCTION": self.dump.functions,
            "PROCEDURE": self.dump.functions,
            "TYPE": self.dump.types,
            "DOMAIN": self.dump.types,
            "INDEX": self.dump.indexes,
        }
        for item in lists.get(kind, []):
            if item.database == database and item.schema == schema and item.name == name:
                return item
        return None

    def _known_object_line(self, kind: str, schema: str, name: str) -> Optional[int]:
        obj = self._find_object(kind, schema, name)
        return obj.line if obj is not None else None

    # ------------------------------------------------------------------ driver

    def build(self) -> Dump:
        try:
            events = scan_sql(self.text)
        except ValueError as exc:
            raise ParseError("{}: {}".format(self.source or "<input>", exc)) from exc
        server, server_line = _header_value(self.text, "-- Dumped from database version")
        dumped_by, dumped_line = _header_value(self.text, "-- Dumped by pg_dump version")
        self.dump.server_version = server
        self.dump.dumped_by = dumped_by
        for event in events:
            if event.kind == "meta":
                self.handle_meta(event.text, event.line)
            elif event.kind == "copy":
                self.dump.statements += 1
                self.handle_copy(event.text, event.line, event.data)
            else:
                self.dump.statements += 1
                self.handle_sql(event.text, event.line)
        self.deferred_checks()
        server_major = _major(server)
        dump_major = _major(dumped_by)
        if server_major is not None and dump_major is not None and dump_major < server_major:
            self.issue(
                "old-pg-dump",
                "warning",
                dumped_line or 1,
                "pg_dump {} is older than source server {}; newer objects may be missing".format(
                    dumped_by, server
                ),
            )
        self.dump.roles = sorted(self.roles.values(), key=lambda item: item.name)
        self.check_roles()
        self.dump.issues.sort(key=lambda item: (item.line, item.code, item.message))
        self.dump.data_bytes = sum(table.data_bytes for table in self.dump.tables)
        if not self.cluster and self.single_connected:
            self.dump.database = self.single_connected
        return self.dump

    # ------------------------------------------------------------------ meta

    def handle_meta(self, meta: str, line: int) -> None:
        body = meta.strip()
        if not body.startswith("\\"):
            return
        body = body[1:]
        command = body.split(None, 1)[0] if body else ""
        argument = body[len(command) :].strip()
        if not command:
            return
        lowered = command.lower()
        if lowered == "connect":
            self._handle_connect(argument, line)
        elif lowered in ("restrict", "unrestrict"):
            return
        elif command in DANGEROUS_META or lowered in DANGEROUS_META:
            self.issue(
                "unsafe-meta-command",
                "error",
                line,
                "psql meta-command \\{} can read, write or execute outside the SQL restore; "
                "remove it before restoring".format(command),
            )
        elif lowered not in SAFE_META:
            self.issue(
                "unknown-meta-command",
                "warning",
                line,
                "unrecognized psql meta-command \\{}; review it before restoring".format(command),
            )

    def _handle_connect(self, argument: str, line: int) -> None:
        if not argument:
            return
        text = argument
        if text.startswith('"'):
            try:
                name, _ = read_identifier(text, 0)
            except ValueError:
                return
        else:
            name = text.split()[0]
        self.current_db = name
        if name in self.databases:
            self.databases[name].connects += 1
        elif name not in BUILTIN_DATABASES:
            self.databases[name] = DatabaseInfo(name=name, line=line, created=False, connects=1)
        if not self.cluster and not self.single_connected:
            self.single_connected = name

    # ------------------------------------------------------------------ copy / insert

    def handle_copy(self, statement: str, line: int, rows: List[str]) -> None:
        match = COPY.match(statement.strip())
        if match is None:
            return
        schema, name = parse_qualified(match.group(1))
        columns = read_column_list(match.group(2)) if match.group(2) else None
        byte_count = sum(len(row.encode("utf-8")) + 1 for row in rows)
        self.pending_data.append(
            {
                "db": self.current_db,
                "schema": schema,
                "name": name,
                "line": line,
                "kind": "copy",
                "columns": columns,
                "row_count": len(rows),
                "data_bytes": byte_count,
                "tuple_counts": [],
            }
        )
        self.record_schema_use_current(schema, line, "table {}.{}".format(schema, name))

    def handle_insert(self, statement: str, line: int) -> bool:
        match = INSERT.match(statement.strip())
        if match is None:
            return False
        schema, name = parse_qualified(match.group(1))
        columns = read_column_list(match.group(2)) if match.group(2) else None
        payload = match.group(3).strip().rstrip(";").strip()
        tuple_counts = self._tuple_value_counts(payload)
        byte_count = len(payload.encode("utf-8"))
        self.pending_data.append(
            {
                "db": self.current_db,
                "schema": schema,
                "name": name,
                "line": line,
                "kind": "insert",
                "columns": columns,
                "row_count": len(tuple_counts) if tuple_counts else 1,
                "data_bytes": byte_count,
                "tuple_counts": tuple_counts,
            }
        )
        self.record_schema_use_current(schema, line, "table {}.{}".format(schema, name))
        return True

    def record_schema_use_current(self, schema: str, line: int, context: str) -> None:
        self.record_schema_use(schema, line, context)

    @staticmethod
    def _tuple_value_counts(payload: str) -> List[int]:
        counts: List[int] = []
        pos = 0
        length = len(payload)
        while pos < length:
            while pos < length and (payload[pos].isspace() or payload[pos] == ","):
                pos += 1
            if pos >= length:
                break
            if payload[pos] != "(":
                return []
            try:
                end = matching_paren(payload, pos)
            except ValueError:
                return []
            counts.append(len(split_top_level(payload[pos + 1 : end])))
            pos = end + 1
        return counts

    # ------------------------------------------------------------------ SQL

    def handle_sql(self, raw_statement: str, line: int) -> None:
        statement = raw_statement.strip()
        if statement.endswith(";"):
            statement = statement[:-1].rstrip()
        if not statement:
            return
        word = first_word(statement)
        if word == "CREATE":
            self._handle_create(statement, line)
        elif word == "ALTER":
            self._handle_alter(statement, line)
        elif word == "COMMENT":
            self._handle_comment(statement, line)
        elif word == "GRANT":
            self._handle_grant(statement, line)
        elif word == "SELECT":
            self._handle_select(statement, line)
        elif word == "INSERT":
            if not self.handle_insert(statement, line):
                self.dump.unknown_statements += 1
        elif word not in DATA_STATEMENTS:
            self.dump.unknown_statements += 1

    def _handle_create(self, statement: str, line: int) -> None:
        match = CREATE_TABLE.match(statement)
        if match is not None:
            self._create_table(match, statement, line)
            return
        match = CREATE_VIEW.match(statement)
        if match is not None:
            schema, name = parse_qualified(match.group(2))
            kind = "MATERIALIZED VIEW" if match.group(1) else "VIEW"
            self.dump.views.append(ObjectInfo(kind, schema, name, line, self.current_db, None))
            self.record_schema_use(schema, line, "{} {}.{}".format(kind.lower(), schema, name))
            return
        match = CREATE_SEQUENCE.match(statement)
        if match is not None:
            schema, name = parse_qualified(match.group(1))
            obj = ObjectInfo("SEQUENCE", schema, name, line, self.current_db, None)
            self.sequences[(self.current_db, schema, name)] = obj
            self.dump.sequences.append(obj)
            self.record_schema_use(schema, line, "sequence {}.{}".format(schema, name))
            return
        match = CREATE_INDEX.match(statement)
        if match is not None:
            self._create_index(match, statement, line)
            return
        match = CREATE_FUNCTION.match(statement)
        if match is not None:
            schema, name = parse_qualified(match.group(1))
            kind = "PROCEDURE" if statement.upper().startswith("CREATE PROCEDURE") else "FUNCTION"
            self.dump.functions.append(ObjectInfo(kind, schema, name, line, self.current_db, None))
            self.record_schema_use(schema, line, "function {}.{}".format(schema, name))
            return
        match = CREATE_TRIGGER.match(statement)
        if match is not None:
            trigger_name = unquote_identifier(match.group(1))
            table_schema, table_name = parse_qualified(match.group(2))
            self.dump.triggers.append(
                ObjectInfo(
                    "TRIGGER",
                    table_schema,
                    trigger_name,
                    line,
                    self.current_db,
                    None,
                    target="{}.{}".format(table_schema, table_name),
                )
            )
            self.pending_triggers.append(
                (self.current_db, table_schema, table_name, trigger_name, table_schema, line)
            )
            return
        match = CREATE_TYPE.match(statement)
        if match is not None:
            kind = match.group(1).upper()
            schema, name = parse_qualified(match.group(2))
            self.dump.types.append(ObjectInfo(kind, schema, name, line, self.current_db, None))
            self.record_schema_use(schema, line, "{} {}.{}".format(kind.lower(), schema, name))
            if kind == "DOMAIN":
                base = CREATE_DOMAIN_BASE.match(statement)
                if base is not None:
                    self.record_type_use(base.group(1), line, "domain {}.{}".format(schema, name))
            return
        match = CREATE_SCHEMA.match(statement)
        if match is not None:
            name = unquote_identifier(match.group(1))
            owner = unquote_identifier(match.group(2)) if match.group(2) else None
            if (self.current_db, name) not in self.schemas:
                self.schemas[(self.current_db, name)] = SchemaInfo(
                    name=name,
                    line=line,
                    database=self.current_db,
                    owner=owner,
                    explicit=True,
                )
                self.dump.schemas.append(self.schemas[(self.current_db, name)])
            if owner:
                self.ref_role(owner, line, "schema {}".format(name), "owner")
            return
        match = CREATE_EXTENSION.match(statement)
        if match is not None:
            name = unquote_identifier(match.group(1))
            schema = unquote_identifier(match.group(2)) if match.group(2) else None
            if (self.current_db, name) not in self.extensions:
                extension = Extension(name=name, schema=schema, line=line, database=self.current_db)
                self.extensions[(self.current_db, name)] = extension
                self.dump.extensions.append(extension)
            if schema:
                self.record_schema_use(schema, line, 'extension "{}"'.format(name))
            else:
                self.issue(
                    "extension-no-schema",
                    "warning",
                    line,
                    "CREATE EXTENSION {} has no WITH SCHEMA clause; it installs into the "
                    "first schema on search_path".format(name),
                )
            return
        match = CREATE_DATABASE.match(statement)
        if match is not None:
            name = unquote_identifier(match.group(1))
            existing = self.databases.get(name)
            if existing is not None and not existing.created:
                self.issue(
                    "connect-before-create",
                    "error",
                    existing.line,
                    "\\connect {} appears before CREATE DATABASE {} (line {})".format(
                        name, name, line
                    ),
                )
                existing.created = True
                existing.line = line
                self.dump.databases.append(existing)
                return
            info = DatabaseInfo(name=name, line=line, created=True)
            self.databases[name] = info
            self.dump.databases.append(info)
            return
        if statement.upper().startswith("CREATE USER MAPPING"):
            return
        match = CREATE_ROLE.match(statement)
        if match is not None:
            name = unquote_identifier(match.group(1))
            role = self.roles.get(name)
            if role is None:
                role = RoleUse(name=name, declared_line=line)
                self.roles[name] = role
            elif role.declared_line is None:
                role.declared_line = line
            self.declared_role_lines[name] = line
            return
        if re.match(
            r"^CREATE\s+(?:FOREIGN\s+DATA\s+WRAPPER|SERVER|PUBLICATION|SUBSCRIPTION|EVENT\s+TRIGGER|COLLATION|TEXT\s+SEARCH|CONVERSION|CAST|OPERATOR|AGGREGATE)\b",
            statement,
            re.IGNORECASE,
        ):
            return
        self.dump.unknown_statements += 1

    def _create_table(self, match: "re.Match[str]", statement: str, line: int) -> None:
        from pgdumpstat.sqlparse import parse_qualified_with_rest

        schema, name, pos = parse_qualified_with_rest(match.group(1))
        open_pos = match.end() - 1
        try:
            close_pos = matching_paren(statement, open_pos)
        except ValueError as exc:
            raise ParseError(
                "{}: {} at line {}".format(self.source or "<input>", exc, line)
            ) from exc
        body = statement[open_pos + 1 : close_pos]
        key = (self.current_db, schema, name)
        if key in self.tables:
            other = self.tables[key]
            self.issue(
                "duplicate-table",
                "error",
                line,
                "table {}.{} is created again; first created at line {}".format(
                    schema, name, other.line
                ),
            )
            return
        columns, primary_key, foreign_keys, uniques = parse_columns(body, line)
        table = Table(
            schema=schema,
            name=name,
            line=line,
            database=self.current_db,
            columns=columns,
            primary_key=primary_key,
            uniques=uniques,
            foreign_keys=foreign_keys,
        )
        self.tables[key] = table
        self.dump.tables.append(table)
        self.record_schema_use(schema, line, "table {}.{}".format(schema, name))
        for column in columns:
            self.record_type_use(
                column.type,
                line,
                'column "{}" of table {}.{}'.format(column.name, schema, name),
            )
            if column.default and NEXTVAL.search(column.default):
                self.pending_defaults.append(
                    (self.current_db, schema, name, column.name, column.default, line)
                )

    def _create_index(self, match: "re.Match[str]", statement: str, line: int) -> None:
        index_name = unquote_identifier(match.group(1))
        schema, table_name = parse_qualified(match.group(2))
        unique = bool(re.match(r"^CREATE\s+UNIQUE\s+INDEX\b", statement, re.IGNORECASE))
        unique_columns: List[str] = []
        rest = statement[match.end() :]
        open_pos = rest.find("(")
        if open_pos != -1:
            try:
                close_pos = matching_paren(rest, open_pos)
            except ValueError:
                close_pos = -1
            if close_pos != -1:
                inner = rest[open_pos + 1 : close_pos]
                tail = rest[close_pos + 1 :]
                columns: List[str] = []
                acceptable = "WHERE" not in tail.upper()
                for item in split_top_level(inner):
                    part = item.strip()
                    if not SIMPLE_INDEX_COLUMN.match(part):
                        acceptable = False
                        break
                    token = part.split()[0]
                    columns.append(unquote_identifier(token))
                if acceptable:
                    unique_columns = columns
        self.dump.indexes.append(
            ObjectInfo(
                "INDEX",
                schema,
                index_name,
                line,
                self.current_db,
                None,
                target="{}.{}".format(schema, table_name),
            )
        )
        self.pending_indexes.append(
            (self.current_db, schema, index_name, schema, table_name, line, unique_columns, unique)
        )

    def _handle_alter(self, statement: str, line: int) -> None:
        match = OWNER_TO_EXTENSION.match(statement)
        if match is not None:
            extension = unquote_identifier(match.group(1))
            owner = unquote_identifier(match.group(2))
            self.ref_role(owner, line, "extension {}".format(extension), "owner")
            return
        match = ALTER_DATABASE_OWNER.match(statement)
        if match is not None:
            name = unquote_identifier(match.group(1))
            owner = unquote_identifier(match.group(2))
            self.ref_role(owner, line, "database {}".format(name), "owner")
            info = self.databases.get(name)
            if info is not None and info.created:
                info.owner = owner
            else:
                self.pending_database_owners.append((name, owner, line))
            return
        match = OWNER_TO.match(statement)
        if match is not None:
            self._handle_owner_to(match, line)
            return
        match = ALTER_SEQUENCE_OWNED_BY.match(statement)
        if match is not None:
            seq_schema, seq_name = parse_qualified(match.group(1))
            parts = _split_parts(match.group(2).strip())
            if len(parts) == 3:
                table_schema, table_name, column = parts
            elif len(parts) == 2:
                table_schema, (table_name, column) = "public", parts
            else:
                return
            self.pending_owned.append(
                (self.current_db, seq_schema, seq_name, table_schema, table_name, column, line)
            )
            return
        match = ALTER_TABLE_DEFAULT.match(statement)
        if match is not None:
            schema, table_name = parse_qualified(match.group(1))
            column = unquote_identifier(match.group(2))
            expression = match.group(3).strip()
            self.pending_defaults.append(
                (self.current_db, schema, table_name, column, expression, line)
            )
            return
        match = ALTER_TABLE_ATTACH.match(statement)
        if match is not None:
            parent_schema, parent_name = parse_qualified(match.group(1))
            child_schema, child_name = parse_qualified(match.group(2))
            self.pending_partitions.append(
                (
                    self.current_db,
                    parent_schema,
                    parent_name,
                    child_schema,
                    child_name,
                    line,
                )
            )
            return
        match = ALTER_TABLE.match(statement)
        if match is not None:
            schema, table_name = parse_qualified(match.group(1))
            rest = match.group(2).strip()
            if rest.upper().startswith("ADD CONSTRAINT"):
                kind, columns, fk = extract_constraint(rest, line)
                if kind:
                    self.pending_constraints.append(
                        (self.current_db, schema, table_name, kind, columns, fk, line)
                    )
            return

    def _handle_owner_to(self, match: "re.Match[str]", line: int) -> None:
        kind = " ".join(match.group(1).upper().split())
        target_text = match.group(2).strip()
        owner = unquote_identifier(match.group(3))
        try:
            if kind == "SCHEMA":
                schema = "public"
                name = unquote_identifier(target_text)
            elif kind in ("FUNCTION", "PROCEDURE"):
                name_part = target_text.split("(", 1)[0].strip()
                schema, name = parse_qualified(name_part)
            else:
                schema, name = parse_qualified(target_text)
        except ValueError:
            return
        label = "{} {}".format(
            kind.lower(), name if kind == "SCHEMA" else "{}.{}".format(schema, name)
        )
        self.ref_role(owner, line, "owner of {}".format(label), "owner")
        if kind == "TABLE":
            table = self.tables.get((self.current_db, schema, name))
            if table is not None:
                table.owner = owner
                return
        elif kind == "SCHEMA":
            info = self.schemas.get((self.current_db, name))
            if info is not None:
                info.owner = owner
                return
        else:
            obj = self._find_object(kind, schema, name)
            if obj is not None:
                obj.owner = owner
                return
        self.pending_owners.append((kind, self.current_db, schema, name, owner, line, label))

    def _handle_comment(self, statement: str, line: int) -> None:
        parsed = parse_comment(statement)
        if parsed is None:
            return
        kind, parts, value = parsed
        if kind == "TABLE" and len(parts) == 2:
            table = self.tables.get((self.current_db, parts[0], parts[1]))
            if table is not None:
                table.comment = value
        elif kind == "EXTENSION" and len(parts) == 1:
            extension = self.extensions.get((self.current_db, parts[0]))
            if extension is not None:
                extension.comment = value

    def _handle_grant(self, statement: str, line: int) -> None:
        match = GRANT.match(statement)
        if match is None:
            return
        for grantee in read_identifier_list(match.group(1)):
            if grantee.upper() in {"GROUP", "USER", "ROLE"}:
                continue
            self.ref_role(grantee, line, "grant at line {}".format(line), "grant")

    def _handle_select(self, statement: str, line: int) -> None:
        match = SETVAL.match(statement)
        if match is not None:
            self.pending_setvals.append((self.current_db, match.group(1).replace("''", "'"), line))

    # --------------------------------------------------------------- deferred

    def deferred_checks(self) -> None:
        self._check_databases()
        self._check_schema_uses()
        self._check_type_uses()
        self._apply_constraints()
        self._apply_indexes()
        self._check_triggers()
        self._apply_partitions()
        self._apply_data()
        self._apply_defaults()
        self._apply_owned()
        self._apply_setvals()
        self._apply_pending_owners()
        self._apply_database_owners()
        self._sync_index_owners()
        self._check_foreign_keys()
        self._check_primary_keys()
        self.dump.issues.sort(key=lambda item: (item.line, item.code, item.message))

    def _check_databases(self) -> None:
        unknown = [
            info
            for info in self.databases.values()
            if not info.created and info.name not in BUILTIN_DATABASES
        ]
        for info in sorted(unknown, key=lambda item: (item.line, item.name)):
            self.issue(
                "connect-unknown-database",
                "warning",
                info.line,
                "\\connect {} names a database that is not created by this dump".format(info.name),
            )
            self.dump.databases.append(info)
        if unknown:
            self.dump.databases.sort(key=lambda item: (item.line, item.name))

    def _check_schema_uses(self) -> None:
        for (db, schema), (line, context) in sorted(self.schema_uses.items()):
            info = self.schemas.get((db, schema))
            if info is None:
                self.issue(
                    "schema-not-created",
                    "error",
                    line,
                    'schema "{}" is required by {} but no CREATE SCHEMA {} precedes it '
                    "in this dump".format(schema, context, schema),
                )
            elif info.line > line:
                self.issue(
                    "schema-order",
                    "error",
                    line,
                    'schema "{}" is used by {} before CREATE SCHEMA {} (line {})'.format(
                        schema, context, schema, info.line
                    ),
                )

    def _check_type_uses(self) -> None:
        for db, schema_opt, name, line, context in self.type_uses:
            extension_name = TYPE_PROVIDERS.get(name)
            if extension_name is None:
                continue
            extension = self.extensions.get((db, extension_name))
            expected_schema = extension.schema if extension and extension.schema else "public"
            if schema_opt is not None and schema_opt != expected_schema:
                continue
            if extension is None:
                self.issue(
                    "extension-type-missing",
                    "error",
                    line,
                    '{} uses type {}, provided by extension "{}", but no '
                    "CREATE EXTENSION {} precedes it in this dump".format(
                        context, name, extension_name, extension_name
                    ),
                )
            elif extension.line > line:
                self.issue(
                    "extension-type-order",
                    "error",
                    line,
                    "{} uses type {} before CREATE EXTENSION {} (line {})".format(
                        context, name, extension_name, extension.line
                    ),
                )

    def _apply_constraints(self) -> None:
        for db, schema, name, kind, columns, fk, line in self.pending_constraints:
            table = self.tables.get((db, schema, name))
            label = "{} constraint".format(kind.lower())
            if table is None:
                self.issue(
                    "table-unknown",
                    "error",
                    line,
                    "{} references table {}.{}, which is not created in this dump".format(
                        label, schema, name
                    ),
                )
                continue
            if table.line > line:
                self.issue(
                    "table-order",
                    "error",
                    line,
                    "{} on table {}.{} appears before CREATE TABLE (line {})".format(
                        label, schema, name, table.line
                    ),
                )
            if kind == "PRIMARY KEY" and columns:
                table.primary_key = columns
            elif kind == "UNIQUE" and columns:
                table.uniques.append(columns)
            elif kind == "FOREIGN KEY" and fk is not None:
                table.foreign_keys.append(fk)

    def _apply_indexes(self) -> None:
        for (
            db,
            _schema,
            index_name,
            table_schema,
            table_name,
            line,
            cols,
            unique,
        ) in self.pending_indexes:
            table = self.tables.get((db, table_schema, table_name))
            if table is None:
                self.issue(
                    "table-unknown",
                    "error",
                    line,
                    "index {} is on table {}.{}, which is not created in this dump".format(
                        index_name, table_schema, table_name
                    ),
                )
                continue
            if table.line > line:
                self.issue(
                    "table-order",
                    "error",
                    line,
                    "index {} on table {}.{} appears before CREATE TABLE (line {})".format(
                        index_name, table_schema, table_name, table.line
                    ),
                )
            table.indexes.append(index_name)
            if unique and cols:
                table.uniques.append(cols)

    def _check_triggers(self) -> None:
        for db, table_schema, table_name, trigger_name, _schema, line in self.pending_triggers:
            table = self.tables.get((db, table_schema, table_name))
            if table is None:
                self.issue(
                    "table-unknown",
                    "error",
                    line,
                    "trigger {} is on table {}.{}, which is not created in this dump".format(
                        trigger_name, table_schema, table_name
                    ),
                )
                continue
            if table.line > line:
                self.issue(
                    "table-order",
                    "error",
                    line,
                    "trigger {} on table {}.{} appears before CREATE TABLE (line {})".format(
                        trigger_name, table_schema, table_name, table.line
                    ),
                )
            table.triggers.append(trigger_name)

    def _apply_partitions(self) -> None:
        for db, p_schema, p_name, c_schema, c_name, line in self.pending_partitions:
            parent = self.tables.get((db, p_schema, p_name))
            child = self.tables.get((db, c_schema, c_name))
            if parent is None:
                self.issue(
                    "table-unknown",
                    "error",
                    line,
                    "ATTACH PARTITION names parent table {}.{}, which is not created in "
                    "this dump".format(p_schema, p_name),
                )
            if child is None:
                self.issue(
                    "table-unknown",
                    "error",
                    line,
                    "ATTACH PARTITION names child table {}.{}, which is not created in "
                    "this dump".format(c_schema, c_name),
                )
                continue
            if parent is not None and (parent.line > line or child.line > line):
                self.issue(
                    "table-order",
                    "error",
                    line,
                    "ATTACH PARTITION for {}.{} appears before its tables are created "
                    "(lines {} and {})".format(c_schema, c_name, parent.line, child.line),
                )
            child.is_partition = True

    def _apply_data(self) -> None:
        for record in self.pending_data:
            db = record["db"]
            schema = record["schema"]
            name = record["name"]
            line = record["line"]
            kind = record["kind"]
            label = "COPY" if kind == "copy" else "INSERT"
            table = self.tables.get((db, schema, name))
            if table is None:
                self.issue(
                    "table-unknown",
                    "error",
                    line,
                    "{} targets table {}.{}, which is not created in this dump".format(
                        label, schema, name
                    ),
                )
                continue
            if table.line > line:
                self.issue(
                    "table-order",
                    "error",
                    line,
                    "{} for table {}.{} appears before CREATE TABLE (line {})".format(
                        label, schema, name, table.line
                    ),
                )
            table.rows += record["row_count"]
            table.data_bytes += record["data_bytes"]
            if kind == "copy":
                table.copy_blocks += 1
            else:
                table.inserts += record["row_count"]
            column_names = table.column_names()
            listed = record["columns"]
            if listed is not None:
                for column in listed:
                    if column not in column_names:
                        self.issue(
                            "data-unknown-column",
                            "error",
                            line,
                            '{} for table {}.{} names column "{}", which is not part of '
                            "CREATE TABLE".format(label, schema, name, column),
                        )
                present = set(listed)
                for column_info in table.columns:
                    if (
                        column_info.name not in present
                        and column_info.not_null
                        and column_info.default is None
                    ):
                        self.issue(
                            "data-missing-column",
                            "error",
                            line,
                            '{} for table {}.{} omits NOT NULL column "{}" with no default'.format(
                                label, schema, name, column_info.name
                            ),
                        )
                expected = len(listed)
            else:
                expected = len(column_names)
            if kind == "insert":
                for tuple_index, count in enumerate(record["tuple_counts"], 1):
                    if count != expected:
                        self.issue(
                            "insert-column-count",
                            "error",
                            line,
                            "INSERT for table {}.{} row {} has {} value(s), expected {}".format(
                                schema, name, tuple_index, count, expected
                            ),
                        )
                        break

    def _apply_defaults(self) -> None:
        for db, schema, name, column, expression, line in self.pending_defaults:
            table = self.tables.get((db, schema, name))
            if table is None:
                self.issue(
                    "table-unknown",
                    "error",
                    line,
                    'default for column "{}" names table {}.{}, which is not created in '
                    "this dump".format(column, schema, name),
                )
                continue
            if table.line > line:
                self.issue(
                    "table-order",
                    "error",
                    line,
                    'default for column "{}" of {}.{} appears before CREATE TABLE (line {})'.format(
                        column, schema, name, table.line
                    ),
                )
            for match in NEXTVAL.finditer(expression):
                try:
                    seq_schema, seq_name = read_regclass(match.group(1))
                except ValueError:
                    continue
                sequence = self.sequences.get((db, seq_schema, seq_name))
                if sequence is None:
                    self.issue(
                        "default-sequence-missing",
                        "error",
                        line,
                        'default for column "{}" of {}.{} uses nextval({}.{}), but that '
                        "sequence is not created in this dump".format(
                            column, schema, name, seq_schema, seq_name
                        ),
                    )
                elif sequence.line > line:
                    self.issue(
                        "default-sequence-order",
                        "error",
                        line,
                        'default for column "{}" of {}.{} uses nextval({}.{}) before '
                        "CREATE SEQUENCE (line {})".format(
                            column, schema, name, seq_schema, seq_name, sequence.line
                        ),
                    )
            for column_info in table.columns:
                if column_info.name == column:
                    column_info.default = expression
                    break

    def _apply_owned(self) -> None:
        for db, seq_schema, seq_name, t_schema, t_name, column, line in self.pending_owned:
            sequence = self.sequences.get((db, seq_schema, seq_name))
            if sequence is None:
                self.issue(
                    "sequence-owned-missing",
                    "error",
                    line,
                    "ALTER SEQUENCE OWNED BY references sequence {}.{}, which is not "
                    "created in this dump".format(seq_schema, seq_name),
                )
            table = self.tables.get((db, t_schema, t_name))
            if table is None:
                self.issue(
                    "sequence-owned-missing",
                    "error",
                    line,
                    "sequence {}.{} is OWNED BY table {}.{}, which is not created in this "
                    "dump".format(seq_schema, seq_name, t_schema, t_name),
                )
                continue
            if table.line > line:
                self.issue(
                    "sequence-owned-order",
                    "error",
                    line,
                    "sequence {}.{} is made OWNED BY {}.{} before CREATE TABLE (line {})".format(
                        seq_schema, seq_name, t_schema, t_name, table.line
                    ),
                )
            if column not in table.column_names():
                self.issue(
                    "sequence-owned-missing",
                    "error",
                    line,
                    'sequence {}.{} is OWNED BY {}.{} column "{}", which does not exist'.format(
                        seq_schema, seq_name, t_schema, t_name, column
                    ),
                )
            elif sequence is not None and sequence.target is None:
                sequence.target = "{}.{}.{}".format(t_schema, t_name, column)

    def _apply_setvals(self) -> None:
        for db, raw_name, line in self.pending_setvals:
            try:
                seq_schema, seq_name = read_regclass(raw_name)
            except ValueError:
                continue
            sequence = self.sequences.get((db, seq_schema, seq_name))
            if sequence is None:
                self.issue(
                    "setval-unknown-sequence",
                    "error",
                    line,
                    "setval targets sequence {}.{}, which is not created in this dump".format(
                        seq_schema, seq_name
                    ),
                )
            elif sequence.line > line:
                self.issue(
                    "setval-order",
                    "error",
                    line,
                    "setval for sequence {}.{} appears before CREATE SEQUENCE (line {})".format(
                        seq_schema, seq_name, sequence.line
                    ),
                )

    def _apply_pending_owners(self) -> None:
        for kind, db, schema, name, owner, line, label in self.pending_owners:
            object_line: Optional[int] = None
            if kind == "TABLE":
                table = self.tables.get((db, schema, name))
                if table is not None:
                    object_line = table.line
                    table.owner = owner
            elif kind == "SCHEMA":
                info = self.schemas.get((db, name))
                if info is not None:
                    object_line = info.line
                    info.owner = owner
            else:
                obj = self._find_object(kind, schema, name, db)
                if obj is not None:
                    object_line = obj.line
                    obj.owner = owner
            if object_line is None:
                self.issue(
                    "owner-unknown-object",
                    "error",
                    line,
                    "owner {} is assigned to {}, which is not created in this dump".format(
                        owner, label
                    ),
                )
            elif object_line > line:
                self.issue(
                    "owner-order",
                    "error",
                    line,
                    "owner {} is assigned to {} before it is created (line {})".format(
                        owner, label, object_line
                    ),
                )

    def _apply_database_owners(self) -> None:
        for name, owner, line in self.pending_database_owners:
            info = self.databases.get(name)
            if info is None:
                if name in BUILTIN_DATABASES:
                    continue
                self.issue(
                    "owner-unknown-object",
                    "error",
                    line,
                    "owner {} is assigned to database {}, which is not created in this dump".format(
                        owner, name
                    ),
                )
            elif info.line > line:
                self.issue(
                    "owner-order",
                    "error",
                    line,
                    "owner {} is assigned to database {} before it is created (line {})".format(
                        owner, name, info.line
                    ),
                )
            else:
                info.owner = owner

    def _sync_index_owners(self) -> None:
        for item in self.dump.indexes:
            for table in self.dump.tables:
                if (
                    table.database == item.database
                    and table.schema == item.schema
                    and "{}.{}".format(table.schema, table.name) == item.target
                ):
                    item.owner = table.owner
                    break

    def _check_foreign_keys(self) -> None:
        for table in self.dump.tables:
            local_columns = set(table.column_names())
            for fk in table.foreign_keys:
                label = fk.name or "(unnamed)"
                for column in fk.columns:
                    if column not in local_columns:
                        self.issue(
                            "fk-unknown-column",
                            "error",
                            fk.line,
                            'foreign key {} on {}.{} names local column "{}", which does '
                            "not exist".format(label, table.schema, table.name, column),
                        )
                try:
                    target_schema, target_name = parse_qualified(fk.target)
                except ValueError:
                    continue
                target = self.tables.get((table.database, target_schema, target_name))
                if target is None:
                    self.issue(
                        "fk-target-missing",
                        "error",
                        fk.line,
                        "foreign key {} on {}.{} references {}.{}, which is not created in "
                        "this dump".format(
                            label, table.schema, table.name, target_schema, target_name
                        ),
                    )
                    continue
                if target.line > fk.line:
                    self.issue(
                        "fk-order",
                        "error",
                        fk.line,
                        "foreign key {} on {}.{} appears before referenced table {}.{} is "
                        "created (line {})".format(
                            label,
                            table.schema,
                            table.name,
                            target_schema,
                            target_name,
                            target.line,
                        ),
                    )
                target_columns = fk.target_columns or list(target.primary_key)
                if not fk.target_columns:
                    fk.target_columns = target_columns
                target_names = set(target.column_names())
                missing = [column for column in target_columns if column not in target_names]
                if missing:
                    self.issue(
                        "fk-unknown-column",
                        "error",
                        fk.line,
                        'foreign key {} on {}.{} references column "{}" that does not '
                        "exist on {}.{}".format(
                            label,
                            table.schema,
                            table.name,
                            missing[0],
                            target_schema,
                            target_name,
                        ),
                    )
                    continue
                if target_columns:
                    wanted = set(target_columns)
                    covered = (
                        bool(target.primary_key) and set(target.primary_key) == wanted
                    ) or any(set(unique) == wanted for unique in target.uniques)
                    if not covered:
                        self.issue(
                            "fk-target-not-unique",
                            "error",
                            fk.line,
                            "foreign key {} on {}.{} references {}.{}({}), but those "
                            "columns have no PRIMARY KEY or UNIQUE constraint in the "
                            "dump".format(
                                label,
                                table.schema,
                                table.name,
                                target_schema,
                                target_name,
                                ", ".join(target_columns),
                            ),
                        )

    def _check_primary_keys(self) -> None:
        for table in self.dump.tables:
            if (
                table.is_partition
                or table.schema.startswith("pg_")
                or table.schema == ("information_schema")
            ):
                continue
            if not table.primary_key:
                self.issue(
                    "table-no-primary-key",
                    "warning",
                    table.line,
                    "table {}.{} has no PRIMARY KEY in the dump".format(table.schema, table.name),
                )

    def check_roles(self) -> None:
        if not self.cluster and not self.external_roles:
            return
        for role in sorted(self.roles.values(), key=lambda item: (item.first_line, item.name)):
            if role.owner_refs + role.grant_refs == 0:
                continue
            if role.name in self.external_roles:
                continue
            if role.declared_line is None:
                self.issue(
                    "role-not-declared",
                    "error",
                    role.first_line or 1,
                    'role "{}" is used by {} but no CREATE ROLE {} is present in the dump '
                    "or roles file".format(role.name, role.first_context, role.name),
                )
            elif role.first_line and role.declared_line > role.first_line:
                self.issue(
                    "role-order",
                    "error",
                    role.first_line,
                    'role "{}" is created at line {} after it is used by {}'.format(
                        role.name, role.declared_line, role.first_context
                    ),
                )
        self.dump.issues.sort(key=lambda item: (item.line, item.code, item.message))


def _split_parts(text: str) -> List[str]:
    from pgdumpstat.ident import read_identifier

    parts: List[str] = []
    pos = 0
    while pos < len(text):
        while pos < len(text) and (text[pos].isspace() or text[pos] == "."):
            pos += 1
        if pos >= len(text):
            break
        value, pos = read_identifier(text, pos)
        parts.append(value)
    return parts
