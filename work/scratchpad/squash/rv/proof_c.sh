#!/bin/bash
# proof_c.sh : copy sq_rv_old to sq_rv_oldcopy, point the new code at it (two roles), compare with sq_rv_old.
set -u
DB=sq_rv_oldcopy; R=/tmp/claude-0/s/887869910331/scratchpad/squash/rv; O=$R/proof_c.out
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
source $R/env2r.sh $DB sq_rv_aold
cd /home/user/work/sq-rehearsal
q() { psql -h localhost -U erp -d $DB -Atc "$1"; }
{
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB TEMPLATE sq_rv_old OWNER erp"
echo "before: $(q 'select count(*) from django_migrations')|$(q "select count(*) from django_migrations where name like '%squashed_2026%'")"
s=$(date +%s.%N); nice -n 19 .venv/bin/python manage.py migrate --noinput > $O.migrate.log 2>&1; rc=$?
echo "migrate: exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc)"; grep -v "^  Rendering\|^$" $O.migrate.log | head -8
nice -n 19 .venv/bin/python manage.py migrate --check > $O.check.log 2>&1; echo "check: exit=$?"; tail -n 3 $O.check.log
nice -n 19 .venv/bin/python manage.py showmigrations > $O.show.log 2>&1; echo "show: exit=$? [X] $(grep -c '\[X\]' $O.show.log) [ ] $(grep -c '\[ \]' $O.show.log) squashed lines $(grep -c 'squashed migrations' $O.show.log)"
nice -n 19 .venv/bin/python manage.py makemigrations --check --dry-run > $O.mm.log 2>&1; echo "mm: exit=$?"; tail -n 2 $O.mm.log
echo "after: $(q 'select count(*) from django_migrations')|$(q "select count(*) from django_migrations where name like '%squashed_2026%'")"
/home/user/work/venv/bin/python $R/cmp/catalog.py $DB sq_rv_aold $R/cmp/cat_oldcopy.txt
/home/user/work/venv/bin/python $R/cmp/rows.py $DB $R/cmp/rows_oldcopy.txt
echo "catalog diff vs sq_rv_old: $(diff $R/cmp/cat_old.txt $R/cmp/cat_oldcopy.txt | grep -c '^[<>]') lines"
diff $R/cmp/cat_old.txt $R/cmp/cat_oldcopy.txt | head -10
echo "rows diff vs sq_rv_old: $(diff $R/cmp/rows_old.txt $R/cmp/rows_oldcopy.txt | grep -c '^[<>]') lines"
diff $R/cmp/rows_old.txt $R/cmp/rows_oldcopy.txt | cut -c1-300 | head -10
echo "migration names added: $(comm -13 $R/cmp/rows_old.txt.migrations $R/cmp/rows_oldcopy.txt.migrations | wc -l) removed: $(comm -23 $R/cmp/rows_old.txt.migrations $R/cmp/rows_oldcopy.txt.migrations | wc -l)"
} > $O 2>&1
