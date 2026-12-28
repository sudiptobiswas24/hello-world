#!/bin/bash
# build_pg.sh TREE DB MODE APPROLE LOG   (MODE 2r = owner + app role as the plant; 1r = one role as the test lanes)
set -u
TREE=$1; DB=$2; MODE=$3; APPROLE=$4; LOG=$5
case "$DB" in sq_fx_*) ;; *) echo "refusing: $DB"; exit 2;; esac
while [ -e /home/user/work/GATE_RUNNING ]; do echo "GATE_RUNNING present, waiting $(date)" >> $LOG; sleep 540; done
export PGPASSWORD=erp
{
echo "tree=$TREE db=$DB mode=$MODE role=$APPROLE start=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg) head=$(git -C $TREE rev-parse --short HEAD) dirty=$(git -C $TREE status --porcelain | wc -l)"
psql -h localhost -U erp -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB OWNER erp"
cd $TREE
if [ "$MODE" = 2r ]; then
  export DATABASE_OWNER_URL=postgres://erp:erp@localhost:5432/$DB DATABASE_URL=postgres://$APPROLE:${APPROLE}_pw@localhost:5432/$DB ERP_DATABASE_AS_OWNER=1
else
  export DATABASE_URL=postgres://erp:erp@localhost:5432/$DB
  unset DATABASE_OWNER_URL ERP_DATABASE_AS_OWNER
fi
s=$(date +%s.%N)
nice -n 19 .venv/bin/python manage.py migrate --noinput
rc=$?
e=$(date +%s.%N)
echo "exit=$rc seconds=$(echo "$e - $s" | bc) end=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg)"
} >> $LOG 2>&1
echo "applied lines: $(grep -c '^  Applying .* OK$' $LOG)" >> $LOG
