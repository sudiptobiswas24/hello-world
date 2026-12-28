#!/bin/bash
# zero.sh : a copy of sq_fx_new, `migrate purchasing zero`, then migrate back; compared with sq_fx_new after (R10).
set -u
F=/tmp/claude-0/s/887869910331/scratchpad/squash/fx; O=$F/z; mkdir -p $O; P=/tmp/claude-0/s/887869910331/scratchpad/squash/rv3/probes
PY=/home/user/work/sq-rehearsal/.venv/bin/python
export PGPASSWORD=erp
while [ -e /home/user/work/GATE_RUNNING ]; do echo "GATE_RUNNING present, waiting $(date -u +%T)"; sleep 540; done
psql -h localhost -U erp -d postgres -q -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS sq_fx_z" -c "CREATE DATABASE sq_fx_z TEMPLATE sq_fx_new"
export DATABASE_OWNER_URL=postgres://erp:erp@localhost:5432/sq_fx_z DATABASE_URL=postgres://sq_fx_app:sq_fx_app_pw@localhost:5432/sq_fx_z ERP_DATABASE_AS_OWNER=1
cd /home/user/work/sq-rehearsal
state() { psql -h localhost -U erp -d sq_fx_z -Atc "select (select count(*) from django_migrations), (select count(*) from django_migrations where name like '%squashed_2026%'), (select count(*) from pg_trigger where tgname like '%ledger%' or tgname like '%books%'), (select count(*) from pg_indexes where schemaname='public' and indexname like '%\_trgm'), (select count(*) from pg_tables where schemaname='public')"; }
echo "before: rows|fresh|triggers|trgm|tables = $(state)"
s=$(date +%s.%N); nice -n 19 .venv/bin/python manage.py migrate purchasing zero --noinput > $O/zero.out 2>&1; rc=$?
echo "zero: exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc); $(grep -cE 'Traceback|Error' $O/zero.out) error lines; last: $(tail -1 $O/zero.out | cut -c1-200)"
echo "after zero: $(state)"
s=$(date +%s.%N); nice -n 19 .venv/bin/python manage.py migrate --noinput > $O/back.out 2>&1; rc=$?
echo "back: exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc); last: $(tail -1 $O/back.out | cut -c1-200)"
nice -n 19 .venv/bin/python manage.py migrate --check > $O/check.out 2>&1; echo "migrate --check exit=$?"
echo "after back: $(state)"
$PY $P/cat2.py sq_fx_z sq_fx_app $O/cat_sq_fx_z.txt
pg_dump -h localhost -U erp --schema-only sq_fx_z > $O/dump_sq_fx_z.sql; echo "pg_dump exit=$?"
$PY $P/normdump.py $O/dump_sq_fx_z.sql $O/norm_sq_fx_z.sql sq_fx_app sq_fx_z
echo "catalogue vs sq_fx_new: $(diff $F/cmp/cat_sq_fx_new.txt $O/cat_sq_fx_z.txt | grep -c '^[<>]') lines differ"
echo "normalised dump vs sq_fx_new: $(diff $F/cmp/norm_sq_fx_new.sql $O/norm_sq_fx_z.sql | grep -c '^[<>]') lines differ"
psql -h localhost -U erp -d postgres -q -c "DROP DATABASE sq_fx_z"
