"""slcmp.py A B OUTDIR: two SQLite files compared my way.
Tables: column definitions split at top-level commas and sorted (column order dropped), constraints kept.
Indexes, triggers, views: their SQL; plus PRAGMA foreign keys and index columns by name; plus every row of every
table but django_migrations (ids dropped; content types/permissions/groups by natural key)."""
import json, re, sqlite3, sys
a, b, outdir = sys.argv[1:4]

def split_top(body):
    parts, depth, cur = [], 0, ""
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur.strip()); cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts

def facts(path):
    con = sqlite3.connect(path)
    con.row_factory = None
    print(path, "integrity:", con.execute("PRAGMA integrity_check").fetchone()[0])
    lines = []
    for typ, name, tbl, sql in con.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY 1,2"):
        if name.startswith("sqlite_autoindex"):
            idx = con.execute(f'PRAGMA index_info("{name}")').fetchall()
            lines.append(json.dumps(["autoindex", tbl, sorted(r[2] for r in idx)]))
            continue
        if typ == "table" and sql:
            m = re.match(r'CREATE TABLE "?([^"\s]+)"?\s*\((.*)\)\s*$', sql, re.S)
            if m:
                for part in sorted(split_top(m.group(2))):
                    lines.append(json.dumps(["tablepart", name, part]))
            else:
                lines.append(json.dumps(["table", name, sql]))
            for fk in con.execute(f'PRAGMA foreign_key_list("{name}")').fetchall():
                lines.append(json.dumps(["fk", name, fk[2], fk[3], fk[4], fk[5], fk[6], fk[7]]))
        elif typ in ("index", "trigger", "view") and sql:
            lines.append(json.dumps([typ, tbl, name, re.sub(r"\s+", " ", sql)]))
    lines.sort()
    ct = dict(con.execute("SELECT id, app_label || '.' || model FROM django_content_type"))
    perm = dict(con.execute("SELECT p.id, t.app_label || '.' || p.codename FROM auth_permission p JOIN django_content_type t ON t.id=p.content_type_id"))
    group = dict(con.execute("SELECT id, name FROM auth_group"))
    rows, counts = [], {}
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")]
    for t in tables:
        if t == "django_migrations":
            continue
        cur = con.execute(f'SELECT * FROM "{t}"')
        cols = [d[0] for d in cur.description]
        n = 0
        for r in cur.fetchall():
            n += 1
            d = dict(zip(cols, r)); d.pop("id", None)
            for k in list(d):
                if k.endswith("content_type_id") and d[k] in ct: d[k] = ct[d[k]]
                elif k == "permission_id" and d[k] in perm: d[k] = perm[d[k]]
                elif k == "group_id" and d[k] in group: d[k] = group[d[k]]
            rows.append(json.dumps([t, d], sort_keys=True, default=str))
        counts[t] = n
    rows.sort()
    seq = sorted(f"{n} {s}" for n, s in con.execute("SELECT name, seq FROM sqlite_sequence")) if con.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone() else []
    names = sorted(f"{x}.{y}" for x, y in con.execute("SELECT app, name FROM django_migrations"))
    return lines, rows, counts, seq, names

A, B = facts(a), facts(b)
for i, kind in enumerate(["schema", "rows", None, "seq", "migrations"]):
    if kind is None:
        continue
    la, lb = (A[i], B[i])
    open(f"{outdir}/A.{kind}", "w").write("\n".join(la) + "\n"); open(f"{outdir}/B.{kind}", "w").write("\n".join(lb) + "\n")
    sa, sb = set(la), set(lb)
    print(f"{kind}: A {len(la)} B {len(lb)}; only A {len(sa - sb)}; only B {len(sb - sa)}")
kinds = {}
for l in A[0]:
    kinds.setdefault(json.loads(l)[0], [0, 0])[0] += 1
for l in B[0]:
    kinds.setdefault(json.loads(l)[0], [0, 0])[1] += 1
print("schema kinds A/B:", json.dumps(kinds))
print("tables with rows A:", {t: n for t, n in A[2].items() if n})
print("tables with rows B:", {t: n for t, n in B[2].items() if n})
