#!/bin/bash
# Information runs on 44b22f8a while wave 3 builds: NOT a gate, and nothing is pushed on them. They find a failure of
# waves 1 and 2 now rather than hours into the combined gate. pg-b (started by g135's chain) is waited for, then
# pg-c, then ist, then the migration test with the deepest chain (core 0016: it undoes and redoes every new
# migration) and the three whose subjects are new; all at nice 19, beside the builders' own nice-19 tests.
T=/home/user/work/w12-gate; L=/home/user/work/info_44b22f8a
mkdir -p "$L"; cd "$L" || exit 2
export GATE_TREE=$T GATE_LOGS=$L
ts() { date -u +%H:%M; }
echo "$(ts) HEAD $(git -C $T rev-parse --short HEAD)"
while pgrep -f "lane\.sh g135 pg-b$" >/dev/null; do sleep 60; done
echo "$(ts) pg-b ended: $(grep -E 'exit=|^Ran|^OK|^FAILED' /home/user/work/gate_g135w/pg-b_driver.txt | tr '\n' ' ')"
for lane in pg-c ist; do
    echo "$(ts) start $lane (MemAvailable $(awk '/MemAvailable/ {printf "%.1f GB", $2/1048576}' /proc/meminfo))"
    nice -n 19 bash "$T/scripts/gate/lane.sh" info "$lane" > "$L/${lane}_driver.txt" 2>&1 < /dev/null
    echo "$(ts) $lane: $(grep -E 'exit=|^Ran|^OK|^FAILED' "$L/${lane}_driver.txt" | tr '\n' ' ')"
done
echo "$(ts) start the selected migration tests"
cd "$T" && nice -n 19 timeout 30000 env PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium .venv/bin/python manage.py test \
    apps.core.tests_numbering_years.CountersCarryAcrossTests \
    apps.inventory.tests_migrations.AReturnToStoresGivesBackItsIssueTests \
    apps.purchasing.tests_receiving_tolerance_migration.LinesPlacedBeforeTheToleranceTests \
    apps.sales.tests_return_inspection.ReturnsMadeBeforeReplacementsMigrate \
    --tag migration --parallel 1 > "$L/mig_selected.log" 2>&1
echo "$(ts) migration tests exit=$? $(grep -E '^Ran|^OK|^FAILED' "$L/mig_selected.log" | tr '\n' ' ')"
echo "$(ts) info done"
