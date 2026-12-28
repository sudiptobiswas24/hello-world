#!/bin/bash
# guard.sh NAME DELETE_SQL_WHERE : copy sq_rv_old to sq_rv_NAME, delete the named rows, try the new code's migrate three ways.
set -u
N=$1; WHERE=$2; DB=sq_rv_$N; O=/tmp/claude-0/s/887869910331/scratchpad/squash/rv/guard_$N.out
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
source /tmp/claude-0/s/887869910331/scratchpad/squash/rv/env2r.sh $DB sq_rv_aold
cd /home/user/work/sq-rehearsal
{
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB TEMPLATE sq_rv_old OWNER erp"
psql -h localhost -U erp -d $DB -v ON_ERROR_STOP=1 -c "DELETE FROM django_migrations WHERE $WHERE"
echo "rows before: $(psql -h localhost -U erp -d $DB -Atc 'select count(*) from django_migrations')"
for how in "manage.py migrate --noinput" "manage.py migrate --noinput --skip-checks" "-c import django;django.setup();from django.core.management import call_command;call_command('migrate',interactive=False,verbosity=1)"; do
  echo "=== $how"
  s=$(date +%s.%N)
  if [ "${how:0:2}" = "-c" ]; then DJANGO_SETTINGS_MODULE=config.settings nice -n 19 .venv/bin/python -c "${how:3}" > $O.tmp 2>&1; rc=$?; else nice -n 19 .venv/bin/python $how > $O.tmp 2>&1; rc=$?; fi
  e=$(date +%s.%N)
  echo "exit=$rc seconds=$(echo "$e - $s" | bc)"
  grep -E "E879|CommandError|Error|error" $O.tmp | cut -c1-400 | tail -4
  echo "rows after: $(psql -h localhost -U erp -d $DB -Atc 'select count(*) from django_migrations')"
done
} > $O 2>&1
