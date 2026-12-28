#!/bin/bash
# zero_back.sh APP : copy sq_rv_new to sq_rv_zb, migrate APP zero and back with the new code (two roles), compare.
set -u
APP=$1; DB=sq_rv_zb; R=/tmp/claude-0/s/887869910331/scratchpad/squash/rv; O=$R/zero_back_$APP.out
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
source $R/env2r.sh $DB sq_rv_anew
cd /home/user/work/sq-rehearsal
q() { psql -h localhost -U erp -d $DB -Atc "$1"; }
facts() {
  echo "  migrations rows: $(q 'select count(*) from django_migrations') squashed: $(q "select count(*) from django_migrations where name like '%squashed_2026%'") purchasing: $(q "select count(*) from django_migrations where app='purchasing'")"
  echo "  triggers: $(q "select count(*) from pg_trigger where not tgisinternal") trgm: $(q "select count(*) from pg_indexes where schemaname='public' and indexname like '%\_trgm'") tables: $(q "select count(*) from pg_class where relnamespace='public'::regnamespace and relkind='r'")"
  echo "  customs rows: $(q "select count(*) from pg_class where relname='purchasing_customsvaluationdefault'" | grep -q 1 && q 'select count(*) from purchasing_customsvaluationdefault' || echo no-table) ledger log present: $(q "select count(*) from pg_class where relname='core_ledgerchange'")"
}
{
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB TEMPLATE sq_rv_new OWNER erp"
echo "before:"; facts
s=$(date +%s); nice -n 19 .venv/bin/python manage.py migrate $APP zero --noinput > $O.zero.log 2>&1; rc=$?
echo "zero: exit=$rc seconds=$(( $(date +%s) - s ))"; grep -E "Unapplying|Error|E879" $O.zero.log | head -20
echo "after zero:"; facts
s=$(date +%s); nice -n 19 .venv/bin/python manage.py migrate --noinput > $O.back.log 2>&1; rc=$?
echo "back: exit=$rc seconds=$(( $(date +%s) - s ))"; grep -E "Applying|Error|E879" $O.back.log | head -20
echo "after back:"; facts
nice -n 19 .venv/bin/python manage.py migrate --check > /dev/null 2>&1; echo "migrate --check exit=$?"
/home/user/work/venv/bin/python $R/cmp/catalog.py $DB sq_rv_anew $R/cmp/cat_zb_$APP.txt
/home/user/work/venv/bin/python $R/cmp/rows.py $DB $R/cmp/rows_zb_$APP.txt
echo "catalog diff vs sq_rv_new: $(diff $R/cmp/cat_new.txt $R/cmp/cat_zb_$APP.txt | grep -c '^[<>]') lines"
diff $R/cmp/cat_new.txt $R/cmp/cat_zb_$APP.txt | head -20
echo "migrations names diff: $(diff $R/cmp/rows_new.txt.migrations $R/cmp/rows_zb_$APP.txt.migrations | grep -c '^[<>]')"
} > $O 2>&1
