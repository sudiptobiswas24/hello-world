#!/bin/bash
LOG=/tmp/claude-0/s/887869910331/scratchpad/squash/fx/logs/audit.log
{
while [ -e /home/user/work/GATE_RUNNING ]; do echo "GATE_RUNNING present, waiting $(date -u +%T)"; sleep 540; done
cd /home/user/work/sq-rehearsal
unset DATABASE_URL DATABASE_OWNER_URL ERP_DATABASE_AS_OWNER
echo "head=$(git rev-parse --short HEAD) dirty=$(git status --porcelain | wc -l) start=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg)"
s=$(date +%s.%N)
PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py audit_invariants --settings=fastsettings
rc=$?
echo "exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc) end=$(date -u +%FT%TZ)"
s=$(date +%s.%N)
PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py makemigrations --check --dry-run --settings=fastsettings
rc=$?
echo "makemigrations exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc) end=$(date -u +%FT%TZ)"
} > $LOG 2>&1
