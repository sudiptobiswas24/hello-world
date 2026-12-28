cd /home/user/work/w3-fix
export DJANGO_DEBUG=true DJANGO_HTTPS=false ERP_PLANT_NETWORKS=127.0.0.1/32
echo "start $(date -u +%H:%M)" >> /home/user/work/calc_w3-fix/demo_setup.out
nice -n 15 .venv/bin/python manage.py migrate --noinput > /home/user/work/calc_w3-fix/demo_migrate.log 2>&1 || { echo "migrate failed $(date -u +%H:%M)" >> /home/user/work/calc_w3-fix/demo_setup.out; exit 1; }
echo "migrated $(date -u +%H:%M)" >> /home/user/work/calc_w3-fix/demo_setup.out
nice -n 15 .venv/bin/python manage.py load_demo --password DemoPlant-2026 > /home/user/work/calc_w3-fix/demo_load.log 2>&1
echo "load_demo exit=$? $(date -u +%H:%M)" >> /home/user/work/calc_w3-fix/demo_setup.out
