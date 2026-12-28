#!/bin/bash
# guard.sh NAME WHERE : sq_rv_old copied to sq_fx_g_NAME, rows WHERE deleted from django_migrations, the corrected
# tree's migrate tried three ways (manage.py, --skip-checks, call_command).
set -u
N=$1; WHERE=$2; F=/tmp/claude-0/s/887869910331/scratchpad/squash/fx; DB=sq_fx_g_$N; O=$F/g/$N
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
export PGPASSWORD=erp DATABASE_OWNER_URL=postgres://erp:erp@localhost:5432/$DB DATABASE_URL=postgres://sq_rv_bold:sq_rv_bold_pw@localhost:5432/$DB ERP_DATABASE_AS_OWNER=1
cd /home/user/work/sq-rehearsal
q() { psql -h localhost -U erp -d $DB -Atc "$1"; }
psql -h localhost -U erp -d postgres -q -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB TEMPLATE sq_rv_old OWNER erp"
echo "== $N: $(psql -h localhost -U erp -d $DB -v ON_ERROR_STOP=1 -Atc "DELETE FROM django_migrations WHERE $WHERE RETURNING app || '.' || name")"
echo "rows before: $(q 'select count(*) from django_migrations')"
i=0
for how in "manage.py migrate --noinput" "manage.py migrate --noinput --skip-checks" "CALL"; do
  i=$((i+1))
  s=$(date +%s.%N)
  if [ "$how" = CALL ]; then
    DJANGO_SETTINGS_MODULE=config.settings nice -n 19 .venv/bin/python -c "import django;django.setup();from django.core.management import call_command;call_command('migrate',interactive=False,verbosity=1)" > $O.$i.log 2>&1; rc=$?
  else
    nice -n 19 .venv/bin/python $how > $O.$i.log 2>&1; rc=$?
  fi
  echo "--- $how: exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc | cut -c1-6); names the tag: $(grep -c 'pre-squash-2026' $O.$i.log); lazy-reference ValueError: $(grep -c 'lazy reference' $O.$i.log); Applying lines: $(grep -c 'Applying' $O.$i.log)"
  grep -E "E879|CommandError|Error" $O.$i.log | cut -c1-400 | tail -2
  echo "rows after: $(q 'select count(*) from django_migrations')"
done
psql -h localhost -U erp -d postgres -q -c "DROP DATABASE $DB"
