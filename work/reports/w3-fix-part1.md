# w3-fix, part 1: wave 2's manufacturing and stores register rows

Worktree /home/user/work/w3-fix, starting from ce0df551. Scenario figures are in /home/user/work/calc_w3-fix/scenarios.py,
a separate plain-Python script. Commits and test results are at the end.

Resumed after a stop. The first builder was stopped by a usage limit at about 18:35 UTC on 26 December, and the
machine restarted at 20:37. At that point:
- O821, O822, O817, O816 and O813 were committed.
- O818/O819 was written but uncommitted, and its last test run had not been read.
- O820 and O812 were written in calc_w3-fix/final but not applied.

I read all of it, re-ran every test that the uncommitted and unapplied work touches, and committed it in three
commits. Nothing was started over and nothing was thrown away. One change of mine: the office photo path's docstrings
and screen text read as a precondition ("for a run its station cannot serve") that no code checks (mistake 1). They
now say the path asks the right, not the reason, so any released run may use it.

## What was built, row by row

### O821: releasing a printed bag asks the artwork gate (fixed)
`WorkOrder.release` (apps/manufacturing/orders.py) now calls `sales.artwork.refuse_unapproved_artwork` before anything
else is checked. It passes the sales line's customer, or None for a stock run.

Effect: a printed bag whose latest version sent to the customer is not approved is not released. A stock run of the
bag asks every standing artwork. A customer's bag whose artwork was retired, with none in its place, is refused.

Tests are in apps/manufacturing/tests_job_view.py, `APrintedBagIsReleasedOnlyToApprovedArtworkTests`. Deccan Cement
approved v1 on 21 May and was sent v2 on 28 May:
- v2 pending: the customer's run is refused and stays draft. A stock run is refused too.
- v2 approved on 30 May: the run releases. After the decision is withdrawn, the next run is refused and the released
  one stays released.
- Artwork retired: the customer's run is refused, and a stock run releases.

Reverse path: a released run is cancelled as before. Withdrawing an approval does not reach back to runs already
released, which is deliberate.

### O822: a print design's approval is the customer's artwork in sales (fixed)
The approval lived in two places. Now there is one:
- `PrintDesign.approved_on` and `approved_by` are gone. They are replaced by `PrintDesign.artwork`, a foreign key to
  `sales.Artwork`.
- `approval()` returns the artwork's latest version sent to the customer, if it is approved and the artwork is active.
- `is_approved()`, `readiness()` and planning read it from there. This is the same answer the release gate reads.
- A design that names another customer's artwork is refused.
- A design with no artwork reads "names no artwork of the customer's in sales, so nothing says it is approved".

API and screen:
- The API returns `artwork`, `artwork_title`, `approved_version`, `approved_on` and `approved_by`. The last three are
  read off the version and cannot be set.
- The design screen (frontend/src/modules/making/PrintDesignForm.tsx) picks "Customer's artwork" from the design
  customer's active artworks. It shows "Approved: Yes, v1", with the day and who approved.
- setup_roles gives Process Engineer view on `sales.artwork` and `sales.artworkversion`, so the engineer can pick one.

Migration 0100_print_design_artwork does four things, in this order:
1. AddField.
2. A data step, which runs before the RemoveFields.
3. RemoveField `approved_by`.
4. RemoveField `approved_on`.

The data step does this for each design that was approved:
- It keeps the old record in the design's notes: "Approved on 21 May 2026 by R. Kulkarni, as the design recorded before
  its approval moved to the artwork in sales (O822)."
- If the design prints exactly one bag that already has a standing artwork for the customer, it links that artwork.
- Otherwise it creates the artwork with a v1, approved on the old day by the old name, taking the file reference from
  the design.

Its test is `TheDesignsApprovalMovesToTheArtwork` (MigrationExecutor, TransactionTestCase, tagged `migration`). It
passed on SQLite this session (see the runs below).

Demo: apps/web/demo_w3fix.py, called by one line from load_demo, records Konkan Agro Foods' atta sack artwork. v1 was
sent 41 days ago and approved by "V. Joshi, purchase head" the next day, and D-ATTA25 names it.
apps/web/tests_load_demo.py reads it back.

Edit and delete paths:
- The artwork stays editable on the design.
- An artwork named by a design cannot be deleted (PROTECT).
- Withdrawing the customer's decision in sales makes the design read "not approved" at once.

### O817: a production target from a day gone by is refused (fixed)
`ProductionTarget.save` (apps/manufacturing/targets.py) refuses `valid_from` before the plant's today:
"From 02 May 2026 it would re-read every day since against itself ... Enter it from today (01 Jun 2026) or a day to
come." Today itself is accepted, and so is any day to come.

It does not use `correction_date()`, because that refuses a day still to come, and a target from next month is
ordinary. The edit path was already refused. Deleting one not yet in force still works, and deleting one in force is
still refused.

Tests are in tests_targets.py: `test_one_from_a_day_gone_by_is_refused`, plus a 400 over the API. The fixture's
targets are now entered "on the day" they took effect, with `on_the_day(MAY)`.

apps/web/demo_mfg.py (manufacturing's demo, outside my file list) enters its targets the same way: inside
`mock.patch(timezone.localdate)` at day(-30). The one line changed is the minimum needed to keep the demo loading.

### O816: output booked with no shift is read against the shifts that booked nothing (fixed)
`daily_against_target` used to give a machine's unshifted output a row with no target, beside a 0% row for every shift.
Now that output's row is read against the summed targets of the shifts that booked nothing of their own, and those
shifts are not listed apart. Their targets are summed only if they share one unit; otherwise there is no target. The
figures come from calc_w3-fix/scenarios.py:

| Case | Shift rows | Unshifted row |
|---|---|---|
| E-1 booked 240 kg by hand all day, both shifts at 120 | none | 240 against 240, 100.00% |
| The day shift's doff 56, plus 90 by hand | D: 56 against 120, 46.67% | 90 against 120, 75.00% |
| A full day (D 112/120 = 93.33%, N 56/120 = 46.67%) plus 30 by hand | D and N as stated | target none, since every shift booked its own |

Tests are in tests_targets.py, `OutputBookedWithNoShiftTests`.

### O813: a counter's movement goes to a run only if the run was on the machine throughout (fixed)
Two new fields on `CounterReading`, both set by the system:
- `taken_at`: when the counter showed the figure, as the bridge says.
- `running`: the run on the machine at that moment. It is None if the run on it now was released after that moment.

A reading's movement is a run's only if the reading before it was read on that same run. A movement across a change
of run, or across a run released while the bridge was out of touch, is no run's. `no_run` says why, for example:
"L-17 was on WO-A when the counter showed the reading before (09:00 on 01 Jun 2026) and on WO-B at this one: what it
moved in between is not one run's."

Refusals:
- A `taken_at` still to come ("the bridge's clock is ahead of the server's").
- A `taken_at` that is not a date and time.
- A `taken_at` before the standing reading it would count from.

The fabric specification is read at the reading's day, not the server's.

Figures (calc_w3-fix/scenarios.py):
- Changeover: 1,000,000, then 1,050,000 on A (13.333336 kg). Then B is named on L-17 and 1,080,000 is nobody's. Then
  1,100,000 goes to B: 20,000 picks, 50.8 m, 5.333335 kg. B used to read 13.333.
- Buffered outage: A released 06:00. Readings taken at 09:00, 10:05, 10:20, 10:45 and 11:00. B released 10:30. All
  arrive later, and only the 11:00 movement is B's: 30,000 picks, 8.000002 kg. B used to be given 26.667 kg.

Migration 0101 adds the two fields and sets `running` to `work_order` on readings already kept, so the first reading
after the upgrade counts as before. Its test is `AKeptReadingWasReadOnTheRunItCountedForTests`, tagged `migration`.

API: POST /api/manufacturing/counter-readings/ takes `taken_at` (ISO 8601). The bridge should send it (see left).

Residual risk, stated plainly: picks woven between a reading taken before a run's release and the release itself, with
the bridge out of touch, are left unattributed and say why, rather than given to the run that was on the loom. Loom
assignment (an operation's machine) has no timestamp, so which run a loom was on in the past cannot be read back
exactly. The rule refuses to guess.

### O818, O819: a photo check its station cannot serve is taken in the office (fixed)
New action POST /api/manufacturing/photo-checks/take/. It is sent as multipart with `operation`, `check`, `taken_by`
(an employee), `photo`, and optionally `machine`, and needs `manufacturing.add_photocheck`. Production Supervisor now
holds add, change and view on photo checks.

It runs the same `take_photo` the station does, with no station:
- The run must be released.
- The check must be one the step asks, and not already standing.
- The person must be employed that day.
- The file must be a real JPEG or PNG.
- A named machine must be in the step's section.

This closes both rows:
- Two released runs on one bank with no loom named: run_on refuses, so no station can tell whose a photo is.
- A machine moved or taken off its station after release.

Either way the run can now have its photos and close. A photo taken badly is voided as before and taken again here.

Screen: the run's page (WorkOrderForm) shows "Take a photo check in the office" below "Photo checks". It is shown only
to a role with add, only while the run is released, and only while a check is still due. It has a check box, "Taken
by" (employee picker), a photo file and Take. The photo's own page reads "— · taken in the office" where a station
would be named.

Tests in tests_photo_checks.py, `WhereNoStationCanTakeItTests`:
- Two runs on one bank.
- The station cleared after release.
- Refusals: the engineer gets 403; a check not asked; a PDF; a machine of another section; a `station` key; a leaver.
- Never twice; taken again after a void; refused once the run is cancelled.

### O820: what came off a step is the step's own record (fixed)
`job_view._came_off` now reads the step's own record wherever the step keeps one. That is the run's output for the
last step, the step counts for an earlier step, and what came back for an outside step. Only a step with no record of
its own is read off its bookings' counts.

The step's record is what the flow is held to (scrap.py), so it is the one that counts. Taking the larger read 600
from 600 booked and 400 counted, which neither record said.

Figures (calc): 600/400 gives 400; 1,800/1,500 gives 1,500; 1,900/2,100 gives 2,100; 700 with nothing counted gives
700. The test `test_a_step_counted_twice_over_is_not_added_up` now expects 1,500 where it expected 1,800, and a new test
covers the 600/400 and 700 cases.

### O812: the lot screen shows the tape on a roll's loom (fixed)
The panel "Tape on its loom while it was woven" is on LotForm. It reads GET /api/manufacturing/lot-trace/<id>/doffs/,
needs `inventory.view_lot`, and shows the columns Doff, Side, Kg and Loaded at (in the plant's time).

### Decision rows (left open; recommendations)
- **O814, counters counted-only?** Recommend confirming counted-only. A loom's output is booked from the roll weighed,
  which also makes the stock and its lot. Booking counter kilogrammes as well would count the same fabric twice, and
  picks turned into kg depend on a spec figure, not a scale. The counters are a check beside the weighing
  (`counted_for`, with the difference).
- **O815, re-file the past on a machine move?** Recommend no. The stage is a fact of the event: record the stage (and
  section) on the ProductionEntry at booking, as the norms are kept on the run, and have stage_of read the kept value,
  falling back to the live one only for entries booked before the change. A reclassification that should reach back
  is then an explicit correction, not a side effect.
- **O823, the sales desk and the job view.** Recommend yes, but not the way the row suggests. The desk is asked "where
  is my order" daily. `manufacturing.view_workorder` would also open the run list, where WorkOrderSerializer shows
  planned_unit_cost, planned_material_cost, conversion_cost and conversion_variance. Map the open-jobs action to
  `sales.view_salesorder` in WorkOrderViewSet's action_permission_map instead, and for a rep narrow it to the customers
  the rep may read. The desk then sees where its orders are and nothing about cost. The row stays.

## Defects seen and not fixed
- minor | apps/sales/artwork.py:9 | the module docstring says wiring refuse_unapproved_artwork into WorkOrder.release
  "is left to its owner"; it is wired now (O821). One-line docstring change for sales' owner.
- minor | apps/manufacturing/dispatch.py:161 | a step is taken as done from its booked quantities alone, ignoring the
  step counts that job_view now reads first (O820's precedence); the two can disagree on whether a step finished.
- rule | counter bridge (outside the repository; deploy/scale_bridge posts weights only) | the bridge must send
  `taken_at` with each reading, the moment the counter showed it (O813). Without it, readings held through an outage
  are each read at arrival. The first one after reconnecting counts from a reading on the old run, so it is nobody's.
  Every later one reads as the new run's, although the old run wove those picks.
- minor | apps/core/tests_permissions.py:499 | expects apps.purchasing.serializers.BillSerializer.read_back_lists to
  be ["carried"], but the serializer declares ["carried", "released", "releasable"] (serializers.py:222). Fails at the
  base ce0df551, untouched by this work: "Lists differ: ['carried', 'released', 'releasable'] != ['carried']".
- minor | frontend/src/shell/commands.test.ts:24 | the palette test compares every screen with every other. It takes
  about 2 s alone, and 6.7 to 8 s with the shared machine loaded, against vitest's 5 s default. It failed in all three
  of my full vitest runs, which read 169 of 170 passed, and passed alone. It fails whenever the machine is busy, and
  grows with each screen added. Fix: give it a timeout, or work out first() once for each name typed.
- minor | apps/core/tests_plant_name.py:53 | my predecessor's apps.core run at 15:30 (calc_w3-fix/run_c1.txt) found
  apps/web/demo_sal.py naming the demo company. That is sales' demo, not this work. I have not re-run it.

## Commits

| Commit | Ids |
|---|---|
| 62c317e6 | O821 |
| 160d6001 | O822 |
| 83430fde | O817 |
| d799d8c5 | O816 |
| 21a34a8f | O813 |
| f9ea4aec | O818, O819 |
| 11ebc412 | O820 |
| 869dba92 | O812 |

Each commit removes its own rows from docs/RISKS.md. O814, O815 and O823 are decisions for the owner and stay.
O874 was excluded from this part.

## Tests that failed without each fix

Each was proved by reverting the fix and running the test.
- O821: tests_job_view APrintedBagIsReleasedOnlyToApprovedArtworkTests: the release went through ("ValidationError
  not raised").
- O822: tests_cylinders TheApprovalIsTheArtworksInSalesTests: "TypeError: PrintDesign() got unexpected keyword
  arguments: 'artwork'".
- O817: tests_targets test_one_from_a_day_gone_by_is_refused: "ValidationError not raised".
- O816: tests_targets OutputBookedWithNoShiftTests read D 0 of 120 kg 0.00%, N 0 of 120 kg 0.00%, and a row of 240
  with no target.
- O813: tests_counters ACounterReadsOneRunAtATimeTests: the changeover reading went to WO-B,
  "(30000.000, WO-2026-00002, 8.000002) != (30000, None, None)".
- O818, O819 (re-proved this session, with floor_api.py and setup_roles.py reverted): WhereNoStationCanTakeItTests,
  all four failed. Example: "AssertionError: 403 != 201 : b'{"detail":"You do not have permission to perform this
  action."}'".
- O820 (this session): "Decimal('600.0000') != Decimal('400')" in
  test_the_steps_own_count_is_what_came_off_and_bookings_only_where_it_keeps_none, and
  "('10 Extrude', Decimal('1800.0000')) != ('10 Extrude', Decimal('1500'))" in
  test_a_step_counted_twice_over_is_not_added_up.
- O812 (this session): TheTapeOnARollsLoomTests: "Locator expected to have count '2'", because the roll's lot had no
  such panel.

## Runs read this session

The gate flag was absent throughout. Each run used fastsettings, --exclude-tag migration and --parallel 1; outputs
are in calc_w3-fix/run_c7*.txt, run_c8.txt and run_c9*.txt.

| Commit | Run | Result |
|---|---|---|
| O818/O819 | tests_photo_checks, tests_station | 66 OK |
| O818/O819 | tests_w3fix_browser, tests_photo_checks_browser | 6 OK, none skipped |
| O818/O819 | the new browser class with GATE_BROWSER_SLOWDOWN=4 | 2 OK |
| O818/O819 | after the wording change, rebuilt: tests_w3fix_browser, tests_photo_checks_browser, tests_photo_checks | 22 OK |
| O818/O819 | core tests_roles, core tests_permissions, web tests | 99 run, 1 failure: the BillSerializer test above, at base |
| O820 | tests_job_view, tests_job_view_browser, tests_job_view_station, tests_maintenance, tests_scrap | 45 OK |
| O812 | tests_w3fix_browser, tests_tape_loads | 35 OK; my third label was a module that does not exist |
| O812 | web tests_browser_trace, web tests_browser_stores, manufacturing tests_trace | 24 OK |
| O812 | TheTapeOnARollsLoomTests with GATE_BROWSER_SLOWDOWN=4 | 1 OK |
| migrations | TheDesignsApprovalMovesToTheArtwork (0100) and AKeptReadingWasReadOnTheRunItCountedForTests (0101), --tag migration, default settings | 2 OK (calc_w3-fix/run_mig2.txt) |

Checks run for every commit:
- audit_invariants: "No invariant findings." (calc_w3-fix/audit_c7.txt, audit_c8.txt, audit_c9.txt). Each run took
  30 to 35 minutes on the shared machine, whose load average was 16 to 24.
- makemigrations --check: "No changes detected".
- tsc -b: clean, for the O818/O819 and O812 commits.
- vitest: 169 of 170 passed. The one failure is the palette timeout above; that file passes alone.
- scripts/gate/screenkeys.py: "831 writes checked against their actions, 19 read by hand, 0 refused, unread or stale".

Not done:
- The demo plant was not driven by hand this session, because the machine was loaded by four other builders.
  O818/O819 and O812 have no demo data; O822's demo artwork was committed by my predecessor and read back by
  tests_load_demo.
- No PostgreSQL run. These commits add no lock: take_photo uses the run's existing lock_rows.
