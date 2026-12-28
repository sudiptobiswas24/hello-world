S=/tmp/claude-0/s/887869910331/scratchpad; C=/home/user/work/calc_w3-portal
cd $S/c7/frontend && (nice -n 19 npx tsc -b > $C/p3_c7_tsc.txt 2>&1; echo "EXIT $?" >> $C/p3_c7_tsc.txt)
cd $S/c7 && PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test apps.web.tests_bulk --settings=fastsettings --exclude-tag migration --parallel 1 --noinput > $C/p3_c7.txt 2>&1; echo "EXIT $?" >> $C/p3_c7.txt
cd $S/c8/frontend && (nice -n 19 npx tsc -b > $C/p3_c8_tsc.txt 2>&1; echo "EXIT $?" >> $C/p3_c8_tsc.txt; nice -n 19 npx vitest run src/forms > $C/p3_c8_vitest.txt 2>&1; echo "EXIT $?" >> $C/p3_c8_vitest.txt)
