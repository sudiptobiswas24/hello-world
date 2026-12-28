cd /home/user/work/w1-demo
export DJANGO_DEBUG=true DJANGO_HTTPS=false ERP_PLANT_NETWORKS=127.0.0.1/32
exec .venv/bin/python manage.py runserver 127.0.0.1:8123 --noreload > /home/user/work/w1-demo-serve.log 2>&1
