"""Dump each project ModelState at the leaves: fields (deconstructed), options, bases, managers, as text lines."""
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
loader = MigrationLoader(None, ignore_no_migrations=True)
state = loader.project_state()
PROJECT = {"accounting","assets","core","gst","hr","inventory","manufacturing","planning","purchasing","quality","sales","web"}
def r(v):
    if isinstance(v, type):
        return f"{v.__module__}.{v.__qualname__}"
    if callable(v) and hasattr(v, "__qualname__"):
        return f"{v.__module__}.{v.__qualname__}"
    return repr(v)
for (app, name), ms in sorted(state.models.items()):
    if app not in PROJECT:
        continue
    for fname, field in ms.fields.items():
        path, args, kwargs = field.deconstruct()[1:]
        print(f"{app}.{name}\tfield\t{fname}\t{path}\t{[r(a) for a in args]}\t{sorted((k, r(v)) for k, v in kwargs.items())}")
    for k, v in sorted(ms.options.items()):
        print(f"{app}.{name}\toption\t{k}\t{r(v) if not isinstance(v,(list,tuple,set)) else sorted(map(repr, v)) if k not in ('indexes','constraints') else sorted(repr(x.deconstruct()) for x in v)}")
    print(f"{app}.{name}\tbases\t{[b if isinstance(b,str) else r(b) for b in ms.bases]}")
    print(f"{app}.{name}\tmanagers\t{[(n, r(m.__class__)) for n, m in ms.managers]}")
