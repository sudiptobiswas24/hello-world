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
#   docker compose run --rm offsite now     a copy this minute
set -eu

# The image is rclone's (Alpine): its busybox date reads a bare HH:MM as today and @seconds, and no more, so those
# are the only forms used here; a moment is written with an explicit format rather than -I.
stamp() { date '+%Y-%m-%dT%H:%M:%S%z'; }

OFFSITE_AT="${OFFSITE_AT:-03:30}"
OFFSITE_REMOTE="${OFFSITE_REMOTE:-erpvault:}"
BACKUP_DIR="${BACKUP_DIR:-/backups}"
STAMPS="$BACKUP_DIR/offsite"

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

case "${1:-}" in
    now) copy; exit $? ;;
    "") ;;
    *) echo "usage: offsite.sh [now]" >&2; exit 2 ;;
esac

while true; do
    now=$(date +%s)
    next=$(date -d "$OFFSITE_AT" +%s)
    [ "$next" -le "$now" ] && next=$((next + 86400))
    echo "$(date '+%F %T') next off-site copy at $(date -d "@$next" '+%F %T')"
    sleep $((next - now))
    copy || true
done
