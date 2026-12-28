#!/bin/bash
f=/home/user/work/g135s_chain.out; g=/home/user/work/g135s_ist.out
pat="passed|STOP|chain (done|ended)|FAIL|TIMED|start ist"
count() { cat $f $g 2>/dev/null | grep -cE "$pat"; }
n=$(count)
while true; do
  if [ "$(count)" -gt "$n" ]; then tail -3 $f; tail -3 $g; exit 0; fi
  if ! pgrep -f "g135s_chain.sh|g135s_ist_run.sh" >/dev/null; then echo "chain and ist runner gone"; tail -3 $f; tail -3 $g; exit 0; fi
  sleep 60
done
