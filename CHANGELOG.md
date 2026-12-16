# Changelog

## 0.1.0 — 2026-12-16

Initial release.

### Added

- `pgdumpstat sql FILE [--roles FILE]` analyzes plain `pg_dump` and
  `pg_dumpall` scripts: table rows and data bytes, owners, primary keys,
  schemas, extensions, roles and databases, with text and JSON output.
- `pgdumpstat toc FILE` analyzes `pg_restore -l` listings: metadata header,
  entry counts by object type and owner, duplicate IDs and objects, missing
  targets and restore-order hazards.
- `pgdumpstat check FILE [--roles FILE]` auto-detects SQL dumps and TOC lists
  and prints findings only. `--json` is accepted before or after the subcommand.
- Scanner for line and block comments, single-quoted and `E''` strings,
  dollar-quoted bodies, quoted identifiers, `COPY ... FROM stdin` blocks and
  psql meta-commands, reporting file- and shell-affecting commands.
- 31 stable SQL finding codes covering unsafe meta-commands, old `pg_dump`
  versions, schema and extension ordering, duplicate tables, data column
  mismatches, insert value counts, sequence defaults and ownership, `setval()`,
  object ownership, cluster `\connect`, foreign keys and role declarations.
- 10 stable TOC finding codes covering malformed lines, unknown types, empty
  lists, missing headers, unknown formats, missing owners, duplicate dump IDs
  and objects, missing targets and ordering. A header entry count mismatch is
  shown in metadata but is not a finding.
- Role checking for cluster dumps or an optional `--roles` file containing one
  role name per line or a globals SQL script.
- Deterministic synthetic examples (`examples/shopdb.sql`, `examples/issues.sql`,
  `examples/shopdb.list`, `examples/issues.list`, `examples/roles.txt`) generated
  by `tools/make_demo.py --check`.
- Read-only offline execution; exit codes 0 clean, 1 findings, 2 errors.
- CI workflow with a test matrix for Python 3.9, 3.11, 3.13 and 3.14, a docs
  drift job and a ruff lint job.
- Python 3.9+, zero runtime dependencies, 426 unit tests; MIT licensed.
