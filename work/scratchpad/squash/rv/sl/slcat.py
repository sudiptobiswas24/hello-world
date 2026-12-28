"""slcat.py FILE OUT: SQLite schema facts as sorted lines (columns, indexes with their SQL, foreign keys, checks)."""
import json, re, sqlite3, sys

db = sqlite3.connect(sys.argv[1])
lines = []
tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
for t in tables:
    for cid, name, typ, notnull, dflt, pk in db.execute(f'PRAGMA table_info("{t}")'):
        lines.append(["column", t, name, typ, notnull, dflt, pk])
    for row in db.execute(f'PRAGMA foreign_key_list("{t}")'):
        lines.append(["fk", t, row[2], row[3], row[4], row[5], row[6], row[7]])
    sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
    for m in re.finditer(r'CONSTRAINT "([^"]+)" CHECK \((.*?)\)(?=, CONSTRAINT|, [A-Z"]|\)$)', sql):
        lines.append(["check", t, m.group(1), m.group(2)])
    for m in re.finditer(r'"([^"]+)" [a-z ]+ NOT NULL CHECK \(([^)]*)\)', sql):
        lines.append(["colcheck", t, m.group(1), m.group(2)])
    lines.append(["checkcount", t, sql.count(" CHECK ")])
for name, t, sql in db.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type='index'"):
    cols = [(r[2], r[3], r[4], r[5]) for r in db.execute(f'PRAGMA index_xinfo("{name}")') if r[5]]
    unique = db.execute(f'PRAGMA index_list("{t}")').fetchall()
    u = [r[2] for r in unique if r[1] == name]
    where = sql.split(" WHERE ", 1)[1] if sql and " WHERE " in sql else ""
    lines.append(["index", t, name, json.dumps(cols), u, where, "auto" if sql is None else "sql"])
for name, t in db.execute("SELECT name, tbl_name FROM sqlite_master WHERE type='trigger'"):
    lines.append(["trigger", t, name])
out = sorted(json.dumps(l, default=str) for l in lines)
open(sys.argv[2], "w").write("\n".join(out) + "\n")
counts = {}
for l in lines:
    counts[l[0]] = counts.get(l[0], 0) + 1
print(sys.argv[1], len(tables), "tables", json.dumps(counts))
