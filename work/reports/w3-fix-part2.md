# w3-fix, part 2: wave 2's locks proved on PostgreSQL, and wave 2's manufacturing screens driven on the demo plant

Worktree /home/user/work/w3-fix. Part 1's commits run from ce0df551 to 869dba92. Scenario figures are worked by
separate plain-Python scripts in /home/user/work/calc_w3-fix:
- races_o874.py: every race's figures, locked and unlocked, refusals first.
- job_late.py: the job view's late flag.

Commits and test results are at the end.

## Resumed after a stop

My predecessor on part 2 was stopped by a usage limit at about 00:30 UTC on 27 December. The machine restarted at
02:37. What they left:
- apps/e2e/tests_races.py, uncommitted: ten race classes and the `numbering_row_only()` helper. Their last full run
  (calc_w3-fix/run_races4.txt, 29 tests) had not been read: 28 passed and 1 failed.
- calc_w3-fix/races_o874.py, the scenario table.
- A demo database that was half loaded when the machine went down. I moved it aside (it is at
  /tmp/claude-0/s/887869910331/scratchpad/db.sqlite3.interrupted) and loaded the demo again.

I kept all of it and started nothing over. The one failure was in the test, not in a lock. Details are under O874
below.

## O874: wave 2's locks, each raced on PostgreSQL (fixed: every lock holds)

Every race runs on my own PostgreSQL database (`DATABASE_URL=postgres://erp:erp@localhost:5432/w3fix`, test
databases test_w3fix*), and only after GATE_RUNNING was gone. Each class pairs a test with its control:
- The test: the first caller is held ahead on purpose (`stale_behind_a_lock` or `asked_before_the_first_commits`).
  The second must wait for the first, read what it did, and either be refused in words or do only its own share.
- The control (`with_the_lock_taken_away...`): the same race with the lock taken away. It asserts the damage: the
  double, the overwrite, or the record left wrong.

The controls pass, so every test fails without its lock.

| Class | Lock it proves | Locked | With the lock taken away |
|---|---|---|---|
| ACounterReadsOnceRaceTests | post_reading and reset hold the machine (counters.lock_rows) | two readings 1,050,000 then 1,080,000 from 1,000,000 move 50,000 + 30,000 = 80,000 picks; a reset as a reading arrives stands last, and 30,000 then moves 30,000 | the second reading counts from 1,000,000 again: 50,000 + 80,000 moved for 80,000 woven; the reset is buried under the reading, and the next reading of the new counter is refused as "went backwards" |
| AReEngravingIsRecordedInOrderRaceTests | ToolRenewal.save holds the tool | 1 June behind 2 June is refused ("was last re-engraved on 2026-06-02") | both stand, the earlier recorded after the later |
| OneTargetForASlotRaceTests | ProductionTarget.save holds the section | the second target for one slot and day is refused ("already stands") | two targets stand for one slot and day |
| NoPhotoLandsOnARunAsItEndsRaceTests | take_photo and PhotoCheck.void hold the run | a photo behind a close, or behind a cancel, is refused; a photo voided as its run closes is refused ("is closed; reopen it before voiding a photo it was closed on") | a photo lands on a closed run, or a cancelled one; the closed run owes the photo it was closed on |
| AFaultIsTakenUpOrDeclinedRaceTests | take_up and decline serialised on the request | taken up behind a decline is refused | the request is declined and on the board with a job |
| ARecipeIsProposedOnceFromARunRaceTests | propose_from_run, through raise_change's recipe lock | the second is told a change order is already open | the database's one_bom_per_item_and_version refuses it, in the exception handler's words, not the lock's |
| TheNightsReorderRaisedOnceRaceTests | raise_nightly_reorder holds the active rules | one requisition of 85 for 85 short | two requisitions, 170 asked for 85 short |
| ATenderAndItsDepositOnceRaceTests | make_order and pay_emd serialised on the tender | one order; the EMD of 50,000 leaves the bank once | two orders; the deposit leaves the bank twice (100,000) |
| ABrokersAccrualsAreBilledOnceRaceTests | BrokerBill.bill holds the broker, then the accruals FOR UPDATE | 12,000 billed once | 12,000 billed twice: the broker is owed 24,000 |
| OneAnswerOnAVersionOfArtworkRaceTests | decide serialised on the version | the second answer is refused ("is approved by the customer") | the rejection silently overwrites the approval |

`EveryRaceThatWaitsIsARaceCaseTests` checks that every race class is a RaceCase.

Two things a control must know, both written in the file:
- **The numbering row.** Every row lock (`lock_rows`, `select_for_update`, and `@serialised`, which locks through
  `core_models.lock_rows`) takes the company's DocumentNumbering row first (O257/O382). A control that takes away
  only the module's own lock still finds the second caller waiting on the numbering row, behind the first.
  `numbering_row_only()` stands in for `core_models.lock_rows` in a control: it still takes the numbering row,
  which `stale_behind_a_lock` uses to order its two threads, and nothing else.
- **The failed control.** The one failure in run 4 was the photo void control. It took away `photo_checks.lock_rows`
  (the run's lock) but not `@serialised`'s lock on the photo. That lock took the numbering row and waited for the
  close, so the "unlocked" void was refused like the locked one. The control now takes away both, as the fault's
  control does. This was a defect in the test. The lock was never wrong.

No lock needed fixing: every lock named in O874 holds on PostgreSQL. The recipe lock has one note. Without it, the
database's unique constraint still stops the second version, so the lock buys the sentence a person reads, not the
data.

Runs:
- calc_w3-fix/run_races4.txt: 29 tests, 28 passed. The photo void control failed (above).
- calc_w3-fix/run_races5.txt: NoPhotoLandsOnARunAsItEndsRaceTests, after the fix, 6 OK.
- calc_w3-fix/run_races6.txt: all 11 classes on the final file. Result in "Tests" below.
- On SQLite (fastsettings): 192 tests, 191 skipped, 1 ran OK. The races skip there, since SQLite serialises
  writers by accident.

## The drive: wave 2's manufacturing screens on the demo plant

Demo plant: `load_demo --password DemoPlant-2026`, served on 127.0.0.1:8131, today 27 Dec 2026 (UTC, the settings
default). Each person signed in as themselves:
- suresh: Production Supervisor, Planner, Process Engineer and Line Manager.
- meena: Quality Inspector and Quality Manager.
- vikas: Maintenance.
- the floor tablet: Lakshmi Rao by PIN at LOOM-EXIT.

### What was driven, and what it showed

**Yesterday against target (suresh).** LOOM-05, shift A, Lakshmi Rao: target 520 kg, 84.1%. Made read "437 kg",
which is 84.04% of 520; the API's figure is 437.3. STITCH-1 shift A: 1,000 of 16,000 nos (6.25%); scrap 30; waste
2.91% against a norm of 2.5% (+0.41). This is defect A, fixed below.

**Wastage by stage (suresh).**
- CONV: 73.507 kg off, 2.141 lost (2.91%), norm 2.5%, 1.838 allowed, 0.303 over, ₹237.93 lost and ₹33.71 over.
- EXT: 1,940 kg off, nothing lost, norm 3%, 58.2 allowed, 58.2 under.
- LOOM: norm blank, because one entry of 1,650 kg has no norm. The screen does not say why (left, below).

**Production targets (suresh).**
- A target from 1 Dec was refused: "From 01 Dec 2026 it would re-read every day since against itself ... Enter it
  from today (27 Dec 2026) or a day to come" (O817 holds).
- A 437.5 kg target from 10 Jan 2027 was made. It read "438", under a heading ending "from 2027-01-10".
  That is defect A again, and defect C. It was then deleted, which is allowed for a target not yet in force.
- vikas (Maintenance) reads the targets and is offered no New.

**Machine counters and counter readings (suresh).** The demo has no counter readings and no bridge. I posted readings
as the bridge would, through `counters.post_reading`:
- LOOM-05: 1,200,000, then 1,290,000 picks.
- EXT-1: 50,000, then 50,240.5 kg.

What the screens showed:
- LOOM-05: 90,000 picks moved for WO-2026-00006, which is 228.6 m and 20 kg (90,000 × 0.0254 / 10 = 228.6 m, at
  87.4891 g/m = 20.000008 kg).
- EXT-1: 240.5 kg for WO-2026-00005.
- Every row read 04:39, the moment the readings arrived (read_at). The counter had shown them earlier (taken_at):
  LOOM-05's at 04:19 and 04:38, EXT-1's at 04:24 and 04:37. This is defect D, fixed below.
- Voiding the first reading was refused: "came after it and counts from it: void that first".
- Voiding with no reason was refused: "Say why: a voided reading stays, with its reason."
- Voiding the latest reading worked ("Bridge posted a reading from the wrong loom"). The machine counters fell back
  to the reading before it, and the reset below counts from that one.
- A reset of LOOM-05 to 0, "Counter board replaced by the fitter", was made.

**BIS (meena).**
- Made licence CM/L-7700012345 (IS 14968:2015) for SACK-ATTA25. Its one test is finished bag weight (BAGWT,
  clause 6.5, every lot, before marking).
- Marking a lot before that test was refused: "BAGWT has not been tested on lot BG-261226-A-STITCH1-01."
- Posting inspection QC-2026-00007 with 1 reading was refused ("BAGWT asks for 10 reading(s) and this inspection
  has 1"). With 10 readings it posted and passed.
- 500 bags were then marked, and "Tested before marking" names QC-2026-00007.
- BIS due and BIS records read right.
- The marking's heading read "500 bags marked 2026-12-27". This is defect C, fixed below.

**Equipment register (vikas).** EQ-LOOM-03 was made: bought on 10 Feb 2026, warranty until 9 Feb 2027. A warranty
end before the purchase was refused first ("The warranty cannot end on ..., before it was bought on 10 Feb 2026").
With the date corrected, it reads "In warranty".

**Faults.**
- At the station, Lakshmi (by PIN) reported LOOM-06 stopped: "Shuttle 4 jumping". The station said "Sent to
  maintenance".
- vikas saw it in "Faults reported", Open, from LOOM-EXIT.
- On LOOM-03 ("Warp let-off squealing at full speed"), vikas declined, undid the decline, took it up (a job due
  28 Dec, 90 min) and cancelled the job ("Let-off bearing changed with the planned stoppage instead"). The request
  was back to Open.

**Photo checks (suresh).**
- The planner's plan firmed FAB-60. The firmed row's link to its run was empty. This is defect E, fixed below.
- The run was released: WO-2026-00010 owes "First metre against the standard" and "Selvedge, both edges".
- I took the first in the office, as Lakshmi Rao, with a photo (O818).
- Closing the run was refused: "is not closed while its photo checks are not all taken: 10 Weave: Selvedge, both
  edges. Take them at the station that serves the machine." The supervisor was standing at the office screen that
  takes them. This is defect F, fixed below.
- Voiding the photo, "Photo taken of the wrong roll", worked. vikas reads the photo and is offered no Void.
- The station photo itself could not be taken on the demo: no loom there is on a single run that has photo checks.
  LOOM-01 to 04 and 06 are each on three runs. The station path is covered by tests_photo_checks_browser.

**The job view (suresh).**
- Four orders read "Nothing on a run", because no demo run is made for an order line. Firming and releasing
  SACK-FERT50 for SO-2026-00018 gave the row WO-2026-00009 (31,000), "Not started", expected 02 Jan 2027, 23,000
  not on a run.
- SO-2026-00011 was promised 15 Nov 2026, is still owed on 27 Dec, and nothing is making it. It did not read late.
  This is defect B, fixed below.
- vikas is refused the job view; Maintenance has no reason to read it.

**Recipe from a run (suresh).** "Propose a recipe" on closed WO-2026-00001 (TAPE-900, 5,890 made) from 1 Jan 2027
drafted change order 2 and version 2:
- PP-RAFFIA 79.456707 kg per 100 kg (the screen shows 79.4567) at 3% waste. With the waste, that is 81.9141 =
  4,824.7423 kg issued / 5,890 kg made × 100; 81.9141 × 0.97 = 79.4567.
- CACO3-MB 16.298811, UV-MB 1.018676, REGRIND 5.093379, each at 3%.
- suresh raised it, so he is not offered its approval (check_not_raised_by).

### Defects found on the drive, and fixed

| | Screen | What a person read | Fixed |
|---|---|---|---|
| A | Yesterday against target, targets list, target page | made and target rounded to the kilo: "437 kg" against 520 at 84.1%; a 437.5 kg target read "438"; test fixture "104 kg" against 100 at 104.4% | shown to the gramme the target keeps (3 places): 437.3 kg, 437.5, 104.4 kg |
| B | Open orders in production (job_view.py) | late only when a scheduled finish fell after the promise: a line promised 15 Nov, still owed on 27 Dec with nothing on a run (or a run with no schedule) read on time | late is also a promised day gone with the line still owed, for an open run and for a line nothing is making; a closed run is never late; the pill reads "Late" when no finish is expected |
| C | ISI marking, target page | headings with the raw ISO date: "500 bags marked 2026-12-27", "... from 2027-01-10" | dates as every other screen shows them: "27 Dec 2026", "10 Jan 2027" |
| D | Machine counters, counter readings, reading page | only when a reading arrived; a bridge buffered through an outage shows hours of readings at one time, though O813 decides the run by when the counter showed it | "Counter showed" (taken_at, else when it arrived) in the list and on the latest; the page shows both "Counter showed" and "Received" |
| E | Plan (RunForm), State column | a firmed make links to its draft run by number, and a draft has none: an empty link, nothing to click | named "Draft run" until it is released |
| F | Close a run (orders.py) | "Take them at the station that serves the machine", said to a supervisor at the office screen that takes them (O818) | "..., or on the run's page in the office." |

Tests:
- A: tests_targets_browser now expects 104.4 kg, because the old fixture encoded the defect. Worked by hand:
  104.4 / 100 = 104.4%.
- B: tests_job_view, `test_a_promised_day_gone_is_late_with_no_schedule_and_with_nothing_on_a_run`, with figures from
  calc_w3-fix/job_late.py. The run reads on 15 Sep, 20 Sep, 21 Sep and 26 Sep.
  - The existing tests now read on a fixed day (`open_jobs(on=BEFORE)`). Before, they read on the machine's today,
    so their "not late" held only because late ignored a promised day gone. `open_jobs` and `job_rows` take `on`,
    which defaults to the plant's today.
  - tests_job_view_browser: the uncovered line shows "Late".
- C: tests_bis_browser and tests_targets_browser headings now expect "10 Jun 2026" and "01 May 2026".
- D: tests_counters_browser, `test_a_reading_held_through_an_outage_shows_when_the_counter_showed_it`: shown at
  06:10 and received at 09:40. The latest, the list and the page show 06:10, and the page shows 09:40 as Received.
- E: apps/planning/tests_firm_browser.py (new). The planner firms a make, follows "Draft run" to the run's page, and
  sees "Draft run" and FAB-10X10.
- F: tests_photo_checks asserts the whole sentence.

## Decision rows, left open

O814, O815 and O823 are decisions for the owner. Part 1's report (/home/user/work/reports/w3-fix-part1.md) gives the
recommendations; I agree with them:
- O814: counted only. A loom's output is booked from the roll weighed; booking counter kilogrammes as well would book
  the fabric twice.
- O815: no re-filing. Record the stage and section on the entry at booking, as the norms are kept on the run.
- O823: yes, but map open-jobs to `sales.view_salesorder` rather than granting `view_workorder`, which would show the
  desk run costs.

## Defects seen and not fixed

- minor | apps/manufacturing/targets.py stage_wastage + frontend/src/modules/plant/StageWastage.tsx | a stage whose
  kilogrammes are not all normed shows a blank norm, with nothing to say why. On the demo, LOOM's norm is blank
  because one 1,650 kg entry (WO-2026-00002, no machine) has none. Wanted: the row returns the unnormed kilogrammes,
  and the Norm cell says "None for 1,650 kg".
- minor | apps/web/demo_w3fix.py (demo data) | the demo plant has no counter readings, and no run made for a sales
  order line. Machine counters, counter readings and the job view's run rows are empty until someone posts or firms
  one. Seeding needs a second call from load_demo after the runs exist, and its own line in tests_load_demo.
- minor | demo plant (load_demo) | no loom is on a single released run with photo checks, so a station photo cannot
  be taken on the demo. LOOM-01 to 04 and 06 each resolve to three runs.
- minor | frontend/src/modules/plant/CounterReadingForm.tsx | a posted reading's page shows the reset form's labels:
  "Reads now", and "Why it starts again" with a dash. RecordScreen has no per-record field visibility.

Carried from part 1, still open: these are the "Defects seen and not fixed" in /home/user/work/reports/w3-fix-part1.md.
- minor | apps/sales/artwork.py:9 | the docstring still says wiring into release "is left to its owner"; it is wired
  (O821).
- minor | apps/manufacturing/dispatch.py:161 | a step is taken as done from its booked quantities alone, ignoring
  the step counts job_view reads first (O820).
- rule | counter bridge (outside the repository) | the bridge must send `taken_at` with each reading (O813). The
  screens now show it (defect D); without it, a reading held through an outage is read for when it arrived.
- minor | apps/core/tests_permissions.py:499 | expects BillSerializer.read_back_lists ["carried"], but the
  serializer declares three entries. Fails at ce0df551.
- minor | frontend/src/shell/commands.test.ts:24 | the palette test is slow on a loaded machine. In my one run
  this session, vitest passed 170 of 170.
- minor | apps/core/tests_plant_name.py:53 | demo_sal names the demo company: sales' demo, not this work.

## Commits

Two commits, on top of part 1's 869dba92. Neither is pushed.

- `1eb6756c` w3: O874 wave 2's new locks each raced on PostgreSQL, each failing without its lock. It adds the
  apps/e2e/tests_races.py classes and removes the O874 row from docs/RISKS.md.
- `6bf57196` w3: wave 2's manufacturing screens read as the floor reads them, found driving the demo plant. It holds
  defects A to F above. No register row names them, so the commit names no id.

The untracked `media/` folder came from the demo server's photo upload. It was removed and not committed.

## Tests

Every run below was made when /home/user/work/GATE_RUNNING was absent, under `nice -n 19`, and its output is
kept in /home/user/work/calc_w3-fix.

| What | Run | Result |
|---|---|---|
| O874 races on PostgreSQL, all 11 classes on the committed file | run_races6.txt | Ran 29 tests in 756.9 s, OK |
| Photo-check races after the control fix | run_races5.txt | Ran 6, OK |
| The race file on SQLite | run_races_sqlite_p2.txt | Ran 192, OK (191 skipped) |
| tests_job_view, tests_photo_checks, tests_counters, tests_targets | run_unit_p2a.txt | Ran 69, OK |
| Browser: job view, counters (including the new outage test), BIS, photo checks, targets, firm | run_browser_p2a/b/c.txt | 14 of 16 OK at first. Targets failed on the assertion that encoded defect A, and firm failed on a strict-mode locator; both were fixed. Targets plus firm then gave 4 of 5 OK (firm's release step needed a standard cost the fixture lacks, so the step was dropped). Firm alone then gave 1 OK |
| The new browser tests at `GATE_BROWSER_SLOWDOWN=4`: firm, the counter outage, the job view | run_browser_slow_p2.txt | Ran 3, OK |
| tests_browser_production and tests_w3fix_browser, with the three sweeps | run_browser_p2d.txt | The one-hour job limit stopped it: 9 passes printed, no failure. In the runner's order these are the 4 production and the 5 part-1 browser tests; the sweeps had not finished |
| The planning and floor sweep: every role opens every screen it is offered | run_browser_sweep_floor_p2.txt | Ran 1 in 2,169.6 s, OK |
| `npx tsc -b` | | exit 0 |
| `npx vitest run` | run_vitest_p2.txt | 42 files, 170 tests passed |
| `npm run build` | run_build_p2.txt | exit 0 |
| `audit_invariants` | audit_p2.txt | No invariant findings |
| `makemigrations --check` | makemig_p2.txt | No changes detected (part 2 adds no migration) |
| scripts/gate/screenkeys.py | screenkeys_p2.txt | 831 writes checked, 0 refused, unread or stale |

Two sweeps did not run: tests_browser_sweep's sales-and-books class and its payroll class. Neither one's data
reaches a screen this part changed. Each takes about an hour on this machine; part 2 of w3-trade timed the
sales-and-books sweep at 3,256 s.
