#!/bin/sh
# Restores the database to a moment: a fresh data directory from the newest base backup finished before it
# (base/, deploy/backup.sh), the archived WAL (wal/, deploy/archive_wal.sh) replayed onto it up to that moment,
# then promoted, and says what it restored to: the last transaction it replayed, by its commit time.
#
#   docker compose stop web scheduler db
#   docker compose run --rm --no-deps db /deploy/restore_to_time.sh "2026-12-15 17:30"
#   docker compose up -d
#
# The moment is plant time (PLANT_TZ, else TZ, else Asia/Kolkata), to the minute: every transaction committed at
# or before it is kept, none after. `latest` instead of a moment replays everything the archive holds (the disk
# under the database lost). It refuses, in words and changing nothing, a moment before the oldest base backup
# finished or after the archive's last transaction, and a data directory a server is running on. A data directory
# that is not empty is emptied only once confirmed (RESTORE_CONFIRM=yes, or yes typed): what it held is in the
# archive up to its last archived segment, and the restore starts a new timeline beside it, so the old one can
# still be restored to afterwards.
#
# Recovery runs on a server of its own that listens on a socket only (RESTORE_SOCKETS, RESTORE_PORT), archiving as
# the live one does (ARCHIVE_COMMAND), so the new timeline's history file reaches the archive. The settings it adds
# to postgresql.auto.conf are taken out again once promoted, and the server is stopped: start the stack after.
# Its log is kept in the data directory (restore_to_time.log). deploy/pitr_drill.sh runs all of this on a scratch
# cluster through these same variables.
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
WAL_ARCHIVE="${WAL_ARCHIVE:-$BACKUP_DIR/wal}"
BASES="$BACKUP_DIR/base"
PGDATA="${PGDATA:-/var/lib/postgresql/data}"
PLANT_TZ="${PLANT_TZ:-${TZ:-Asia/Kolkata}}"
RESTORE_PORT="${RESTORE_PORT:-5432}"
RESTORE_SOCKETS="${RESTORE_SOCKETS:-/var/run/postgresql}"
RESTORE_USER="${RESTORE_USER:-${POSTGRES_USER:-postgres}}"
RESTORE_WAIT="${RESTORE_WAIT:-3600}"
ARCHIVE_COMMAND="${ARCHIVE_COMMAND:-/deploy/archive_wal.sh %p %f}"
export TZ="$PLANT_TZ" WAL_ARCHIVE

refuse() { echo "restore_to_time: $*; nothing changed" >&2; exit 2; }
failed() { echo "restore_to_time: FAILED: $*" >&2; exit 1; }
when() { date -d "@$1" '+%Y-%m-%d %H:%M:%S'; }

target="${1:-}"
case "$target" in
    latest) target_epoch="" ;;
    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]\ [0-9][0-9]:[0-9][0-9])
        target_epoch=$(date -d "$target" +%s 2>/dev/null) || refuse "$target is not a day and a time on the clock"
        # Read back: a day that does not exist (30 February) or a minute the clock skips is not taken for another.
        [ "$(date -d "@$target_epoch" '+%Y-%m-%d %H:%M')" = "$target" ] || refuse "$target is not a moment on the clock in $PLANT_TZ"
        ;;
    *) refuse "say the moment as \"YYYY-MM-DD HH:MM\" in plant time ($PLANT_TZ), or latest; not '$target'" ;;
esac

# The newest base backup finished at or before the moment (by name, which is by stamp).
chosen="" oldest=""
for base in "$BASES"/erp_*; do
    [ -f "$base/finished" ] || continue
    finished=$(cut -d' ' -f1 "$base/finished")
    [ -n "$oldest" ] || oldest="$finished"
    if [ -z "$target_epoch" ] || [ "$finished" -le "$target_epoch" ]; then
        chosen="$base"
    fi
done
[ -n "$oldest" ] || refuse "there is no base backup in $BASES to start from (docker compose run --rm backup base)"
[ -n "$chosen" ] || refuse "$target is before the oldest base backup, which finished at $(when "$oldest"): nothing older is kept"

# The archive's last transaction, read from its newest segments with PostgreSQL's own pg_waldump. A moment after it
# cannot be reached: recovery would run out of WAL first. pg_waldump exits non-zero at the end of every segment
# (there is no next record to read), so its status says nothing here; what it printed does.
last=""
dumped=$(mktemp)
for segment in $(ls "$WAL_ARCHIVE" | grep -E '^[0-9A-F]{24}$' | sort -r | head -n 16); do
    pg_waldump --path="$WAL_ARCHIVE" "$segment" > "$dumped" 2> /dev/null || true
    last=$(sed -n 's/.*desc: COMMIT \([0-9-]* [0-9:]*\).*/\1/p' "$dumped" | tail -n 1)
    [ -n "$last" ] && break
done
rm -f -- "$dumped"
if [ -n "$target_epoch" ]; then
    [ -n "$last" ] || refuse "the archive in $WAL_ARCHIVE holds no transaction to replay to $target; restore latest instead"
    last_epoch=$(date -d "$last" +%s)
    [ "$target_epoch" -le "$last_epoch" ] || refuse "$target is after the newest archived WAL: its last transaction committed at $last; restore to that minute or earlier, or latest"
fi

# The database's files belong to the postgres user: as root (docker compose run), make the directory theirs and
# go on as them. Every refusal above has been asked first, as whoever ran it: a refused restore makes nothing.
if [ "$(id -u)" = 0 ]; then
    mkdir -p "$PGDATA"
    chown postgres:postgres "$PGDATA"
    chmod 700 "$PGDATA"
    if command -v gosu > /dev/null; then exec gosu postgres sh "$0" "$@"; fi
    exec runuser -u postgres -- sh "$0" "$@"
fi

if [ -f "$PGDATA/postmaster.pid" ] && pg_ctl -D "$PGDATA" status > /dev/null 2>&1; then
    refuse "a server is running on $PGDATA: stop it first (docker compose stop web scheduler db)"
fi
if [ -n "$(ls -A "$PGDATA")" ]; then
    if [ "${RESTORE_CONFIRM:-}" != "yes" ]; then
        printf 'This replaces EVERYTHING in %s with %s replayed to %s.\nType yes to go on: ' "$PGDATA" "$(basename "$chosen")" "$target"
        read -r answer || answer=""
        [ "$answer" = "yes" ] || refuse "not confirmed"
    fi
fi

started=$(date +%s)
find "$PGDATA" -mindepth 1 -maxdepth 1 -exec rm -rf {} + || failed "could not empty $PGDATA"
tar -C "$PGDATA" -xzf "$chosen/base.tar.gz" || failed "unpacking $chosen/base.tar.gz"
tar -C "$PGDATA/pg_wal" -xzf "$chosen/pg_wal.tar.gz" || failed "unpacking $chosen/pg_wal.tar.gz"
chmod 700 "$PGDATA"
log="$PGDATA/restore_to_time.log"
# Taken out again once promoted (below): they are for this recovery, not the server's.
{
    echo "restore_command = 'cp \"$WAL_ARCHIVE/%f\" \"%p\"'"
    echo "archive_mode = 'on'"
    echo "archive_command = '$ARCHIVE_COMMAND'"
    echo "recovery_target_action = 'promote'"
    if [ -n "$target_epoch" ]; then
        echo "recovery_target_time = '$(date -u -d "@$target_epoch" '+%Y-%m-%d %H:%M:%S')+00'"
    fi
} >> "$PGDATA/postgresql.auto.conf"
: > "$PGDATA/recovery.signal"

pg_ctl -D "$PGDATA" -l "$log" -w -t "$RESTORE_WAIT" start \
    -o "-p $RESTORE_PORT -c listen_addresses='' -c unix_socket_directories='$RESTORE_SOCKETS'" > /dev/null \
    || failed "the server did not start: $(grep -E 'FATAL|PANIC' "$log" | tail -n 3)"
ask() { psql -X -q -At -h "$RESTORE_SOCKETS" -p "$RESTORE_PORT" -U "$RESTORE_USER" -d postgres "$@"; }
# Recovering until promoted; a server that stops on its own did not reach the moment, and its log says why.
while [ "$(ask -c 'SELECT pg_is_in_recovery()' 2> /dev/null || true)" != "f" ]; do
    pg_ctl -D "$PGDATA" status > /dev/null 2>&1 \
        || failed "recovery stopped short: $(grep -E 'FATAL|PANIC' "$log" | tail -n 3)"
    [ $(($(date +%s) - started)) -lt "$RESTORE_WAIT" ] \
        || failed "still recovering after ${RESTORE_WAIT}s; the server is left running, see $log"
    sleep 1
done
ask -c "ALTER SYSTEM RESET restore_command" -c "ALTER SYSTEM RESET archive_mode" \
    -c "ALTER SYSTEM RESET archive_command" -c "ALTER SYSTEM RESET recovery_target_action" \
    -c "ALTER SYSTEM RESET recovery_target_time" > /dev/null || failed "could not take the recovery settings out"
timeline=$(ask -c "SELECT timeline_id FROM pg_control_checkpoint()") || timeline="?"
pg_ctl -D "$PGDATA" -m fast -w stop > /dev/null || failed "could not stop the restored server"
took=$(($(date +%s) - started))

# What it restored to, as PostgreSQL said it: where it stopped, and the last transaction it replayed.
stopped=$(sed -n 's/.*\(recovery stopping .*\)$/\1/p' "$log" | tail -n 1)
replayed=$(sed -n 's/.*last completed transaction was at log time \(.*\)$/\1/p' "$log" | tail -n 1)
echo "restored to ${target}: $(basename "$chosen") (finished $(cut -d' ' -f2 "$chosen/finished")) and the archived WAL," \
     "the last transaction replayed committed at ${replayed:-unknown}; ${stopped:-replayed to the end of the archive};" \
     "now on timeline $timeline; took ${took}s"
