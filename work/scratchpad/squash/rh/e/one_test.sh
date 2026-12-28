#!/bin/bash
# usage: one_test.sh TREE SETTINGS LOG
TREE=$1; SET=$2; LOG=$3
{
ls /home/user/work/GATE_RUNNING 2>/dev/null && { echo "gate running, not started"; exit 1; }
cd $TREE
export PYTHONPATH=/tmp/claude-0/s/887869910331/scratchpad/squash/rh/pgset DATABASE_URL=postgres://erp:erp@localhost:5432/sq_t_base
unset DATABASE_OWNER_URL ERP_DATABASE_AS_OWNER
echo "tree=$TREE head=$(git rev-parse --short HEAD) settings=$SET start=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg)"
s=$(date +%s.%N)
nice -n 19 .venv/bin/python manage.py test apps.core.tests_review_audit.ApplicationLayerProbes.test_p02_a_set_null_cascade_on_user_delete_leaves_an_event_on_the_child --settings=$SET --parallel 1 --noinput -v 2
rc=$?
e=$(date +%s.%N)
echo "exit=$rc seconds=$(echo "$e - $s" | bc) end=$(date -u +%FT%TZ) load=$(cut -d' ' -f1-3 /proc/loadavg)"
} > $LOG 2>&1
