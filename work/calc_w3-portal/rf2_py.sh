#!/bin/bash
# Python lanes for the w3-portal review fixes, one after another (no gate may be running).
cd /home/user/work/w3-portal
C=/home/user/work/calc_w3-portal
wait_gate() { while [ -f /home/user/work/GATE_RUNNING ]; do sleep 60; done; }
wait_gate
nice -n 19 .venv/bin/python manage.py makemigrations --check --dry-run > $C/rf2_mm.txt 2>&1; echo exit=$? >> $C/rf2_mm.txt
wait_gate
nice -n 19 .venv/bin/python manage.py audit_invariants > $C/rf2_audit.txt 2>&1; echo exit=$? >> $C/rf2_audit.txt
wait_gate
PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test apps.portal apps.web --settings=fastsettings --exclude-tag migration --parallel 1 > $C/rf2_portal_web.txt 2>&1; echo exit=$? >> $C/rf2_portal_web.txt
wait_gate
PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test apps.core --settings=fastsettings --exclude-tag migration --parallel 1 > $C/rf2_core.txt 2>&1; echo exit=$? >> $C/rf2_core.txt
