#!/bin/sh
# Nightly backup, run by the `backup` service. Sleeps until BACKUP_AT
# (plant time), dumps the whole database in PostgreSQL's custom format and
# archives the attachments beside it (the `media` volume, at MEDIA_DIR),
# keeps BACKUP_KEEP_DAYS of them, and goes back to sleep.
#
# One backup is two files with one stamp:
#   erp_YYYY-MM-DD_HHMM.dump            the database
#   erp_YYYY-MM-DD_HHMM.media.tar.gz    every attached file
# The database says a file is attached; only the archive holds it.
#
#   docker compose run --rm backup now                 a backup this minute
#   docker compose run --rm backup restore <file>      see restore.sh
#   docker compose run --rm backup drill               the monthly proof: see restore_drill.sh
#   docker compose run --rm backup base                a base backup alone (the first, after archiving starts)
#   docker compose run --rm backup media               the attachments copied beside the WAL, now
#
# Where ERP_WAL_ARCHIVE=yes (the db service archives its WAL into wal/ beside the backups), each night also takes a
# base backup with pg_basebackup into base/erp_YYYY-MM-DD_HHMM/: the database's files, which the archived WAL
# replays onto, to any moment since (restore_to_time.sh). The newest BASE_KEEP are kept, and of the WAL, the
# segment the oldest of them starts from and everything after it: nothing a kept base backup needs goes.
# The attachments are not in the WAL, so between nights the service also copies them beside it, into media/, every
# MEDIA_EVERY seconds (300, as often as archive_timeout finishes a segment): new and changed files only, the bytes a
# changed file replaces kept in media_versions/ under the copy's own time, and a file gone from the volume kept with
# when it was first seen gone (deploy/media_copy.sh keep). restore_to_time.sh puts back the version that stood at its
# moment, and offsite.sh ships media/ and media_versions/ with wal/. Pruning the base backups prunes them too, by the
# same window: a version replaced, or a file gone, before the oldest kept base backup finished (media_copy.sh prune).
#
# Runs as the role that owns the tables (DATABASE_URL here is the owner's, docker-compose.yml): the
# application's own role reads no more than it must and cannot drop the schema a restore replaces. The
# dump keeps the grants to the application's role; its next start (migrate) gives them again regardless.
#
# Not in the backup: ERP_FIELD_KEYS, which seals each login's second factor
# in the database (O255) and each person's PAN, bank account, date of birth,
# UAN and ESI number (O686). A restore needs it as well, or every enrolled
# login sets up its phone again and nobody's particulars can be read; keep
# it off the machine, apart from these.
#
# A backup on the same disk as the database survives a bad import or a
# dropped table. It does not survive the disk. Copy /backups off the
# machine; see RUNBOOK.md.
set -eu

BACKUP_AT="${BACKUP_AT:-02:00}"
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS:-30}"
BACKUP_DIR="${BACKUP_DIR:-/backups}"
MEDIA_DIR="${MEDIA_DIR:-/media}"
BASE_KEEP="${BASE_KEEP:-7}"
MEDIA_EVERY="${MEDIA_EVERY:-300}"
here=$(cd "$(dirname "$0")" && pwd)
WAL_ARCHIVE="${WAL_ARCHIVE:-$BACKUP_DIR/wal}"
BASES="$BACKUP_DIR/base"
case "$BASE_KEEP" in
    ''|*[!0-9]*|0) echo "BASE_KEEP must be a whole number of base backups, one or more, not '$BASE_KEEP'" >&2; exit 2 ;;
esac
case "$MEDIA_EVERY" in
    ''|*[!0-9]*|0) echo "MEDIA_EVERY must be a whole number of seconds, not '$MEDIA_EVERY'" >&2; exit 2 ;;
esac
archiving() { [ "${ERP_WAL_ARCHIVE:-}" = "yes" ]; }
# Where the backups go is a whole path (O343): relative, it means whatever directory the service was
# started from, and retention and the restore then look in another place than the night wrote to.
case "$BACKUP_DIR" in
    /*) ;;
    *) echo "BACKUP_DIR must be an absolute path, not '$BACKUP_DIR'; nothing backed up" >&2; exit 2 ;;
esac

# Says why tonight's backup stopped, and stops it. Every step of dump() asks this by hand rather
# than leaning on `set -e`: the loop calls dump as `dump || ...`, and a shell ignores `set -e` in a
# function called that way, so a failed pg_dump went on to print "backup written" and the retention
# lines deleted every older backup with no new one made (O314).
#
# A failed night takes its own half-written files with it: kept, a disk-full failure added more
# every night until a later success swept them.
failed() {
    echo "$(date '+%F %T') BACKUP FAILED: $*; older backups kept" >&2
    if [ -n "${stamp:-}" ]; then
        rm -rf -- "${target}.partial" "${media}.partial" "${manifest}.partial" "${manifest}.unsorted.partial" \
            "${check}"
    fi
    return 1
}

dump() {
    stamp=$(date +%Y-%m-%d_%H%M)
    target="${BACKUP_DIR}/erp_${stamp}.dump"
    media="${BACKUP_DIR}/erp_${stamp}.media.tar.gz"
    manifest="${BACKUP_DIR}/erp_${stamp}.media.sha256"
    check="${BACKUP_DIR}/erp_${stamp}.checked.partial"
    [ -d "$MEDIA_DIR" ] || { failed "no attachments directory at $MEDIA_DIR: mount the media volume"; return 1; }
    # The database first, then the files (O244): an attachment's file is written before its record is
    # committed, so every record the dump holds has its file by then, and the archive taken after it holds
    # them all. Each part stays .partial until all three are written, so a dump with no archive beside it is
    # never left looking complete.
    pg_dump --format=custom --no-owner --file="${target}.partial" "$DATABASE_URL" \
        || { failed "pg_dump exited $?"; return 1; }
    [ -s "${target}.partial" ] || { failed "pg_dump wrote nothing"; return 1; }
    tar -C "$MEDIA_DIR" -czf "${media}.partial" . || { failed "archiving the attachments exited $?"; return 1; }
    tar -tzf "${media}.partial" > /dev/null || { failed "the attachments archive does not read back"; return 1; }
    # What each archived file is, byte for byte, read from the archive itself: read from the live
    # directory, a scan uploaded between the two was listed and not archived, and the night's backup
    # could not be restored at all. The restore checks every file it puts back against it.
    # No pipe anywhere here: a pipe reports only its last stage, and a sha256sum that failed inside
    # one wrote a manifest of empty hashes that said "backup written" (review of O314). Each file's
    # hash is taken with its status asked, tar fails when one is not, and sort is a step of its own.
    tar -xzf "${media}.partial" --to-command='h=$(sha256sum) || exit 1; printf "%s  %s\n" "${h%% *}" "$TAR_FILENAME"' \
        > "${manifest}.unsorted.partial" || { failed "hashing the archived attachments exited $?"; return 1; }
    sort -k2 -o "${manifest}.partial" "${manifest}.unsorted.partial" || { failed "sorting the manifest exited $?"; return 1; }
    rm -f -- "${manifest}.unsorted.partial"
    # The night's set counts only once it verifies as the restore will check it: every archived file,
    # read from the archive once more, matched against the manifest, strictly. Read as a stream (O344):
    # unpacked beside the backups, the check needed room on the backup disk for a second copy of every
    # attachment while it ran. The hash here is asked as `sha256sum -`, a call
    # of its own, and each file must appear in the manifest at that hash, and the manifest list no
    # file the archive does not hold: a plant with nothing attached has an empty manifest and an
    # archive with no file, and a file in an archive whose manifest is empty fails here.
    MANIFEST="${manifest}.partial" tar -xzf "${media}.partial" \
        --to-command='h=$(sha256sum -) || exit 1; grep -Fxq -- "${h%% *}  $TAR_FILENAME" "$MANIFEST" || exit 1; echo "$TAR_FILENAME"' \
        > "$check" || { failed "the manifest does not verify against the archive"; return 1; }
    [ "$(wc -l < "$check")" -eq "$(wc -l < "${manifest}.partial")" ] \
        || { failed "the manifest lists a file the archive does not hold"; return 1; }
    rm -f -- "$check"
    # Renamed only once complete, so a half-written file is never taken
    # for a backup.
    mv "${manifest}.partial" "$manifest" && mv "${media}.partial" "$media" && mv "${target}.partial" "$target" \
        || { failed "renaming tonight's files into place"; return 1; }
    echo "$(date '+%F %T') backup written: $target ($(du -h "$target" | cut -f1)), $media ($(du -h "$media" | cut -f1), $(tar -tzf "$media" | grep -vc '/$') files)"
    # Only now, with tonight's three files in place and verified, does anything older go.
    find "$BACKUP_DIR" -name 'erp_*.dump' -mtime +"$BACKUP_KEEP_DAYS" -delete
    find "$BACKUP_DIR" -name 'erp_*.media.tar.gz' -mtime +"$BACKUP_KEEP_DAYS" -delete
    find "$BACKUP_DIR" -name 'erp_*.media.sha256' -mtime +"$BACKUP_KEEP_DAYS" -delete
    find "$BACKUP_DIR" -name '*.partial' -mmin +60 -delete
}

# A base backup: the cluster's files as pg_basebackup copies them (tar, gzip), with the WAL that makes them
# consistent, so one base backup restores even without the archive. Like the dump, it is .partial until it reads
# back whole, and only then does anything older go.
base_failed() {
    echo "$(date '+%F %T') BASE BACKUP FAILED: $*; older base backups and their WAL kept" >&2
    [ -n "${base:-}" ] && rm -rf -- "${base}.partial"
    return 1
}

basebackup() {
    base="${BASES}/erp_$(date +%Y-%m-%d_%H%M)"
    mkdir -p "$BASES" || { base_failed "cannot make $BASES"; return 1; }
    [ -d "$WAL_ARCHIVE" ] || { base_failed "no WAL archive at $WAL_ARCHIVE: a base backup is nothing to replay onto"; return 1; }
    [ ! -e "$base" ] || { base_failed "$base already exists"; return 1; }
    rm -rf -- "${base}.partial"
    pg_basebackup --dbname="$DATABASE_URL" --pgdata="${base}.partial" --format=tar --gzip --wal-method=stream \
        --checkpoint=fast --label="$(basename "$base")" \
        || { base_failed "pg_basebackup exited $?"; return 1; }
    # Written by our clock once pg_basebackup has returned, which is after the backup's own end: a restore to a
    # moment after this can start from it, never one before.
    finished=$(date +%s)
    tar -xzOf "${base}.partial/base.tar.gz" backup_label > "${base}.partial/backup_label" \
        || { base_failed "its base.tar.gz does not read back"; return 1; }
    tar -tzf "${base}.partial/pg_wal.tar.gz" > /dev/null || { base_failed "its pg_wal.tar.gz does not read back"; return 1; }
    # pg_basebackup makes its folder for its own user alone, here root; the restore runs as postgres and must read
    # it, as it reads the dumps beside it.
    chmod -R go+rX "${base}.partial" || { base_failed "could not make it readable to the restore"; return 1; }
    # The first segment it needs, as the backup itself says: pruning keeps that one and everything after it.
    start=$(sed -n 's/^START WAL LOCATION: .* (file \([0-9A-F]\{24\}\))$/\1/p' "${base}.partial/backup_label")
    [ -n "$start" ] || { base_failed "its backup_label names no starting WAL segment"; return 1; }
    printf '%s %s %s\n' "$finished" "$(date -d "@$finished" '+%Y-%m-%dT%H:%M:%S%z')" "$start" > "${base}.partial/finished" \
        && mv "${base}.partial" "$base" || { base_failed "putting $base in place"; return 1; }
    echo "$(date '+%F %T') base backup written: $base ($(du -sh "$base" | cut -f1)), replays from WAL $start"
    prune_bases
}

# The newest BASE_KEEP base backups stay; then every WAL segment before the one the oldest kept starts from goes
# (pg_archivecleanup, on every timeline; .history files stay). A base backup with no `finished` line is not one.
prune_bases() {
    total=0
    for kept in "$BASES"/erp_*; do
        [ -f "$kept/finished" ] && total=$((total + 1))
    done
    over=$((total - BASE_KEEP))
    oldest=""
    for kept in "$BASES"/erp_*; do
        [ -f "$kept/finished" ] || continue
        if [ "$over" -gt 0 ]; then
            rm -rf -- "$kept" || { echo "could not retire $kept" >&2; return 1; }
            echo "$(date '+%F %T') base backup retired: $kept"
            over=$((over - 1))
            continue
        fi
        oldest="$kept"
        break
    done
    [ -n "$oldest" ] || return 0
    pg_archivecleanup "$WAL_ARCHIVE" "$(cut -d' ' -f3 "$oldest/finished")" \
        || { echo "$(date '+%F %T') WAL PRUNING FAILED: pg_archivecleanup exited $?; all WAL kept" >&2; return 1; }
    # A copy archive_wal.sh began and did not finish (its dot-name); PostgreSQL has since retried it.
    find "$WAL_ARCHIVE" -maxdepth 1 -type f -name '.*' -mmin +60 -delete
    find "$BASES" -maxdepth 1 -name '*.partial' -mmin +60 -exec rm -rf {} +
    # The attachments by the same window: no restore can be to a moment before the oldest kept base backup finished.
    [ -d "$BACKUP_DIR/media" ] || return 0
    pruned=$(sh "$here/media_copy.sh" prune "$MEDIA_DIR" "$BACKUP_DIR/media" "$BACKUP_DIR/media_versions" \
        "$(cut -d' ' -f1 "$oldest/finished")") \
        || { echo "$(date '+%F %T') ATTACHMENTS PRUNING FAILED: every version and gone file kept" >&2; return 1; }
    [ "$pruned" = 0 ] || echo "$(date '+%F %T') attachments pruned beside the WAL: $pruned files from before $(basename "$oldest")"
}

# The attachments beside the WAL (media/), and when they were last copied (media/.copied: epoch, time, files copied).
copy_media() {
    copied=$(sh "$here/media_copy.sh" keep "$MEDIA_DIR" "$BACKUP_DIR/media" "$BACKUP_DIR/media_versions") \
        || { echo "$(date '+%F %T') ATTACHMENTS COPY FAILED: the copy beside the WAL is as it was; tried again in ${MEDIA_EVERY}s" >&2; return 1; }
    printf '%s %s %s\n' "$(date +%s)" "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$copied" > "$BACKUP_DIR/media/.copied.part" \
        && mv "$BACKUP_DIR/media/.copied.part" "$BACKUP_DIR/media/.copied" \
        || { echo "$(date '+%F %T') ATTACHMENTS COPY FAILED: could not record it" >&2; return 1; }
    [ "$copied" = 0 ] || echo "$(date '+%F %T') attachments copied beside the WAL: $copied"
}

case "${1:-}" in
    now) dump; if archiving; then basebackup; fi; exit 0 ;;
    base) basebackup; exit 0 ;;
    media) copy_media; exit $? ;;
    restore) shift; exec /deploy/restore.sh "$@" ;;
    drill) exec /deploy/restore_drill.sh ;;
    "") ;;
    *) echo "usage: backup.sh [now | base | media | restore /backups/<file>.dump | drill]" >&2; exit 2 ;;
esac

while true; do
    now=$(date +%s)
    next=$(date -d "today $BACKUP_AT" +%s)
    [ "$next" -le "$now" ] && next=$(date -d "tomorrow $BACKUP_AT" +%s)
    echo "$(date '+%F %T') next backup at $(date -d "@$next" '+%F %T')"
    # Until then, where the WAL is archived, the attachments are copied beside it every MEDIA_EVERY seconds, by the
    # clock; without the archive one sleep reaches the night.
    while true; do
        if archiving; then copy_media || true; fi
        nap=$((next - $(date +%s)))
        [ "$nap" -gt 0 ] || break
        if archiving && [ "$nap" -gt "$MEDIA_EVERY" ]; then nap=$MEDIA_EVERY; fi
        sleep "$nap"
        archiving || break
    done
    # dump() has said why on stderr; the loop goes on to tomorrow's attempt.
    dump || true
    # The base backup is the night's second half, asked whether the dump went or not: each is a way back alone.
    if archiving; then basebackup || true; fi
done
