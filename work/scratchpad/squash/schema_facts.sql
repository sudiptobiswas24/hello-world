select 'table '||c.relname from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relkind='r'
union all
select 'column '||table_name||'.'||column_name||' '||data_type||coalesce('('||character_maximum_length||')','')||coalesce(' num('||numeric_precision||','||numeric_scale||')','')||' null='||is_nullable||' default='||coalesce(regexp_replace(column_default,'_seq''::regclass','_seq'),'-')||' collation='||coalesce(collation_name,'-')
  from information_schema.columns where table_schema='public'
union all
select 'constraint '||conrelid::regclass::text||' '||conname||' '||pg_get_constraintdef(oid) from pg_constraint where connamespace='public'::regnamespace
union all
select 'index '||indexname||' '||regexp_replace(indexdef,'^CREATE (UNIQUE )?INDEX \S+ ON ','\1') from pg_indexes where schemaname='public'
union all
select 'trigger '||tgrelid::regclass::text||' '||tgname from pg_trigger where not tgisinternal
union all
select 'function '||p.proname from pg_proc p where p.pronamespace='public'::regnamespace
union all
select 'extension '||extname from pg_extension
union all
select 'comment '||objoid::regclass::text||' '||objsubid||' '||description from pg_description d join pg_class c on c.oid=d.objoid where c.relnamespace='public'::regnamespace
union all
select 'sequence '||c.relname from pg_class c where c.relnamespace='public'::regnamespace and c.relkind='S'
order by 1;
