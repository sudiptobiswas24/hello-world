# w2-pur: correction after review

Worktree `/home/user/work/w2-pur`, branch tip `88b2a88f` (on top of `4c18f893`). Calculations in
`/home/user/work/calc_w2-pur/review_scenarios.py` (F1 to F8 and F7b). Nothing pushed.

All eight findings were right. I confirmed each one with the reviewer's probe
(`/home/user/work/calc_review_w2-pur/probe_w2pur.py`, all 10 cases failed at `4c18f893`, log
`calc_w2-pur/review_probe_head.log`) and with a test of my own that fails without the fix. Seven are fixed in
purchasing. One (finding 4) needs a line in core's schedule, which is outside my files: the exact change is under
"Left". At the tip the probe passes every case for the eight findings (`calc_w2-pur/review_probe_final.log`). The
two probe cases that still fail are not among the eight; they are listed under "Seen, not fixed".

## Commits

| Commit | Finding | Subject |
|---|---|---|
| a8902893 | 5, 6 | the scorecard counts a supplier's weight claims only, and names bills and claims only to whoever reads them |
| fe54300a | 3 | a reorder rule counts what is on order and what is sold in its stocking unit, never asking twice across a unit |
| 909c5bca | 2 | a line met short within its tolerance bills only what came, as one closed short does |
| dc21ef84 | 1 | the approval policy weighs each line at the most its receiving tolerance lets be received and billed |
| 09b4ec7f | 7 | a freight charge made in error is taken back by a debit note naming the delivery, which may then be carried on the bill that owes it |
| 6aa922c2 | 8 | the goods receipt screen shows where a routed line's goods are, moves them on, and puts a move back |
| cb34fe82 | 7 | a debit note that leaves a freight bill at nothing takes back every delivery it charged |
| 88b2a88f | 4 | the nightly reorder command says it waits for its line in the schedule, not that the scheduler runs it |

`6aa922c2` was amended once before anything else was built on it. The first version added `routed` to the receipt
line's serializer, and that read each line's warehouse one query at a time. The full purchasing run caught it in
`tests_screens_api.NamesOnListsTests` (8 queries against 5). The amended commit prefetches the warehouse and reads
the route field, so every commit is green on its own.

## Finding by finding

### 1. Receiving tolerance never checked by the approval policy: right, fixed (dc21ef84)
- Confirmed. The probe showed 200 for a 50% tolerance on a confirmed order, and a draft at 90% confirmed without
  approval. My `ToleranceWeighedByThePolicyTests` (as Purchasing Clerk, over the API) failed without the fix:
  `200 != 400` twice, and the reason was not in `[]`.
- Fix. `policy_figures()` and `policy_breaches()` now weigh each line at `at_its_most()`, i.e. at
  `most_receivable()`. The order total is weighed by `total_at_its_most()`, which adds tax, and `check_approver()`
  uses it too. This uses the existing `ChangesWithinItsApproval` rule, so a quantity raise, a tolerance raise and a
  draft confirm all go through the same check (mistake 5: shared, not copied). The refusal reads "The order may
  come to 1425000.00 with its receiving tolerance, above the 960000.00 limit." Figures from F1: 50% gives
  1,425,000, refused; 1.1% gives 960,450, refused; 1% gives 959,500, allowed; draft at 90% gives 1,805,000, refused.
- Not changed on purpose: the budget's `committed()` is still what the order binds (its quantity). Anything
  received above that reaches the budget as spent when it is billed, so weighing tolerance there too would count
  it twice.

### 2. Line met short within tolerance still billable to its full quantity: right, fixed (909c5bca)
- Confirmed. The probe found the GRNI debit at 3,800.00 for 40 kg that nothing awaits, and a line that read partly
  billed for ever. `MetShortWithinToleranceTests` failed without the fix (3 failures; the commit message names
  them).
- Fix. New `is_met(received)` and `is_met_short(received)` on `PurchaseOrderLine`. `is_fully_received()` and
  `quantity_open()` use `is_met`. `ordered_limit()` returns what was received when the line is closed short or met
  short, as close-short already did. The bill's refusal names "the received quantity of a line met within its
  tolerance". At the tip: ORDERED, a bill for 10,000 against 9,960 met is refused (limit 9,960); RECEIVED, the
  order reads fully billed, with 0 unbilled.
- Sales has the same shape in `invoice_limit`. That code is not mine, so the exact change is under "Left".

### 3. Nightly reorder raising the same need twice across a unit: right, fixed (fe54300a)
- Confirmed. Before the fix: on_order 0.0850, projected 15.085, and the night raised 84.915 kg. With the fix:
  on_order 85, projected 100, nothing raised. With a sale in tonnes: 85, 50, 50. `NeverTwiceAcrossAUnitTests`
  failed without the fix.
- Fix. `ReorderRule.on_order()` and `committed()` convert each line's open quantity with
  `item.to_stock_quantity(quantity, line.uom or item.uom)`.

### 4. reorder_nightly not in the schedule's JOBS: right, but the fix is outside my files
- Confirmed: `apps/core/schedule.py` has no reorder job.
- The fix belongs to core (exact change under "Left"). In my files, the command's docstring no longer claims the
  scheduler runs it (mistake 1). It now says nothing runs it yet except a hand run, and that the Health screen shows
  a failed night only once the job is scheduled (88b2a88f).

### 5. Scorecard records shown to roles refused bills and claims: right, fixed (a8902893)
- `vendor-performance-records` now hands out `prices` only to readers of bills and `claims` only to readers of weight
  claims (`SCORECARD_RECORDS_READ_AS`). For anyone else they are `null`. The detail screen says "Each bill is shown
  to whoever reads bills." / "Each claim is shown to whoever reads weight claims.", and it links lines, receipts and
  inspections only for those allowed to open them.
- Tests: `ScorecardReviewTests` (Warehouse Staff and Production Planner get None; the Purchase Manager sees
  BILL-2026-00001 at 97.00 with variance 19,880.00, and the claim at 5,700.00, Open). Browser:
  `VendorScorecardInTheBrowserTests.test_the_store_reads_the_figures_not_each_bill_and_claim`.

### 6. Transporter's weight claims counted on the vendor's scorecard: right, fixed (a8902893)
- Claims now filter on `against=ClaimAgainst.SUPPLIER`. The probe's case now reads 0 and 0.00 (before:
  1 and 5,700.00).

### 7. A debit note frees no freight delivery: right, fixed (09b4ec7f, cb34fe82)
- A debit note on a freight bill now takes deliveries back (new model `FreightRelease`; migration 0108 changes
  `FreightDelivery.delivery` from one-to-one to a foreign key). Once the note posts, the delivery reads unbilled and
  can be carried on the bill that owes it. Whether a delivery is charged is worked out from its charges and their
  releases (`freight.standing`), not stored. The March bill keeps its row, showing "Taken back on DN-...".
- There are three ways to take a delivery back:
  - A draft note names them: Bill screen, "Deliveries taken back" panel, POST or DELETE `bills/{id}/released/`.
  - The screen's Debit note button, debiting the whole bill, takes back every delivery the bill charges. Its
    confirm question says so. It sends `debit_note {"take_back": [...]}`.
  - A note that leaves the bill at nothing takes back every remaining charge as it posts, whether named or not
    (cb34fe82). This is the probe's own case.
- Refused: naming a delivery on a bill that is not a note; on a note of a bill that does not charge it; twice; on a
  posted note; carrying it elsewhere while its note is still a draft; posting a note that names a delivery charged on
  another bill (the edit path). Deleting a draft note removes its names.
- The bill screen's delivery picker now reads purchasing's `unbilled-freight` list (`?search=` added).
- Tests: `FreightTakenBackTests` (6) and `FreightBillDebitedWholeTests` (3; F7b: whole note 4,500.00 leaves 0.00;
  half note 2,250.00 leaves 2,250.00 and takes back nothing; last note 2,250.00 takes back both). Browser:
  `FreightBillInTheBrowserTests.test_carried_in_error_taken_back_and_charged_on_the_bill_that_owes_it` (AP
  Manager: Debit note, the delivery is taken back, then picked and carried on April's bill).
- Migration 0108 is schema only (AlterField and CreateModel), with no data step, so it needs no MigrationExecutor
  test. I read the generated output (`calc_w2-pur/rv_mig_f7.txt`): both operations name the models I meant.

### 8. Receipt routing endpoints with no screen: right, fixed (6aa922c2)
- Each line of a posted receipt that came in through a route now has a panel on the goods receipt screen,
  "On its way in: <goods>". It shows:
  - each step with the quantity there and "Here now";
  - "Move on to <next step>", for all of it or a typed quantity (`advance/`, for `purchasing.change_goodsreceipt`);
  - each move still standing, with its transfer, and a "Put back in <step>" button that cancels that transfer
    (`inventory.change_stocktransfer`). This is the reverse of a move.
- Nothing is offered in inspection; goods leave inspection through acceptance, as before. `route/` now also returns
  `next_step`, `movable` and `hops`. Receipt lines carry `routed`.
- Tests: `MovedOnFromTheReceiptScreenTests` (3; F8: 100 kg; 40 moved leaves 60 and 40; put back gives 100 and 0;
  the Purchase Manager reads the route and gets 403 moving). Browser: `ReceiptRouteInTheBrowserTests` (Warehouse
  Staff moves 40, puts it back, then moves all 100; the Purchase Manager reads the steps and is offered neither
  action).

## Checks run
- At `0951311c`, before the amend: all of `apps.purchasing` (1,758 tests). One failure, the N+1 query above, now
  fixed in `6aa922c2`.
- After the amend and cb34fe82: every purchasing module that raises debit notes (921 tests; the only failure was
  the same N+1, then fixed); `tests_screens_api` and `tests_receipt_routing` (89 OK); `tests_freight` (17 OK);
  `tests_reorder_nightly` (22 OK).
- Browser: all of `apps.web.tests_browser_receiving` (freight 3, tolerance 3, scorecard 3, route 2), green after
  each change that touched them.
- Frontend: `npx tsc -b` clean; `npx vitest run` 38 files and 151 tests passed; `npm run build` OK.
- `audit_invariants`: "No invariant findings." before each commit. `makemigrations --check`: "No changes detected".
- At the tip `88b2a88f`: all of `apps.purchasing`, "Ran 1761 tests in 1030.232s, OK"
  (`calc_w2-pur/rv_full_purchasing_tip.log`).

## How to use
- Freight charged in error (AP Manager): open the posted freight bill and press Debit note. The question names the
  deliveries it takes back. After that, open the bill that owes the delivery and use "Add a delivery". A draft
  debit note can name deliveries itself in its "Deliveries taken back" panel.
- Goods received through a bay (Warehouse Staff): open the posted receipt. In "On its way in", type a quantity or
  leave it empty, and press "Move on to WH1". To undo a move, press "Put back in BAY" on its row.
- Approval: raising a line's tolerance or its quantity past the policy is refused, with the figure the order may
  come to.

## Left (outside my files, exact changes)
- `apps/core/schedule.py`, in `JOBS` after plan_nightly:
  `Job("reorder_nightly", datetime.time(2, 0), "drafts a purchase requisition for each item fallen to its reorder point, net of what is on order and asked for; never twice for one need, and fails naming a rule short with nobody to ask"),`
  plus a core test: `self.assertIn("reorder_nightly", [job.command for job in JOBS])`. After that lands, the
  command's docstring can say again that the scheduler runs it.
- `apps/sales/models.py:1706` `invoice_limit()`, the same fix as finding 2:
  `if self.is_closed_short() or (self.least_accepted() <= shipped < self.quantity): return shipped`.
  A better option is to share one `met_short` helper between the two sides.
- `apps/sales/views.py:692` filter `freight_charge__isnull`: since 0108 this reads "ever charged" rather than
  "charged now". With `=false` it lists a delivery that was taken back and charged again once per charge. No screen
  uses it any more (the bill picker reads `unbilled-freight`). Either drop it, or add `.distinct()` and filter
  through `apps.purchasing.freight.standing`.

## Seen, not fixed
- rule | apps/purchasing/models.py | A draft order's vendor changed after its lines were saved: each line keeps the
  old vendor's stamped receiving tolerance (probe VendorChangedOnADraft: 2% from the first vendor, most receivable
  10,200).
- rule | apps/purchasing/models.py | Order 2 cancelled while its draft receipt B sits on a truck weighed for two
  orders. B can neither post ("cancelled; confirm it"), be deleted, nor leave the truck ("post this receipt as it
  stands"), so it is stuck (probe OneOfTheTruckOnACancelledOrder).
- minor | apps/purchasing/models.py:7127 | The scorecard's open-line test copies `least_accepted()` and reads only the
  line's stamped percent. A line whose tolerance comes from the master, or that takes no tolerance, can read open
  on the scorecard while the order reads it met.
- minor | apps/sales/views.py:692 | See "Left": `freight_charge__isnull=false` repeats a delivery that was charged
  twice.
- minor | frontend/src/modules/purchasing/BillForm.tsx | The screen's Debit note debits the whole bill only. A
  partial debit of a freight bill that names deliveries can be made only over the API (`debit_note` with
  `quantities` and `take_back`).
