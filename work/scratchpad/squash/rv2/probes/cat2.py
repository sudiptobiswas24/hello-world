"""cat2.py DB APPROLE OUT: schema facts of DB (my own queries), sorted lines; the app role's name and the db name masked."""
import json, sys
import psycopg

db, approle, out = sys.argv[1], sys.argv[2], sys.argv[3]
conn = psycopg.connect(f"postgresql://erp:erp@localhost:5432/{db}")
cur = conn.cursor()
NS = "n.nspname NOT IN ('pg_catalog','information_schema','pg_toast')"
Q = {
 "rel": f"""SELECT n.nspname, c.relname, c.relkind, pg_get_userbyid(c.relowner), c.relpersistence, c.relreplident,
              c.relrowsecurity, coalesce(array_to_string(c.reloptions, ','), ''), coalesce(c.relacl::text, '')
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {NS} AND c.relkind <> 'i'""",
 "col": f"""SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
              coalesce(pg_get_expr(d.adbin, d.adrelid), ''), a.attidentity, a.attgenerated,
              coalesce(co.collname, ''), a.attstorage, coalesce(col_description(c.oid, a.attnum), ''),
              coalesce(a.attacl::text, '')
            FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
            LEFT JOIN pg_collation co ON co.oid=a.attcollation AND a.attcollation <> 100
            WHERE {NS} AND c.relkind IN ('r','p','v','m') AND a.attnum>0 AND NOT a.attisdropped""",
 "con": f"""SELECT c.relname, k.conname, k.contype, pg_get_constraintdef(k.oid), k.condeferrable, k.condeferred,
              k.convalidated, k.connoinherit
            FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {NS}""",
 "idx": f"""SELECT t.relname, i.relname, pg_get_indexdef(x.indexrelid), x.indisunique, x.indisprimary, x.indisvalid,
              x.indisready, x.indimmediate, coalesce(pg_get_expr(x.indpred, x.indrelid), '')
            FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_class t ON t.oid=x.indrelid
            JOIN pg_namespace n ON n.oid=t.relnamespace WHERE {NS}""",
 "trg": f"""SELECT c.relname, t.tgname, t.tgenabled, pg_get_triggerdef(t.oid)
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE {NS} AND NOT t.tgisinternal""",
 "fn": f"""SELECT n.nspname, p.proname, pg_get_function_identity_arguments(p.oid), p.prosecdef,
              coalesce(array_to_string(p.proconfig, ','), ''), pg_get_userbyid(p.proowner), md5(pg_get_functiondef(p.oid)),
              coalesce(p.proacl::text, ''), p.provolatile
            FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE {NS} AND p.prokind IN ('f','p')
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=p.oid AND d.deptype='e')""",
 "extfn": f"""SELECT e.extname, count(*) FROM pg_depend d JOIN pg_extension e ON e.oid=d.refobjid
            WHERE d.deptype='e' AND d.classid='pg_proc'::regclass GROUP BY 1""",
 "ext": "SELECT extname, extversion, extnamespace::regnamespace::text, pg_get_userbyid(extowner) FROM pg_extension",
 "seq": f"""SELECT s.relname, format_type(q.seqtypid, NULL), q.seqstart, q.seqincrement, q.seqmax, q.seqmin, q.seqcycle,
              q.seqcache, coalesce(t.relname, ''), coalesce(d.deptype::text, '')
            FROM pg_sequence q JOIN pg_class s ON s.oid=q.seqrelid JOIN pg_namespace n ON n.oid=s.relnamespace
            LEFT JOIN pg_depend d ON d.objid=s.oid AND d.classid='pg_class'::regclass AND d.refclassid='pg_class'::regclass
            LEFT JOIN pg_class t ON t.oid=d.refobjid WHERE {NS}""",
 "defacl": """SELECT pg_get_userbyid(defaclrole), coalesce(defaclnamespace::regnamespace::text,''), defaclobjtype,
              defaclacl::text FROM pg_default_acl""",
 "db": "SELECT datacl::text, pg_get_userbyid(datdba), pg_encoding_to_char(encoding), datcollate FROM pg_database WHERE datname=current_database()",
 "nsp": "SELECT nspname, coalesce(nspacl::text,''), pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema'",
 "relcomment": f"""SELECT c.relname, obj_description(c.oid, 'pg_class') FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE {NS} AND obj_description(c.oid, 'pg_class') IS NOT NULL""",
 "policy": "SELECT tablename, policyname, cmd, qual, with_check FROM pg_policies WHERE schemaname='public'",
 "rule": "SELECT tablename, rulename, definition FROM pg_rules WHERE schemaname='public'",
 "view": "SELECT viewname, md5(definition) FROM pg_views WHERE schemaname='public'",
 "type": f"""SELECT t.typname, t.typtype FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
            WHERE {NS} AND t.typtype NOT IN ('c','b') AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=t.oid AND d.deptype='e')""",
 "role": """SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolcanlogin, rolinherit, rolbypassrls FROM pg_roles
            WHERE rolname = %(approle)s""",
}
lines = []
for kind, sql in Q.items():
    cur.execute(sql, {"approle": approle}) if kind == "role" else cur.execute(sql)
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
