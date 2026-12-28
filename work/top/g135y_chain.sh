#!/bin/bash
# Gate g135 (fourth start): waves 1, 2 and 3 with the migration squash and the g135 pg-a test fix, on 7db2b6ed
# (base d5f9b1e4). The third start (9d40576d) failed one test in pg-a, PostgreSQL only: a test assumed a database
# built without migrations. Order changed so the two lanes that had never run wave 3 on PostgreSQL go first:
# ui alone; pg-b beside pg-c; mig beside pg-a; ist once mig has ended. No browser lane (ist, pg-c) beside mig.
T=/home/user/work/w12-gate; L=/home/user/work/gate_g135y; P=g135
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
    passed "$name" || { echo "$(ts) STOP: $name did not pass, read $L/${name}_driver.txt"; return 1; }
    echo "$(ts) $name passed"
}
( while true; do echo "$(ts) $(awk '/MemAvailable/ {printf "%.1f", $2/1048576}' /proc/meminfo) GB free, load $(cut -d' ' -f1 /proc/loadavg)"; sleep 60; done ) >> "$L/mem.log" & memlog=$!
echo "$(ts) HEAD $HEAD"
end() { kill $memlog; echo "$(ts) chain ended with a lane not passed"; exit 1; }
lane ui || end
( lane pg-b ) & b=$!
sleep 20
( lane pg-c ) & c=$!
wait $b; rb=$?; wait $c; rc=$?
[ $rb$rc = 00 ] || end
( lane mig GATE_BASE=$BASE ) & m=$!
sleep 20
( lane pg-a ) & a=$!
wait $m; rm_=$?
[ $rm_ = 0 ] || { wait $a; end; }
lane ist; ri=$?
wait $a; ra=$?
kill $memlog
if [ $ri$ra = 00 ] && passed ui && passed mig && passed pg-a && passed pg-b && passed ist && passed pg-c; then
    echo "$(ts) chain done"; else echo "$(ts) chain ended with a lane not passed"; fi
