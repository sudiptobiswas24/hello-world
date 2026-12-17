#!/bin/sh
# The attachments' copy beside the WAL (O697), every version a restore to a moment can still want (O706), and no
# more (O705):
#
#   media_copy.sh keep <live> <copy> <versions>          the backup service, every MEDIA_EVERY seconds (backup.sh media)
#   media_copy.sh restore <copy> <versions> <live> <t>   a restore to a moment, after the database (restore_to_time.sh)
#   media_copy.sh prune <live> <copy> <versions> <t>     with the night's base backups (backup.sh, prune_bases)
#
# keep: copies every file of <live> that <copy> lacks or holds another version of (another modification time: a file
# rewritten in place, or one a restore put back older). The bytes it replaces are moved first into
# <versions>/<epoch>_<UTC time>/<path>, a folder named by this copy's own clock and claimed by it alone, so what stood
# before is kept with when it was replaced. A file gone from <live> stays in <copy>, and <copy>/.gone records, as
# "<epoch> <path>", when a copy first saw it gone: its own time says when it was written, not when it went. A file
# back in <live> leaves the record. A <live> with no file while <copy> holds some is refused, nothing recorded: an
# unmounted volume is not every attachment deleted, and recorded as gone they would be pruned a window later.
#
# restore: for the moment t (seconds since the epoch, or latest), puts back into <live> for each file the version that
# stood at t: the oldest replaced version kept after t, else the current copy. A file of <live> with other bytes is
# overwritten (restore_to_time.sh runs keep first, so the copy holds them, and again after, so it records what was
# put back); no file of <live> is removed. A file attached after t comes back too; no record restored to t names it.
#
# prune: t is when the oldest kept base backup finished; restore_to_time.sh restores to no moment before it, so no
# restore the archive can still do wants a version replaced at or before t, or a file first seen gone at or before t
# and not back in <live>. Both go; everything else stays. It is the window the WAL is pruned by, not a second one.
#
# Each file is written under a dot-name and renamed into place: a copy cut short (a power cut, a full disk) never
# bears the file's name, so it is copied again next time. Dot-names are never copied: they are such copies, or the
# copy's own records (.copied, .gone). Prints how many files it copied, put back or removed; any failure exits
# non-zero.
set -eu

TAB=$(printf '\t')
fail() { echo "media_copy: $*" >&2; exit 1; }
usage() {
    echo "usage: media_copy.sh keep <live> <copy> <versions> | restore <copy> <versions> <live> <t>" \
         "| prune <live> <copy> <versions> <t>" >&2
    exit 2
}
work=$(mktemp -d) || fail "cannot make a working folder"
trap 'rm -rf -- "$work"' EXIT

# Every file under a folder that is not a dot-name, by its path within it, one a line, in one order (LC_ALL=C).
files() { (cd "$1" && find . -type f ! -name '.*') | sed 's|^\./||' | LC_ALL=C sort; }
# Writes $1 to $2 under a dot-name, then renames it into place, keeping its modification time.
place() {
    folder=$(dirname "$2")
    part="$folder/.$(basename "$2").part"
    if ! { mkdir -p "$folder" && cp -p -- "$1" "$part" && mv -f -- "$part" "$2"; }; then
        rm -f -- "$part"
        fail "copying $1 to $2 failed"
    fi
}
moment() { case "$1" in ''|*[!0-9]*) return 1 ;; esac; }
# The version folders, oldest first: <epoch>_<UTC time>; anything else there is not one.
folders() { ls "$1" 2> /dev/null | while IFS= read -r name; do moment "${name%%_*}" && echo "$name"; done | sort -n; }

keep() {
    live="$1" copy="$2" versions="$3"
    [ -d "$live" ] || fail "no directory at $live"
    mkdir -p "$copy" "$versions" && copy=$(cd "$copy" && pwd) && versions=$(cd "$versions" && pwd) \
        || fail "cannot make $copy and $versions"
    files "$live" > "$work/live"
    files "$copy" > "$work/held"
    if [ ! -s "$work/live" ] && [ -s "$work/held" ]; then
        fail "no file at all in $live while the copy holds $(wc -l < "$work/held"): is the volume mounted? nothing copied or recorded as gone"
    fi
    # This copy's own folder for what it replaces, by its clock: claimed with mkdir, never shared with another copy.
    while :; do
        now=$(date +%s)
        stamp="${now}_$(date -u -d "@$now" '+%Y-%m-%dT%H%M%SZ')"
        mkdir -- "$versions/$stamp" 2> /dev/null && break
        [ -d "$versions" ] || fail "cannot write $versions"
        sleep 1
    done
    cd "$live"
    copied=0
    while IFS= read -r path; do
        if [ -e "$copy/$path" ]; then
            [ "$path" -nt "$copy/$path" ] || [ "$path" -ot "$copy/$path" ] || continue
            { mkdir -p "$(dirname "$versions/$stamp/$path")" && mv -- "$copy/$path" "$versions/$stamp/$path"; } \
                || fail "keeping the version of $path it replaces in $versions/$stamp failed"
        fi
        place "$path" "$copy/$path"
        copied=$((copied + 1))
    done < "$work/live"
    rmdir -- "$versions/$stamp" 2> /dev/null || true
    # Gone from the volume: when first seen so, kept from the record; a file back on the volume leaves it.
    LC_ALL=C comm -23 "$work/held" "$work/live" > "$work/gone"
    touch "$copy/.gone"
    awk -v now="$now" 'FILENAME == ARGV[1] { at = index($0, " "); first[substr($0, at + 1)] = substr($0, 1, at - 1); next }
                       { print (($0 in first) ? first[$0] : now) " " $0 }' "$copy/.gone" "$work/gone" > "$copy/.gone.part" \
        && mv -f -- "$copy/.gone.part" "$copy/.gone" || fail "recording the files gone from $live failed"
    echo "$copied"
}

restore() {
    copy="$1" versions="$2" live="$3" t="$4"
    [ -d "$copy" ] || fail "no directory at $copy"
    [ "$t" = latest ] || moment "$t" || fail "the moment is seconds since the epoch, or latest, not '$t'"
    mkdir -p "$live" || fail "cannot make $live"
    # Each version folder after t, oldest first, then the current copy: the first to name a file is what stood at t.
    {
        if [ "$t" != latest ] && [ -d "$versions" ]; then
            folders "$versions" | while IFS= read -r folder; do
                [ "${folder%%_*}" -gt "$t" ] || continue
                files "$versions/$folder" | sed "s|^|$versions/$folder$TAB|"
            done
        fi
        files "$copy" | sed "s|^|$copy$TAB|"
    } | awk -F "$TAB" '!seen[$2]++' > "$work/chosen"
    put=0
    while IFS="$TAB" read -r root path; do
        [ -e "$live/$path" ] && cmp -s -- "$root/$path" "$live/$path" && continue
        place "$root/$path" "$live/$path"
        put=$((put + 1))
    done < "$work/chosen"
    echo "$put"
}

prune() {
    live="$1" copy="$2" versions="$3" t="$4"
    [ -d "$live" ] || fail "no directory at $live: nothing pruned"
    moment "$t" || fail "the oldest base backup's moment is seconds since the epoch, not '$t'"
    removed=0
    if [ -d "$versions" ]; then
        for folder in $(folders "$versions"); do
            [ "${folder%%_*}" -le "$t" ] || continue
            removed=$((removed + $(find "$versions/$folder" -type f | wc -l)))
            rm -rf -- "${versions:?}/$folder" || fail "removing $versions/$folder failed"
        done
    fi
    if [ -f "$copy/.gone" ]; then
        : > "$copy/.gone.part"
        while IFS= read -r line; do
            at="${line%% *}" path="${line#* }"
            if moment "$at" && [ "$at" -le "$t" ] && [ ! -e "$live/$path" ]; then
                rm -f -- "$copy/$path" || fail "removing $copy/$path failed"
                removed=$((removed + 1))
            else
                printf '%s\n' "$line" >> "$copy/.gone.part"
            fi
        done < "$copy/.gone"
        mv -f -- "$copy/.gone.part" "$copy/.gone" || fail "recording what was pruned failed"
        find "$copy" -mindepth 1 -type d -empty -delete
    fi
    echo "$removed"
}

case "${1:-}" in
    keep) [ $# -eq 4 ] || usage; keep "$2" "$3" "$4" ;;
    restore) [ $# -eq 5 ] || usage; restore "$2" "$3" "$4" "$5" ;;
    prune) [ $# -eq 5 ] || usage; prune "$2" "$3" "$4" "$5" ;;
    *) usage ;;
esac
