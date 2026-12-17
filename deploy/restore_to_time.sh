#!/bin/sh
# Restores the database to a moment: a fresh data directory from the newest base backup finished before it
# (base/, deploy/backup.sh), the archived WAL (wal/, deploy/archive_wal.sh) replayed onto it up to that moment,
# then promoted, and says what it restored to: the last transaction it replayed, by its commit time. Then the
# attachments, from the copy beside the backups (media/ and media_versions/, written every five minutes by the backup
# service): each file as it stood at the moment, the oldest version replaced after it, else the current copy, is put
# into the media volume (MEDIA_DIR) where it lacks it or holds other bytes; none is removed (media_copy.sh restore).
# The volume is copied in first and again after (media_copy.sh keep), so what it held and what was put back are both
# kept. It refuses, before touching anything, when there is no such copy or no volume to put it into:
# RESTORE_MEDIA=no restores the database alone.
#
#   docker compose stop web scheduler backup db
#   docker compose run --rm --no-deps db /deploy/restore_to_time.sh "2026-12-15 17:30" [TIMELINE]
#   docker compose up -d
#   docker compose run --rm --no-deps db /deploy/restore_to_time.sh timelines     the histories the archive holds
#
# The moment is plant time (PLANT_TZ, else TZ, else Asia/Kolkata), to the minute: every transaction committed at
# or before it is kept, none after. `latest` instead of a moment replays everything the archive holds (the disk
# under the database lost). It refuses, in words and changing nothing, a moment before the oldest base backup
# finished or after the archive's last transaction, and a data directory a server is running on. A data directory
# that is not empty is emptied only once confirmed (RESTORE_CONFIRM=yes, or yes typed): what it held is in the
# archive up to its last archived segment, and the restore starts a new timeline beside it, so the old one can
# still be restored to afterwards.
#
# Every restore starts a new timeline; the one it left goes on in the archive. TIMELINE (a number, default latest,
# the newest the archive holds) is the history recovered along: after a restore to 14:55 made timeline 2, the
# abandoned 15:00 to 18:00 is timeline 1's, and `"<day> 17:30" 1` goes back to it. `timelines` lists each one,
# where it left its parent and its last transaction, from the .history files and segments in the archive. The base
# backup chosen must lie on that history (taken on that timeline, or on an ancestor before the history left it),
# and the moment must be at or before that timeline's last archived transaction: both are refused otherwise.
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
MEDIA_DIR="${MEDIA_DIR:-/media}"
RESTORE_MEDIA="${RESTORE_MEDIA:-yes}"
here=$(cd "$(dirname "$0")" && pwd)
export TZ="$PLANT_TZ" WAL_ARCHIVE

refuse() { echo "restore_to_time: $*; nothing changed" >&2; exit 2; }
failed() { echo "restore_to_time: FAILED: $*" >&2; exit 1; }
when() { date -d "@$1" '+%Y-%m-%d %H:%M:%S'; }

# Positions in the WAL: an LSN "X/Y" as a number, a segment's first byte from its name (16 MB segments, as initdb
# makes them), and timelines in the archive (timeline 1, and one more for each NNNNNNNN.history).
SEGMENT=16777216
lsn() { echo $(( 0x${1%/*} * 4294967296 + 0x${1#*/} )); }
segment_start() { echo $(( 0x$(echo "$1" | cut -c9-16) * 4294967296 + 0x$(echo "$1" | cut -c17-24) * SEGMENT )); }
history_of() { [ "$1" -gt 1 ] && cat "$WAL_ARCHIVE/$(printf '%08X' "$1").history" 2> /dev/null || true; }
newest_timeline() {
    newest=1
    for history in "$WAL_ARCHIVE"/*.history; do
        [ -f "$history" ] || continue
        number=$((0x$(basename "$history" .history)))
        [ "$number" -gt "$newest" ] && newest=$number
    done
    echo "$newest"
}
# The last transaction on a timeline's history, by its commit time: its own segments, newest first, then each
# ancestor's up to where the history left it (pg_waldump --end); the abandoned rest of an ancestor is not on it.
# pg_waldump exits non-zero at the end of every segment (there is no next record to read), so its status says
# nothing here; what it printed does.
last_commit() {
    found="" looked=0 dumped=$(mktemp)
    chain="$1 -"
    # Each line of N.history is "parent switchpoint reason", oldest first: walked newest first.
    for line in $(history_of "$1" | awk 'NF >= 2 { print $1 "@" $2 }' | sort -t@ -k1,1nr); do
        chain="$chain ${line%@*} ${line#*@}"
    done
    set -- $chain
    while [ $# -ge 2 ] && [ -z "$found" ]; do
        hex=$(printf '%08X' "$1") limit="$2"
        shift 2
        for segment in $(ls "$WAL_ARCHIVE" | grep -E "^${hex}[0-9A-F]{16}\$" | sort -r); do
            end=""
            if [ "$limit" != "-" ]; then
                [ "$(segment_start "$segment")" -lt "$(lsn "$limit")" ] || continue
                end="--end=$limit"
            fi
            pg_waldump --path="$WAL_ARCHIVE" $end "$segment" > "$dumped" 2> /dev/null || true
            found=$(sed -n 's/.*desc: COMMIT \([0-9-]* [0-9:]*\).*/\1/p' "$dumped" | tail -n 1)
            looked=$((looked + 1))
            [ -n "$found" ] || [ "$looked" -ge 16 ] && break
        done
    done
    rm -f -- "$dumped"
    echo "$found"
}

if [ "${1:-}" = "timelines" ]; then
    newest=$(newest_timeline) number=1
    while [ "$number" -le "$newest" ]; do
        last=$(last_commit "$number")
        left=$(history_of "$number" | awk 'NF >= 2 { line = $0 } END { if (line != "") print line }')
        if [ -n "$left" ]; then
            set -- $left
            parent=$1 at=$2
            shift 2
            echo "timeline $number: from timeline $parent at $at ($*); last transaction ${last:-none archived}"
        elif [ "$number" = 1 ]; then
            echo "timeline 1: the first; last transaction ${last:-none archived}"
        fi
        number=$((number + 1))
    done
    exit 0
fi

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
along="${2:-latest}"
case "$along" in
    latest) timeline=$(newest_timeline) ;;
    ''|*[!0-9]*|0*) refuse "say the timeline as its number (restore_to_time.sh timelines lists them), or latest; not '$along'" ;;
    *)
        timeline=$((along))
        [ "$timeline" = 1 ] || [ -f "$WAL_ARCHIVE/$(printf '%08X' "$timeline").history" ] \
            || refuse "the archive holds no timeline $timeline: $(sh "$0" timelines | cut -d: -f1 | tr '\n' ',' | sed 's/,$//; s/,/, /g')"
        ;;
esac
# The attachments come back with the database, or the operator says the database alone.
case "$RESTORE_MEDIA" in
    no) ;;
    yes)
        [ -d "$BACKUP_DIR/media" ] || refuse "there is no copy of the attachments beside the backups ($BACKUP_DIR/media, which the backup service writes every five minutes): RESTORE_MEDIA=no restores the database alone"
        [ -d "$MEDIA_DIR" ] || refuse "there is no attachments volume at $MEDIA_DIR to put them back into (the db service mounts media there): RESTORE_MEDIA=no restores the database alone"
        ;;
    *) refuse "RESTORE_MEDIA is yes or no, not '$RESTORE_MEDIA'" ;;
esac
# Each file as it stood at the moment (O706); nothing on the volume is removed. The volume is copied in first, so
# bytes it held and the copy did not yet are kept as the version the restore replaced, and again after, so the copy
# records what the restore put back. A volume with no file (the disk lost) has nothing to copy in first.
restore_media() {
    [ "$RESTORE_MEDIA" = yes ] || return 0
    copied=$(cut -d' ' -f2 "$BACKUP_DIR/media/.copied" 2> /dev/null) || copied="an unrecorded time"
    if [ -n "$(find "$MEDIA_DIR" -type f ! -name '.*' | head -n 1)" ]; then
        sh "$here/media_copy.sh" keep "$MEDIA_DIR" "$BACKUP_DIR/media" "$BACKUP_DIR/media_versions" > /dev/null \
            || failed "the database is restored, the attachments are not: copying $MEDIA_DIR in first failed"
    fi
    put=$(sh "$here/media_copy.sh" restore "$BACKUP_DIR/media" "$BACKUP_DIR/media_versions" "$MEDIA_DIR" \
        "${target_epoch:-latest}") \
        || failed "the database is restored, the attachments are not: putting them back into $MEDIA_DIR failed"
    sh "$here/media_copy.sh" keep "$MEDIA_DIR" "$BACKUP_DIR/media" "$BACKUP_DIR/media_versions" > /dev/null \
        || failed "the attachments are put back, but recording them in $BACKUP_DIR/media failed"
    as_of="${target_epoch:+$target}"
    echo "attachments: $put files put back into $MEDIA_DIR as they stood at ${as_of:-the end of the archive}, from the" \
         "copy beside the backups, last copied at ${copied:-an unrecorded time}; none removed"
}

# A base backup lies on the timeline's history when it was taken on that timeline, or on an ancestor before the
# history left it (its checkpoint before the switch point): PostgreSQL refuses any other, but only after the data
# directory has been emptied, so it is asked here first.
on_history() {
    taken=$(sed -n 's/^START TIMELINE: \([0-9]*\)$/\1/p' "$1/backup_label")
    point=$(sed -n 's/^CHECKPOINT LOCATION: \([0-9A-F]*\/[0-9A-F]*\)$/\1/p' "$1/backup_label")
    [ -n "$taken" ] && [ -n "$point" ] || return 1
    [ "$taken" = "$timeline" ] && return 0
    switch=$(history_of "$timeline" | awk -v t="$taken" '$1 == t { print $2 }')
    [ -n "$switch" ] && [ "$(lsn "$point")" -lt "$(lsn "$switch")" ]
}

# The newest base backup finished at or before the moment (by name, which is by stamp) on the timeline's history.
chosen="" oldest="" before=""
for base in "$BASES"/erp_*; do
    [ -f "$base/finished" ] || continue
    finished=$(cut -d' ' -f1 "$base/finished")
    [ -n "$oldest" ] || oldest="$finished"
    if [ -z "$target_epoch" ] || [ "$finished" -le "$target_epoch" ]; then
        before="$base"
        on_history "$base" && chosen="$base"
    fi
done
[ -n "$oldest" ] || refuse "there is no base backup in $BASES to start from (docker compose run --rm backup base)"
[ -n "$before" ] || refuse "$target is before the oldest base backup, which finished at $(when "$oldest"): nothing older is kept"
[ -n "$chosen" ] || refuse "no base backup finished before $target lies on timeline $timeline's history (restore_to_time.sh timelines)"

# The timeline's last archived transaction, read with PostgreSQL's own pg_waldump. A moment after it cannot be
# reached: recovery would run out of WAL first.
last=$(last_commit "$timeline")
if [ -n "$target_epoch" ]; then
    [ -n "$last" ] || refuse "the archive in $WAL_ARCHIVE holds no transaction on timeline $timeline to replay to $target; restore latest instead"
    last_epoch=$(date -d "$last" +%s)
    [ "$target_epoch" -le "$last_epoch" ] || refuse "$target is after the newest archived WAL on timeline $timeline: its last transaction committed at $last; restore to that minute or earlier, or latest"
fi

# The database's files belong to the postgres user: as root (docker compose run), make the directory theirs and
# restore the database as them; the attachments, which belong to the application's user, are put back as root
# once that has succeeded. Every refusal above has been asked first, as whoever ran it: a refused restore makes
# nothing.
if [ "$(id -u)" = 0 ]; then
    mkdir -p "$PGDATA"
    chown postgres:postgres "$PGDATA"
    chmod 700 "$PGDATA"
    if command -v gosu > /dev/null; then
        gosu postgres env RESTORE_MEDIA=no sh "$0" "$@" || exit $?
    else
        runuser -u postgres -- env RESTORE_MEDIA=no sh "$0" "$@" || exit $?
    fi
    restore_media
    exit 0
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
    echo "recovery_target_timeline = '$along'"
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
    -c "ALTER SYSTEM RESET recovery_target_time" -c "ALTER SYSTEM RESET recovery_target_timeline" > /dev/null || failed "could not take the recovery settings out"
now_on=$(ask -c "SELECT timeline_id FROM pg_control_checkpoint()") || now_on="?"
pg_ctl -D "$PGDATA" -m fast -w stop > /dev/null || failed "could not stop the restored server"
took=$(($(date +%s) - started))

# What it restored to, as PostgreSQL said it: where it stopped, and the last transaction it replayed.
stopped=$(sed -n 's/.*\(recovery stopping .*\)$/\1/p' "$log" | tail -n 1)
replayed=$(sed -n 's/.*last completed transaction was at log time \(.*\)$/\1/p' "$log" | tail -n 1)
echo "restored to ${target}: $(basename "$chosen") (finished $(cut -d' ' -f2 "$chosen/finished")) and the archived WAL," \
     "the last transaction replayed committed at ${replayed:-unknown}; ${stopped:-replayed to the end of the archive};" \
     "now on timeline $now_on, branched from timeline $timeline, which stays in the archive" \
     "(restore_to_time.sh timelines; a moment on it: restore_to_time.sh \"YYYY-MM-DD HH:MM\" $timeline); took ${took}s"
restore_media
