#!/bin/bash
# build_pg.sh TREE DB MODE LOG : drop and create DB (must start sq_), migrate from nothing with the tree's history.
# MODE 2r: the plant's way (deploy/entrypoint.sh): owner erp migrates (ERP_DATABASE_AS_OWNER=1), app role sq_app.
# MODE 1r: the test lanes' way: one role, erp.
set -u
TREE=$1; DB=$2; MODE=$3; LOG=$4
case "$DB" in sq_*) ;; *) echo "refusing: $DB does not start sq_"; exit 2;; esac
while [ -e /home/user/work/GATE_RUNNING ]; do echo "GATE_RUNNING present, waiting $(date)"; sleep 540; done
export PGPASSWORD=erp
{
echo "tree=$TREE db=$DB mode=$MODE start=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg) head=$(git -C $TREE rev-parse --short HEAD)"
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB OWNER erp"
cd $TREE
if [ "$MODE" = 2r ]; then
  export DATABASE_OWNER_URL=postgres://erp:erp@localhost:5432/$DB DATABASE_URL=postgres://sq_app:sq_app_pw@localhost:5432/$DB ERP_DATABASE_AS_OWNER=1
else
  export DATABASE_URL=postgres://erp:erp@localhost:5432/$DB
  unset DATABASE_OWNER_URL ERP_DATABASE_AS_OWNER
fi
s=$(date +%s.%N)
nice -n 19 .venv/bin/python manage.py migrate --noinput
rc=$?
e=$(date +%s.%N)
echo "exit=$rc seconds=$(echo "$e - $s" | bc) end=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg)"
echo "applied lines: $(grep -c '^  Applying .* OK$' $LOG 2>/dev/null)"
} > $LOG 2>&1
