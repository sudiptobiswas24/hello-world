#!/bin/bash
# Proof (c) again, on the final tree (with the squash guard): a copy of the old-history database, new code.
set -u
R=/tmp/claude-0/s/887869910331/scratchpad/squash/rh2/c; mkdir -p $R
P=/tmp/claude-0/s/887869910331/scratchpad/squash/rh/proof
export PGPASSWORD=erp
while [ -e /home/user/work/GATE_RUNNING ]; do echo "GATE_RUNNING present, waiting $(date -u +%T)"; sleep 540; done
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS sq_old_copy" -c "CREATE DATABASE sq_old_copy TEMPLATE sq_old"
echo "before: $(psql -h localhost -U erp -d sq_old_copy -Atc "select count(*), count(*) filter (where name like '%squashed_2026%') from django_migrations")"
cd /home/user/work/sq-rehearsal
echo "head=$(git rev-parse --short HEAD) dirty=$(git status --short | wc -l) load=$(cut -d' ' -f1-3 /proc/loadavg)"
export DATABASE_OWNER_URL=postgres://erp:erp@localhost:5432/sq_old_copy DATABASE_URL=postgres://sq_app:sq_app_pw@localhost:5432/sq_old_copy ERP_DATABASE_AS_OWNER=1
run() { local name=$1; shift; local s=$(date +%s.%N); nice -n 19 .venv/bin/python manage.py "$@" > $R/$name.out 2>&1; local rc=$?; echo "$name: exit=$rc seconds=$(echo "$(date +%s.%N) - $s" | bc)"; }
run migrate migrate --noinput
run check migrate --check
run show showmigrations
run mm makemigrations --check --dry-run
echo "migrate said: $(tail -1 $R/migrate.out)"
echo "showmigrations: [X] $(grep -c '\[X\]' $R/show.out), [ ] $(grep -c '\[ \]' $R/show.out), squashed lines $(grep -c 'squashed migrations)' $R/show.out)"
echo "makemigrations said: $(tail -1 $R/mm.out)"
echo "after: $(psql -h localhost -U erp -d sq_old_copy -Atc "select count(*), count(*) filter (where name like '%squashed_2026%') from django_migrations")"
pg_dump -h localhost -U erp --schema-only sq_old_copy > $R/sq_old_copy.sql
python3 $P/normdump.py $R/sq_old_copy.sql > $R/sq_old_copy.norm
echo "dump lines: $(wc -l < $R/sq_old_copy.sql), normalised $(wc -l < $R/sq_old_copy.norm); diff against sq_old normalised: $(diff $P/sq_old.norm $R/sq_old_copy.norm | wc -l) lines"
/home/user/work/sq-rehearsal/.venv/bin/python $P/rows.py sq_old sq_old_copy > $R/rows.out 2>&1; echo "rows: $(tail -1 $R/rows.out)"
