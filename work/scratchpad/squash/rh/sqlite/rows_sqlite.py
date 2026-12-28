"""Every table's rows in two SQLite databases, django_migrations left out, compared; content type and permission
ids by natural key, and, where rows differ, again without timestamps, row ids and content type ids.
Usage: rows_sqlite.py A.sqlite3 B.sqlite3"""
import json, sqlite3, sys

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


def tables(c):
    return [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                     "AND name NOT LIKE 'sqlite_%' ORDER BY 1")]


def columns(c, t):
    return [(r[1], r[2]) for r in c.execute(f'PRAGMA table_info("{t}")')]


def rows(c, t, bare=False):
    if t in NATURAL and not bare:
        q = NATURAL[t]
    else:
        cols = sorted(columns(c, t))
        if bare:
            cols = [(n, k) for n, k in cols if n != "id" and not k.lower().startswith("datetime")]
        sel = [f'(SELECT app_label || \'.\' || model FROM django_content_type y WHERE y.id = x."{n}")'
               if bare and n == "content_type_id" else f'x."{n}"' for n, k in cols]
        q = "SELECT " + ", ".join(sel) + f' FROM "{t}" x'
    return sorted(json.dumps(r, default=str) for r in c.execute(q).fetchall())


a, b = (sqlite3.connect(f"file:{p}?mode=ro", uri=True) for p in sys.argv[1:3])
ta, tb = set(tables(a)) - {"django_migrations"}, set(tables(b)) - {"django_migrations"}
print(f"tables: A {len(ta)}, B {len(tb)}; only in A: {sorted(ta - tb)}; only in B: {sorted(tb - ta)}")
held = same = 0
for t in sorted(ta & tb):
    ra, rb = rows(a, t), rows(b, t)
    if not ra and not rb:
        continue
    held += 1
    if ra == rb:
        same += 1
        print(f"same     {t}: {len(ra)} rows")
        continue
    print(f"DIFFERS  {t}: A {len(ra)} rows, B {len(rb)} rows")
    if t not in NATURAL:
        print(f"    without timestamps, row ids and content type ids: "
              f"{'the same' if rows(a, t, True) == rows(b, t, True) else 'still differ'}")
    for r in sorted(set(ra) - set(rb))[:8]:
        print(f"    only in A: {r[:240]}")
    for r in sorted(set(rb) - set(ra))[:8]:
        print(f"    only in B: {r[:240]}")
print(f"tables holding rows in either: {held}; identical: {same}; differing: {held - same}")
