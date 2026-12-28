cd /home/user/work/w12-int
PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium PYTHONPATH=scripts/gate nice -n 5 timeout 14000 .venv/bin/python manage.py test apps --settings=fastsettings --exclude-tag migration --parallel 4 > /home/user/work/w12-int-suite.log 2>&1
echo "exit=$?" >> /home/user/work/w12-int-suite.log
