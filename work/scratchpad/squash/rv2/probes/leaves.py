"""Print each project app's leaf nodes and conflicts, for the tree in the current directory (no database)."""
import os, sys
sys.path.insert(0, os.getcwd())
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
for name in ("DATABASE_URL", "DATABASE_OWNER_URL", "ERP_DATABASE_AS_OWNER"):
    os.environ.pop(name, None)
from django.conf import settings
settings.DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
import django
django.setup()
from django.db.migrations.loader import MigrationLoader
loader = MigrationLoader(None, ignore_no_migrations=True)
conflicts = loader.detect_conflicts()
print("conflicts:", conflicts)
for app in sys.argv[1:]:
    print(app, "leaves:", loader.graph.leaf_nodes(app))
    for key in sorted(loader.graph.node_map):
        if key[0] == app:
            node = loader.graph.node_map[key]
            print("  ", key[1], "<-", sorted(p.key for p in node.parents))
