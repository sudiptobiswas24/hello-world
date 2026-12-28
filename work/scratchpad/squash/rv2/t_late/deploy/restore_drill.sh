#!/bin/sh
# The monthly proof that a backup restores (the review panel: "a backup that has never been restored is a hope"):
#
#   docker compose run --rm backup drill
#
# Restores the newest backup into a scratch database beside the live one, checks every attachment in its archive
# against the manifest, counts what came back, drops the scratch database, and writes what it found and how long
# it took to drills/last_drill beside the backups. The live database and the attachments are not touched. The
# Health screen and the morning checks read that file: a drill older than 35 days is listed until the next one.
#
# A drill that fails writes drills/last_failure instead, and says why on stderr.
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
DRILLS="$BACKUP_DIR/drills"
# Named by whoever runs it, or by its own process: a test names its own, and asks only after that one (g109).
scratch="${ERP_DRILL_SCRATCH:-erp_drill_$$}"
scratch_url="${DATABASE_URL%/*}/$scratch"

failed() {
    echo "$(date '+%F %T') RESTORE DRILL FAILED: $*" >&2
    printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" > "$DRILLS/last_failure" || true
    psql --quiet --no-psqlrc "$DATABASE_URL" -c "DROP DATABASE IF EXISTS $scratch" > /dev/null 2>&1 || true
    exit 1
}

mkdir -p "$DRILLS"
# The newest by name: a backup's name is its stamp (erp_YYYY-MM-DD_HHMM), so the last in order is the latest.
newest=""
for dump in "$BACKUP_DIR"/erp_*.dump; do
    [ -e "$dump" ] && newest="$dump"
done
[ -n "$newest" ] || failed "no backup in $BACKUP_DIR to restore"
archive="${newest%.dump}.media.tar.gz"
manifest="${newest%.dump}.media.sha256"
started=$(date +%s)

pg_restore --list "$newest" > /dev/null || failed "$(basename "$newest") is not a readable backup"
# An empty database, and everything in the dump but a public schema of its own if it carries one (an empty
# database has it already): pg_restore then stops at the first error, so a drill that passes restored everything.
psql --quiet --no-psqlrc --set=ON_ERROR_STOP=1 "$DATABASE_URL" -c "CREATE DATABASE $scratch TEMPLATE template0" \
    > /dev/null || failed "could not make the scratch database $scratch"
pg_restore --list "$newest" > "$DRILLS/.contents" || failed "could not list $(basename "$newest")"
grep -v ' SCHEMA - public ' "$DRILLS/.contents" > "$DRILLS/.restore" || failed "$(basename "$newest") holds nothing"
pg_restore --no-owner --no-privileges --exit-on-error --use-list="$DRILLS/.restore" --dbname="$scratch_url" \
    "$newest" || failed "pg_restore of $(basename "$newest") exited $?"
rm -f -- "$DRILLS/.contents" "$DRILLS/.restore"
entries=$(psql --no-psqlrc -tA --set=ON_ERROR_STOP=1 "$scratch_url" \
    -c "SELECT count(*) FROM accounting_journalentry") || failed "the restored books do not read"
attachments=$(psql --no-psqlrc -tA --set=ON_ERROR_STOP=1 "$scratch_url" \
    -c "SELECT count(*) FROM core_attachment") || failed "the restored attachments do not read"
psql --quiet --no-psqlrc --set=ON_ERROR_STOP=1 "$DATABASE_URL" -c "DROP DATABASE $scratch" > /dev/null \
    || failed "could not drop the scratch database $scratch"

# Every archived file, read from the archive and matched against the manifest, as the restore checks it. No pipe:
# a pipe reports only its last stage, and a tar that failed inside one would count as checked (O314's lesson).
[ -f "$archive" ] && [ -f "$manifest" ] || failed "$(basename "$newest") has no attachments archive and manifest beside it"
MANIFEST="$manifest" tar -xzf "$archive" \
    --to-command='h=$(sha256sum -) || exit 1; grep -Fxq -- "${h%% *}  $TAR_FILENAME" "$MANIFEST" || exit 1; echo x' \
    > "$DRILLS/.matched" || failed "an attachment in the archive does not match its manifest"
files=$(wc -l < "$DRILLS/.matched")
rm -f -- "$DRILLS/.matched"
listed=$(wc -l < "$manifest")
[ "$files" -eq "$listed" ] || failed "the archive holds $files files and the manifest lists $listed"

took=$(( $(date +%s) - started ))
said="$(date '+%Y-%m-%dT%H:%M:%S%z') $(basename "$newest") restored in ${took}s: $entries journal entries, $attachments attachments on record, $files files matched"
printf '%s\n' "$said" > "$DRILLS/last_drill.partial" && mv "$DRILLS/last_drill.partial" "$DRILLS/last_drill" \
    || failed "could not record the drill"
rm -f -- "$DRILLS/last_failure"
echo "$said"
