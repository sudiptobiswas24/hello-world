#!/bin/bash
# The gate for waves 1 and 2, with the sentinel wave 3's builders wait on: while it exists they run no tests.
echo "gate g135 (waves 1+2) running since $(date -u +%H:%M); expected about 6 hours" > /home/user/work/GATE_RUNNING
bash /home/user/work/g135w_chain.sh d5f9b1e4 > /home/user/work/g135w_chain.out 2>&1
rm -f /home/user/work/GATE_RUNNING
