"""Every table's rows in two PostgreSQL databases, django_migrations left out, compared.

Row ids of content types and permissions are made in the order the migrations happened to make them, so those, and
every column pointing at them, are compared by natural key: content type (app_label, model), permission
(app_label, model, codename). Every other column is compared as stored, ids included.
Usage: rows.py DB_A DB_B
"""
import json, subprocess, sys
import psycopg

def connect(db):
    return psycopg.connect(f"postgresql://erp:erp@localhost:5432/{db}", autocommit=True)

NATURAL = {
    "django_content_type": "SELECT app_label, model FROM django_content_type",
    "auth_permission": """SELECT t.app_label, t.model, p.codename, p.name FROM auth_permission p
                          JOIN django_content_type t ON t.id = p.content_type_id""",
    "auth_group_permissions": """SELECT g.name, t.app_label, p.codename FROM auth_group_permissions x
                          JOIN auth_group g ON g.id = x.group_id JOIN auth_permission p ON p.id = x.permission_id
                          JOIN django_content_type t ON t.id = p.content_type_id""",
    "core_guardedright": """SELECT t.app_label, p.codename FROM core_guardedright g
                          JOIN auth_permission p ON p.id = g.permission_id
                          JOIN django_content_type t ON t.id = p.content_type_id""",
}

def tables(conn):
    return [r[0] for r in conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1").fetchall()]

def columns(conn, table):
    return sorted(r[0] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s",
        [table]).fetchall())


def rows(conn, table):
    """Columns in name order (the two builds order a table's columns differently)."""
    if table in NATURAL:
        cur = conn.execute(NATURAL[table])
    else:
        cur = conn.execute("SELECT " + ", ".join(f'"{c}"' for c in columns(conn, table)) + f' FROM "{table}"')
    cols = [d.name for d in cur.description]
    return cols, sorted(json.dumps(r, default=str) for r in cur.fetchall())


def without_build_facts(conn, table):
    """The rows less what records when and in what order the build made them: timestamp columns, the row id, and
    content type ids (by natural key)."""
    kept = [c for c, kind in conn.execute(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name = %s ORDER BY column_name", [table]).fetchall()
        if not kind.startswith("timestamp") and c != "id"]
    select = []
    for c in kept:
        if c == "content_type_id":
            select.append(f'(SELECT app_label || \'.\' || model FROM django_content_type t WHERE t.id = x."{c}")')
        else:
            select.append(f'x."{c}"')
    cur = conn.execute("SELECT " + ", ".join(select) + f' FROM "{table}" x')
    return kept, sorted(json.dumps(r, default=str) for r in cur.fetchall())

a, b = (connect(db) for db in sys.argv[1:3])
ta, tb = set(tables(a)) - {"django_migrations"}, set(tables(b)) - {"django_migrations"}
print(f"tables: {sys.argv[1]} {len(ta)}, {sys.argv[2]} {len(tb)}; only in {sys.argv[1]}: {sorted(ta - tb)}; "
      f"only in {sys.argv[2]}: {sorted(tb - ta)}")
with_rows = same = 0
for t in sorted(ta & tb):
    ca, ra = rows(a, t)
    cb, rb = rows(b, t)
    if ra or rb:
        with_rows += 1
    if ra == rb and ca == cb or (sorted(ca) == sorted(cb) and not ra and not rb):
        if ra:
            same += 1
            print(f"same     {t}: {len(ra)} rows")
        continue
    print(f"DIFFERS  {t}: {sys.argv[1]} {len(ra)} rows, {sys.argv[2]} {len(rb)} rows (columns {ca})")
    if t not in NATURAL:
        ka, xa = without_build_facts(a, t)
        kb, xb = without_build_facts(b, t)
        print(f"    without timestamps, row ids and content type ids: "
              f"{'the same' if (ka, xa) == (kb, xb) else 'still differ'} (columns {ka})")
    sa, sb = set(ra), set(rb)
    for r in sorted(sa - sb)[:12]:
        print(f"    only in {sys.argv[1]}: {r[:300]}")
    for r in sorted(sb - sa)[:12]:
        print(f"    only in {sys.argv[2]}: {r[:300]}")
print(f"tables holding rows in either: {with_rows}; identical: {same}; differing: {with_rows - same}")
