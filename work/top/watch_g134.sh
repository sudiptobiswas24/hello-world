#!/bin/bash
# Wait up to 7000 s for gate g134's chain to print STOP or its end. Lanes passing are not reported one by one;
# the chain's file says them.
O=/home/user/work/g134_chain.out
end=$((SECONDS+7000))
until grep -qE "chain done|chain ended|STOP" "$O" || [ $SECONDS -ge $end ]; do sleep 30; done
uptime; cat "$O"; tail -3 /home/user/work/gate_g134/mem.log 2>/dev/null
