#!/bin/bash
# Gate g133: O714 and O713 on the pushed g132 tip and its HANDOFF entry. Two lanes at a time; no browser lane
# beside mig: ui alone; mig beside pg-a then pg-b; ist once mig has ended; pg-c once mig and pg-b have ended,
# beside ist. Nothing else runs on the machine while ist does (g131: a loaded machine took ist to 8,130 seconds
# of its 9,000). Rebuilt on 19 December after the session moved to a new container and every log was lost.
T=/home/user/work/g133; L=/home/user/work/gate_g133; P=g133
BASE=${1:?the base: the pushed HANDOFF commit after g132}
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
gone() { while pgrep -f "lane\.sh [^ ]+ $1$" > /dev/null; do sleep 30; done; }
( while true; do echo "$(ts) $(awk '/MemAvailable/ {printf "%.1f", $2/1048576}' /proc/meminfo) GB free, load $(cut -d' ' -f1 /proc/loadavg)"; sleep 60; done ) >> "$L/mem.log" & memlog=$!
echo "$(ts) HEAD $HEAD"
lane ui || { kill $memlog; echo "$(ts) chain ended with a lane not passed"; exit 1; }
( lane mig GATE_BASE=$BASE ) & m=$!
sleep 20
( gone mig; if passed mig; then lane ist; else echo "$(ts) STOP: mig did not pass, read $L/mig_driver.txt"; exit 1; fi ) & s1=$!
( lane pg-a && lane pg-b && { gone mig; passed mig && lane pg-c; } ) & s2=$!
wait $m; wait $s1; r1=$?; wait $s2; r2=$?
kill $memlog
if [ $r1$r2 = 00 ] && passed ui && passed mig && passed pg-a && passed pg-b && passed ist && passed pg-c; then
    echo "$(ts) chain done"; else echo "$(ts) chain ended with a lane not passed"; fi
