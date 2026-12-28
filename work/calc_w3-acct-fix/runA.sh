cd /home/user/work/w3-acct
PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test apps.assets apps.accounting --settings=fastsettings --exclude-tag migration --parallel 1 > /home/user/work/calc_w3-acct-fix/DF_apps.txt 2>&1
echo "exit=$?" >> /home/user/work/calc_w3-acct-fix/DF_apps.txt
