#!/bin/bash
# Records when the fresh build's line in mig_pg.log gets its verdict (polled every 5 s).
L=/tmp/claude-0/s/887869910331/scratchpad/squash/rh2/mig_pg.log
until grep -qE "test_built_as_the_plant_builds_it .*\.\.\. (ok|FAIL|ERROR|skipped)" $L || grep -q "^exit=" $L; do sleep 5; done
echo "verdict seen at $(date -u +%FT%TZ): $(grep -oE 'test_built_as_the_plant_builds_it .*\.\.\. [a-zA-Z]+' $L | tail -c 40)"
