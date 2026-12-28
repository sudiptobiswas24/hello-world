#!/bin/bash
# compare.sh : sq_fx_new (fresh history, two roles) against sq_rv_old (old history, two roles): catalogue, normalised
# pg_dump, rows, the app role's grants, column order.
set -u
F=/tmp/claude-0/s/887869910331/scratchpad/squash/fx; O=$F/cmp; P=/tmp/claude-0/s/887869910331/scratchpad/squash/rv3/probes
C=/tmp/claude-0/s/887869910331/scratchpad/squash/rv3/cmp; PY=/home/user/work/sq-rehearsal/.venv/bin/python
export PGPASSWORD=erp
$PY $P/cat2.py sq_fx_new sq_fx_app $O/cat_sq_fx_new.txt
pg_dump -h localhost -U erp --schema-only sq_fx_new > $O/dump_sq_fx_new.sql; echo "pg_dump exit=$?"
$PY $P/normdump.py $O/dump_sq_fx_new.sql $O/norm_sq_fx_new.sql sq_fx_app sq_fx_new
$PY $P/rows2.py sq_fx_new $O/rows_sq_fx_new.txt
echo "catalogue vs sq_rv_old: $(diff $C/cat_sq_rv_old.txt $O/cat_sq_fx_new.txt | grep -c '^[<>]') lines differ"
echo "normalised dump vs sq_rv_old: $(diff $C/norm_sq_rv_old.sql $O/norm_sq_fx_new.sql | grep -c '^[<>]') lines differ"
diff $C/rows_sq_rv_old.txt $O/rows_sq_fx_new.txt > $O/rows.diff
echo "rows vs sq_rv_old: $(grep -c '^[<>]' $O/rows.diff) lines differ; row lines old $(wc -l < $C/rows_sq_rv_old.txt) new $(wc -l < $O/rows_sq_fx_new.txt)"
grep '^[<>]' $O/rows.diff | cut -c1-200
echo "django_migrations: $(psql -h localhost -U erp -d sq_fx_new -Atc "select count(*), count(*) filter (where name like '%squashed_2026%') from django_migrations")"
echo "app role grants:"; psql -h localhost -U erp -d sq_fx_new -At -v role=sq_fx_app -f $F/grants.sql
echo "trgm: $(psql -h localhost -U erp -d sq_fx_new -Atc "select count(*) from pg_indexes where schemaname='public' and indexname like '%\_trgm'")"
psql -h localhost -U erp -d sq_fx_new -Atc "select indexname from pg_indexes where schemaname='public' and indexname like '%\_trgm' order by 1" > $O/trgm_new.txt
echo "trgm names vs old: $(diff $F/out/trgm_old.txt $O/trgm_new.txt | grep -c '^[<>]') lines differ"
$PY $P/colorder.py sq_rv_old sq_fx_new 2>&1 | head -6
