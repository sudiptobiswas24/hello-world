#!/bin/sh
# The nightly copy off the premises, run by the `offsite` service (docker compose --profile offsite up -d). Sleeps
# until OFFSITE_AT (plant time, after the night's backup), copies the last two days' backups to OFFSITE_REMOTE with
# rclone, looks that the newest arrived, and writes offsite/last_copy beside the backups. The Health screen reads
# that file: a copy older than thirty hours is listed, and go_live_check refuses a plant that sends none.
#
# Until this ran as a service the copy was a root cron line nobody looked at (the review panel's security seat).
#
# OFFSITE_REMOTE is an rclone `crypt` remote over the storage (RUNBOOK.md, "The copy off the premises"), so what
# leaves the plant is encrypted with keys that never leave it. The storage's region is in India: the Companies
# (Accounts) Rules keep a daily backup of books kept electronically on servers in India.
#
# Where the db service archives its WAL (wal/ beside the backups, docker-compose.yml), the archive and the base
# backups (base/) go too, every OFFSITE_WAL_EVERY seconds rather than nightly: what a fire loses is then at most the
# five minutes a segment waits to be finished (archive_timeout) plus this interval and one copy's own time
# (RUNBOOK.md, "Restoring to a moment"). Each copy is asked of the far side and written to offsite/last_wal_copy.
# The attachments the backup service copies beside the WAL (media/, every MEDIA_EVERY seconds) go with it, and the
# versions it kept of files changed since (media_versions/), which a restore to an earlier moment puts back.
#
#   docker compose run --rm offsite now     a copy this minute (the night's, then the WAL's)
#   docker compose run --rm offsite wal     the WAL archive and base backups alone
set -eu

# The image is rclone's (Alpine): its busybox date reads a bare HH:MM as today and @seconds, and no more, so those
# are the only forms used here; a moment is written with an explicit format rather than -I.
stamp() { date '+%Y-%m-%dT%H:%M:%S%z'; }

OFFSITE_AT="${OFFSITE_AT:-03:30}"
OFFSITE_REMOTE="${OFFSITE_REMOTE:-erpvault:}"
BACKUP_DIR="${BACKUP_DIR:-/backups}"
STAMPS="$BACKUP_DIR/offsite"
OFFSITE_WAL_EVERY="${OFFSITE_WAL_EVERY:-300}"
case "$OFFSITE_WAL_EVERY" in
    ''|*[!0-9]*|0) echo "OFFSITE_WAL_EVERY must be a whole number of seconds, not '$OFFSITE_WAL_EVERY'" >&2; exit 2 ;;
esac

# A folder on the far side: erpvault: + wal is erpvault:wal, a path remote gains a /.
far() {
    case "$OFFSITE_REMOTE" in
        *:) printf '%s%s' "$OFFSITE_REMOTE" "$1" ;;
        *) printf '%s/%s' "${OFFSITE_REMOTE%/}" "$1" ;;
    esac
}

failed() {
    echo "$(date '+%F %T') OFF-SITE COPY FAILED: $*" >&2
    printf '%s %s\n' "$(stamp)" "$*" > "$STAMPS/last_failure" || true
    return 1
}

copy() {
    mkdir -p "$STAMPS" || { echo "cannot write $STAMPS" >&2; return 1; }
    newest=""
    for dump in "$BACKUP_DIR"/erp_*.dump; do
        [ -e "$dump" ] && newest="$dump"
    done
    [ -n "$newest" ] || { failed "no backup in $BACKUP_DIR to copy"; return 1; }
    name=$(basename "$newest")
    # copy, not sync: a backup deleted here, by accident or by BACKUP_KEEP_DAYS, stays there.
    rclone copy "$BACKUP_DIR" "$OFFSITE_REMOTE" --max-age 48h --include 'erp_*' \
        || { failed "rclone copy exited $?"; return 1; }
    # What the far side holds now, asked of it rather than assumed from the copy's exit.
    rclone lsf "$OFFSITE_REMOTE" --include "$name" > "$STAMPS/.listed" \
        || { failed "rclone lsf exited $?"; return 1; }
    grep -Fxq -- "$name" "$STAMPS/.listed" || { failed "$name is not on the far side after the copy"; return 1; }
    rm -f -- "$STAMPS/.listed" "$STAMPS/last_failure"
    printf '%s %s\n' "$(stamp)" "$name" > "$STAMPS/last_copy.partial" \
        && mv "$STAMPS/last_copy.partial" "$STAMPS/last_copy" || { failed "could not record the copy"; return 1; }
    echo "$(date '+%F %T') off-site copy holds $name"
}

wal_failed() {
    echo "$(date '+%F %T') OFF-SITE WAL COPY FAILED: $*" >&2
    printf '%s %s\n' "$(stamp)" "$*" > "$STAMPS/last_wal_failure" || true
    return 1
}

# The WAL archive, then the base backups and the attachments beside them (copy, not sync: what pruning removes here
# stays there). The newest segment by name is the latest (timeline, then position); it is looked for on the far
# side after the copy.
ship_wal() {
    [ -d "$BACKUP_DIR/wal" ] || return 0
    mkdir -p "$STAMPS" || { echo "cannot write $STAMPS" >&2; return 1; }
    newest=""
    for segment in "$BACKUP_DIR"/wal/[0-9A-F]*; do
        [ -f "$segment" ] && newest=$(basename "$segment")
    done
    # A dot-name is a copy archive_wal.sh has not finished.
    rclone copy "$BACKUP_DIR/wal" "$(far wal)" --exclude '.*' || { wal_failed "rclone copy of wal exited $?"; return 1; }
    if [ -d "$BACKUP_DIR/base" ]; then
        rclone copy "$BACKUP_DIR/base" "$(far base)" --exclude '*.partial/**' \
            || { wal_failed "rclone copy of base exited $?"; return 1; }
    fi
    # A dot-name is a file media_copy.sh has not finished, or the copy's own record.
    if [ -d "$BACKUP_DIR/media" ]; then
        rclone copy "$BACKUP_DIR/media" "$(far media)" --exclude '.*' \
            || { wal_failed "rclone copy of media exited $?"; return 1; }
    fi
    if [ -d "$BACKUP_DIR/media_versions" ]; then
        rclone copy "$BACKUP_DIR/media_versions" "$(far media_versions)" --exclude '.*' \
            || { wal_failed "rclone copy of media_versions exited $?"; return 1; }
    fi
    if [ -n "$newest" ]; then
        rclone lsf "$(far wal)" --include "$newest" > "$STAMPS/.wal_listed" || { wal_failed "rclone lsf exited $?"; return 1; }
        grep -Fxq -- "$newest" "$STAMPS/.wal_listed" || { wal_failed "$newest is not on the far side after the copy"; return 1; }
        rm -f -- "$STAMPS/.wal_listed"
    fi
    rm -f -- "$STAMPS/last_wal_failure"
    printf '%s %s\n' "$(stamp)" "${newest:-nothing archived yet}" > "$STAMPS/last_wal_copy.partial" \
        && mv "$STAMPS/last_wal_copy.partial" "$STAMPS/last_wal_copy" || { wal_failed "could not record the copy"; return 1; }
}

case "${1:-}" in
    now) copy; ship_wal; exit $? ;;
    wal) ship_wal; exit $? ;;
    "") ;;
    *) echo "usage: offsite.sh [now | wal]" >&2; exit 2 ;;
esac

next_night() {
    next=$(date -d "$OFFSITE_AT" +%s)
    [ "$next" -le "$(date +%s)" ] && next=$((next + 86400))
    echo "$(date '+%F %T') next off-site copy at $(date -d "@$next" '+%F %T')" >&2
    echo "$next"
}

night=$(next_night)
while true; do
    if [ "$(date +%s)" -ge "$night" ]; then
        copy || true
        night=$(next_night)
    fi
    # Without a WAL archive here, the night's copy is all there is to wait for.
    wait=$((night - $(date +%s)))
    if [ -d "$BACKUP_DIR/wal" ]; then
        ship_wal || true
        wait=$((night - $(date +%s)))
        [ "$wait" -gt "$OFFSITE_WAL_EVERY" ] && wait=$OFFSITE_WAL_EVERY
    fi
    [ "$wait" -gt 0 ] && sleep "$wait"
done
