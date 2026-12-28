#!/bin/bash
# exp_c.sh : sq_rv_old copied; the rehearsal's code pointed at it (two roles); compared with sq_rv_old.
set -u
R=/tmp/claude-0/s/887869910331/scratchpad/squash/rv2; P=$R/probes; C=$R/cmp; DB=sq_rv_oldcopy; O=$R/exp_c.out
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
source $R/env2r.sh $DB sq_rv_bold
PY=/home/user/work/venv/bin/python
cd /home/user/work/sq-rehearsal
q() { psql -h localhost -U erp -d $DB -Atc "$1"; }
{
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB TEMPLATE sq_rv_old OWNER erp"
echo "before: rows=$(q 'select count(*) from django_migrations') squashed=$(q "select count(*) from django_migrations where name like '%squashed_2026%'")"
s=$(date +%s.%N); nice -n 19 .venv/bin/python manage.py migrate --noinput > $O.migrate.log 2>&1; rc=$?
echo "migrate: exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc)"; grep -v "^  Rendering\|^$" $O.migrate.log | tail -4
nice -n 19 .venv/bin/python manage.py migrate --check > $O.check.log 2>&1; echo "migrate --check: exit=$?"
nice -n 19 .venv/bin/python manage.py showmigrations > $O.show.log 2>&1; echo "showmigrations: exit=$? [X]=$(grep -c '\[X\]' $O.show.log) [ ]=$(grep -c '\[ \]' $O.show.log) squashed-lines=$(grep -c 'squashed migrations' $O.show.log)"
nice -n 19 .venv/bin/python manage.py makemigrations --check --dry-run > $O.mm.log 2>&1; echo "makemigrations --check: exit=$? $(tail -n1 $O.mm.log)"
echo "after: rows=$(q 'select count(*) from django_migrations') squashed=$(q "select count(*) from django_migrations where name like '%squashed_2026%'")"
$PY $P/cat2.py $DB sq_rv_bold $C/cat_$DB.txt
pg_dump -h localhost -U erp --schema-only $DB > $C/dump_$DB.sql; $PY $P/normdump.py $C/dump_$DB.sql $C/norm_$DB.sql sq_rv_bold $DB
$PY $P/rows2.py $DB $C/rows_$DB.txt
echo "cat vs sq_rv_old: $(diff $C/cat_sq_rv_old.txt $C/cat_$DB.txt | grep -c '^[<>]') lines"; diff $C/cat_sq_rv_old.txt $C/cat_$DB.txt | head -5
echo "norm dump vs sq_rv_old: $(diff $C/norm_sq_rv_old.sql $C/norm_$DB.sql | grep -c '^[<>]') lines"
echo "rows vs sq_rv_old: $(diff $C/rows_sq_rv_old.txt $C/rows_$DB.txt | grep -c '^[<>]') lines"
echo "migration names: added $(comm -13 $C/rows_sq_rv_old.txt.migrations $C/rows_$DB.txt.migrations | wc -l) removed $(comm -23 $C/rows_sq_rv_old.txt.migrations $C/rows_$DB.txt.migrations | wc -l)"
echo "vs sq_rv_new names: only-new $(comm -23 $C/rows_sq_rv_new.txt.migrations $C/rows_$DB.txt.migrations | wc -l) only-copy $(comm -13 $C/rows_sq_rv_new.txt.migrations $C/rows_$DB.txt.migrations | wc -l)"
} > $O 2>&1
