cd /home/user/work/w3-fix
export DJANGO_DEBUG=true DJANGO_HTTPS=false ERP_PLANT_NETWORKS=127.0.0.1/32
exec nice -n 10 .venv/bin/python manage.py runserver 127.0.0.1:8131 --noreload > /home/user/work/calc_w3-fix/demo_serve.log 2>&1
