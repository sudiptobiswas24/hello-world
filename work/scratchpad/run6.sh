S=/tmp/claude-0/s/887869910331/scratchpad; C=/home/user/work/calc_w3-portal
cd $S/c6/frontend && (nice -n 19 npx tsc -b > $C/p3_c6_tsc.txt 2>&1; echo "EXIT $?" >> $C/p3_c6_tsc.txt)
cd $S/c6 && PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test apps.web.tests_export apps.web.tests_load_demo.TheTradingListsShowTheDemoTests --settings=fastsettings --exclude-tag migration --parallel 1 --noinput > $C/p3_c6.txt 2>&1; echo "EXIT $?" >> $C/p3_c6.txt
