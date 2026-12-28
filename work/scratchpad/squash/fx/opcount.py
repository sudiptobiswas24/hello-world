import os, sys
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
for k in ("DATABASE_URL", "DATABASE_OWNER_URL", "ERP_DATABASE_AS_OWNER"): os.environ.pop(k, None)
sys.path.insert(0, os.getcwd())
from django.conf import settings
settings.DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
import django; django.setup()
from django.db.migrations.loader import MigrationLoader
loader = MigrationLoader(None, ignore_no_migrations=True)
proj = [(k, m) for k, m in loader.disk_migrations.items() if (type(m).__module__ or "").startswith("apps.")]
total = sum(len(m.operations) for k, m in proj)
print(f"project migrations {len(proj)}, operations {total}")
for k, m in sorted(proj, key=lambda x: -len(x[1].operations))[:8]:
    print(f"  {k[0]}.{k[1]} {len(m.operations)}")
