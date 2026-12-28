#!/bin/bash
D=/tmp/claude-0/s/887869910331/scratchpad/squash/fx/sqlite
while [ -e /home/user/work/GATE_RUNNING ]; do echo "GATE_RUNNING present, waiting $(date -u +%T)"; sleep 540; done
rm -f $D/sq_fx_new.sqlite3
cd /home/user/work/sq-rehearsal
s=$(date +%s.%N); echo "start=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg) head=$(git rev-parse --short HEAD) dirty=$(git status --porcelain | wc -l)"
env -u DATABASE_URL -u DATABASE_OWNER_URL -u ERP_DATABASE_AS_OWNER PYTHONPATH=$D DJANGO_SETTINGS_MODULE=sq_fx_sqlite_new \
    nice -n 19 .venv/bin/python manage.py migrate --noinput
rc=$?; echo "exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc) load=$(cut -d' ' -f1-3 /proc/loadavg)"
