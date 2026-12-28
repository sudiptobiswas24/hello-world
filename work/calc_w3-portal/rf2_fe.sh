#!/bin/bash
# Frontend checks, the build, then the touched browser tests.
cd /home/user/work/w3-portal
C=/home/user/work/calc_w3-portal
wait_gate() { while [ -f /home/user/work/GATE_RUNNING ]; do sleep 60; done; }
wait_gate
(cd frontend && nice -n 19 npx tsc -b) > $C/rf2_tsc.txt 2>&1; echo exit=$? >> $C/rf2_tsc.txt
wait_gate
(cd frontend && nice -n 19 npx vitest run) > $C/rf2_vitest.txt 2>&1; echo exit=$? >> $C/rf2_vitest.txt
wait_gate
(cd frontend && nice -n 19 npm run build) > $C/rf2_build.txt 2>&1; echo exit=$? >> $C/rf2_build.txt
wait_gate
PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test apps.web.tests_browser_portal apps.web.tests_browser_excel apps.web.tests_browser_whatsapp --settings=fastsettings --exclude-tag migration --parallel 1 > $C/rf2_browser.txt 2>&1; echo exit=$? >> $C/rf2_browser.txt
