#!/bin/bash
# build.sh TREE WHICH  (WHICH = old|new)
D=/tmp/claude-0/s/887869910331/scratchpad/squash/rh/sqlite
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
rm -f $D/sq_$2.sqlite3
cd $1
start=$(date +%s); echo "start=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg) head=$(git rev-parse --short HEAD)"
env -u DATABASE_URL -u DATABASE_OWNER_URL -u ERP_DATABASE_AS_OWNER PYTHONPATH=$D DJANGO_SETTINGS_MODULE=sq_sqlite_$2 \
    nice -n 19 .venv/bin/python manage.py migrate --noinput
rc=$?; echo "exit=$rc seconds=$(( $(date +%s) - start )) load=$(cut -d' ' -f1-3 /proc/loadavg)"
