"""colorder.py DB_A DB_B: tables whose column order differs (attnum order of live columns), and dropped columns."""
import sys
import psycopg
def cols(db):
    with psycopg.connect(f"postgresql://erp:erp@localhost:5432/{db}") as c:
        rows = c.execute("""SELECT c.relname, a.attname, a.attisdropped FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
            WHERE c.relnamespace='public'::regnamespace AND c.relkind='r' AND a.attnum>0 ORDER BY c.relname, a.attnum""").fetchall()
    order, dropped = {}, {}
    for t, a, d in rows:
        (dropped if d else order).setdefault(t, []).append(a)
    return order, dropped
a, ad = cols(sys.argv[1]); b, bd = cols(sys.argv[2])
diff = sorted(t for t in a if t in b and a[t] != b[t])
same_set = [t for t in diff if sorted(a[t]) == sorted(b[t])]
print(f"tables {len(a)} / {len(b)}; column order differs in {len(diff)} (same columns, other order: {len(same_set)})")
print(f"dropped-column slots: {sys.argv[1]} {sum(map(len, ad.values()))} in {len(ad)} tables; {sys.argv[2]} {sum(map(len, bd.values()))}")
for t in diff[:5]:
    print(" ", t, "\n    A:", a[t][-6:], "\n    B:", b[t][-6:])
