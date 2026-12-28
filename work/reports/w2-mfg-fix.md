# w2-mfg review fixes

Worktree: /home/user/work/w2-mfg (base a75aeb40; review tip was d98b9bbf). Calculations:
/home/user/work/calc_w2-mfg/review/. Reviewer's probes: /home/user/work/calc_review_w2-mfg/.

Four of the five findings were right, and each is fixed in its own commit. A test fails without each fix; the
failure lines are below. The fifth finding (L27 split and merge) is right as well, but it was not built in this
round. Its worked scenario table and a plan are below, and it is listed under "left".

## Commits

| Commit | Finding | Subject |
|---|---|---|
| 1f207160 | 3 (L27 reject) | w2 review: L27 a recipe proposed from a run reads per what came off the machine, not per good output |
| 0b4c8955 | 4 (job view) | w2 review: the job view reads what came off each step from the floor's counts and the run's output |
| 7222cd17 | 2 (L29 count) | w2 review: L29 the ISI register counts a lot's bags by production output net of voids |
| 6a85e073 | 1 (L11 photos) | w2 review: L11 a run owes the photo checks of the steps that ran, and checks only where a station serves |

No O row was fixed, and no L item was finished. L27 stays open because split and merge are not built. L11 and L29
were already struck. No migration was needed, and RISKS.md was not changed.

## Finding 1: photo checks block the close of an abandoned run (right)

Confirmed with the probe's numbers: 100 kg of warp drawn at 120 into the released run, nothing woven. Before the
fix, close() refused with "WO-2026-00002 is not closed while its photo checks are not all taken: 10 Weave: First
metre against the standard; 10 Weave: Selvedge", and cancel() refused because material was drawn. That left
12,000.00 in WIP. Checks on a step at a section no station serves were accepted when written.

**Fix (apps/manufacturing/photo_checks.py, orders.py, routing.py):**
- **What a close asks for.** close() asks `checks_owed(run)`: the untaken checks of the steps that ran. A step ran
  if any of these is true:
  - time was booked on it;
  - a standing step count was made off it;
  - for the last step, the run has standing output;
  - scrap was booked at the step;
  - a photo of the step is already standing.
- **What `checks_untaken` still shows.** It is unchanged, so the station and the run screen still list every
  check.
- **Where checks may be written.** `check_photographable(step)` refuses photo checks on a step at a section where no
  station serves a machine. It asks when the step is written (RoutingOperation.save) and again at release, because a
  station may have left the section since. The refusal reads: "No station serves PRINT, so nobody can take a photo
  at 20 Print. Set up a station for its machines first, or ask no photo of this step."
- **Why not a supervisor waiver.** Of the reviewer's two options I chose "only steps that ran". It needs no new
  record, and it is read off the documents. A waiver would need a model, an endpoint, a screen and a browser test.
  The case it would still cover is listed under "left": a step that ran, but whose photo cannot be taken because
  run_on() refuses the loom.

**Tests that failed without the fix** (apps/manufacturing/tests_photo_checks.py):
- `test_a_run_abandoned_before_its_photographed_step_is_closed`: ValidationError "WO-2026-00002 is not closed while
  its photo checks are not all taken: 10 Weave: First metre against the standard; 10 Weave: Selvedge."
- `test_its_steps_ask_no_photo`: ValidationError not raised.
- `test_a_run_is_not_released_on_a_step_whose_station_has_gone`: ValidationError not raised. This was proven alone,
  with the routing check in place and the release check removed.

Also added: `test_a_step_that_ran_owes_every_check`, where a roll is weighed and both checks are still refused. The
existing `test_the_run_is_not_closed_while_a_check_is_untaken` still holds, because a photo already standing means
the step ran.

## Finding 2: made(lot) counts receipts, not production net of voids (right)

Confirmed on the real path. 1,000 kg of output was posted into lot T-1 and then voided. made() read 1000 before the
void and 1000 after it, with movements [issue -1000, receipt +1000]. A customer return of 2,000 raised made(L1) to
22,000, and a second marking of 2,000 was accepted.

**Fix:**
- **What counts as made.** `quality.bis.made()` and `made_on()` now read what production put into the lot, as the
  entries that did it record. Manufacturing registers `orders.output_into(lot)` through
  `quality.bis.register_lot_output`, because quality imports no manufacturing (the same pattern as
  register_lot_sources). `output_into` takes the standing posted entries at the quantity they put on the shelf.
  lots_in_order, bags_since and due() follow from it.
- **The reverse path.** `ProductionEntry.void` asks `quality.bis.check_marked_within(lot, quantity, what)`, which
  is the marking check run backwards. It holds the lot first, as a marking does. Output is not voided from under its
  marking: "500 bags of lot BG-260601-D-C1-01 are ISI-marked and voiding … would leave 0 made in it. Void the
  marking first, saying why."
- **One check for both paths.** Marking and void share `marked()` and the same wording.
- **What is not "made".** Bags received from a job-worker and lots re-made by a rebatch (transfer-in) are not made.
  Neither counted before either, because only receipts counted and a rebatch writes transfers.

**Tests that failed without the fix:**
- tests_isi_register `test_a_lot_made_and_voided_has_made_nothing`: Decimal('1000') != Decimal('0').
- tests_isi_register `test_an_output_is_not_voided_from_under_its_marking`: ValidationError not raised.
- tests_isi_register `test_bags_whose_output_was_voided_are_not_marked`: ValidationError not raised.
- tests_bis `test_bags_a_customer_sent_back_are_not_made_a_second_time`: Decimal('22000') != Decimal('20000').

**The BIS fixture.** It now states what production made into each fixture lot through a stand-in provider,
registered in setUp and removed by addCleanup. The real provider is tested on the real path in
apps/manufacturing/tests_isi_register.py: a bag count at the conversion station, marked, then voided.

## Finding 3: propose_from_run divides by good output only (right)

Confirmed, with the reviewer's figure exactly: 77.319592 virgin. My first expected figures in the calc were wrong,
because I had missed that an issue line keeps four places. With the draw at 797.1092 the calc gives exactly what
the code gives (calc_w2-mfg/review/l27_reject.py).

**Fix:** the draw is divided by good plus scrapped, which is what came off the machine, the basis release scales
on (bom.start_for). The reject allowance is still copied to the draft by raise_change. A run that went to plan now
proposes 75.000007 / 14.999998 / 8.000003 / 1.999996, against 75 / 15 / 8 / 2 in use. The last place moves because
the draw is the requirement rounded to the issue line's four places.

**Test that failed without the fix:** tests_bom_from_run
`test_a_run_exactly_to_plan_on_a_reject_allowance_proposes_its_recipe_back`: 'PP-RAFFIA': Decimal('77.319592') !=
Decimal('75.000007').

## Finding 4: the job view reads time bookings only (right)

Confirmed. One roll of 104.4 kg was weighed off L-17 for the run's only step: made 104.4000, stage "Not started",
Weave 0. A step count of 1,800 on Extrude also gave "Not started".

**Fix (job_view.py):** what came off a step is what the step's own record says:
- for the last step, the run's output;
- for an earlier step, the standing step counts;
- for an outside step, what came back;
- in each case, the time-booking count instead if it is larger. These are two claims about one flow, so the view
  takes the larger and never the sum.

**Tests that failed without the fix:**
- tests_job_view_station `test_a_roll_weighed_off_the_only_step_is_what_came_off_it`: (104.4000, 'Not started') !=
  (104.4000, '10 Weave').
- tests_job_view `test_a_step_count_and_the_runs_output_are_what_came_off_its_steps`: ('Not started', [0, 0]) !=
  ('10 Extrude', [1800, 0]).
- tests_job_view `test_a_step_counted_twice_over_is_not_added_up`: 1900.0000 != 2100.0000.

The job view browser test (time bookings only) is unchanged and green.

## Finding 5: L27 run split and merge not built (right; not built this round)

Confirmed: there is no model, method or endpoint for splitting or merging a WorkOrder in apps/manufacturing. The
only "merge" in orders.py merges BOM lines at release. Building it properly needs all of the following:
- a WIP transfer document that both runs' unaccounted() read;
- its void, with refusals;
- split and merge methods on WorkOrder with re-scaled requirements;
- API actions as the planner;
- a screen with a browser test, and demo data.

That is a feature, not a fix, and it did not fit this round after the four fixes. Its scenario table, with the
refusals listed first and the figures worked total-first, is
/home/user/work/calc_w2-mfg/review/l27_split_merge.py:
- **Split.** Run A has 10,000 ordered and WIP 1,001,700.00. 4,000 is split into B, moving 2,400 kg of warp at the
  posted 288,000.00 and 1,680 kg of weft at the posted 199,080.00. Afterwards A has 6,000 ordered and WIP
  514,620.00; B has 4,000 and WIP 487,080.00. Conversion already booked stays with A.
- **Void of the split.** It restores both runs exactly.
- **Merge.** Merging B into C (WIP 300,000.00) leaves C with 8,000 ordered and WIP 787,080.00. B ends at 0 with no
  variance. Its void restores B.
- **Refusals R1-R7.** These cover the run's status, quantities, component holdings, mismatched runs, merging a run
  into itself or one with a clock running, a void after either run closed or produced from what it took, and the
  correction date.

## Test runs (fastsettings, --exclude-tag migration, --parallel 1)

- apps.quality + tests_isi_register + tests_bag_counts + tests_bales: 227 tests OK (skipped=2).
- Photo browser, job view browser, tests_demo_mfg, tests_routing, tests_station: 101 tests OK. The browser tests
  ran: they are listed as "ok" under -v 2, and the build is in apps/web/static/web.
- Final checks on the tip (6a85e073): apps.manufacturing + apps.quality + apps.planning, browser tests included
  (PLAYWRIGHT_CHROMIUM_EXECUTABLE set): "Ran 2783 tests in 2223.946s, OK (skipped=2)". audit_invariants: "No
  invariant findings." makemigrations --check: "No changes detected". Logs are in calc_w2-mfg/review/ (run_full.log,
  audit_tip.log, mm_tip.txt).
- The frontend was not touched, so tsc and vitest were not needed. The demo loader's photographed step (R-FAB 10)
  has the LOOM-EXIT station, and tests_demo_mfg is green.
- No migration was added, so no migration-tagged run was needed.

## Left

- L27 split and merge: not built. The scenario table is above; the plan is in the "left" list of the structured
  return.
- rule | apps/manufacturing/station.py run_on | A step that ran owes its photos, but a photo is taken only while
  run_on() picks the run as the single released run on the loom or its bank. A second released run on the same
  bank with no loom assigned blocks the photo, so the first run cannot be closed until the planner assigns a loom.
  There is no office path to take or waive a photo.
- rule | apps/manufacturing/photo_checks.py check_photographable | The edit path of the station rule is not
  guarded. If a machine is moved to another section, or taken off its station in the admin, after a run is released
  with photo checks there, the run owes photos nobody can take. Only the routing step's save and release ask.
  Stations are not edited over the API, so this is admin-only.
- minor | apps/manufacturing/job_view.py _came_off | A step counted partly on time bookings and partly on the step
  screen reads the larger of the two, not their total. Two recording paths exist for one flow, and nothing says
  which is authoritative.
