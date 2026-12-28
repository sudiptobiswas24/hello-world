#!/bin/bash
# exp_after.sh SRC ROLE TAG : SRC copied to sq_rv_a_TAG; t_after's code (sales 0003 added after the squash, a new
# table and a seed) migrates it with two roles; the new table's trigger, grants and row are read.
set -u
SRC=$1; ROLE=$2; TAG=$3; R=/tmp/claude-0/s/887869910331/scratchpad/squash/rv2; DB=sq_rv_a_$TAG; O=$R/exp_after_$TAG.out
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
source $R/env2r.sh $DB $ROLE
cd $R/t_after
q() { psql -h localhost -U erp -d $DB -Atc "$1"; }
{
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB TEMPLATE $SRC OWNER erp"
s=$(date +%s); nice -n 19 .venv/bin/python manage.py migrate --noinput > $O.migrate.log 2>&1; echo "migrate: exit=$? seconds=$(( $(date +%s) - s ))"
grep -E "Applying|Error|E879" $O.migrate.log | cut -c1-200
echo "rows: $(q 'select count(*) from sales_afterthesquash')"
echo "trigger: $(q "select tgname from pg_trigger where tgrelid='sales_afterthesquash'::regclass and not tgisinternal")"
echo "grants to $ROLE: $(q "select string_agg(privilege_type, ',' order by privilege_type) from information_schema.role_table_grants where table_name='sales_afterthesquash' and grantee='$ROLE'")"
echo "sequence grant: $(q "select relacl from pg_class where relname='sales_afterthesquash_id_seq'")"
echo "recorded: $(q "select name from django_migrations where app='sales' and name like '0003%'")"
nice -n 19 .venv/bin/python manage.py migrate --check > /dev/null 2>&1; echo "migrate --check exit=$?"
s=$(date +%s); nice -n 19 .venv/bin/python manage.py migrate sales 0002_squashed_2026_special --noinput > $O.back.log 2>&1; echo "back one: exit=$? seconds=$(( $(date +%s) - s ))"
grep -E "Unapplying|Error" $O.back.log | cut -c1-200
echo "table after back: $(q "select to_regclass('sales_afterthesquash')") web special recorded: $(q "select count(*) from django_migrations where app='web' and name like '0001_squashed%'") triggers: $(q 'select count(*) from pg_trigger where not tgisinternal')"
s=$(date +%s); nice -n 19 .venv/bin/python manage.py migrate --noinput > $O.fwd.log 2>&1; echo "forward: exit=$? seconds=$(( $(date +%s) - s ))"
echo "rows: $(q 'select count(*) from sales_afterthesquash') trigger: $(q "select tgname from pg_trigger where tgrelid='sales_afterthesquash'::regclass and not tgisinternal") triggers: $(q 'select count(*) from pg_trigger where not tgisinternal')"
} > $O 2>&1
