"""slrows.py FILE OUT : every row of every table, columns by name, times masked; content types and permissions by
natural key; django_migrations left out (its own file)."""
import json, sqlite3, sys, re

db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
ct = {i: f"{a}.{m}" for i, a, m in db.execute("select id, app_label, model from django_content_type")}
perm = {i: f"{ct[c]}:{n}" for i, c, n in db.execute("select id, content_type_id, codename from auth_permission")}
grp = {i: n for i, n in db.execute("select id, name from auth_group")}
timey = re.compile(r"(_at|^applied|^at|^moment|^when|^created|^updated|^recorded|^changed|^date_joined|^last_login)$")
lines, counts = [], {}
for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
    cols = [r[1] for r in db.execute(f'PRAGMA table_info("{t}")')]
    rows = db.execute(f'SELECT * FROM "{t}"').fetchall()
    counts[t] = len(rows)
    if t == "django_migrations":
        open(sys.argv[2] + ".migrations", "w").write("\n".join(sorted(f"{r[1]}.{r[2]}" for r in rows)) + "\n")
        continue
    for r in rows:
        d = dict(zip(cols, r))
        for c in cols:
            if timey.search(c):
                d[c] = "<time>"
        if t == "django_content_type":
            d.pop("id")
        if t == "auth_permission":
            d.pop("id"); d["content_type_id"] = ct[d["content_type_id"]]
        if t == "auth_group_permissions":
            d.pop("id"); d["group_id"] = grp[d["group_id"]]; d["permission_id"] = perm[d["permission_id"]]
        if "content_type_id" in d and t != "auth_permission" and d["content_type_id"] in ct:
            d["content_type_id"] = ct[d["content_type_id"]]
        lines.append(t + " " + json.dumps(d, sort_keys=True, default=str))
open(sys.argv[2], "w").write("\n".join(sorted(lines)) + "\n")
open(sys.argv[2] + ".counts", "w").write("\n".join(f"{k} {v}" for k, v in sorted(counts.items())) + "\n")
print(sys.argv[1], sum(counts.values()), "rows in", len(counts), "tables")
