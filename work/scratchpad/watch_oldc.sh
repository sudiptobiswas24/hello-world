#!/bin/bash
# The fourth start's pg-c: report when its lane ends, with its result and any FAIL or ERROR lines.
while pgrep -f "w12-gate/scripts/gate/lane.sh g135 pg-c" >/dev/null; do sleep 60; done
tail -4 /home/user/work/gate_g135y/pg-c_driver.txt
grep -E "^(FAIL|ERROR):" /home/user/work/gate_g135y/g135_pg_C.log | head -30
