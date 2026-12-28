"""rows.py DB OUT: every row of every table but django_migrations, as JSON lines; permission and content type ids by natural key."""
import json, sys
import psycopg
db, out = sys.argv[1], sys.argv[2]
conn = psycopg.connect(f"postgresql://erp:erp@localhost:5432/{db}")
cur = conn.cursor()
cur.execute("SELECT id, app_label || '.' || model FROM django_content_type")
ct = {i: k for i, k in cur.fetchall()}
cur.execute("SELECT p.id, t.app_label || '.' || p.codename FROM auth_permission p JOIN django_content_type t ON t.id = p.content_type_id")
perm = {i: k for i, k in cur.fetchall()}
cur.execute("SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r' ORDER BY 1")
tables = [r[0] for r in cur.fetchall()]
lines, counts = [], {}
for t in tables:
    if t == "django_migrations":
        continue
    cur.execute(f'SELECT to_jsonb(x) FROM "{t}" x')
    rows = [r[0] for r in cur.fetchall()]
    if not rows:
        continue
    counts[t] = len(rows)
    for r in rows:
        for k in list(r):
            if k in ("content_type_id",) and r[k] in ct:
                r[k] = ct[r[k]]
            if k in ("permission_id",) and r[k] in perm:
                r[k] = perm[r[k]]
            if t in ("django_content_type", "auth_permission") and k == "id":
                r[k] = None
            if t == "core_guardedright" and k == "id":
                r[k] = None
        lines.append(json.dumps([t, r], sort_keys=True, default=str))
lines.sort()
open(out, "w").write("\n".join(lines) + "\n")
print(db, "tables", len(tables), "with rows", json.dumps(counts))
cur.execute("SELECT app, name FROM django_migrations")
names = sorted(f"{a}.{n}" for a, n in cur.fetchall())
open(out + ".migrations", "w").write("\n".join(names) + "\n")
print(db, "django_migrations rows", len(names))
