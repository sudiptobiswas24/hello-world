"""slcat2.py FILE OUT : SQLite schema as sorted lines, column order ignored, auto-index names ignored, every CHECK
clause kept whole (balanced parentheses), the table's other clauses too."""
import json, re, sqlite3, sys

db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
out = []


def clauses(sql):
    body = sql[sql.index("(") + 1: sql.rindex(")")]
    parts, depth, cur, q = [], 0, "", None
    for ch in body:
        if q:
            cur += ch
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur.strip()); cur = ""
        else:
            cur += ch
    parts.append(cur.strip())
    return parts


for (t, sql) in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
    for p in clauses(sql):
        if p.startswith('"'):
            name = p.split('"')[1]
            out.append(["col", t, name, p])
        else:
            out.append(["tcl", t, p])
for name, t, sql in db.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type='index'"):
    cols = [(r[2], r[3], r[4]) for r in db.execute(f'PRAGMA index_xinfo("{name}")') if r[5]]
    u = [r[2] for r in db.execute(f'PRAGMA index_list("{t}")') if r[1] == name][0]
    if sql is None:
        out.append(["autoindex", t, json.dumps(cols), u])
    else:
        out.append(["index", t, name, re.sub(r"\s+", " ", sql)])
for name, t, sql in db.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type in ('trigger','view')"):
    out.append(["trigger/view", t, name, sql])
lines = sorted(json.dumps(x) for x in out)
open(sys.argv[2], "w").write("\n".join(lines) + "\n")
k = {}
for x in out:
    k[x[0]] = k.get(x[0], 0) + 1
print(sys.argv[1], json.dumps(k))
