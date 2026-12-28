#!/bin/bash
# audit_at.sh NAME BASE PATCH : audit_invariants and makemigrations --check on BASE + PATCH in the audit worktree.
name=$1; base=$2; patch=$3; out=/home/user/work/calc_w3-trade/p3b/${name}_audit.txt
cd /home/user/work/w3-trade-audit || exit 2
git checkout -q -- . && git clean -fdq apps docs frontend/src && git checkout -q --detach "$base" && git apply "$patch" || { echo "apply failed" > "$out"; exit 1; }
nice -n 19 .venv/bin/python manage.py makemigrations --check --dry-run > /home/user/work/calc_w3-trade/p3b/${name}_mm.txt 2>&1; echo "exit $?" >> /home/user/work/calc_w3-trade/p3b/${name}_mm.txt
nice -n 19 .venv/bin/python manage.py audit_invariants > "$out" 2>&1; echo "exit $?" >> "$out"
