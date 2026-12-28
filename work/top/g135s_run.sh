#!/bin/bash
# The gate for waves 1 to 3 and the squash; the sentinel says a gate is running.
echo "gate g135 (waves 1-3, the squash and three g135 fixes, sixth start) running since $(date -u +%H:%M); expected about 6 hours" > /home/user/work/GATE_RUNNING
bash /home/user/work/g135s_chain.sh d5f9b1e4 > /home/user/work/g135s_chain.out 2>&1
rm -f /home/user/work/GATE_RUNNING
