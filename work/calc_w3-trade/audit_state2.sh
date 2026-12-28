#!/bin/bash
# audit_state.sh STATE... : for each prepared state in turn, makemigrations --check and audit_invariants in the audit worktree.
for name in "$@"; do
  /home/user/work/calc_w3-trade/at.sh /home/user/work/w3-trade-audit2 "$name" > /dev/null
  cd /home/user/work/w3-trade-audit2
  out=/home/user/work/calc_w3-trade/p3b/${name}_audit.txt
  nice -n 19 .venv/bin/python manage.py makemigrations --check --dry-run > /home/user/work/calc_w3-trade/p3b/${name}_mm.txt 2>&1; echo "exit $?" >> /home/user/work/calc_w3-trade/p3b/${name}_mm.txt
  nice -n 19 .venv/bin/python manage.py audit_invariants > "$out" 2>&1; echo "exit $?" >> "$out"
done
