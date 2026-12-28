"""rows2.py DB OUT: every row of every public table but django_migrations, as sorted JSON lines; ids of content types,
permissions and groups by natural key; ids of the row itself dropped; timestamps kept (compare with and without).
Writes OUT.migrations (app.name per line) and OUT.counts."""
import json, sys
import psycopg
db, out = sys.argv[1], sys.argv[2]
conn = psycopg.connect(f"postgresql://erp:erp@localhost:5432/{db}")
cur = conn.cursor()
cur.execute("SELECT id, app_label || '.' || model FROM django_content_type")
ct = dict(cur.fetchall())
cur.execute("SELECT p.id, t.app_label || '.' || p.codename FROM auth_permission p JOIN django_content_type t ON t.id=p.content_type_id")
perm = dict(cur.fetchall())
cur.execute("SELECT id, name FROM auth_group")
group = dict(cur.fetchall())
cur.execute("SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','p') ORDER BY 1")
tables = [r[0] for r in cur.fetchall()]
lines, counts = [], {}
for t in tables:
    if t == "django_migrations":
        continue
    cur.execute(f'SELECT to_jsonb(x) FROM "{t}" x')
    rows = [r[0] for r in cur.fetchall()]
    counts[t] = len(rows)
    for r in rows:
        r.pop("id", None)
        for k in list(r):
            if k.endswith("content_type_id") and r[k] in ct:
                r[k] = ct[r[k]]
            elif k == "permission_id" and r[k] in perm:
                r[k] = perm[r[k]]
            elif k == "group_id" and r[k] in group:
                r[k] = group[r[k]]
        lines.append(json.dumps([t, r], sort_keys=True, default=str))
lines.sort()
open(out, "w").write("\n".join(lines) + "\n")
open(out + ".counts", "w").write("\n".join(f"{t} {n}" for t, n in sorted(counts.items())) + "\n")
cur.execute("SELECT app, name FROM django_migrations")
names = sorted(f"{a}.{n}" for a, n in cur.fetchall())
open(out + ".migrations", "w").write("\n".join(names) + "\n")
print(db, "tables", len(tables), "with rows", json.dumps({t: n for t, n in counts.items() if n}), "django_migrations", len(names))
