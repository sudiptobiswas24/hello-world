#!/bin/bash
# exp_zero.sh SRC ROLE APP TAG : SRC copied to sq_rv_z_TAG; the rehearsal's code migrates APP to zero and back
# (two roles); catalogue, rows and recorded names compared with SRC.
set -u
SRC=$1; ROLE=$2; APP=$3; TAG=$4; R=/tmp/claude-0/s/887869910331/scratchpad/squash/rv3; P=$R/probes; C=$R/cmp
DB=sq_rv_z_$TAG; O=$R/exp_zero_$TAG.out; PY=/home/user/work/venv/bin/python
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
source $R/env2r.sh $DB $ROLE
cd /home/user/work/sq-rehearsal
q() { psql -h localhost -U erp -d $DB -Atc "$1"; }
facts() { echo "  rows=$(q 'select count(*) from django_migrations') squashed=$(q "select count(*) from django_migrations where name like '%squashed_2026%'") triggers=$(q "select count(*) from pg_trigger where not tgisinternal") trgm=$(q "select count(*) from pg_indexes where indexname like '%\_trgm'") tables=$(q "select count(*) from pg_class where relnamespace='public'::regnamespace and relkind='r'") log=$(q "select to_regclass('core_ledgerchange') is not null")"; }
{
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB TEMPLATE $SRC OWNER erp"
echo "before:"; facts
s=$(date +%s); nice -n 19 .venv/bin/python manage.py migrate $APP zero --noinput > $O.zero.log 2>&1; rc=$?
echo "zero: exit=$rc seconds=$(( $(date +%s) - s ))"; grep -E "Unapplying|Error|E879" $O.zero.log | cut -c1-200 | head -20
echo "after zero:"; facts
s=$(date +%s); nice -n 19 .venv/bin/python manage.py migrate --noinput > $O.back.log 2>&1; rc=$?
echo "back: exit=$rc seconds=$(( $(date +%s) - s ))"; grep -E "Applying|Error|E879" $O.back.log | cut -c1-200 | head -20
echo "after back:"; facts
nice -n 19 .venv/bin/python manage.py migrate --check > /dev/null 2>&1; echo "migrate --check exit=$?"
$PY $P/cat2.py $DB $ROLE $C/cat_$DB.txt
pg_dump -h localhost -U erp --schema-only $DB > $C/dump_$DB.sql; $PY $P/normdump.py $C/dump_$DB.sql $C/norm_$DB.sql $ROLE $DB
$PY $P/rows2.py $DB $C/rows_$DB.txt
echo "cat vs $SRC: $(diff $C/cat_$SRC.txt $C/cat_$DB.txt | grep -c '^[<>]') lines"; diff $C/cat_$SRC.txt $C/cat_$DB.txt | head -8
echo "norm dump vs $SRC: $(diff $C/norm_$SRC.sql $C/norm_$DB.sql | grep -c '^[<>]') lines"
echo "rows vs $SRC: $(diff $C/rows_$SRC.txt $C/rows_$DB.txt | grep -c '^[<>]') lines"; diff $C/rows_$SRC.txt $C/rows_$DB.txt | cut -c1-250 | head -8
echo "names: only-src $(comm -23 $C/rows_$SRC.txt.migrations $C/rows_$DB.txt.migrations | wc -l) only-copy $(comm -13 $C/rows_$SRC.txt.migrations $C/rows_$DB.txt.migrations | wc -l)"
} > $O 2>&1
