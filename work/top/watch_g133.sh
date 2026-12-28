#!/bin/bash
# Wait up to 7000 s for gate g133's chain or its pg side stream to print STOP or an end, or for a lane to pass
# (reported once each).
O=/home/user/work/g133_chain.out; P=/home/user/work/g133_pg.out; SEEN=/home/user/work/gate_g133/.reported
mkdir -p "$(dirname "$SEEN")"; touch "$SEEN" "$P"
end=$((SECONDS+7000))
until grep -qE "chain done|chain ended" "$O" && grep -qE "pg lanes (done|ended)" "$P" || [ $SECONDS -ge $end ] \
      || [ -n "$(cat "$O" "$P" | grep -E ' passed$|STOP' | grep -vxFf "$SEEN")" ]; do sleep 30; done
cat "$O" "$P" | grep -E ' passed$|STOP' >> "$SEEN"
uptime; cat "$O"; echo "--- pg side stream"; cat "$P"; tail -3 /home/user/work/gate_g133/mem.log 2>/dev/null
