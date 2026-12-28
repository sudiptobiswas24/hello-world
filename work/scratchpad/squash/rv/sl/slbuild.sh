#!/bin/bash
# slbuild.sh TREE NAME : migrate a fresh SQLite file under rv/sl with the tree's code
set -u
while [ -e /home/user/work/GATE_RUNNING ]; do sleep 540; done
D=/tmp/claude-0/s/887869910331/scratchpad/squash/rv/sl
rm -f $D/$2.sqlite3
cd $1
s=$(date +%s)
env -u DATABASE_URL -u DATABASE_OWNER_URL SQ_SQLITE=$D/$2.sqlite3 PYTHONPATH=$D DJANGO_SETTINGS_MODULE=sqsettings nice -n 19 .venv/bin/python manage.py migrate --noinput > $D/$2.log 2>&1
echo "exit=$? seconds=$(( $(date +%s) - s ))" >> $D/$2.log
