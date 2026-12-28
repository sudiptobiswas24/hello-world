import os, sys
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
for k in ("DATABASE_URL", "DATABASE_OWNER_URL", "ERP_DATABASE_AS_OWNER"): os.environ.pop(k, None)
sys.path.insert(0, os.getcwd())
from django.conf import settings
settings.DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
import django; django.setup()
from django.db.migrations.loader import MigrationLoader
loader = MigrationLoader(None, ignore_no_migrations=True, load=False)
loader.load_disk()
taken = {tuple(n): k for k, m in loader.disk_migrations.items() for n in m.replaces or ()}
print(sorted(f"{k[0]}.{k[1]} takes a name {taken[k][0]}.{taken[k][1]} replaces" for k in loader.disk_migrations if k in taken))
try:
    MigrationLoader(None, ignore_no_migrations=True)
except Exception as e:
    print("full loader:", type(e).__name__, e)
