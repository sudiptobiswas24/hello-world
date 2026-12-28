#!/bin/sh
# The db service's entrypoint (docker-compose.yml): makes the WAL archive's directory on the backups' disk and
# gives it to the postgres user, which runs the archive_command, then hands over to the image's own entrypoint
# unchanged. The backups' directory is made by docker as root, so without this every segment's copy was refused
# and PostgreSQL kept them all in pg_wal, retrying, until the database's own disk filled.
#
#   docker compose run --rm --no-deps db /deploy/restore_to_time.sh "2026-12-15 17:30"   passes straight through
#
# A directory it cannot prepare (the disk not mounted, a share that refuses root) does not keep the database down:
# it starts, every segment's copy fails and is retried, and the Health screen and check_health say so.
set -u

WAL_ARCHIVE="${WAL_ARCHIVE:-/backups/wal}"
# 755: the web container lists the segments' names to see where the archive ends (apps/web/health.py,
# _archived_end); each segment stays readable by the postgres user alone.
if ! { mkdir -p "$WAL_ARCHIVE" && chown postgres:postgres "$WAL_ARCHIVE" && chmod 755 "$WAL_ARCHIVE"; }; then
    echo "db_start: could not prepare $WAL_ARCHIVE; the database starts and archiving is retried until it can" >&2
fi
exec docker-entrypoint.sh "$@"
