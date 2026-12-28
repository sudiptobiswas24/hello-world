#!/bin/bash
# Gate g135, sixth start: ist again on the same tip. The first ist ran out of its 9000-second limit beside pg-c at
# 10,738 of 11,502 tests, none failed (exit 124, no verdict): waves 1-3 took the browser tests from 186 to 350. This
# runs the same command on the same clean tree from a copy of scripts/gate whose only change is the ist limit,
# 14000 seconds (O970). It starts once mig has ended: no browser lane beside mig (O592).
L=/home/user/work/gate_g135s; T=/home/user/work/w13-gate; OUT=/home/user/work/g135s_ist.out
ts() { date -u +%H:%M; }
until grep -qE " mig passed$| LANE FAILED: mig " /home/user/work/g135s_chain.out; do sleep 60; done
while pgrep -f "lane\.sh [^ ]+ mig$" >/dev/null || pgrep -f "lane\.sh [^ ]+ ist$" >/dev/null; do sleep 30; done
[ -f "$L/ist_driver.txt" ] && mv -f "$L/ist_driver.txt" "$L/ist_driver.txt.timed_out_0823"
echo "$(ts) start ist again, limit 14000 s (MemAvailable $(awk '/MemAvailable/ {printf "%.1f GB", $2/1048576}' /proc/meminfo))" >> "$OUT"
GATE_TREE=$T GATE_LOGS=$L bash /home/user/work/gate_tools_ist/lane.sh g135 ist > "$L/ist_driver.txt" 2>&1 < /dev/null
if grep -q "^HEAD $(git -C $T rev-parse HEAD) dirty=0" "$L/ist_driver.txt" && grep -qE "exit=0$" "$L/ist_driver.txt" \
   && grep -q "^OK" "$L/ist_driver.txt" && ! grep -q "^FAILED" "$L/ist_driver.txt"; then
    echo "$(ts) ist passed (second run)" >> "$OUT"
else
    echo "$(ts) LANE FAILED: ist (second run) did not pass, read $L/ist_driver.txt" >> "$OUT"
fi
