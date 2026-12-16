#!/usr/bin/env bash
# Publish pgdumpstat 0.1.0 to github.com/davidpluharik-wq/pgdumpstat.
#
# Safe to run twice: each step checks whether it already happened. It never
# force-pushes and never touches any other repository.

set -euo pipefail

cd "$(dirname "$0")"

REPO="davidpluharik-wq/pgdumpstat"
DESCRIPTION="Offline analyzer for plain pg_dump SQL scripts and pg_restore TOC lists: table sizes, ownership, extensions and restore-order hazards."
TOPICS='{"names":["postgresql","pg-dump","pg-restore","backup","restore","sql","cli","database"]}'
TAG="v0.1.0"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()  { printf '  ok  %s\n' "$*"; }
skip() { printf '  --  %s\n' "$*"; }

say "Checking local repository"
if [ "$(git branch --show-current)" != "main" ] || [ -n "$(git status --porcelain)" ]; then
  echo "  Publish requires main with all changes committed." >&2
  exit 1
fi
EXPECTED_REMOTE="https://github.com/$REPO.git"
if [ "$(git remote get-url --push origin)" != "$EXPECTED_REMOTE" ]; then
  echo "  Expected origin push URL: $EXPECTED_REMOTE" >&2
  exit 1
fi
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  if [ "$(git rev-parse "$TAG^{commit}")" != "$(git rev-parse HEAD)" ]; then
    echo "  $TAG points to a different commit; review the release version before publishing." >&2
    exit 1
  fi
fi

say "Checking authentication"
LOGIN=$(gh api user --jq .login)
if [ "$LOGIN" != "davidpluharik-wq" ]; then
  echo "  Logged in as $LOGIN, expected davidpluharik-wq." >&2
  echo "  Run: gh auth login -h github.com" >&2
  exit 1
fi
ok "authenticated as $LOGIN"

say "Checking the repository exists"
if gh repo view "$REPO" >/dev/null 2>&1; then
  ok "repository exists"
else
  gh repo create "$REPO" --public --description "$DESCRIPTION"
  ok "created public repository $REPO"
fi

say "Pushing main"
git push -u origin main
ok "main pushed"

say "Setting repository metadata"
DESCRIPTION_JSON=${DESCRIPTION//\\/\\\\}
gh api -X PATCH "repos/$REPO" -f description="$DESCRIPTION_JSON" >/dev/null
ok "description set"
gh api -X PUT "repos/$REPO/topics" --input - <<<"$TOPICS" >/dev/null
ok "8 topics set"

say "Tagging $TAG"
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  skip "tag $TAG already exists locally"
else
  git tag -a "$TAG" -m "pgdumpstat 0.1.0"
  ok "tagged $TAG"
fi
git push origin "$TAG"
ok "tag pushed"

say "Creating the release"
if gh release view "$TAG" -R "$REPO" >/dev/null 2>&1; then
  skip "release $TAG already exists"
else
  gh release create "$TAG" --verify-tag -R "$REPO" --title "pgdumpstat 0.1.0" --notes-file - <<'NOTES'
First release. Offline analyzer for plain pg_dump/pg_dumpall SQL scripts and
pg_restore -l TOC lists; zero runtime dependencies.

### What it does

- `pgdumpstat sql FILE [--roles FILE]` parses a plain SQL dump (COPY blocks,
  dollar-quoted bodies, quoted identifiers, psql meta-commands) and reports
  table sizes, ownership, schemas, extensions, roles and restore-order
  hazards; `--roles` accepts a role list or globals dump.
- `pgdumpstat toc FILE` parses `pg_restore -l` metadata and entries, counts
  object types and owners, and reports duplicate dump IDs, duplicate objects,
  missing targets and ordering hazards.
- `pgdumpstat check FILE [--roles FILE]` auto-detects SQL or TOC and prints
  findings only; `--json` is accepted before or after the subcommand.
- 31 SQL and 10 TOC finding codes with stable identifiers and source lines.
  Exit 0 when clean, 1 on findings, 2 on usage, I/O, roles or parse errors.

### Notes

- Python 3.9+, zero runtime dependencies, MIT licensed.
- Read-only and offline: it never connects to PostgreSQL, executes SQL or
  starts subprocesses. Binary custom/directory/tar archives must be listed
  with `pg_restore -l` first.
- The checked-in `examples/` reproduce the README output; the suite covers
  the parser, analyzer, renderer and CLI on Python 3.9, 3.11, 3.13 and 3.14.
NOTES
  ok "release published"
fi

say "Done"
printf '  repo     https://github.com/%s\n' "$REPO"
printf '  release  https://github.com/%s/releases/tag/%s\n' "$REPO" "$TAG"
printf '  actions  https://github.com/%s/actions\n' "$REPO"
cat <<'NEXT'

Next: wait for CI to finish on Python 3.9, 3.11, 3.13 and 3.14. Once it is green,
add this line under the first heading in README.md and commit:

  [![CI](https://github.com/davidpluharik-wq/pgdumpstat/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/davidpluharik-wq/pgdumpstat/actions/workflows/ci.yml)

Only add the badge if the run passed; a red badge is worse than no badge.
NEXT
