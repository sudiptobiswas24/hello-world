"""catalog.py DB APPROLE OUT: every schema fact of DB as sorted lines, the app role's name replaced by APPROLE."""
import json, sys
import psycopg

db, approle, out = sys.argv[1], sys.argv[2], sys.argv[3]
conn = psycopg.connect(f"postgresql://erp:erp@localhost:5432/{db}")
cur = conn.cursor()
Q = {
 "table": """SELECT c.relname, c.relkind, pg_get_userbyid(c.relowner), c.relpersistence, c.relrowsecurity,
               coalesce(array_to_string(c.reloptions, ','), '')
             FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','p','v','m','f')""",
 "column": """SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
               coalesce(pg_get_expr(d.adbin, d.adrelid), ''), a.attidentity, a.attgenerated,
               coalesce((SELECT collname FROM pg_collation WHERE oid = a.attcollation AND a.attcollation <> 100), ''),
               coalesce(col_description(c.oid, a.attnum), '')
             FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
             WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped""",
 "constraint": """SELECT c.relname, k.conname, k.contype, pg_get_constraintdef(k.oid), k.condeferrable, k.condeferred, k.convalidated
             FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid WHERE c.relnamespace='public'::regnamespace""",
 "index": """SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname='public'""",
 "trigger": """SELECT c.relname, t.tgname, t.tgenabled, pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
             WHERE c.relnamespace='public'::regnamespace AND NOT t.tgisinternal""",
 "function": """SELECT p.proname, pg_get_function_identity_arguments(p.oid), p.prosecdef, coalesce(array_to_string(p.proconfig, ','), ''),
               pg_get_userbyid(p.proowner), md5(p.prosrc), coalesce(array_to_string(p.proacl::text[], ','), '')
             FROM pg_proc p WHERE p.pronamespace='public'::regnamespace""",
 "extension": "SELECT extname, extversion, extnamespace::regnamespace::text FROM pg_extension",
 "sequence": """SELECT s.relname, format_type(q.seqtypid, NULL), q.seqstart, q.seqincrement, q.seqmax, q.seqmin, q.seqcycle,
               pg_get_userbyid(s.relowner), coalesce(array_to_string(s.relacl::text[], ','), '')
             FROM pg_sequence q JOIN pg_class s ON s.oid=q.seqrelid WHERE s.relnamespace='public'::regnamespace""",
 "acl": """SELECT c.relname, c.relkind, coalesce(array_to_string(c.relacl::text[], ','), '') FROM pg_class c
             WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','p','v','m','S')""",
 "defacl": """SELECT pg_get_userbyid(defaclrole), coalesce(defaclnamespace::regnamespace::text,''), defaclobjtype,
               array_to_string(defaclacl::text[], ',') FROM pg_default_acl""",
 "dbacl": "SELECT datname IS NOT NULL, array_to_string(datacl::text[], ',') FROM pg_database WHERE datname = current_database()",
 "schemaacl": "SELECT nspname, array_to_string(nspacl::text[], ','), pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname='public'",
 "tablecomment": """SELECT c.relname, obj_description(c.oid, 'pg_class') FROM pg_class c
             WHERE c.relnamespace='public'::regnamespace AND obj_description(c.oid, 'pg_class') IS NOT NULL""",
 "policy": "SELECT tablename, policyname, cmd, qual, with_check FROM pg_policies WHERE schemaname='public'",
 "rule": "SELECT tablename, rulename, definition FROM pg_rules WHERE schemaname='public'",
 "type": """SELECT t.typname, t.typtype FROM pg_type t WHERE t.typnamespace='public'::regnamespace AND t.typtype NOT IN ('c','b') """,
}
lines = []
for kind, sql in Q.items():
    cur.execute(sql)
    for row in cur.fetchall():
        text = json.dumps([kind] + [str(v) for v in row])
        if approle != "none":
            text = text.replace(approle, "APPROLE")
        text = text.replace(db, "DBNAME")
        lines.append(text)
lines.sort()
open(out, "w").write("\n".join(lines) + "\n")
counts = {}
for line in lines:
    k = json.loads(line)[0]
    counts[k] = counts.get(k, 0) + 1
print(db, json.dumps(counts))
