#!/bin/bash
f=/home/user/work/g135z_chain.out
n=$(grep -cE "passed|STOP|chain (done|ended)|FAIL" $f)
while true; do
  m=$(grep -cE "passed|STOP|chain (done|ended)|FAIL" $f)
  if [ "$m" -gt "$n" ]; then tail -4 $f; exit 0; fi
  if ! pgrep -f g135z_chain.sh >/dev/null; then echo "chain process gone"; tail -4 $f; exit 0; fi
  sleep 60
done
