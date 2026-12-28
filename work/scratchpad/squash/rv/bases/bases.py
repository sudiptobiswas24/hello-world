"""For each project model in the migration state at the leaves: its bases other than models.Model, by module."""
import os, sys
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
for n in ("DATABASE_URL", "DATABASE_OWNER_URL", "ERP_DATABASE_AS_OWNER"):
    os.environ.pop(n, None)
sys.path.insert(0, os.getcwd())
from django.conf import settings
settings.DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
import django
django.setup()
from django.db.migrations.loader import MigrationLoader
from django.db import models
loader = MigrationLoader(None, ignore_no_migrations=True)
state = loader.project_state()
rows = []
for (app, name), ms in sorted(state.models.items()):
    if not app in {"accounting","assets","core","gst","hr","inventory","manufacturing","planning","purchasing","quality","sales","web"}:
        continue
    for b in ms.bases:
        if isinstance(b, str):
            continue
        if b is models.Model:
            continue
        mod = getattr(b, "__module__", "?")
        rows.append(f"{app}.{name}\t{mod}.{b.__qualname__}")
print("\n".join(rows))
print(f"# {len(rows)} non-Model class bases", file=sys.stderr)
# Does the rendered historical class carry the mixin's save/delete?
apps = state.apps
for label, model in (("sales", "invoicepayment"), ("purchasing", "billpayment"), ("manufacturing", "materialissue"), ("sales", "invoice"), ("purchasing", "purchaseorder")):
    try:
        cls = apps.get_model(label, model)
    except LookupError as e:
        print(label, model, "missing", file=sys.stderr); continue
    owner_save = next((k.__module__ + "." + k.__qualname__ for k in cls.__mro__ if "save" in k.__dict__), None)
    owner_delete = next((k.__module__ + "." + k.__qualname__ for k in cls.__mro__ if "delete" in k.__dict__), None)
    print(f"historical {label}.{model}: save from {owner_save}; delete from {owner_delete}", file=sys.stderr)
