#!/bin/bash
# Proof (c) on the corrected tree: a copy of the old-history database (sq_rv_old, two roles), the new code.
set -u
F=/tmp/claude-0/s/887869910331/scratchpad/squash/fx; R=$F/c; P=/tmp/claude-0/s/887869910331/scratchpad/squash/rv3/probes
C=/tmp/claude-0/s/887869910331/scratchpad/squash/rv3/cmp; PY=/home/user/work/sq-rehearsal/.venv/bin/python
export PGPASSWORD=erp
while [ -e /home/user/work/GATE_RUNNING ]; do echo "GATE_RUNNING present, waiting $(date -u +%T)"; sleep 540; done
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS sq_fx_c" -c "CREATE DATABASE sq_fx_c TEMPLATE sq_rv_old"
echo "before: rows, fresh names = $(psql -h localhost -U erp -d sq_fx_c -Atc "select count(*), count(*) filter (where name like '%squashed_2026%') from django_migrations")"
cd /home/user/work/sq-rehearsal
echo "head=$(git rev-parse --short HEAD) dirty=$(git status --porcelain | wc -l) load=$(cut -d' ' -f1-3 /proc/loadavg)"
export DATABASE_OWNER_URL=postgres://erp:erp@localhost:5432/sq_fx_c DATABASE_URL=postgres://sq_rv_bold:sq_rv_bold_pw@localhost:5432/sq_fx_c ERP_DATABASE_AS_OWNER=1
run() { local name=$1; shift; local s=$(date +%s.%N); nice -n 19 .venv/bin/python manage.py "$@" > $R/$name.out 2>&1; local rc=$?; echo "$name: exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc)"; }
run migrate migrate --noinput
run check migrate --check
run show showmigrations
run mm makemigrations --check --dry-run
echo "migrate said: $(grep -v '^  ' $R/migrate.out | tail -2 | tr '\n' ' ')"
echo "showmigrations: [X] $(grep -c '\[X\]' $R/show.out), [ ] $(grep -c '\[ \]' $R/show.out), squashed lines $(grep -c 'squashed migrations)' $R/show.out)"
echo "makemigrations said: $(tail -1 $R/mm.out)"
echo "after: rows, fresh names = $(psql -h localhost -U erp -d sq_fx_c -Atc "select count(*), count(*) filter (where name like '%squashed_2026%') from django_migrations")"
$PY $P/cat2.py sq_fx_c sq_rv_bold $R/cat_sq_fx_c.txt
pg_dump -h localhost -U erp --schema-only sq_fx_c > $R/dump_sq_fx_c.sql; echo "pg_dump exit=$?"
$PY $P/normdump.py $R/dump_sq_fx_c.sql $R/norm_sq_fx_c.sql sq_rv_bold sq_fx_c
$PY $P/rows2.py sq_fx_c $R/rows_sq_fx_c.txt
echo "catalogue vs sq_rv_old: $(diff $C/cat_sq_rv_old.txt $R/cat_sq_fx_c.txt | grep -c '^[<>]') lines differ"
echo "normalised dump vs sq_rv_old: $(diff $C/norm_sq_rv_old.sql $R/norm_sq_fx_c.sql | grep -c '^[<>]') lines differ"
echo "rows vs sq_rv_old: $(diff $C/rows_sq_rv_old.txt $R/rows_sq_fx_c.txt | grep -c '^[<>]') lines differ; row lines $(wc -l < $R/rows_sq_fx_c.txt)"
