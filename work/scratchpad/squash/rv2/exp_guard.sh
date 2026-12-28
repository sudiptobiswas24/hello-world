#!/bin/bash
# exp_guard.sh NAME WHERE : sq_rv_old copied to sq_rv_g_NAME, rows WHERE deleted from django_migrations, the
# rehearsal's migrate tried three ways (manage.py, --skip-checks, call_command).
set -u
N=$1; WHERE=$2; R=/tmp/claude-0/s/887869910331/scratchpad/squash/rv2; DB=sq_rv_g_$N; O=$R/exp_guard_$N.out
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
source $R/env2r.sh $DB sq_rv_bold
cd /home/user/work/sq-rehearsal
q() { psql -h localhost -U erp -d $DB -Atc "$1"; }
{
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB TEMPLATE sq_rv_old OWNER erp"
psql -h localhost -U erp -d $DB -v ON_ERROR_STOP=1 -c "DELETE FROM django_migrations WHERE $WHERE"
echo "rows before: $(q 'select count(*) from django_migrations')"
i=0
for how in "manage.py migrate --noinput" "manage.py migrate --noinput --skip-checks" "CALL"; do
  i=$((i+1)); echo "=== $how"
  s=$(date +%s.%N)
  if [ "$how" = CALL ]; then
    DJANGO_SETTINGS_MODULE=config.settings nice -n 19 .venv/bin/python -c "import django;django.setup();from django.core.management import call_command;call_command('migrate',interactive=False,verbosity=1)" > $O.$i.log 2>&1; rc=$?
  else
    nice -n 19 .venv/bin/python $how > $O.$i.log 2>&1; rc=$?
  fi
  echo "exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc)"
  grep -E "E879|CommandError|Error:" $O.$i.log | cut -c1-330 | tail -3
  echo "rows after: $(q 'select count(*) from django_migrations')"
done
} > $O 2>&1
