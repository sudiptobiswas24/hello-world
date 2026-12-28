# w3-fix, review fixes

Worktree /home/user/work/w3-fix (detached, on part 2's tip 6bf57196). Scenario figures:
/home/user/work/calc_w3-fix/review_scenarios.py (plain Python, run and printed before any test was written).

## Commits

| Commit | Subject | Closes |
|---|---|---|
| 4df78c04 | w3 review: O813 a held reading is no run's when a run left or came back to the loom after it was taken | finding 1 (counters.py) |
| 2167b394 | w3 review: O822 a print design is approved by the artwork of the bag it prints, asked from both sides | finding 2 (tooling.py) |

Both messages end with `Gate: {GATE}` and the two trailer lines. Nothing pushed. No RISKS.md rows touched: O813 and
O822 were already off the register, and these commits finish them.

## Finding 1: counters.py, O813 half fixed. Confirmed, fixed.

Confirmed with the probe's scenario and numbers, as a regression test
(tests_counters.AHeldReadingIsReadOnTheRunOnTheLoomWhenItWasTakenTests). WO-A names L-17 (released 06:00), WO-B
waits for the bank (released 07:00), read live at 09:00 on A, A closed at 10:00, readings taken at 09:30, 09:50,
10:30, 11:00 arrive together, 20,000 picks each (50.8 m, 5.333335 kg). Before the fix the 09:30 reading stored
running = B, and the 09:50, 10:30 and 11:00 movements were B's: 16.000 kg. Failure line without the fix:

    First differing element 0:
    (Decimal('20000.000'), <WorkOrder: WO-2026-00002>, None, None)
    (Decimal('20000'), None, None, None)

One difference from the probe: the probe closes A with `update(status="closed")`, which leaves `closed_at` blank.
close() always keeps closed_at, so that state is one no screen or method makes; my test closes A at 10:00 with
closed_at kept, as the scenario says. With closed_at blank, my fix cannot see when A left, and the probe as written
still reads B.

What is true now (running_when, the one place a reading's run is decided):
- the run on the loom now is the run a reading was taken on only where nothing that decides which run is on the loom
  changed since the reading: the run now on it was not released or reopened after it, and no run that could have
  been on it then was closed or cancelled after it;
- "could have been" mirrors run_on's own filter: a run naming the machine, or one left to its section's bank, except
  that a bank run leaving changes nothing when the run now on the loom is named on it (named outranks the bank);
- otherwise the reading is on no run known, and says which run left or came, how, and when, e.g.
  "WO-2026-00001 was closed at 10:00 on 01 Jun 2026, after the counter showed this (09:30 on 01 Jun 2026): which run
  L-17 was on then is not known."

By hand and in the test: 09:30 and 09:50 are on no run known (A was closed after them); 09:50 to 10:30 is nobody's
(it straddles the change); 10:30 to 11:00 is B's alone: counted_for(B) = 5.333 kg, counted_for(A) = 0.000. The 09:30
and 09:50 picks were A's on the floor, but nothing kept says so once A is closed; "not known" is the honest answer
the reviewer asked for, not a guess.

The reverse paths, built in the same sitting: a run now keeps `cancelled_at` (cancel() kept no moment at all) and
`reopened_at` (reopen() clears closed_at, so a run closed at 09:10 and reopened later looked as though it had been on
the floor all along). Migration 0102 adds both to workorder only (both operations name it, read in
calc_w3-fix/mm_review1.txt). No data step: a run cancelled or reopened before the upgrade keeps no moment, and only
a reading held across the upgrade itself could ask about one. Both fields are editable=False (set by the system).

Tests (all four in the class): closed after the reading (the probe); cancelled after it, through cancel(), which now
keeps when; the run now on the loom reopened after it, through reopen(); a bank run that left while the named run wove
changes nothing (A keeps 5.333335 kg), which guards against the rule turning every outage into nobody's picks.

## Finding 2: tooling.py, a design borrowing another bag's approval. Confirmed, fixed.

Confirmed on the tests_cylinders fixture (tests_cylinders.ADesignIsApprovedByItsOwnBagsArtworkTests): D-ULT prints
the laminated sack, whose v2 is sent and waiting; Ultratech's SACK-25 has its own artwork, v1 approved. Before the
fix, naming the 25 kg artwork on D-ULT was saved, and the process engineer's PATCH answered 200 with
`is_approved: True, approved_version: 1, artwork_title: 'Ultratech 25 kg'`. Failure lines without the fix:
`AssertionError: ValidationError not raised` (the design side and the specification side) and `200 != 400` (API).

What is true now: one rule, `PrintDesign.refuse_another_bags_artwork(specifications, field)`: the design's artwork is
the artwork of the bag of every specification printed with it.
- PrintDesign.save asks it of every specification naming the design; refused beside `artwork`.
- BagSpecification.save asks it of itself when it names a design; refused beside `print_design`.
- A design printing no bag yet may name any of its customer's artworks (which bag it prints cannot be known yet);
  the first specification to name it is asked. A design printing two different bags cannot name either's artwork,
  which is how the 0100 data step already left such a design (unlinked).
- After the refusal D-ULT still names its own bag's artwork and reads its v2: not approved, tooling_ready
  (None, "D-ULT's artwork is not approved").

Edit path: every save asks, so changing a specification's bag or design, or a design's artwork, is asked. Delete
path: taking a design off a specification, or an artwork off a design, removes the link and needs no check.

## Checks run

| Check | Result | File (calc_w3-fix/) |
|---|---|---|
| apps.manufacturing + apps.web.tests_load_demo, fastsettings, --exclude-tag migration, --parallel 1, both fixes | 2234 tests OK (23 skipped) | run_review_mfg.txt |
| tests_counters, tests_cylinders, tests_orders with only the first fix (second set aside, then re-applied) | 126 OK | (console) |
| tests_cylinders, tests_tooling, tests_process_rolls, tests_counters with both | 105 OK | (console) |
| The two migration tests that cross 0102 (AKeptReadingWasReadOnTheRunItCountedForTests for 0101, TheDesignsApprovalMovesToTheArtwork for 0100), --tag migration, default settings | 2 OK | run_review_mig.txt |
| apps.manufacturing --tag migration, all nine | stopped by me after 1 of 9 in 44 minutes (the machine was running another agent's sales migration lane); 1 passed before the stop | run_review_mig_all_stopped.txt |
| audit_invariants | No invariant findings | audit_review.txt |
| makemigrations --check | No changes detected | mm_check_review.txt |

No frontend file changed (the new fields are not in a serializer; the design screen's picker is unchanged), so no
build, tsc, vitest or browser run was needed.

## Left, seen and not fixed

- rule | apps/manufacturing/counters.py running_when | a run's operation moved to another loom (operation.machine
  changed by the schedule's commit or over the API) while the bridge was out of touch is not seen: held readings are
  read on today's assignment. The moment an operation's machine changes is not kept; keeping it (set in
  WorkOrderOperation.save when machine changes) would let running_when ask it as it now asks closed_at.
- rule | apps/sales/artwork.py refuse_unapproved_artwork (O821 gate, called by WorkOrder.release) | a printed sack
  (its specification names a print design) whose bag has no artwork on record in sales is released: the gate passes
  a bag with none. After this fix the design can no longer borrow another bag's approval, so the planner's readiness
  holds such a run off the board, but release itself still passes. Exact change: in WorkOrder.release, after the
  gate, refuse where BagSpecification(bom=self.bom).print_design exists and its approval() is None; it changes every
  printed run's release in the tests and the demo, so it is a decision, not a review fix.
- rule | apps/sales/artwork.py refuse_unapproved_artwork | a stock run (no customer) of a bag whose only artwork was
  retired passes: it asks only standing artworks (the probe's last line printed "passes").
- minor | frontend/src/modules/making/PrintDesignForm.tsx | the artwork picker still lists every active artwork of
  the customer; the server refuses another bag's beside the field now. Narrowing it needs the bag items the design
  prints in the print-design API (bag_specifications), then `item` in the picker's query.
