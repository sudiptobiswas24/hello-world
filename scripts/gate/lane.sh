#!/bin/bash
# One lane of the release gate, run as its own background job.
#
#   scripts/gate/lane.sh <prefix> ui|ist|pg-a|pg-b|pg-c|mig
#
# GATE_TREE  the worktree to gate (default: this repository's root). Keep it
#            clean and do not edit it while a lane runs.
# GATE_LOGS  where logs go (default: /tmp/gate-logs).
# GATE_BASE  mig lane only, optional: the pushed commit a whole gate last passed on. With it the lane runs
#            only the apps migneeded.py says <GATE_BASE>..HEAD needs, and says which it skipped and why.
#            Without it every app runs, as before.
#
# A background job may run two hours at most, and a lane killed at the limit
# has no verdict. Each lane runs two workers on a four-core machine, so run
# two lanes at a time, never more: five at once (g25) ran every one past the
# limit. Beside one other lane, ist takes about 100 minutes, pg-c 90 and
# pg-a 65. Order: ui alone (it builds the office app the browser tests
# open); ist with pg-c; then mig, detached, with pg-a and then pg-b beside
# it. No browser lane (ist, pg-c) beside mig: mig's two workers take about
# 8 GB, and a browser page crashed for want of memory beside it (O592).
# mig counts as a lane. g26 ran a third full suite beside ist and mig: it
# passed its own 9000-second limit twice with no verdict, and each rerun
# cost two hours. So mig runs beside at most one other lane.
# The full suite runs twice: on SQLite under Asia/Kolkata (ist) and on
# PostgreSQL under UTC (pg-a, pg-b, pg-c). A third run, SQLite under UTC,
# was dropped in g51 (owner, 18 November): each of its halves runs in one
# of the two, the plant runs PostgreSQL, and it cost about 110 minutes a
# gate. Migrations still run on SQLite, in mig.
# A lane run detached (setsid nohup) is not a job the session tracks, and a
# session with no tracked job running is reclaimed with its container: g26
# lost three detached lanes that way. Keep a tracked watcher job running for
# as long as any lane runs:
#   timeout 7000 bash -c 'while pgrep -f "[l]ane.sh <prefix>" >/dev/null; do sleep 60; done'
# and start another when it ends. The bracket matters: unbracketed, the
# pattern matches the watcher's own bash -c line, so it never sees the lane
# end and runs to its timeout (g28 missed pg-a's finish by 40 minutes). Give that job the Bash tool's own timeout
# of 7200000 too: its default ends the job at 30 minutes (g27).
# A test lane refuses to start without the built office app, or while a ui
# lane is building it: g27 started a lane beside ui, the build emptied
# apps/web/static/web as it began, and 159 browser tests skipped under
# an OK (400 skipped, not 241). GATE_BROWSERS=1 (in PW below) makes a
# browser test that cannot run fail instead (apps/web/tests_browser.py).
# A lane run again keeps the last run's log as <log>.prev: read it first. g26
# reran a lane before reading a line its timed-out log had, and lost it.
# A lane is refused while the same lane runs, from any tree (alone, O636):
# pgrep it before believing a restart killed it.
# Stop a lane with TERM, to its pid or to the chain's whole group: its tests stop with it (stopped,
# O702). kill -9 runs no trap and leaves them running in timeout's own group.
# Never edit this file while a lane is running from it: bash reads a
# script as it runs, and the lane then executes shifted lines.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
TREE="${GATE_TREE:-$(cd "$HERE/../.." && pwd)}"
LOGS="${GATE_LOGS:-/tmp/gate-logs}"
mkdir -p "$LOGS"
cd "$TREE" || exit 2
P=$1
LANE_NAME=$2
# The lane's own output, kept: a stop arrives inside a command whose output goes to its log.
exec 3>&1
PW="PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium GATE_BROWSERS=1"
echo "HEAD $(git rev-parse HEAD) dirty=$(git status --short | wc -l) lane=$2"
built() {  # a test lane needs the office app built, and not being rebuilt under it
    if pgrep -f "lane.sh [^ ]+ ui$" > /dev/null; then
        echo "$1: REFUSED, a ui lane is building the office app; start $1 when it has finished"; exit 3
    fi
    if [ ! -f apps/web/static/web/index.html ]; then
        echo "$1: REFUSED, the office app is not built; run the ui lane first"; exit 3
    fi
}
keep() { [ -f "$1" ] && mv -f "$1" "$1.prev"; true; }  # keep <log>: the last run's log, read before it is lost
alone() {  # alone <lane> <this lane's pid>: refused while the same lane runs, from any tree (O636)
    # g73 started pg-a again over a pg-a near its end, read as killed by a restart there had not been: the second
    # run dropped the test databases WITH (FORCE), which ended the first's connections, and it failed with 19
    # errors no test made. Asked before anything is dropped or a log is moved. pgrep writes to a file, not to $(...): a command
    # substitution is a copy of this shell, and pgrep would find it.
    local found pid
    found=$(mktemp)
    pgrep -f "lane\.sh [^ ]+ $1\$" > "$found"
    while read -r pid; do
        if [ "$pid" != "$2" ]; then
            rm -f "$found"
            echo "$1: REFUSED, a $1 lane is running already (pid $pid), and what it runs on would be dropped under it;" \
                "wait for it to end"
            exit 3
        fi
    done < "$found"
    rm -f "$found"
}
pg_up() {  # PostgreSQL started if it is down, and waited for until it takes connections
    # `service postgresql start` can return while a server shut down uncleanly is still recovering. After the
    # container restart of 25 November g59's pg-a and pg-b started together and found it down; pg-a's drops
    # and its run met "the database system is starting up" and it failed in its first seconds with no test
    # run, while pg-b's drops came after recovery and it ran. pg_isready exits 1 while the server starts and
    # 2 while nothing answers: start it on either, then wait for 0.
    pg_isready -q || service postgresql start > /dev/null
    local waited=0
    until pg_isready -q; do
        [ $waited -ge 600 ] && { echo "PostgreSQL is not taking connections after 600 seconds"; exit 4; }
        sleep 2; waited=$((waited + 2))
    done
}

TIMED=""
stopped() {  # the lane stopped (TERM or INT, to it or to its group): its tests are stopped with it (O702)
    # timeout puts itself and the tests in a process group of their own, so a signal to the lane or to the chain
    # above it never reached them: g98's first try was stopped at 21:59 and its mig tests ran on beside the restarted
    # lane until the machine ran out of memory at 22:50. timeout passes a TERM on to its whole group. A lane killed
    # with -9 runs no trap: stop a lane with TERM.
    if [ -n "$TIMED" ]; then kill -TERM "$TIMED" 2> /dev/null; wait "$TIMED"; fi
    echo "$LANE_NAME: stopped, and the tests it started with it" >&3
    exit 143
}
timed() {  # timed <seconds> <command...>: the command under timeout, where a stop reaches it
    # In the background and waited for: bash runs a trap only once its foreground command has ended, and wait
    # returns at once for a signal.
    timeout "$@" 3>&- &
    TIMED=$!
    wait "$TIMED"
    local rc=$?
    TIMED=""
    return $rc
}
trap stopped TERM INT

pg_half() {  # pg_half <A|B> <database name> <labels...>
    local half=$1 db=$2; shift 2
    built "pg-$half"
    pg_up
    # Always fresh: a run killed mid-test leaves rows a kept database hands the next run.
    for n in "" _1 _2 _3 _4; do
        su postgres -c "psql -q -c 'DROP DATABASE IF EXISTS test_$db$n WITH (FORCE)'" 2>&1 | grep -v NOTICE
    done
    keep "$LOGS/${P}_pg_$half.log"
    timed 12000 env $PW DATABASE_URL="postgres://erp:erp@localhost:5432/$db" .venv/bin/python manage.py test "$@" \
        --parallel 2 --keepdb --noinput --exclude-tag migration > "$LOGS/${P}_pg_$half.log" 2>&1
    echo "pg $half exit=$?"; grep -E "^Found|^Ran|^OK|^FAILED" "$LOGS/${P}_pg_$half.log"
}

alone "$2" "$$"
case "$2" in
ui)
    {
        echo "HEAD: $(git rev-parse HEAD) dirty=$(git status --short | wc -l)"
        echo "UI:"; (cd frontend && npx tsc -b && npx vite build > /dev/null && npx vitest run 2>&1 | grep -E "Tests |Test Files") || echo "UI FAILED"
        python3 "$HERE/names.py" apps/core/tests_roles.py apps/core/tests_settings.py
        # The gate's own tests ran only on GitHub until g60; the lane that sets the Gate line runs them too.
        echo "gate tests: $(python3 -m unittest "$HERE/tests_migneeded.py" "$HERE/tests_lane.py" "$HERE/tests_depsaudit.py" \
            "$HERE/tests_tagcheck.py" 2>&1 \
            | grep -E '^Ran|^OK|^FAILED' | tr '\n' ' ')"
        python3 "$HERE/registercheck.py" origin/claude/erp-creation-guidance-ox5afo HEAD || echo "REGISTER FAILED"
        # Every pin asked of the published advisories (O689): one found fails the gate until it is bumped or allowed.
        python3 "$HERE/depsaudit.py" || echo "DEPS FAILED"
        .venv/bin/python "$HERE/screenkeys.py" || echo "SCREENS FAILED"
        echo "AUDIT:"; .venv/bin/python manage.py audit_invariants 2>&1 | tail -3
        .venv/bin/python manage.py makemigrations --check --dry-run 2>&1 | tail -2
    } > "$LOGS/gate_${P}.out" 2>&1
    cat "$LOGS/gate_${P}.out"
    ;;
ist)
    built ist
    keep "$LOGS/${P}_ist.log"
    timed 9000 env $PW DJANGO_TIME_ZONE=Asia/Kolkata PYTHONPATH="$HERE" DJANGO_SETTINGS_MODULE=fastsettings \
        .venv/bin/python manage.py test apps --parallel 2 --exclude-tag migration --settings=fastsettings > "$LOGS/${P}_ist.log" 2>&1
    rc=$?; echo "ist exit=$rc"; [ $rc = 124 ] && echo "ist: TIMED OUT, no verdict"; grep -E "^Found|^Ran|^OK|^FAILED" "$LOGS/${P}_ist.log"
    ;;
hotfix)
    # Under an hour, for a defect that stops dispatch, pay or the books (the review panel: "a busy-shift fix must
    # ship the same day"): after the ui lane, the apps the range changes and apps.e2e, on SQLite under Asia/Kolkata.
    # Its Gate line says hotfix; the full gate runs on the next tip, and the HANDOFF entry names it until it has.
    [ -n "${GATE_BASE:-}" ] || { echo "hotfix: REFUSED, name the pushed base: GATE_BASE=<sha> lane.sh $P hotfix"; exit 3; }
    built hotfix
    git diff --name-only "$GATE_BASE" HEAD -- apps > "$LOGS/${P}_hotfix.files" \
        || { echo "hotfix: REFUSED, $GATE_BASE is not a commit here"; exit 3; }
    APPS=$(cut -d/ -f2 "$LOGS/${P}_hotfix.files" | sort -u | sed 's/^/apps./' | tr '\n' ' ')
    keep "$LOGS/${P}_hotfix.log"
    echo "apps: ${APPS}apps.e2e" > "$LOGS/${P}_hotfix.log"
    timed 3600 env $PW DJANGO_TIME_ZONE=Asia/Kolkata PYTHONPATH="$HERE" DJANGO_SETTINGS_MODULE=fastsettings \
        .venv/bin/python manage.py test $APPS apps.e2e --parallel 2 --exclude-tag migration --settings=fastsettings \
        >> "$LOGS/${P}_hotfix.log" 2>&1
    rc=$?; echo "hotfix exit=$rc"; [ $rc = 124 ] && echo "hotfix: TIMED OUT, no verdict"
    grep -E "^apps:|^Found|^Ran|^OK|^FAILED" "$LOGS/${P}_hotfix.log"
    ;;
pg-a)
    pg_half A erp apps.sales apps.purchasing apps.accounting apps.gst apps.core
    ;;
pg-b)
    pg_half B erp2 apps.manufacturing apps.inventory apps.hr apps.planning
    ;;
pg-c)
    # Split from pg-b in g25: 4,471 tests at two workers ran past the two-hour limit beside one other lane.
    pg_half C erp3 apps.quality apps.assets apps.imports apps.portal apps.e2e apps.web
    ;;
mig)
    # One app at a time on two workers (O429). Whole, the lane took about four hours: past the two-hour job
    # limit, and past the container's uptime three times in g25. Three workers outgrew the memory limit (one
    # killed at 5.5 GB, the runner then waiting for it with no CPU). Run this lane detached
    # (setsid nohup ... &) and run it again after any restart: an app that passed on this HEAD is not re-run.
    # The tests SQLite skips are PostgreSQL's own and run there after: before g25 one had run in no gate.
    # Since the squash of 2026 (O879) the history is a few migrations an app, and the lane is the step tests of
    # migrations written after it plus, on PostgreSQL, a database built from the history as the plant builds it
    # (apps/web/tests_fresh_build.py: the models' schema, the change log and its role, the seeded rows, the
    # trigram indexes). gateline.py refuses a lane that did not build it. Until the squash a step test undid and
    # redid every migration after its own, and the lane took ten of the gate's thirteen hours (g135).
    # Each run below still builds its test database from the history: in the squash rehearsal, with other
    # agents' runs on the machine, one build took 2,822 to 3,178 seconds (PostgreSQL and SQLite alike); after
    # the squash with wave 3, four builds at once on four cores, 713 to 731 seconds (O880). The limits stay at
    # about twice the rehearsal's: 7,200 seconds an app (one build), 10,800 for PostgreSQL (two builds).
    M="$LOGS/${P}_mig"; mkdir -p "$M"; HEAD=$(git rev-parse HEAD)
    .venv/bin/python scripts/gate/migcount.py > "$M/count.txt" || { echo "mig: counting failed"; exit 1; }
    .venv/bin/python scripts/gate/migcount.py --skips > "$M/skips.txt" || { echo "mig: listing skips failed"; exit 1; }
    # With GATE_BASE, only what the range needs (migneeded.py says why). needed.txt is the record gateline.py
    # reads and works out again: a skip is written down, never just absent. PGDONE is a marker of its own, so
    # a part-run of the PostgreSQL-only tests is never taken for the whole of them on the same HEAD.
    PGDONE="$M/pg.done"; PGMARK="$HEAD"
    if [ -n "${GATE_BASE:-}" ]; then
        GATE_TREE="$TREE" python3 "$HERE/migneeded.py" "$GATE_BASE" "$HEAD" > "$M/needed.txt.new" \
            || { echo "mig: migneeded failed, nothing run"; exit 1; }
        mv -f "$M/needed.txt.new" "$M/needed.txt"
        SINCE=$(sed -n 's/^range \(.......\).*/\1/p' "$M/needed.txt")
        grep '^need ' "$M/needed.txt"
        cp "$M/skips.txt" "$M/skips.all.txt"
        while read -r id; do
            if grep -q "^need $(echo "$id" | cut -d. -f2):" "$M/needed.txt"; then echo "$id"; fi
        done < "$M/skips.all.txt" > "$M/skips.txt"
        echo "PostgreSQL-only: $(wc -l < "$M/skips.txt") of $(wc -l < "$M/skips.all.txt") needed"
        PGDONE="$M/pg.base.done"; PGMARK="$HEAD $(sed -n 's/^range \([0-9a-f]*\)\.\..*/\1/p' "$M/needed.txt")"
    else
        rm -f "$M/needed.txt" "$M/skips.all.txt"
    fi
    for app in $(grep -v '^total ' "$M/count.txt" | cut -d' ' -f1); do
        if [ -f "$M/needed.txt" ] && ! grep -q "^need $app:" "$M/needed.txt"; then
            echo "$app skipped: no migration change since $SINCE"; continue
        fi
        if [ "$(cat "$M/$app.done" 2>/dev/null)" = "$HEAD" ]; then echo "$app passed already on this HEAD"; continue; fi
        timed 7200 env $PW .venv/bin/python manage.py test "apps.$app" --tag migration --parallel 2 \
            > "$M/$app.log" 2>&1
        rc=$?; echo "$app exit=$rc $(grep -E '^Ran|^OK|^FAILED' "$M/$app.log" | tr '\n' ' ')"
        [ $rc = 0 ] && echo "$HEAD" > "$M/$app.done"
    done
    rm -f "$M/pg.log"
    if [ -s "$M/skips.txt" ]; then
        if [ "$(cat "$PGDONE" 2>/dev/null)" != "$PGMARK" ]; then
            pg_up
            su postgres -c "psql -q -c 'DROP DATABASE IF EXISTS test_erp9 WITH (FORCE)'" 2>&1 | grep -v NOTICE
            # Two builds from the history: the test database, and the fresh build's own (test_erp9_fresh).
            timed 10800 env DATABASE_URL="postgres://erp:erp@localhost:5432/erp9" .venv/bin/python manage.py test \
                $(cat "$M/skips.txt") --tag migration --noinput > "$M/pg.run.log" 2>&1
            rc=$?; [ $rc = 0 ] && echo "$PGMARK" > "$PGDONE"
            echo "PostgreSQL-only exit=$rc $(grep -E '^Ran|^OK|^FAILED' "$M/pg.run.log" | tr '\n' ' ')"
        fi
    fi
    echo "mig finished"
    ;;
*)
    echo "unknown lane: $2"; exit 2
    ;;
esac
