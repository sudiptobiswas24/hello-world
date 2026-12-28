"""seqstate.py DB OUT: every sequence's last_value and is_called (data, not schema: pg_dump --schema-only omits it)."""
import sys
import psycopg
db, out = sys.argv[1], sys.argv[2]
conn = psycopg.connect(f"postgresql://erp:erp@localhost:5432/{db}")
cur = conn.cursor()
cur.execute("SELECT schemaname, sequencename, last_value FROM pg_sequences WHERE schemaname='public' ORDER BY 2")
rows = [f"{s}.{n} {v}" for s, n, v in cur.fetchall()]
open(out, "w").write("\n".join(rows) + "\n")
print(db, len(rows), "sequences;", sum(1 for r in rows if not r.endswith(" None")), "used")
