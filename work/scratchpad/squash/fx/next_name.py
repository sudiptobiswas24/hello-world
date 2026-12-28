import os, sys
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
for k in ("DATABASE_URL", "DATABASE_OWNER_URL", "ERP_DATABASE_AS_OWNER"): os.environ.pop(k, None)
sys.path.insert(0, os.getcwd())
from django.conf import settings
settings.DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
import django; django.setup()
from django.core.management import call_command
call_command("makemigrations", *sys.argv[1:], dry_run=True, verbosity=1)
