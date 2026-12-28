#!/bin/bash
# The migration-tagged tests, on PostgreSQL, one role (as the lanes run), test database sq_fx_tmig.
LOG=/tmp/claude-0/s/887869910331/scratchpad/squash/fx/logs/mig_pg.log
{
while [ -e /home/user/work/GATE_RUNNING ]; do echo "GATE_RUNNING present, waiting $(date -u +%T)"; sleep 540; done
cd /home/user/work/sq-rehearsal
export PYTHONPATH=/tmp/claude-0/s/887869910331/scratchpad/squash/fx/pgset DATABASE_URL=postgres://erp:erp@localhost:5432/sq_fx_base
unset DATABASE_OWNER_URL ERP_DATABASE_AS_OWNER
echo "head=$(git rev-parse --short HEAD) dirty=$(git status --porcelain | wc -l) start=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg)"
s=$(date +%s.%N)
nice -n 19 .venv/bin/python manage.py test --tag migration --settings=sq_fx_tmig --parallel 1 --noinput -v 2
rc=$?
e=$(date +%s.%N)
echo "exit=$rc seconds=$(echo "$e - $s" | bc) end=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg)"
} > $LOG 2>&1
