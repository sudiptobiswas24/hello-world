# w2-mfg part 2: L11, the job view, L27 (the recipe half), and the demo

Worktree: /home/user/work/w2-mfg (base a75aeb40). Calculations: /home/user/work/calc_w2-mfg.
Part 1 (O724, O736, plus L29 and L25 server side) is in /home/user/work/reports/w2-mfg-part1.md.

## Commits (part 2)

| Commit | Subject |
|---|---|
| 0464b51d | w2: L11 the equipment register: maker, serial, vendor, warranty and papers, kept by maintenance |
| b7658f20 | w2: L11 faults reported from the station, taken up as a job, declined or withdrawn |
| a105c343 | w2: L11 step instructions and photo checks on the station, kept on the run, a run not closed without them |
| 765d1767 | w2: the WIP and sales-order job view: each open order's runs, the stage each reached, its expected finish |
| 7afe2a74 | w2: L27 a recipe proposed from what a closed run used, as a change order the engineer applies or rejects |
| fb6f02ee | w2: the demo shows L11: the equipment register, two faults from the floor, the weaving step's photo checks |
| d98b9bbf | w2: the job view shows what came off each step as it shows every quantity, 1,800 and not 1800 |

## What was built, and how to use it

### L11, the equipment register (0464b51d)
`apps/manufacturing/equipment.py`. Plant > Equipment register, kept by Maintenance; floor roles read it.
- **What it holds.** One row per piece of equipment: tag, name, machine or bank, maker, model, serial, the vendor (a
  party), bought on, installed on, warranty to and what it covers. The papers (invoice, warranty card, manual) are
  attachments on the row.
- **Warranty.** The warranty today is "in", "ending" (under 30 days) or "out", with the days left. Plant > Warranties
  ending lists those ending within the days asked.
- **Refusals:**
  - a warranty or installation before the purchase;
  - a maker's serial already in the register;
  - a machine named with another bank;
  - deleting a row that has papers (retire it instead: turn In use off).

### L11, faults reported from the station (b7658f20)
`apps/manufacturing/maintenance_requests.py`.
- **Raising one.** At the loom tablet the operator presses "Report a fault", picks the machine, says what is wrong and
  whether the machine has stopped, signed in by PIN. The dialog shows what is already reported on that machine.
- **What the office does with it.** Plant > Faults reported (Maintenance, Production Supervisor; the Planner reads).
  - Maintenance takes it up: a job on that machine, with the operator's words as the fault, due on a day, with a
    fitter.
  - Or Maintenance declines it, saying why, and can undo the decline.
  - Whoever raised it in error withdraws it, saying why.
- **State.** Read off the request and its job, never stored:
  - a job cancelled or deleted leaves the request open;
  - the job completed makes it done;
  - the completion reopened puts it back in hand.
- **Never edited or deleted.** The job screen shows the report it came from.

### L11, step instructions and photo checks (a105c343)
`apps/manufacturing/photo_checks.py`.
- **Writing them.** A routing step has instructions and photo checks, one check a line. The Process Engineer writes
  them on Making > Routing steps, or from the routing's Steps panel.
  - Refused: a check named twice, one longer than 120 letters, checks on a step a vendor does.
- **Frozen at release.** Release copies both to each run's step, so a step rewritten later reaches only runs released
  after.
- **At the station.** When the operator scans a loom, the station page shows the run's step on that loom: its
  instructions and each check, with "Take photo" (the tablet's camera) or who took it and when. The photo is checked
  as a JPEG or PNG by its contents, not its name, and kept on the photo-check row, not as a loose attachment.
- **In the office.**
  - The run page has a Photo checks panel: every check its steps ask, taken or due.
  - Production > Photo checks lists the photos; each opens with the image.
  - The Production Supervisor voids one taken badly, saying why. It is then taken again at the station.
- **Rules:**
  - one standing photo per check;
  - taken only while the run is released, by someone employed that day, on a loom the station serves, for that run's
    step on that loom;
  - never edited or deleted;
  - not voided on a closed run (reopen it first);
  - **a run is not closed while a check of its steps has no standing photo.** The refusal names the step and check.

### The WIP and sales-order job view (765d1767)
`apps/manufacturing/job_view.py`. Production > Open orders in production (Planner, Supervisor and every role that
reads runs).
- **Which orders.** Every confirmed order with a line still owed.
- **What each row shows.** One row per run made for a line, plus one row for a line nothing is making:
  - the order, customer, item, promised date and quantity ordered;
  - the run and its quantity;
  - the stage reached: the last step anybody counted anything off, "Not started" or "Closed";
  - what came off each step, formatted as every quantity is (1,800);
  - the expected finish: the committed schedule's finish of the last step, else the run's scheduled end, marked
    late when after the promised day;
  - what nobody has started.
- **Agrees with the planner's list.** It reads the same lines and runs as `demand.coverage`.
- **Endpoint.** `/api/manufacturing/work-orders/open-jobs/?customer=`.

### L27, a recipe proposed from what a run used (7afe2a74)
`apps/manufacturing/bom_from_run.py`.
- **Proposing.** On a closed run the Process Engineer presses "Propose a recipe", gives the first day and why, and
  lands on a draft BOM change order.
- **What the draft says.** Each line's gross for one batch is what the run used for one batch, net of returns. The
  line keeps its own waste allowance: net = gross x (1 - waste/100).
- **After that.** The engineer edits the draft, then applies or rejects it as any change order.
- **Lines left alone.** A line the run drew none of is left as it was, and the order's reason names it.
- **Refused:**
  - a run not closed;
  - a closed run that made nothing;
  - a computed recipe (change its specification);
  - a recipe with a change already open;
  - a first day on or before the recipe's own.
- **Permission.** The Process Engineer was given view of runs, their components and their steps, to reach a closed
  run.

### Demo (fb6f02ee)
`apps/web/demo_mfg.py`, from the same load_demo line part 1 added:
- EQ-LOOM-05 from Lohia Corp, warranty ending in 19 days;
- the tape line, out of warranty;
- Lakshmi Rao's open report of LOOM-03's squealing let-off;
- Ganesh More's report of STITCH-1's dull cutter, taken up as a job;
- the weaving step (R-FAB 10) with its instructions and two photo checks.

## Figures, worked first
Each scenario was worked by its own script before the code:
- `calc_w2-mfg/l11_floor.py`:
  - warranty days: 312 in; 19 ending; -792 out; the edges at 30 and 29 days;
  - a request's life;
  - the photo-check flow;
- `calc_w2-mfg/wip_jobs.py`: WO-A at 20 Wind, 1,800 and 1,200, late on 22 Sep; WO-B not started, 18 Sep; line 2
  uncovered 1,000;
- `calc_w2-mfg/l27_bom_from_run.py`: nets 75.66, 14.55, 8.73 and 1.94 from 780, 150, 90 and 20 kg used on 1,000 kg
  made.

## Tests
New test files, all in apps/manufacturing:

| File | Tests | What it drives |
|---|---|---|
| tests_equipment.py | 8 | register refusals, warranty days at each edge, papers, delete, API by role |
| tests_equipment_browser.py | 2 | Maintenance enters L-17 with serial, vendor and a warranty ending in 19 days, attaches its card, finds it under Warranties ending, retires the old extruder; the supervisor reads and can change nothing |
| tests_maintenance_requests.py | 9 | raised at the station, taken up, declined and undone, withdrawn, state from the job, edit/delete refused, API by role |
| tests_maintenance_requests_browser.py | 2 | an operator reports at the tablet (and is told it is already reported); maintenance takes it up, cancels the job (open again), declines and undoes the decline; the supervisor withdraws one; the engineer is offered none of it |
| tests_photo_checks.py | 8 | step refusals, take refusals, the standing/void life, close refused, copy at release, station multipart API, office API by role |
| tests_photo_checks_browser.py | 2 | the engineer writes the checks, the operator takes one on the tablet, the supervisor opens and voids it; the engineer reads only, a rep has no link |
| tests_job_view.py | 4 | the worked figures, orders left out, a closed run, the API by role |
| tests_job_view_browser.py | 1 | the planner reads the figures and follows the run; a rep is not offered the screen |
| tests_bom_from_run.py | 4 | refusals, the proposal's nets and its rejection, a line drawn none of, the API by role |
| tests_bom_from_run_browser.py | 1 | the engineer proposes from a closed run, reads 75.66 on the draft, rejects it; the supervisor is not offered it |
| tests_demo_mfg.py | +1 | the demo's register, faults and photo checks |

Run as briefed (fastsettings, --exclude-tag migration, --parallel 1), the browser lanes also at GATE_BROWSER_SLOWDOWN=4:
- before each commit, its own tests with apps.core.tests_roles, apps.core.tests_permissions and apps.web.tests:
  photo checks 150 tests OK; job view 128 OK; L27 113 OK; demo 4 OK, and the nine modules that load the demo (tests_load_demo, the stores crawls, the e2e outputs and the rest) 144 OK; the job view's figures (d98b9bbf) 31 OK with apps.web.tests.
  An earlier run of the whole of apps.manufacturing with those three (2,227 tests) had one failure: the
  write-around-the-mixin check read JobWorkChallanViewSet.perform_destroy with inspect.getsource after I had added
  the job view's action to views.py mid-run, so it read the moved lines. It passed alone and in the 150;
- audit_invariants "No invariant findings." and makemigrations --check "No changes detected" on each commit's tree;
- tsc clean, vitest 37 files and 148 tests passed, on each commit that touched the frontend.

Not run, as briefed: PostgreSQL (the race tests for take_photo, void, take_up and decline), the migration-tagged
tests, and the whole suite. Migrations 0097 to 0099 add tables and columns only; none moves data, so none has a
MigrationExecutor test.

## What is left
- **Run split and merge (the other half of L27): not built.** L27 stays open in docs/RISKS.md. What it needs,
  for whoever takes it:
  - **Split:** a released run into two of the same item, recipe and routing, quantities summing to the first.
  - **What moves with each part.**
    - Its share of what was issued, by lot where lots were drawn. Moved at the figures the issues were posted at,
      not today's average (audit shape "a void at the figure it was posted at").
    - Its share of the time booked and of any output already counted, by an entry between the two runs' WIP.
  - **Merge:** two released runs of the same item, recipe and routing into one. Each run's WIP is moved at its
    posted figures, and the emptied run is closed short, not deleted.
  - **The reverse:** a split is undone, and a merge unpicked, only while nothing has been posted on the run made by
    it since. It is @serialised on both runs, with lock_rows in rank order. A scenario table is needed first.
- **The counter bridge client (L25), carried from part 1, outside my files:** a new
  `deploy/counter_bridge/counter_bridge.py`, with a RUNBOOK and a systemd unit, on the scale bridge's pattern.
  - It posts `{"machine", "kind": "picks"|"kg", "value": running total, "key"}` to
    `/api/manufacturing/counter-readings/`, signed in with the "Counter bridge" login's API key.
  - It retries with the same key until it gets 201 or 200.
  - L25 stays open.
- **The Doffs panel, carried from part 1, outside my files:** in frontend/src/modules/stores/LotForm.tsx, a panel
  "Tape on its loom while it was woven".
  - It reads `/api/manufacturing/lot-trace/${id}/doffs/`, rows `data.doffs`, with the lot-trace read permission.
  - Columns: doff, side, kg, loaded_at.
- **A photo taken in the office on an operator's behalf is not built.** RecordScreen has no file-field kind, so a
  photo is taken only at a station serving the machine. A plant whose camera is not on the tablet needs that kind
  first (frontend/src/views, not mine).
- **Sales roles cannot read the job view.** It needs view_workorder, which no sales role holds. If the sales desk
  should see it, the exact change is setup_roles: add `*view("manufacturing", "workorder")` to the Sales Rep and
  Sales Manager roles. That is the owner's decision, so I did not make it.
- **Not run, as briefed:**
  - PostgreSQL: `race()` tests for take_photo against void, take_up against decline, and propose against a second
    propose. Each path takes @serialised or lock_rows, but SQLite proves nothing there.
  - The migration-tagged tests.
  - The whole suite.
- **Defects seen and not fixed:**
  - minor | apps/manufacturing/counters.py | a changeover between two readings credits the new run with what the old
    one wove (carried from part 1)
  - minor | apps/manufacturing/targets.py | a section's stage is read live off WorkCentre.stage, so setting it after
    output re-reads past days (carried from part 1, left on purpose)
