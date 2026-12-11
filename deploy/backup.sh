#!/bin/sh
# Back up an installation: the platform database and the volume of graphs and tasks, into one folder.
#
#   deploy/backup.sh /path/to/a/new/folder
#
# What is in a backup: every record (people, connections with their sealed passwords, tasks,
# reviews, sets, evaluations, cost, the audit log) and every graph and task package, which hold
# values and rows copied from connected databases. Keep it where few people can read it.
#
# What is NOT in a backup: deploy/.env. It holds the key that opens stored passwords. Keep a
# copy of it somewhere else; without it a restored installation has every record and cannot
# open one stored connection password.
#
# The builder, the runner and the worker are stopped while it runs, so that nothing is written
# between the database being dumped and the volume being archived, and are started again when
# it ends, however it ends. The web application, the API and the reader stay up.
#
# See docs/DEPLOYMENT.md, section 7.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
compose() { docker compose -f "$here/docker-compose.yml" "$@"; }
say() { printf '%s\n' "$*"; }
fail() { printf 'backup: %s\n' "$*" >&2; exit 1; }
sum_of() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
ask_db() { compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -v ON_ERROR_STOP=1 -c "$0"' "$1"; }

[ $# -eq 1 ] || fail "give one folder to write the backup into: deploy/backup.sh /path/to/a/new/folder"
target=$1
if [ -e "$target" ] && [ -n "$(ls -A "$target" 2>/dev/null)" ]; then
  fail "$target is not empty. A backup is written into a new or empty folder, so that none is overwritten."
fi
compose ps --status running --services 2>/dev/null | grep -qx db || fail "the platform database is not running. Start the installation first."

umask 077
mkdir -p "$target"
target=$(cd "$target" && pwd)

# Stop what writes. Whatever happens next, start again what was running.
stopped=""
for service in builder runner worker; do
  if compose ps --status running --services | grep -qx "$service"; then stopped="$stopped $service"; fi
done
restart() {
  if [ -n "$stopped" ]; then
    # shellcheck disable=SC2086
    compose start $stopped >/dev/null 2>&1 || say "backup: could not start again:$stopped. Start them with: docker compose -f deploy/docker-compose.yml up -d"
  fi
}
trap restart EXIT
if [ -n "$stopped" ]; then
  say "Stopping what writes:$stopped"
  # shellcheck disable=SC2086
  compose stop $stopped >/dev/null 2>&1
fi

say "Dumping the platform database"
compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$target/platform.dump"
[ -s "$target/platform.dump" ] || fail "the dump is empty"

# The database first, the volume second: a package is on disk before its record names it, and a
# graph before its build says it succeeded, so everything the dump names is in the archive.
say "Archiving graphs and task packages"
compose run --rm --no-deps -T builder tar -C /data -czf - . > "$target/stores.tar.gz"
[ -s "$target/stores.tar.gz" ] || fail "the archive is empty"

migration=$(ask_db "SELECT version_num FROM alembic_version")
[ -n "$migration" ] || fail "the platform database has never been migrated: there is nothing to back up"
version=$(compose run --rm --no-deps -T api python -c "import importlib.metadata as m; print(m.version('graph-task-factory'))")
counts=$(ask_db "SELECT 'connections ' || (SELECT count(*) FROM connections) || ', graphs ' || (SELECT count(DISTINCT connection_id) FROM graph_builds WHERE status = 'succeeded') || ', tasks ' || (SELECT count(*) FROM tasks) || ', task revisions ' || (SELECT count(*) FROM task_revisions) || ', frozen versions ' || (SELECT count(*) FROM task_set_versions) || ', audit entries ' || (SELECT count(*) FROM audit_log)")

{
  say "made: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  say "product-version: $version"
  say "migration: $migration"
  say "holds: $counts"
  say "sha256 platform.dump: $(sum_of "$target/platform.dump")"
  say "sha256 stores.tar.gz: $(sum_of "$target/stores.tar.gz")"
  say "not-in-this-backup: deploy/.env, which holds the key that opens stored passwords"
} > "$target/MANIFEST"

say "Backed up to $target"
say "  $counts"
say "  the platform database at migration $migration, product version $version"
say "deploy/.env is not in it. Keep a copy of that file somewhere else."
