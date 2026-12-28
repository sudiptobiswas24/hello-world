"""For each project app: which apps' fresh migrations `migrate <app> zero` unapplies (its dependents, transitively)."""
import os, sys
sys.path.insert(0, os.getcwd())
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
from django.conf import settings
settings.DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
import django
django.setup()
from django.db.migrations.loader import MigrationLoader
g = MigrationLoader(None, ignore_no_migrations=True).graph
apps_ = sorted({k[0] for k in g.nodes if not k[0] in ("admin", "auth", "contenttypes", "sessions")})
for app in apps_:
    roots = [k for k in g.nodes if k[0] == app and not any(p[0] == app for p in g.node_map[k].parents)]
    hit = set()
    for r in roots:
        hit |= {k[0] for k in g.backwards_plan(r)}
    print(app, "->", sorted(hit - {app}))
