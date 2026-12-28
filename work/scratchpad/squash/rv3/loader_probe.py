import os, sys, traceback
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
for n in ("DATABASE_URL", "DATABASE_OWNER_URL", "ERP_DATABASE_AS_OWNER"):
    os.environ.pop(n, None)
sys.path.insert(0, os.getcwd())
import django
from django.conf import settings
django.setup()
from django.db.migrations.loader import MigrationLoader
try:
    loader = MigrationLoader(None, ignore_no_migrations=True)
    print("leaves sales:", loader.graph.leaf_nodes("sales"))
    print("collider in graph:", ("sales", "0003_invoice_billing_address_invoice_currency_and_more") in loader.graph.nodes)
except Exception as e:
    print("LOADER ERROR:", type(e).__name__, str(e)[:400])
