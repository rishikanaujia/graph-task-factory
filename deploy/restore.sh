#!/bin/sh
# Restore a backup made by deploy/backup.sh into an installation that holds nothing.
#
#   deploy/restore.sh /path/to/the/backup
#
# RESTORE ONLY A BACKUP YOU MADE. A backup is not data alone: its database dump is run as the
# platform database's own account, and can do whatever that account can. The checksums below
# show that a backup was not damaged since it was made; whoever could alter its files could
# alter its manifest too, so they do not show where it came from.
#
# Before anything is written it checks that the backup is whole (its two files have the sizes
# and checksums its manifest recorded), that it was not made by a newer version than this one,
# and that this installation is empty: no table in the platform database, no file on the volume
# of graphs and tasks. It never restores over an installation that holds anything.
#
# Then it restores the database and the volume, brings the tables to this version's migration,
# and checks that everything the database names is on disk and reads.
#
# deploy/.env must be the one the backed-up installation had, or at least hold the same pair of
# keys: without the private key, no stored connection password can be opened.
#
# See docs/DEPLOYMENT.md, section 7.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
compose() { docker compose -f "$here/docker-compose.yml" "$@"; }
say() { printf '%s\n' "$*"; }
fail() { printf 'restore: %s\n' "$*" >&2; exit 1; }
sum_of() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
ask_db() { compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -v ON_ERROR_STOP=1 -c "$0"' "$1"; }
recorded() { sed -n "s/^$1: //p" "$source/MANIFEST" | head -1; }

[ $# -eq 1 ] || fail "give the folder a backup was written into: deploy/restore.sh /path/to/the/backup"
[ -d "$1" ] || fail "$1 is not a folder"
source=$(cd "$1" && pwd)
[ -f "$source/MANIFEST" ] || fail "$source has no MANIFEST: it is not a backup made by deploy/backup.sh"

say "Checking the backup"
for file in platform.dump stores.tar.gz; do
  [ -s "$source/$file" ] || fail "$file is missing from the backup, or empty"
  wanted=$(recorded "sha256 $file")
  [ -n "$wanted" ] || fail "the manifest records no checksum for $file"
  [ "$(sum_of "$source/$file")" = "$wanted" ] || fail "$file is not as the manifest recorded it: the backup has been damaged since it was made. Nothing was restored."
done
migration=$(recorded migration)
[ -n "$migration" ] || fail "the manifest does not say which migration the database was at"
compose run --rm --no-deps -T api python -c "import sys; from graph_task_factory.dal import migrations; sys.exit(0 if migrations.known(sys.argv[1]) else 1)" "$migration" \
  || fail "the backup's database is at migration $migration, which this version does not have: it was made by a newer version. Restore it with that version, or a later one."

running=$(compose ps --status running --services 2>/dev/null | grep -vx db || true)
[ -z "$running" ] || fail "this installation is running ($(echo $running)). A backup is restored into one that holds nothing: stop it, and see docs/DEPLOYMENT.md, section 7, for how to empty it."

say "Starting the platform database"
compose up -d --wait db >/dev/null 2>&1 || fail "the platform database did not start"
tables=$(ask_db "SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog', 'information_schema')")
[ "$tables" = "0" ] || fail "the platform database already holds $tables tables. A backup is restored only into an empty installation. To empty this one, and lose what it holds: docker compose -f deploy/docker-compose.yml down -v"
files=$(compose run --rm --no-deps -T builder sh -c 'ls -A /data | wc -l' | tr -d '[:space:]')
[ "$files" = "0" ] || fail "the volume of graphs and tasks already holds files. A backup is restored only into an empty installation. To empty this one, and lose what it holds: docker compose -f deploy/docker-compose.yml down -v"

say "Restoring the platform database"
compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges --exit-on-error' < "$source/platform.dump"

say "Restoring graphs and task packages"
compose run --rm --no-deps -T builder tar -C /data -xzf - < "$source/stores.tar.gz"

# Rights are not restored from the dump: the migration gives the services' account its own, on every table.
say "Bringing the tables to this version's migration, and the services' account up to date"
compose run --rm migrate >/dev/null 2>&1 || fail "the tables could not be migrated. Run: docker compose -f deploy/docker-compose.yml run --rm migrate"

say "Checking that everything the database names is on disk"
if compose run --rm --no-deps -T builder python -m graph_task_factory.workers.verify_data; then
  # What the manifest says it holds, without anything a terminal would act on.
  say "Restored: $(recorded holds | tr -cd '[:alnum:] ,')"
  say "Start the installation with: docker compose -f deploy/docker-compose.yml up -d"
else
  fail "the restore finished, and the check above found the data is not whole. See what it names before starting the installation."
fi
