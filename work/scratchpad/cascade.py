import os, sys, re, glob, django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
sys.path.insert(0, os.getcwd())
django.setup()
from django.db.migrations.loader import MigrationLoader
loader = MigrationLoader(None, ignore_no_migrations=True)
g = loader.graph
targets = set()
for f in glob.glob("apps/*/tests*.py"):
    s = open(f).read()
    if 'tag("migration")' not in s: continue
    for m in re.finditer(r'\("(\w+)",\s*"(\d{4}_\w+)"\)', s):
        targets.add((f.split('/')[1], m.group(1), m.group(2)))
tot = 0
rows = []
for app_of_test, app, name in sorted(targets):
    if (app, name) not in g.nodes: continue
    # migrating back to (app,name) unapplies every descendant of each child of it in the same app
    kids = [c.key for c in g.node_map[(app, name)].children if c.key[0] == app]
    desc = set()
    for k in kids: desc |= set(g.backwards_plan(k))
    ops = sum(len(loader.graph.nodes[d].operations) for d in desc)
    rows.append((app_of_test, app, name, len(desc), ops))
for r in rows: print(*r)
print("models", sum(1 for _ in django.apps.apps.get_models()), "migrations", len(g.nodes))
