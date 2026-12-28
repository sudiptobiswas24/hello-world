#!/bin/bash
# compare.sh : catalogue, pg_dump and rows of the four builds, and the comparisons between them.
set -u
R=/tmp/claude-0/s/887869910331/scratchpad/squash/rv2; P=$R/probes; C=$R/cmp; mkdir -p $C
export PGPASSWORD=erp
PY=/home/user/work/venv/bin/python
for spec in "sq_rv_old sq_rv_bold" "sq_rv_new sq_rv_bnew" "sq_rv_old1 none" "sq_rv_new1 none"; do
  set -- $spec
  $PY $P/cat2.py $1 $2 $C/cat_$1.txt
  pg_dump -h localhost -U erp --schema-only $1 > $C/dump_$1.sql; echo "pg_dump $1 exit=$?"
  $PY $P/normdump.py $C/dump_$1.sql $C/norm_$1.sql $2 $1
  $PY $P/rows2.py $1 $C/rows_$1.txt
done
d() { echo "$1 vs $2 ($3): $(diff $C/$3_$1.* $C/$3_$2.* 2>/dev/null | grep -c '^[<>]') lines differ"; }
for kind in cat norm rows; do
  for pair in "sq_rv_old sq_rv_new" "sq_rv_old1 sq_rv_new1" "sq_rv_old sq_rv_old1" "sq_rv_new sq_rv_new1"; do
    set -- $pair
    a=$(ls $C/${kind}_$1.* | grep -v counts | grep -v migrations | head -1); b=$(ls $C/${kind}_$2.* | grep -v counts | grep -v migrations | head -1)
    echo "$kind $1 vs $2: $(diff $a $b | grep -c '^[<>]') lines differ"
  done
done
