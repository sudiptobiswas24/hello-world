cd /home/user/work/w3-acct/frontend && nice -n 19 npm run build > /home/user/work/calc_w3-acct-fix/DF_build.txt 2>&1; echo "build exit=$?" >> /home/user/work/calc_w3-acct-fix/DF_build.txt
cd /home/user/work/w3-acct
PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test apps.web.tests_browser_schedule_ii apps.web.tests_browser_w3acct apps.web.tests_load_demo --settings=fastsettings --exclude-tag migration --parallel 1 > /home/user/work/calc_w3-acct-fix/DF_web.txt 2>&1
echo "exit=$?" >> /home/user/work/calc_w3-acct-fix/DF_web.txt
