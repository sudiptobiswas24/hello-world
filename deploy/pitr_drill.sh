#!/bin/sh
# The proof that a restore to a moment works, on a scratch cluster of its own (never the plant's database):
#
#   sudo deploy/pitr_drill.sh /path/to/an/empty/scratch/folder
#
# Makes a cluster in <folder>/pg on DRILL_PORT (5499), listening on a socket in <folder>/run only, archiving with
# deploy/archive_wal.sh into <folder>/backups/wal, its attachments in <folder>/media. Writes 100 rows at t1 and
# attaches a file; takes a base backup with deploy/backup.sh; writes 100 rows at t2 and attaches a second file, after
# the night's backup, which the five-minute copy (backup.sh media) takes beside the WAL; waits for the next minute, which is the moment to restore to; writes 100 rows at t3
# and rewrites scan_t2.pdf in place under its name, copied again (O706: the copy keeps the bytes it replaced);
# waits for the minute after, a second moment, and writes 100 rows at t4; finishes the segment; stops the cluster
# and deletes its data directory, as a lost disk would. Then asks deploy/restore_to_time.sh for a moment before the
# oldest base backup and one after the archive (both refused) and for the first noted minute, timed; starts what it
# restored, and counts: t1 and t2 back, t3 not, and both attached files back, scan_t2.pdf with the bytes it had at
# the moment, not the rescan's. It writes a row on that new timeline, then goes back to the history
# it left: the second minute along timeline 1, where t3 is back, and the rescan, and neither t4 nor the new timeline's row is. Stops
# and removes the cluster, and exits non-zero on any count that is not so. Needs PostgreSQL 16's server binaries
# (PG_BIN).
set -eu

DRILL="${1:?usage: pitr_drill.sh <empty scratch folder>}"
PORT="${DRILL_PORT:-5499}"
PG_BIN="${PG_BIN:-/usr/lib/postgresql/16/bin}"
here=$(cd "$(dirname "$0")" && pwd)
export PATH="$PG_BIN:$PATH" TZ="${PLANT_TZ:-Asia/Kolkata}"
export PGDATA="$DRILL/pg" BACKUP_DIR="$DRILL/backups" WAL_ARCHIVE="$DRILL/backups/wal" MEDIA_DIR="$DRILL/media"
export RESTORE_PORT="$PORT" RESTORE_SOCKETS="$DRILL/run" RESTORE_USER=postgres RESTORE_CONFIRM=yes
export ARCHIVE_COMMAND="$here/archive_wal.sh %p %f" PLANT_TZ="$TZ"

[ -x "$PG_BIN/initdb" ] || { echo "no PostgreSQL server binaries in $PG_BIN" >&2; exit 2; }
[ ! -e "$PGDATA" ] && [ ! -e "$BACKUP_DIR" ] || { echo "$DRILL holds a cluster already: remove it first" >&2; exit 2; }
# Run as postgres; root hands over (the server refuses to run as root).
if [ "$(id -u)" = 0 ]; then
    as() { runuser -u postgres -- env PATH="$PATH" TZ="$TZ" WAL_ARCHIVE="$WAL_ARCHIVE" "$@"; }
else
    as() { "$@"; }
fi
say() { echo "$(date '+%H:%M:%S') $*"; }
sql() { as psql -X -q -At -h "$RESTORE_SOCKETS" -p "$PORT" -U postgres -d postgres -v ON_ERROR_STOP=1 -c "$1"; }
start() {
    as pg_ctl -D "$PGDATA" -l "$DRILL/server.log" -w start -o "-p $PORT -c listen_addresses='' \
-c unix_socket_directories='$RESTORE_SOCKETS' -c wal_level=replica -c archive_mode=on \
-c archive_command='$ARCHIVE_COMMAND' -c archive_timeout=300" > /dev/null
}
cleanup() {
    [ -f "$PGDATA/postmaster.pid" ] && as pg_ctl -D "$PGDATA" -m immediate -w stop > /dev/null 2>&1 || true
    rm -rf -- "$PGDATA" "$BACKUP_DIR" "$RESTORE_SOCKETS" "$MEDIA_DIR"
}
trap cleanup EXIT

mkdir -p "$DRILL" "$WAL_ARCHIVE" "$RESTORE_SOCKETS" "$MEDIA_DIR/2026/12"
chown postgres:postgres "$DRILL" "$WAL_ARCHIVE" "$BACKUP_DIR" "$RESTORE_SOCKETS" 2> /dev/null || true
install -d -o postgres -g postgres -m 700 "$PGDATA" 2> /dev/null || mkdir -m 700 "$PGDATA"
as initdb -D "$PGDATA" -U postgres --auth=trust > "$DRILL/initdb.log"
start
say "scratch cluster on port $PORT, archiving to $WAL_ARCHIVE"
sql "CREATE TABLE drill (id serial PRIMARY KEY, phase text NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp())"
sql "INSERT INTO drill (phase) SELECT 't1' FROM generate_series(1, 100)"
echo "scanned at t1" > "$MEDIA_DIR/2026/12/scan_t1.pdf"
say "t1: 100 rows, scan_t1.pdf attached"
# As whoever runs the drill (root), as the backup container runs it: the restore, as postgres, must still read it.
env BACKUP_DIR="$BACKUP_DIR" DATABASE_URL="host=$RESTORE_SOCKETS port=$PORT user=postgres dbname=postgres" \
    ERP_WAL_ARCHIVE=yes sh "$here/backup.sh" base
sql "INSERT INTO drill (phase) SELECT 't2' FROM generate_series(1, 100)"
echo "scanned at t2" > "$MEDIA_DIR/2026/12/scan_t2.pdf"
say "t2: 100 rows, last at $(sql "SELECT max(at) FROM drill WHERE phase = 't2'"), scan_t2.pdf attached"
# The five-minute copy of the attachments beside the WAL, as the backup service runs it between nights.
env BACKUP_DIR="$BACKUP_DIR" MEDIA_DIR="$MEDIA_DIR" ERP_WAL_ARCHIVE=yes sh "$here/backup.sh" media
say "attachments copied beside the WAL: $(find "$BACKUP_DIR/media" -type f ! -name '.*' | wc -l) files, recorded $(cut -d' ' -f2 "$BACKUP_DIR/media/.copied")"
# The moment is a whole minute: the next one to begin after t2, waited for, so t2 is before it and t3 after.
now=$(date +%s)
sleep $((60 - now % 60 + 1))
target=$(date -d "@$(( $(date +%s) / 60 * 60 ))" '+%Y-%m-%d %H:%M')
say "the moment noted: $target"
sql "INSERT INTO drill (phase) SELECT 't3' FROM generate_series(1, 100)"
say "t3: 100 rows, first at $(sql "SELECT min(at) FROM drill WHERE phase = 't3'")"
# O706: the same name rewritten in place after the moment; the copy keeps the bytes it replaces, under its own time.
echo "rescanned at t3" > "$MEDIA_DIR/2026/12/scan_t2.pdf"
env BACKUP_DIR="$BACKUP_DIR" MEDIA_DIR="$MEDIA_DIR" ERP_WAL_ARCHIVE=yes sh "$here/backup.sh" media
say "scan_t2.pdf rewritten in place and copied again; versions kept: $(find "$BACKUP_DIR/media_versions" -type f | wc -l)"
# The second moment, for the way back to this history after a restore has left it: t3 before it, t4 after.
sleep $((60 - $(date +%s) % 60 + 1))
second=$(date -d "@$(( $(date +%s) / 60 * 60 ))" '+%Y-%m-%d %H:%M')
say "the second moment noted: $second"
sql "INSERT INTO drill (phase) SELECT 't4' FROM generate_series(1, 100)"
say "t4: 100 rows, first at $(sql "SELECT min(at) FROM drill WHERE phase = 't4'")"
segment=$(sql "SELECT pg_walfile_name(pg_switch_wal())")
# Until the switched segment is in the archive: the stop would ship it anyway, but this is the proof that it went.
for _ in $(seq 1 60); do
    [ -f "$WAL_ARCHIVE/$segment" ] && break
    sleep 1
done
[ -f "$WAL_ARCHIVE/$segment" ] || { echo "$segment never reached the archive" >&2; exit 1; }
say "segment $segment switched and archived; archiver: $(sql "SELECT archived_count || ' archived, ' || failed_count || ' failed' FROM pg_stat_archiver")"
as pg_ctl -D "$PGDATA" -m fast -w stop > /dev/null
rm -rf -- "$PGDATA" "$MEDIA_DIR"
mkdir -p "$MEDIA_DIR"
say "cluster stopped, its data directory and its attachments deleted (an empty media volume in their place)"

refused() {
    if sh "$here/restore_to_time.sh" "$1" 2> "$DRILL/refusal.txt"; then
        echo "restore_to_time.sh $1 was not refused" >&2
        exit 1
    fi
    say "refused $1: $(cat "$DRILL/refusal.txt")"
}
refused "$(date -d "@$((now - 86400))" '+%Y-%m-%d %H:%M')"
refused "$(date -d "@$((now + 86400))" '+%Y-%m-%d %H:%M')"
refused "15/12/2026 17:30"
[ ! -e "$PGDATA" ] || [ -z "$(ls -A "$PGDATA")" ] || { echo "a refused restore wrote into $PGDATA" >&2; exit 1; }

began=$(date +%s)
sh "$here/restore_to_time.sh" "$target"
say "restore_to_time.sh took $(($(date +%s) - began))s by the clock outside it"
start
counts=$(sql "SELECT string_agg(phase || '=' || n, ' ' ORDER BY phase) FROM (SELECT phase, count(*) AS n FROM drill GROUP BY phase) c")
say "restored rows: $counts"
media=$(cat "$MEDIA_DIR/2026/12/scan_t1.pdf" "$MEDIA_DIR/2026/12/scan_t2.pdf" 2> /dev/null | tr '\n' ';' || true)
say "restored attachments: $media"
[ "$media" = "scanned at t1;scanned at t2;" ] \
    || { echo "DRILL FAILED: expected scan_t1.pdf and scan_t2.pdf back, found '$media'" >&2; exit 1; }
say "timeline $(sql "SELECT timeline_id FROM pg_control_checkpoint()"), in recovery: $(sql "SELECT pg_is_in_recovery()")"
sql "INSERT INTO drill (phase) VALUES ('after')"
history=$(sql "SELECT pg_walfile_name(pg_switch_wal())")
for _ in $(seq 1 60); do
    [ -f "$WAL_ARCHIVE/$history" ] && break
    sleep 1
done
say "after the restore it writes and archives: $(ls "$WAL_ARCHIVE" | grep -c '') files in the archive, $(ls "$WAL_ARCHIVE" | grep '\.history$' | tr '\n' ' ')"
[ "$counts" = "t1=100 t2=100" ] || { echo "DRILL FAILED: expected t1=100 t2=100, found $counts" >&2; exit 1; }
[ -f "$WAL_ARCHIVE/$history" ] || { echo "DRILL FAILED: the restored server's $history was not archived" >&2; exit 1; }

# The way back: the restore was to the wrong moment, and the history it left (timeline 1, with t3 and t4) is wanted.
as pg_ctl -D "$PGDATA" -m fast -w stop > /dev/null
sh "$here/restore_to_time.sh" timelines | while IFS= read -r line; do say "$line"; done
sh "$here/restore_to_time.sh" "$second" 1
start
again=$(sql "SELECT string_agg(phase || '=' || n, ' ' ORDER BY phase) FROM (SELECT phase, count(*) AS n FROM drill GROUP BY phase) c")
say "restored along timeline 1 to $second: $again; now timeline $(sql "SELECT timeline_id FROM pg_control_checkpoint()")"
[ "$again" = "t1=100 t2=100 t3=100" ] \
    || { echo "DRILL FAILED: back along timeline 1, expected t1=100 t2=100 t3=100, found $again" >&2; exit 1; }
rescan=$(cat "$MEDIA_DIR/2026/12/scan_t2.pdf" 2> /dev/null || true)
say "scan_t2.pdf at $second: $rescan"
[ "$rescan" = "rescanned at t3" ] \
    || { echo "DRILL FAILED: at $second scan_t2.pdf should hold the rescan, found '$rescan'" >&2; exit 1; }
say "DRILL PASSED: t1 and t2 restored, t3 not, and the file attached after the night's backup, as it stood then; then back along timeline 1, t3 restored with the rescan, and neither t4 nor timeline 2's row"
