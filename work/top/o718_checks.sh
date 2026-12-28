#!/bin/bash
cd /home/user/work/g134
export PYTHONPATH=/home/user/work/g134/scripts/gate
echo "start $(date -u +%H:%M)"
nice timeout 3000 .venv/bin/python manage.py test apps.hr apps.web apps.imports --settings=fastsettings --exclude-tag migration --parallel 2 2>&1 | grep -E "^Ran|^OK|^FAILED|^(FAIL|ERROR):" ; echo "tests exit=${PIPESTATUS[0]}"
.venv/bin/python manage.py audit_invariants 2>&1 | tail -3; echo "audit exit=${PIPESTATUS[0]}"
.venv/bin/python manage.py makemigrations --check --dry-run > /home/user/work/o718_mm.txt 2>&1; echo "makemigrations exit=$?"; cat /home/user/work/o718_mm.txt | tail -2
python3 scripts/gate/names.py apps/core/tests_roles.py apps/core/tests_settings.py 2>&1 | tail -2; echo "names exit=${PIPESTATUS[0]}"
.venv/bin/python scripts/gate/screenkeys.py 2>&1 | tail -2; echo "screenkeys exit=${PIPESTATUS[0]}"
cd frontend && npx tsc -b 2>&1 | tail -3; echo "tsc exit=${PIPESTATUS[0]}"
npx vitest run 2>&1 | grep -E "Tests|Test Files|FAIL" | tail -3; echo "vitest exit=${PIPESTATUS[0]}"
npm run build > /home/user/work/o718_build.txt 2>&1; echo "build exit=$?"
echo "end $(date -u +%H:%M)"
