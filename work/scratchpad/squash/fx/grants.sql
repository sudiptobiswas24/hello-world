\set role :'role'
SELECT 'tables without SIUD', count(*) FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','p')
  AND c.relname NOT IN ('core_ledgerchange','core_recordevent')
  AND NOT (has_table_privilege(:role, c.oid, 'SELECT') AND has_table_privilege(:role, c.oid, 'INSERT') AND has_table_privilege(:role, c.oid, 'UPDATE') AND has_table_privilege(:role, c.oid, 'DELETE'));
SELECT 'tables with SIUD', count(*) FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','p')
  AND (has_table_privilege(:role, c.oid, 'SELECT') AND has_table_privilege(:role, c.oid, 'INSERT') AND has_table_privilege(:role, c.oid, 'UPDATE') AND has_table_privilege(:role, c.oid, 'DELETE'));
SELECT 'tables with TRUNCATE/TRIGGER/REFERENCES', count(*) FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','p')
  AND (has_table_privilege(:role, c.oid, 'TRUNCATE') OR has_table_privilege(:role, c.oid, 'TRIGGER') OR has_table_privilege(:role, c.oid, 'REFERENCES'));
SELECT 'log/edit', c.relname, string_agg(p, ',' ORDER BY p) FROM pg_class c, unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE']) p
  WHERE c.relname IN ('core_ledgerchange','core_recordevent') AND c.relnamespace='public'::regnamespace AND has_table_privilege(:role, c.oid, p) GROUP BY c.relname;
SELECT 'sequences without USAGE,SELECT,UPDATE', count(*) FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND c.relkind='S'
  AND c.relname <> 'core_ledgerchange_id_seq'
  AND NOT (has_sequence_privilege(:role, c.oid, 'USAGE') AND has_sequence_privilege(:role, c.oid, 'SELECT') AND has_sequence_privilege(:role, c.oid, 'UPDATE'));
SELECT 'sequences', count(*) FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND c.relkind='S';
SELECT 'log seq', has_sequence_privilege(:role, 'core_ledgerchange_id_seq', 'USAGE'), has_sequence_privilege(:role, 'core_ledgerchange_id_seq', 'SELECT'), has_sequence_privilege(:role, 'core_ledgerchange_id_seq', 'UPDATE');
SELECT 'defacl', d.defaclobjtype, a.privilege_type FROM pg_default_acl d JOIN pg_namespace n ON n.oid=d.defaclnamespace, aclexplode(d.defaclacl) a
  WHERE n.nspname='public' AND a.grantee=(SELECT oid FROM pg_roles WHERE rolname=:role) ORDER BY 2,3;
