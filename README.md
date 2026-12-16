# pgdumpstat

[![CI](https://github.com/davidpluharik-wq/pgdumpstat/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/davidpluharik-wq/pgdumpstat/actions/workflows/ci.yml)

Offline analyzer for plain `pg_dump`/`pg_dumpall` SQL scripts and `pg_restore -l`
TOC lists: table sizes, ownership, extensions, restore-order hazards and missing
targets. It never connects to a database, never executes SQL, and has no runtime
dependencies.

## Purpose

`pgdumpstat` reads a PostgreSQL dump as text and tells you what is inside it and
what would go wrong when you restore it. It accepts two inputs:

- plain SQL output from `pg_dump` or `pg_dumpall`, including `COPY` data blocks
- the table-of-contents listing produced by `pg_restore -l`

Every command is deterministic and works offline on UTF-8 text files. Text is
column-aligned for terminals; `--json` emits the same model for scripts.

## Problem

A restore often fails for reasons that were already visible in the dump file:

- a table or sequence appears before its schema or extension
- a `COPY` block or `INSERT` names a column that does not exist, or omits a
  `NOT NULL` column
- a foreign key points at a table whose target columns are not unique, or at a
  table created later
- ownership is assigned to a role that was not dumped, or before the object exists
- a psql meta-command such as `\!` or `\lo_import` sneaked into the script
- a TOC list has duplicate dump IDs, duplicate objects, or data entries before
  their table

Testing a restore requires a PostgreSQL server; `pg_restore --list` only shows
entries. `pgdumpstat` checks the files themselves before anything is restored,
and gives each finding a stable code and source line.

## Features

- **Plain SQL analysis** with a real scanner for comments, single-quoted strings,
  `E''` strings, dollar-quoted function bodies, quoted identifiers, `COPY ...
  FROM stdin` blocks and psql meta-commands.
- **Table overview**: rows, data bytes, owner, primary key, columns, indexes,
  triggers, unique constraints and foreign keys. Also counts schemas, extensions,
  roles, databases, views, sequences, functions, types and statements.
- **31 stable SQL finding codes** covering unsafe meta-commands, schema and
  extension order, duplicate tables, data column mismatches, sequence defaults
  and ownership, `setval()`, object ownership, cluster connections, foreign keys
  and role declarations.
- **`pg_restore -l` TOC analysis**: metadata header, entry counts by object type
  and owner, duplicate IDs and objects, missing targets and ordering hazards
  (10 finding codes). A declared/actual entry count mismatch is shown in text
  output but is not a finding.
- **Role checking** with `--roles FILE`, accepting a plain list or a
  `pg_dumpall --globals-only` script. Role findings run for cluster dumps or when
  a roles file is supplied.
- **Auto-detection** in `pgdumpstat check`, which prints only findings.
- **Two outputs**: aligned text for people, indented JSON with a stable key order
  for scripts. `--json` works before or after the subcommand.
- **Predictable exits**: 0 clean, 1 findings, 2 usage/I/O/parse errors.
- Python 3.9+, zero third-party packages, MIT licensed.

## How it works

1. The loader reads the file as UTF-8 and either uses the requested kind or
   auto-detects a TOC list: the first non-blank text starts with `;` and one of
   `Archive created at` or `TOC Entries:` appears in the first 1200 characters.
   Everything else is treated as SQL.
2. For SQL, the scanner splits the script into statements, `COPY` blocks and
   meta-commands while respecting quoting and dollar tags. Statements are matched
   against patterns for `CREATE`, `ALTER`, `COMMENT`, `GRANT`, `COPY`, `INSERT`,
   `SETVAL` and related forms. Unrecognized statements are counted in
   `unknown_statements` and otherwise ignored.
3. The SQL builder records tables, schemas, extensions, sequences, roles and
   objects with line numbers, then runs deferred checks sorted by source line.
   Cross-references (schema use, extension types, constraints, data, defaults,
   ownership, sequence links, foreign keys, role references) are resolved after
   the whole file is read, so forward references are reported as order findings
   with both line numbers. Findings are sorted by `(line, code, message)`.
4. For TOC lists, each entry line is parsed as `dump_id; catalog_oid object_oid
   TYPE namespace name owner`. Header metadata is collected separately. Checks
   track seen dump IDs and object keys, and verify that targets precede the
   entries that reference them.
5. Rendering never changes the model. Text and JSON are two views over the same
   `Dump` or `TocDocument` object, so their counts and findings always agree.

Nothing is written, no subprocess is started, and no network or database
connection is opened.

## Requirements

- Python 3.9 or newer (CI runs 3.9, 3.11, 3.13 and 3.14); no third-party
  packages are needed at runtime.
- Inputs are UTF-8 text: a plain SQL dump from `pg_dump`/`pg_dumpall`, a
  `pg_restore -l` listing, and optionally a role list or globals SQL script.
- `pgdumpstat` does not decode binary custom, directory or tar archives. Create
  a listing first with `pg_restore -l backup.dump > backup.list`.

## Installation

From a checkout:

```sh
python -m pip install .
```

For development, install in editable mode with `python -m pip install -e .`.
Either way the console script is `pgdumpstat`, and `python -m pgdumpstat` works
without installing.

## Quick start

The repository ships with generated examples under `examples/`. A clean plain
SQL dump prints a summary, table sizes, objects and `no findings`, and exits 0:

```console
$ pgdumpstat sql examples/shopdb.sql
examples/shopdb.sql (PostgreSQL dump, plain SQL)
server 18.7 (Debian 18.7-1), pg_dump 18.7 (Debian 18.7-1)
4 tables, 14 rows, 461 bytes of data; 2 schemas, 2 extensions, 3 roles
tables:
  TABLE             ROWS  BYTES  OWNER       PRIMARY KEY
  audit.order_log      2     54  etl         id
  shop.customers       3    169  shop_owner  id
  shop.order_items     5     85  shop_owner  order_id, sku
  shop.orders          4    153  shop_owner  id
extensions: citext (public), pgcrypto (public)
schemas: audit (etl), shop (shop_owner)
roles: etl, reporting, shop_owner
no findings
```

For a dump with hazards, findings are printed in source-line order and the
command exits 1:

```console
$ pgdumpstat sql examples/issues.sql
examples/issues.sql (PostgreSQL dump, plain SQL)
server 18.7 (Debian 18.7-1), pg_dump 16.4
2 tables, 1 row, 21 bytes of data; 0 schemas, 0 extensions, 1 role
tables:
  TABLE         ROWS  BYTES  OWNER        PRIMARY KEY
  public.notes     1     21  ghost_owner  id
  shop.orders      0      0  -            -
roles: ghost_owner
warning [old-pg-dump] line 6: pg_dump 16.4 is older than source server 18.7 (Debian 18.7-1); newer objects may be missing
error [unsafe-meta-command] line 19: psql meta-command \! can read, write or execute outside the SQL restore; remove it before restoring
error [extension-type-missing] line 25: column "tags" of table shop.orders uses type citext, provided by extension "citext", but no CREATE EXTENSION citext precedes it in this dump
error [schema-not-created] line 25: schema "shop" is required by table shop.orders but no CREATE SCHEMA shop precedes it in this dump
warning [table-no-primary-key] line 25: table shop.orders has no PRIMARY KEY in the dump
error [duplicate-table] line 48: table public.notes is created again; first created at line 36
error [default-sequence-order] line 54: default for column "id" of public.notes uses nextval(shop.late_seq) before CREATE SEQUENCE (line 63)
error [fk-target-not-unique] line 56: foreign key notes_order_id_fkey on public.notes references shop.orders(id), but those columns have no PRIMARY KEY or UNIQUE constraint in the dump
error [setval-unknown-sequence] line 61: setval targets sequence shop.missing_seq, which is not created in this dump
9 findings: 7 errors, 2 warnings
```

Pass `--roles` with roles known to exist on the target server; it accepts a
text file with one role name per line (blank lines and `#`/`--` comments are
ignored) or a `pg_dumpall --globals-only` script. The same example gains a
`role-not-declared` finding for `ghost_owner`:

```console
$ pgdumpstat sql examples/issues.sql --roles examples/roles.txt
examples/issues.sql (PostgreSQL dump, plain SQL)
server 18.7 (Debian 18.7-1), pg_dump 16.4
2 tables, 1 row, 21 bytes of data; 0 schemas, 0 extensions, 1 role
tables:
  TABLE         ROWS  BYTES  OWNER        PRIMARY KEY
  public.notes     1     21  ghost_owner  id
  shop.orders      0      0  -            -
roles: ghost_owner
warning [old-pg-dump] line 6: pg_dump 16.4 is older than source server 18.7 (Debian 18.7-1); newer objects may be missing
error [unsafe-meta-command] line 19: psql meta-command \! can read, write or execute outside the SQL restore; remove it before restoring
error [extension-type-missing] line 25: column "tags" of table shop.orders uses type citext, provided by extension "citext", but no CREATE EXTENSION citext precedes it in this dump
error [schema-not-created] line 25: schema "shop" is required by table shop.orders but no CREATE SCHEMA shop precedes it in this dump
warning [table-no-primary-key] line 25: table shop.orders has no PRIMARY KEY in the dump
error [duplicate-table] line 48: table public.notes is created again; first created at line 36
error [default-sequence-order] line 54: default for column "id" of public.notes uses nextval(shop.late_seq) before CREATE SEQUENCE (line 63)
error [fk-target-not-unique] line 56: foreign key notes_order_id_fkey on public.notes references shop.orders(id), but those columns have no PRIMARY KEY or UNIQUE constraint in the dump
error [role-not-declared] line 59: role "ghost_owner" is used by owner of table public.notes but no CREATE ROLE ghost_owner is present in the dump or roles file
error [setval-unknown-sequence] line 61: setval targets sequence shop.missing_seq, which is not created in this dump
10 findings: 8 errors, 2 warnings
```

TOC listings are analyzed with `toc`. This one is clean and exits 0:

```console
$ pgdumpstat toc examples/shopdb.list
examples/shopdb.list (pg_restore TOC list, CUSTOM, database shopdb)
pg_dump 18.7 (Debian 18.7-1), dump version 1.16-0, compression gzip
43 entries; 18 object types, 3 owners
types:
  CONSTRAINT         5
  TABLE              4
  TABLE DATA         4
  DEFAULT            3
  SEQUENCE           3
  SEQUENCE OWNED BY  3
  SEQUENCE SET       3
  COMMENT            2
  EXTENSION          2
  FK CONSTRAINT      2
  FUNCTION           2
  INDEX              2
  SCHEMA             2
  TYPE               2
  ACL                1
  DOMAIN             1
  TRIGGER            1
  VIEW               1
owners:
  shop_owner  30
  etl         9
  reporting   1
no findings
```

A TOC with ordering, duplicate and missing-target hazards exits 1:

```console
$ pgdumpstat toc examples/issues.list
examples/issues.list (pg_restore TOC list, CUSTOM, database shopdb)
pg_dump 18.7, dump version 1.16-0, compression gzip
6 entries (header declares 7); 4 object types, 1 owner
types:
  TABLE         3
  SCHEMA        1
  SEQUENCE SET  1
  TABLE DATA    1
owners:
  shop_owner  5
error [toc-order] line 17: TABLE DATA orders appears before its table (line 18)
warning [toc-owner-missing] line 18: Table entry shop.orders has no owner
error [toc-duplicate-id] line 20: dump ID 229 is already used at line 19 (TABLE)
error [toc-duplicate-object] line 20: TABLE shop.order_items already appears at line 19
error [toc-target-missing] line 21: SEQUENCE SET missing_seq is listed without its sequence earlier in the TOC
5 findings: 4 errors, 1 warning
```

`check` auto-detects SQL or TOC and prints only findings. A clean input is one
line:

```console
$ pgdumpstat check examples/shopdb.sql
examples/shopdb.sql: no findings
```

Note that console blocks for `issues` examples show output from commands that
exit 1; that is the expected status when any finding is reported.

## CLI reference

```
pgdumpstat [--version] [--json] COMMAND ...
```

| Command | Usage | Purpose |
| --- | --- | --- |
| `sql` | `pgdumpstat sql [--json] [--roles FILE] FILE` | analyze a plain `pg_dump` or `pg_dumpall` SQL script |
| `toc` | `pgdumpstat toc [--json] FILE` | analyze output of `pg_restore -l` |
| `check` | `pgdumpstat check [--json] [--roles FILE] FILE` | auto-detect SQL dump or TOC list and print findings only |

Options:

- `--json` emits JSON instead of text; accepted before or after the subcommand.
- `--roles FILE` is accepted by `sql` and `check` (only when the input is SQL;
  on a TOC list it exits 2) and never by `toc`. It reads one role name per line
  or a globals SQL dump.
- `--version` prints `pgdumpstat 0.1.0`.

Exit codes:

- `0` no findings
- `1` at least one finding (error or warning)
- `2` usage error, unreadable input, invalid UTF-8, parse error, or bad roles file

Errors go to stderr as `pgdumpstat: <message>` and nothing is written to stdout
when the exit code is 2.

### SQL findings

| Code | Severity | Meaning |
| --- | --- | --- |
| `old-pg-dump` | warning | `pg_dump` major version is older than the source server version in the header. |
| `unsafe-meta-command` | error | psql `\!`, `\i`, `\ir`, `\o`, `\copy`, `\w`, `\write`, `\lo_import` or `\lo_export` can affect files or run shell commands; remove it before restoring. |
| `unknown-meta-command` | warning | Backslash command is not one of the psql commands a dump normally uses. |
| `extension-no-schema` | warning | `CREATE EXTENSION` has no `WITH SCHEMA`, so it installs into the first schema on `search_path`. |
| `duplicate-table` | error | The same table is created again; the first definition is kept. |
| `schema-not-created` | error | An object uses a non-system schema with no earlier `CREATE SCHEMA`. |
| `schema-order` | error | An object uses a schema before its `CREATE SCHEMA` line. |
| `extension-type-missing` | error | A column or domain uses a type from a known contrib extension (citext, hstore, ltree, cube, seg, isn, intarray) without `CREATE EXTENSION`. |
| `extension-type-order` | error | Such a type is used before the `CREATE EXTENSION` line. |
| `table-unknown` | error | A constraint, index, trigger, default, `COPY`, `INSERT` or partition attachment names a table that is not created in the dump. |
| `table-order` | error | One of those statements appears before the table's `CREATE TABLE`. |
| `data-unknown-column` | error | A `COPY` or `INSERT` column list names a column the table does not have. |
| `data-missing-column` | error | A `COPY` or `INSERT` omits a `NOT NULL` column that has no default. |
| `insert-column-count` | error | An `INSERT ... VALUES` row has a different number of values than columns. |
| `default-sequence-missing` | error | A `nextval()` default names a sequence that is not created in the dump. |
| `default-sequence-order` | error | A `nextval()` default appears before `CREATE SEQUENCE`. |
| `sequence-owned-missing` | error | `ALTER SEQUENCE ... OWNED BY` names a sequence, table or column that does not exist in the dump. |
| `sequence-owned-order` | error | `OWNED BY` appears before the owning table is created. |
| `setval-unknown-sequence` | error | `setval()` names a sequence that is not created in the dump. |
| `setval-order` | error | `setval()` appears before `CREATE SEQUENCE`. |
| `owner-unknown-object` | error | `ALTER ... OWNER TO` names an object that is not created in the dump or has another kind. |
| `owner-order` | error | Ownership is assigned before the object or database is created. |
| `connect-before-create` | error | `\connect` names a database before its `CREATE DATABASE` in a cluster dump. |
| `connect-unknown-database` | warning | `\connect` names a database that the dump never creates. |
| `fk-unknown-column` | error | A foreign key names a local or referenced column that does not exist. |
| `fk-target-missing` | error | A foreign key references a table that is not created in the dump. |
| `fk-order` | error | A foreign key appears before the referenced table is created. |
| `fk-target-not-unique` | error | Foreign key target columns have no `PRIMARY KEY`/`UNIQUE` constraint or plain unique index in the dump. |
| `table-no-primary-key` | warning | A table outside `pg_*` and `information_schema` has no `PRIMARY KEY`. |
| `role-not-declared` | error | Ownership or a grant uses a role with no `CREATE ROLE` in a cluster dump and no entry in the roles file. |
| `role-order` | error | A role is used before its `CREATE ROLE` line. |

### TOC findings

| Code | Severity | Meaning |
| --- | --- | --- |
| `toc-malformed-line` | error | A non-blank, non-comment line is not a `pg_restore` TOC entry. |
| `toc-unknown-type` | error | The entry's object description is not recognized. |
| `toc-empty` | error | No TOC entries were found. |
| `toc-missing-header` | warning | The list has no `pg_restore` metadata header. |
| `toc-unknown-format` | warning | Header `Format:` is not `CUSTOM`, `DIRECTORY` or `TAR`. |
| `toc-owner-missing` | warning | A schema, table, sequence, view, materialized view, function, type or domain entry has no owner. |
| `toc-duplicate-id` | error | A non-zero dump ID is used more than once. |
| `toc-duplicate-object` | error | The same type, namespace and name is listed more than once. |
| `toc-target-missing` | error | A data, sequence or table-scoped entry is listed without its target earlier in the TOC. |
| `toc-order` | error | An entry appears before the schema, table, sequence, view, type or extension it refers to. |

## JSON output

With `--json`, `sql` and `check` (for SQL) emit one object with keys in this
order: `ok`, `file`, `kind` (`sql`), `format` (`plain` or `cluster`), `database`,
`databases`, `server_version`, `pg_dump_version`, `roles_file`, `errors`,
`warnings`, `findings`, `stats`, `tables`, `extensions`, `schemas`, `roles`.
`stats` always contains `tables`, `rows`, `data_bytes`, `schemas`, `extensions`,
`roles`, `databases`, `views`, `indexes`, `sequences`, `functions`, `triggers`,
`types`, `statements` and `unknown_statements`. Each table carries `name`,
`schema`, `qualified`, `database`, `owner`, `columns`, `column_count`,
`primary_key`, `unique_constraints`, `foreign_keys`, `rows`, `data_bytes`,
`avg_row_bytes`, `copy_blocks`, `inserts`, `indexes` and `triggers`.

For TOC lists the keys are `ok`, `file`, `kind` (`toc`), `format`, `database`,
`metadata`, `declared_entries`, `errors`, `warnings`, `findings`, `stats`,
`types`, `owners` and `entries`. `stats` contains `entries`, `object_types`,
`owners` and `max_dump_id`; each entry has `dump_id`, `catalog_oid`,
`object_oid`, `type`, `namespace`, `name`, `owner` and `line`. Findings are
objects with `code`, `severity`, `line` and `message`.

This is the complete JSON output of `pgdumpstat --json check examples/issues.list`
(exit code 1):

```json
{
  "ok": false,
  "file": "examples/issues.list",
  "kind": "toc",
  "format": "CUSTOM",
  "database": "shopdb",
  "metadata": {
    "archive_created_at": "2026-01-15 09:30:00 UTC",
    "dbname": "shopdb",
    "toc_entries": "7",
    "compression": "gzip",
    "dump_version": "1.16-0",
    "format": "CUSTOM",
    "integer": "4 bytes",
    "offset": "8 bytes",
    "dumped_from_database_version": "18.7",
    "dumped_by_pg_dump_version": "18.7",
    "selected_toc_entries": ""
  },
  "declared_entries": 7,
  "errors": 4,
  "warnings": 1,
  "findings": [
    {
      "code": "toc-order",
      "severity": "error",
      "line": 17,
      "message": "TABLE DATA orders appears before its table (line 18)"
    },
    {
      "code": "toc-owner-missing",
      "severity": "warning",
      "line": 18,
      "message": "Table entry shop.orders has no owner"
    },
    {
      "code": "toc-duplicate-id",
      "severity": "error",
      "line": 20,
      "message": "dump ID 229 is already used at line 19 (TABLE)"
    },
    {
      "code": "toc-duplicate-object",
      "severity": "error",
      "line": 20,
      "message": "TABLE shop.order_items already appears at line 19"
    },
    {
      "code": "toc-target-missing",
      "severity": "error",
      "line": 21,
      "message": "SEQUENCE SET missing_seq is listed without its sequence earlier in the TOC"
    }
  ],
  "stats": {
    "entries": 6,
    "object_types": 4,
    "owners": 1,
    "max_dump_id": 3681
  },
  "types": {
    "SCHEMA": 1,
    "SEQUENCE SET": 1,
    "TABLE": 3,
    "TABLE DATA": 1
  },
  "owners": {
    "shop_owner": 5
  },
  "entries": [
    {
      "dump_id": 9,
      "catalog_oid": 2615,
      "object_oid": 16532,
      "type": "SCHEMA",
      "namespace": "-",
      "name": "shop",
      "owner": "shop_owner",
      "line": 16
    },
    {
      "dump_id": 3661,
      "catalog_oid": 0,
      "object_oid": 16551,
      "type": "TABLE DATA",
      "namespace": "shop",
      "name": "orders",
      "owner": "shop_owner",
      "line": 17
    },
    {
      "dump_id": 228,
      "catalog_oid": 1259,
      "object_oid": 16567,
      "type": "TABLE",
      "namespace": "shop",
      "name": "orders",
      "owner": "",
      "line": 18
    },
    {
      "dump_id": 229,
      "catalog_oid": 1259,
      "object_oid": 16587,
      "type": "TABLE",
      "namespace": "shop",
      "name": "order_items",
      "owner": "shop_owner",
      "line": 19
    },
    {
      "dump_id": 229,
      "catalog_oid": 1259,
      "object_oid": 16587,
      "type": "TABLE",
      "namespace": "shop",
      "name": "order_items",
      "owner": "shop_owner",
      "line": 20
    },
    {
      "dump_id": 3681,
      "catalog_oid": 0,
      "object_oid": 0,
      "type": "SEQUENCE SET",
      "namespace": "shop",
      "name": "missing_seq",
      "owner": "shop_owner",
      "line": 21
    }
  ]
}
```

## Configuration

There are no configuration files, environment variables or saved state. All
input comes from arguments:

- `FILE` is read-only UTF-8 text.
- `--roles FILE` is optional. A text role list accepts one role per line,
  optionally double-quoted, with `#` and `--` comments and blank lines ignored.
  A globals SQL dump is recognized by its `CREATE ROLE`/`CREATE USER`
  statements; multi-line statements and other SQL are skipped.
- Role checks only run when the dump is a cluster dump (`pg_dumpall`) or when
  `--roles` is supplied, because a single-database dump does not record server
  roles. `PUBLIC`, `CURRENT_USER`, `SESSION_USER` and similar pseudo-roles are
  not reported.

## Security notes

- `pgdumpstat` is read-only and offline. It opens only the input file and the
  optional roles file, writes nothing, starts no subprocess and opens no sockets
  or database connections.
- SQL text is never executed, and psql meta-commands are never run. Commands
  that can read or write files (`\i`, `\ir`, `\o`, `\w`, `\write`,
  `\copy`, `\lo_import`, `\lo_export`) or invoke a shell (`\!`) are reported
  as `unsafe-meta-command` so you can remove them before restoring.
- Output and JSON include object names, owners and roles from the dump; treat
  them with the same care as the dump file.
- Static analysis cannot prove a restore will succeed. It checks the dump's own
  consistency and ordering; server settings, permissions, disk space and
  environment still matter. Always test restores.

## Limitations

- Only plain SQL dumps and `pg_restore -l` text listings are parsed. Custom,
  directory and tar archives are not decoded; run `pg_restore -l` on them first.
- `pg_dump`'s own `--inserts` form is supported and its `--column-inserts`
  form is counted like any `INSERT`; views, functions, triggers, types and
  indexes are counted in JSON stats but their bodies are not validated.
- A declared `TOC Entries:` count that differs from the number of parsed entries
  is shown in text and JSON metadata but is not a finding. Real PostgreSQL
  listings can legitimately differ.
- Data sizes are bytes of the `COPY` row text or `INSERT` tuple text in the
  dump file, not PostgreSQL on-disk or TOAST size. `avg_row_bytes` is `round(data_bytes / rows)` and is 0 for empty tables.
- Foreign key target uniqueness recognizes inline and `ALTER TABLE` primary keys
  and unique constraints, plus plain unique indexes. Partial, expression and
  invalid indexes do not count.
- Extension type checks cover the contrib type names listed in `ident.py`
  (citext, hstore, ltree/lquery/ltxtquery, cube, seg, isn types, int2vector).
  Other extension-defined types are not guessed. Unqualified types are checked
  against the extension schema, defaulting to `public`.
- `table-no-primary-key` warns for tables outside `pg_*` and
  `information_schema`, including `public`.
- Unrecognized SQL statements are counted as `unknown_statements` and otherwise
  ignored; dynamic SQL inside `DO` blocks and procedural bodies is not analyzed.
- The tool is not affiliated with or endorsed by the PostgreSQL project.

## Development

Run the checks from the repository root:

```sh
python3 -m unittest discover -s tests -t .
python3 tools/make_demo.py --check
python3 scripts/check_readme.py
ruff check .
ruff format --check .
```

`tools/make_demo.py` is the single source of truth for the five example files
under `examples/`; `--check` fails if they differ. `scripts/check_readme.py`
reruns every command shown in the Quick start and compares the output line by
line. The test suite also includes a Python 3.9 grammar and standard-library
guard, since only 3.14 runs locally; the CI matrix runs the suite on 3.9, 3.11,
3.13 and 3.14. The checked-in test suite has 426 tests.

## License

MIT © 2026 David Pluhařík. See [LICENSE](LICENSE).
