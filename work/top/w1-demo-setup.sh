cd /home/user/work/w1-demo
export DJANGO_DEBUG=true DJANGO_HTTPS=false ERP_PLANT_NETWORKS=127.0.0.1/32
nice -n 10 .venv/bin/python manage.py migrate --noinput > /home/user/work/w1-demo-migrate.log 2>&1 || { echo "migrate failed" >> /home/user/work/w1-demo-setup.out; exit 1; }
echo "migrated $(date -u +%H:%M)" >> /home/user/work/w1-demo-setup.out
nice -n 10 .venv/bin/python manage.py load_demo --password DemoPlant-2026 > /home/user/work/w1-demo-load.log 2>&1
echo "load_demo exit=$? $(date -u +%H:%M)" >> /home/user/work/w1-demo-setup.out
