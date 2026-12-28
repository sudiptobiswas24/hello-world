#!/bin/bash
# Gate g135 (sixth start): waves 1-3, the squash and three g135 fixes, on 94807aeb (base d5f9b1e4).
# The fifth start was stopped once the fourth's pg-c showed a stale race test (fixed in 94807aeb). The lanes that
# never finished on this code go first: ui; ist beside pg-c; pg-b once ist ends; mig once pg-c ends (no browser
# lane beside mig); pg-a once pg-b ends. A lane that fails is reported at once, and the rest run on, so one cycle
# finds every failure.
T=/home/user/work/w13-gate; L=/home/user/work/gate_g135s; P=g135
BASE=${1:?the base: the pushed base d5f9b1e4}
export GATE_TREE=$T GATE_LOGS=$L
mkdir -p "$L"; cd "$L" || exit 2
ts() { date -u +%H:%M; }
HEAD=$(git -C "$T" rev-parse HEAD)
passed() {
    local d="$L/$1_driver.txt"
    [ -f "$d" ] && grep -q "^HEAD $HEAD dirty=0" "$d" || return 1
    case $1 in
        ui)  ! grep -qiE "failed|Traceback" "$d" && grep -q "names: clean" "$d" && grep -q "^register: 0 row" "$d" \
                 && grep -q "No invariant findings" "$d" && grep -q "No changes detected" "$d" ;;
        mig) grep -q "^mig finished" "$d" && ! grep -qE "exit=[1-9]" "$d" ;;
        *)   grep -qE "exit=0$" "$d" && grep -q "^OK" "$d" && ! grep -q "^FAILED" "$d" ;;
    esac
}
lane() {
    local name=$1; shift
    if passed "$name"; then echo "$(ts) $name passed already"; return 0; fi
    [ -f "$L/${name}_driver.txt" ] && mv -f "$L/${name}_driver.txt" "$L/${name}_driver.txt.before_$(date -u +%H%M)"
    echo "$(ts) start $name (MemAvailable $(awk '/MemAvailable/ {printf "%.1f GB", $2/1048576}' /proc/meminfo))"
    env "$@" bash "$T/scripts/gate/lane.sh" $P "$name" > "$L/${name}_driver.txt" 2>&1 < /dev/null
    passed "$name" || { echo "$(ts) LANE FAILED: $name did not pass, read $L/${name}_driver.txt"; return 1; }
    echo "$(ts) $name passed"
}
( while true; do echo "$(ts) $(awk '/MemAvailable/ {printf "%.1f", $2/1048576}' /proc/meminfo) GB free, load $(cut -d' ' -f1 /proc/loadavg)"; sleep 60; done ) >> "$L/mem.log" & memlog=$!
echo "$(ts) HEAD $HEAD"
end() { kill $memlog; echo "$(ts) chain ended with a lane not passed"; exit 1; }
failed=""
lane ui || { kill $memlog; echo "$(ts) chain ended with a lane not passed: ui"; exit 1; }
( lane ist ) & i=$!
sleep 20
( lane pg-c ) & c=$!
wait $i || failed="$failed ist"
( lane pg-b ) & b=$!
wait $c || failed="$failed pg-c"
( lane mig GATE_BASE=$BASE ) & m=$!
wait $b || failed="$failed pg-b"
( lane pg-a ) & a=$!
wait $m || failed="$failed mig"
wait $a || failed="$failed pg-a"
kill $memlog
if [ -z "$failed" ]; then echo "$(ts) chain done"; else echo "$(ts) chain ended with a lane not passed:$failed"; exit 1; fi
