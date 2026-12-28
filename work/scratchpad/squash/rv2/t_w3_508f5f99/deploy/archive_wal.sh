#!/bin/sh
# PostgreSQL's archive_command (docker-compose.yml, the db service): archive_wal.sh %p %f
#
# Copies one finished WAL segment (or a .history or .backup file) into WAL_ARCHIVE, on the backups' disk, so the
# database can be replayed onto last night's base backup to any moment since (deploy/restore_to_time.sh).
#
# PostgreSQL deletes or recycles a segment only once this exits 0, and retries it (every minute, for ever) while it
# exits anything else, so every failure here exits non-zero and nothing is ever dropped:
#   - the archive directory missing or not writable: non-zero, PostgreSQL keeps the segment and tries again;
#   - a file of that name already there with the same bytes: 0 (a crash between our copy and PostgreSQL
#     recording it makes it ask again; PostgreSQL's documentation asks for exactly this);
#   - a file of that name already there with other bytes: non-zero, and it is never overwritten. That is two
#     clusters archiving into one directory, or a restored server writing over its own past: a person looks.
# The copy is written under a dot-name, flushed to the disk, then linked to its real name: a link never replaces
# an existing file, and a half-written copy is never under a segment's name for a restore to read.
set -u

src="${1:?usage: archive_wal.sh %p %f}"
name="${2:?usage: archive_wal.sh %p %f}"
dir="${WAL_ARCHIVE:-/backups/wal}"
dest="$dir/$name"
part="$dir/.$name.$$"

said() { echo "archive_wal: $*" >&2; }

[ -d "$dir" ] || { said "no archive directory at $dir; $name kept and retried"; exit 1; }
if [ -e "$dest" ]; then
    cmp -s -- "$src" "$dest" && exit 0
    said "$dest already exists with other contents; not overwritten, $name kept and retried"
    exit 1
fi
cp -- "$src" "$part" || { said "copying $name exited $?"; rm -f -- "$part"; exit 1; }
sync -- "$part" || { said "flushing $name to the disk exited $?"; rm -f -- "$part"; exit 1; }
if ! ln -- "$part" "$dest"; then
    rm -f -- "$part"
    # Another copy arrived between the look and the link: the same bytes are a success, others are not.
    cmp -s -- "$src" "$dest" && exit 0
    said "could not put $name in place"
    exit 1
fi
rm -f -- "$part"
# The directory's own entry, so the new name survives a power cut as well as the bytes.
sync -- "$dir" || { said "flushing $dir exited $?"; exit 1; }
exit 0
