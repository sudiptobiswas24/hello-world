#!/bin/bash
# usage: fix3_lane.sh <out-name> <labels...>   (refuses while the gate runs)
C=/home/user/work/calc_w3-acct
out=$C/$1; shift
cd /home/user/work/w3-acct
if [ -f /home/user/work/GATE_RUNNING ]; then echo "GATE RUNNING: not started" > $out; exit 3; fi
echo "tip $(git rev-parse --short HEAD); diff $(git diff | md5sum | cut -c1-8); start $(date -u +%H:%M:%S)" > $out
PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test "$@" --settings=fastsettings --exclude-tag migration --parallel 1 >> $out 2>&1
echo "exit=$? end $(date -u +%H:%M:%S)" >> $out
