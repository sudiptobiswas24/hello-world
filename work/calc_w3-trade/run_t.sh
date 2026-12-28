#!/bin/bash
# run_t.sh OUT WORKTREE labels... : one test run, killed if the release gate starts (GATE_RUNNING appears).
out=$1; wt=$2; shift 2
cd "$wt" || exit 2
export PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium
setsid env PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test "$@" --settings=fastsettings --exclude-tag migration --parallel 1 > "$out" 2>&1 &
pid=$!
while kill -0 $pid 2>/dev/null; do
  if [ -f /home/user/work/GATE_RUNNING ]; then kill -- -$pid; echo "KILLED: the gate started" >> "$out"; fi
  sleep 10
done
wait $pid; echo "exit $?" >> "$out"
