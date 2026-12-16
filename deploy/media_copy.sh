#!/bin/sh
# Copies every attached file in FROM that TO lacks, or holds an older copy of, into TO, and never deletes there:
#
#   media_copy.sh /media /backups/media      the backup service, every MEDIA_EVERY seconds (backup.sh media)
#   media_copy.sh /backups/media /media      a restore to a moment, after the database (restore_to_time.sh)
#
# An attachment is only ever added (Django's storage gives a new file a free name, never another's), so the copy
# beside the WAL holds every file attached up to its last cycle, and a restore to any moment since finds each file
# its records name. A file attached after the moment comes back too; no record names it.
#
# Each file is written under a dot-name and renamed into place: a copy cut short (a power cut, a full disk) never
# bears the file's name, so it is copied again next time. Dot-names are never copied: they are such copies, or the
# copy's own record (.copied). Prints how many files it copied; any failure exits non-zero.
set -eu

from="${1:?usage: media_copy.sh <from> <to>}"
to="${2:?usage: media_copy.sh <from> <to>}"
[ -d "$from" ] || { echo "media_copy: no directory at $from" >&2; exit 1; }
mkdir -p "$to" && to=$(cd "$to" && pwd) || { echo "media_copy: cannot make $to" >&2; exit 1; }
cd "$from"
find . -type f ! -name '.*' | {
    copied=0
    while IFS= read -r path; do
        path=${path#./}
        [ -e "$to/$path" ] && [ ! "$path" -nt "$to/$path" ] && continue
        folder=$(dirname "$to/$path")
        part="$folder/.$(basename "$path").part"
        if ! { mkdir -p "$folder" && cp -p -- "$path" "$part" && mv -f -- "$part" "$to/$path"; }; then
            rm -f -- "$part"
            echo "media_copy: copying $path to $to failed" >&2
            exit 1
        fi
        copied=$((copied + 1))
    done
    echo "$copied"
}
