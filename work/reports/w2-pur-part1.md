# w2-pur part 1: O723, O733, O725

Worktree `/home/user/work/w2-pur`, based on a75aeb40. Calc folder `/home/user/work/calc_w2-pur`
(`scenarios.py` holds every expected number, worked apart from the code; refusals first).

A first builder built all three parts and stopped, uncommitted, at a usage limit. A second checked that work
against the brief and CLAUDE.md, proved each fix fails when reverted, and committed it in three commits. The machine
then restarted again. This session picked up the fourth piece: a receipt-screen wording fix found while driving the
demo plant. It tightened that piece's tests, found and fixed a browser-test race that only a loaded machine shows,
committed it, and finished this report. All five commits are listed below; every one was tested in the state it
commits.

## Commits

1. `0968d70e` w2: O723 a posted freight bill's deliveries stand: carry and uncarry refused, the correction a
   debit note
2. `337edaa9` w2: O733 a receiving tolerance either way, the excess within it received and billed; one truck,
   several orders, its net split by invoice weight
3. `0a920073` w2: O725 the vendor scorecard by value, with what quality found and the records behind each figure
   (with the demo, `apps/web/demo_pur.py`)
4. `bde81214` w2: a truck heavier than its invoice reads over it on the receipt, not short by a negative
5. `1fe9a917` w2: a truck's share names the function that splits it

## What was built and how to use it

### O723: a posted freight bill's deliveries stand
- `apps/purchasing/freight.py`: `refuse_changing_a_posted_bill(bill, doing)`. Carry and uncarry both call it after
  locking the delivery, so the bill's lock comes second (the lock order: delivery before bill). A posted bill
  refuses in words and names the correction: a debit note.
- Bill screen (`BillForm.tsx`): the "Deliveries carried" panel offers Add and Remove only on a draft.
- Reverse, edit and delete paths: uncarry is the reverse of carry and is refused on a posted bill as carry is. A
  draft still takes a delivery and gives it back, and deleting a draft frees its deliveries (tested). The correction
  for a posted bill is a debit note. A debit note does not yet free the delivery: see "What is left".

### O733: a receiving tolerance, and one truck carrying several orders
- **Agree a tolerance**: Purchasing > Vendors > Receiving tolerances (`/app/purchasing/receiving-tolerances`).
  - One row per item gives a per cent either way. A row naming a vendor overrides it for that vendor.
  - The Purchase Manager creates, edits and deletes; the Purchasing Clerk reads.
  - API: `/api/purchasing/receiving-tolerances/`.
- **On the order**: each line writes its tolerance down when it is saved, as a term of the order.
  - Precedence: the line's own figure, then the item and vendor row, then the item row, then 0.
  - While the order is a draft, the order screen's "Receiving tolerance" section lets the buyer change a line's
    figure ("Line N tolerance") and shows "Up to" (`most_receivable`). Once confirmed, it is shown, not typed over.
  - Drop-ship, job work, an outside step and a charge are received to their quantity exactly and refuse a
    tolerance in words.
  - A row edited or deleted later does not change lines already ordered.
- **Receiving**:
  - Up to the quantity plus its tolerance is received. The excess within it is billed (the bill takes what came)
    and clears the accrual.
  - Beyond it is refused: "Receiving 10060 of ... would exceed the ordered quantity (10000, and 0.5% over it
    accepted: at most 10050; 0 already received)."
  - Short within the tolerance, the line counts as met (`least_accepted`), and nothing more is awaited.
  - Editing a line's quantity or tolerance below what was received or billed is refused; a changed tolerance
    withdraws an approval as a changed price does.
- **One truck, several orders**: create each order's receipt and choose the same weighbridge slip on each, with
  its invoice or challan weight.
  - Until the first of them posts, the weighbridge net is split by those weights, to the gramme (largest
    remainders, `split_by_weight`).
  - Each receipt keeps its share at posting (`weighed_net_kg`, set by the system).
  - The receipt screen's "Weighed" line reads "(its share of the truck's X kg, split with ... by invoice weight)",
    then the weighbridge against the invoice: "short 20, within the tolerance", "short 36, beyond the tolerance: a
    claim", "over the invoice by 30" or "as invoiced" (`againstTheInvoice` in `tolerance.tsx`, commit 4). The
    allowance there is the item's weight tolerance (0.50% by default), which decides a weight claim; the receiving
    tolerance decides how much may be received against the order.
  - Refusals: a receipt with no invoice weight on a shared truck; more received than the share and its
    allowance; joining, leaving, changing weight or deleting once any receipt of the truck has posted, checked
    under the gate visit's lock.
  - The weight claim and landed cost by weight read the share.
- **Reverse paths**:
  - A return of one receipt of the set (a goods receipt has no void; a full return is its reversal) leaves the
    other receipts' kept shares as they stand.
  - A claim on a receipt returned in full is refused by the existing check.
  - An overrun within tolerance that is sent back clears its accrual.
  - Joining, leaving, changing and deleting share one guard, `GoodsReceipt._keep_the_trucks_split`, which save()
    and delete() both ask.
  - A weighing named by a receipt cannot be replaced (the existing `Weighing.replace` check), so a re-weigh cannot
    leave a posted share behind.
- **Migration 0105**: existing lines get tolerance 0 (their old meaning), then the default is dropped. A receipt
  posted before the change reads its whole net. `tests_receiving_tolerance_migration` (tagged migration) checks
  both. It was **not run**: the brief's lane runs with MIGRATE False, and the brief says it need not be.

### O725: the vendor scorecard by value
- `vendor_performance` (purchasing/models.py) values every quantity at what a unit of its line cost after its
  discount, in base currency, at the order's rate on its day (or the first receipt's rate where none stood then).
  Fill, on time, days late, days to deliver and returns are weighted by that value, so 16 MT and 16,000 kg of the
  same polymer weigh alike.
- New figures:
  - inspections rejected, count and value (and the rate against value delivered);
  - certificates of analysis posted outside specification and not voided, for a batch the vendor's lines brought
    in;
  - weight claims not withdrawn, count and value;
  - price variance, as net price billed over net price ordered, at the bill's rate.
- `GET /api/purchasing/purchasing-reports/vendor-performance-records/?vendor=&start=&end=` returns one vendor's
  figures and the records behind them: lines, receipts and returns, bills over price, inspections, certificates
  and claims.
- Only orders placed with the vendor count (confirmed). A draft has not been sent yet: counted, it read as goods
  ordered and never received, under an order with no number. A cancelled order was already left out.
- Screens: Vendor scorecard (`/app/purchasing/vendor-scorecard`) with the new columns. Each vendor's name opens
  `/app/purchasing/vendor-scorecard/<vendor id>` (the span kept), which shows the figures and one table per kind
  of record, each linking to its document. Readable with `purchasing.view_purchaseorder`.

### Demo
- `apps/web/demo_pur.py`, called from load_demo's weighbridge step ("Copolymer short on the weighbridge") by a
  local import plus a call: two lines inside the step, so nothing at the top of the file can collide with another
  builder's import.
  - PP-RAFFIA is agreed within 0.5%.
  - A Granule House lorry brings two orders of 6,000 and 4,000 kg by challan. The weighbridge nets 10,030 kg
    (26,050 less 16,020), split 6,018 and 4,012 kg; each is within its half per cent (at most 6,030 and 4,020) and
    both are posted. Against their challans the two are 18 and 12 kg over (scenarios.py W9); the first was driven
    and reads "over the invoice by 18".
  - The first order is billed at 6,018 kg x 112 = 6,74,016.00.
  - The scorecard then shows Granule House with 1 certificate outside specification (lot PP-2610-B) and 1 weight
    claim of 8,680.00.
- `apps/web/tests_demo_pur.py` loads the demo and checks all of these figures, including over the API as the
  demo's Purchase Manager.

### Shared files touched (own lines only)
- `frontend/src/app/registry.ts`: the Receiving tolerances screen, and the scorecard's detail route.
- `frontend/src/app/groups.ts`: "receiving-tolerances" added to purchasing's Vendors group (one line; apps/web
  EveryScreenIsInOneGroupTests requires every screen in a group). It is not on the brief's shared list, but it is
  the same kind of file as registry.ts, and the line is purchasing's only.
- `apps/core/management/commands/setup_roles.py`: receivingtolerance view for the Purchasing Clerk, full for the
  Purchase Manager.
- `apps/web/management/commands/load_demo.py`: the two-line call above.
- `apps/web/tests_load_demo.py`: the gate test now expects the demo's second inward lorry (see "What is left").
- New files in apps/web, so nothing collides: `demo_pur.py`, `tests_demo_pur.py`, `tests_browser_receiving.py`.
- `docs/RISKS.md`: rows O723, O733, O725 removed, each in its fixing commit. No L item covers this part (L17
  Weighbridge was struck before).

## Tests

Every run used the brief's form (`PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels>
--settings=fastsettings --exclude-tag migration --parallel 1`). Browser tests ran after `npm run build`, with
`PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium`. Never the whole suite, never PostgreSQL. Logs are in
`calc_w2-pur/resume/`.

**Commit 1 (O723)**, in its own state (`snap-o723`):
- tsc clean, vitest 148 passed, build OK.
- tests_freight, tests_browser_receiving's freight class and apps.web.tests: 36 tests OK.
- audit_invariants: no findings. makemigrations --check: no changes.
- Fails without the fix: with freight.py put back, 3 of the 4 PostedFreightBillStandsTests fail ("ValidationError
  not raised" twice, and "200 != 400" over the API). The fourth checks that a draft still takes a delivery and
  gives it back.

**Commit 2 (O733)**, in its own state (`snap-o733`):
- tsc clean, vitest 148 passed, build OK.
- apps.purchasing, inventory.tests_gate, core.tests_roles and core.tests_permissions: 1,791 tests OK.
- tests_browser_receiving (the freight, tolerance and split-truck classes), apps.web.tests and tests_load_demo:
  84 tests OK.
- audit_invariants: no findings. makemigrations --check: no changes.
- Fails without the fix: with the posting limit put back to the quantity, the in-tolerance receipt is refused
  ("Receiving 10040 ... would exceed the ordered quantity"). With the comparison reading the truck's whole net, the
  split truck reads "(9940.000 ...) != (5964.000 ...)".
- One existing assertion changed: tests_two_lines_of_one_order_line expected "Receiving 12.0000 of". The refusal
  now formats the quantity as other refusals do, so it reads "Receiving 12 of". The 12 (6 plus 6) is still checked.

**Commit 3 (O725 and the demo)**:
- tsc clean, vitest 148 passed, build OK.
- apps.purchasing and inventory.tests_gate: 1,725 tests. The one failure was the "Receiving 12 of" wording, fixed
  in commit 2.
- The modules nearest the change: 282 tests OK. These were tests_freight, receiving_tolerance,
  scorecard_by_value, vendor_performance, weight_claims, landed_cost, landed_kept, returns_and_landed, imports,
  review_gate and inventory.tests_gate.
- The demo and core run: 989 tests OK, 16 skipped. It covered tests_two_lines, tests_load_demo,
  audit2_stores_demo, planning.tests_default_receiving, inventory.tests_roles, review_stores2_crawl and urls, the
  e2e untaxed, lines_in_one_save and outputs tests, and apps.core.
  - Its one failure was tests_load_demo's gate test, which now expects the demo's second lorry. The test was
    updated and its class rerun: 4 tests OK.
- Browser runs: tests_browser_receiving all OK; 52 other web tests OK (tests_demo_pur, apps.web.tests,
  tests_browser_purchasing, buying, review_purch and gate, and the Payroll and PlanningAndTheFloor sweeps).
- After the draft-order change: scorecard_by_value, vendor_performance, rfq_from_requisitions,
  core.tests_report_endpoints, web.tests_demo_pur and web.tests_browser_receiving: 60 tests OK.
- audit_invariants: no findings. makemigrations --check: no changes.
- Fails without the fix:
  - With a line's worth put back to one per unit (quantity weighting), test_tonnes_and_kilos_weigh_alike fails
    ((16016.00, 8016.00) != (3040000.00, 2280000.00)).
  - With drafts counted again, test_a_draft_is_not_yet_placed_with_the_vendor fails ((3, 2, 4750000.00, 48.00) !=
    (2, 1, 3040000.00, 75.00)).

**Commit 4 (the receipt's wording)**, in this tree after the restart:
- tsc clean, vitest 151 passed (38 files), build OK.
- tests_browser_receiving: 7 tests OK. That includes the new test_a_truck_heavier_than_its_invoice_reads_over_it,
  and the split truck now checks "short 36, beyond the tolerance: a claim".
- Fails without the fix: with GoodsReceiptForm.tsx put back and rebuilt, the new test fails; the screen read
  "10,030 kg net (typed); invoice 10,000; received 10,030; short -30, within the tolerance".
- **A race found and fixed.** With audit_invariants running beside it (load about 8), the split-truck test failed
  once. Its second receipt's quantity box still read 4000 fifteen seconds after 3976 was typed. The test typed the
  quantity before the invoice weight's save had landed. It now waits for the invoice weight to be read back first;
  the heavier-truck test does the same. After the fix: 7 OK twice with audit_invariants beside it (load 11.8), and
  7 OK at `GATE_BROWSER_SLOWDOWN=4`. A first run under load had also shown 1 failure and 2 errors whose output
  was not kept. The reproduction showed only this race, and no failure has appeared in the five runs since.
- audit_invariants: no findings. makemigrations --check: no changes.

**Commit 5 (a docstring)**: `share_of_the_weighing` named `_apportion` as its split; it is `split_by_weight`.
apps.purchasing: 1,702 tests OK. audit_invariants: no findings. makemigrations --check: no changes.

**Driven on the demo plant in a browser** (a scratch test in the calc folder, never committed:
`calc_w2-pur/snap-final/apps/web/tests_drive_demo_pur.py`, screenshots in `calc_w2-pur/resume/shots/`). It
loaded the demo and drove it as the demo's own people:
- As ravi (Purchase Manager): the Receiving tolerances list shows PP-RAFFIA at 0.50%. The first order's tolerance
  section shows 6,000 ordered, 0.50%, up to 6,030.
- The scorecard, over the demo's span, shows Granule House at 1,30,53,000.00 ordered and 1,03,98,360.00 received,
  in full 79.66% and on time 95.26%. Its detail shows 1 certificate outside specification (COA-2028-00002, MFI 4.1
  against 2.8 to 3.6) and 1 weight claim of 8,680.00 (WCL-2028-00001), each figure with its records.
  - This drive found the draft order counted, as a line with no order number. Fixed in commit 3.
- As sunita (Stores Manager): GRN-2028-00017 reads "6,018 kg net ... its share of the truck's 10,030 kg, split
  with GRN-2028-00018 ... by invoice weight". It read "short -18, within the tolerance"; fixed in commit 4 to
  "over the invoice by 18".
  - She sent the 18 kg over the order back. The line then reads received 6,000, open 0, and billed 6,018, so a debit
    note is due for 18. GRN-2028-00018 reads its 4,012 kg share.
  - No 403 or 404 was seen.

## What is left

Defects seen and not fixed (kind | file | defect):
- rule | apps/purchasing/freight.py | A delivery carried in error on a freight bill that has since posted stays
  charged after the debit note that corrects it. `FreightDelivery.delivery` is one-to-one and uncarry is refused on
  a posted bill (O723), so the delivery is never listed as unbilled again nor carried on the right bill.
  - The change: give `FreightDelivery` a `released_by` foreign key to the debit note and make `delivery` a foreign
    key with `UniqueConstraint(fields=["delivery"], condition=Q(released_by__isnull=True))`.
  - Add release and unrelease on a draft debit note of the carrying bill, sharing `refuse_changing_a_posted_bill`.
  - Have `carry()` and `unbilled_freight()` treat a charge whose debit note has posted as gone.
  - Outside these files: `apps/sales/views.py:692` filters deliveries by `freight_charge__isnull`, which would then
    mean "ever charged". The bill screen's picker uses that filter, so sales would need a "not charged" filter
    that skips released charges.
  - Not built here: it needs that sales change and a design decision on how a debit note names deliveries.
- minor | apps/purchasing/models.py (PurchaseOrderLine.volume_called_off) | A blanket call-off received over its
  quantity, within its tolerance, draws up to the tolerance more than the agreement commits: the agreement counts
  call-off quantities, not what came. Whether an agreement takes the tolerance too is a decision. If it does not:
  volume_called_off returns max(quantity, received), and most_receivable for a call-off line is capped at what the
  agreement has left, taken under the agreement's lock when the receipt posts (a lock-order change).
- minor | apps/purchasing/models.py (_scorecard) | The scorecard values a foreign order at the rate table's rate
  on the order's day (`rate_on`), because a purchase order keeps no rate of its own: a rate corrected later moves
  past scorecards (mistake 4's shape). The change: the order keeps its rate when confirmed.
- minor | apps/sales/models.py and apps/purchasing/models.py | Delivery tolerance (sales) and receiving tolerance
  (purchasing) are two implementations of one rule, not shared (mistake 5). A shared helper in
  accounting/mixins.py needs an owner outside this area.

Not done, or done outside the files owned:
- `tests_receiving_tolerance_migration` (tagged migration, MigrationExecutor in a TransactionTestCase) was written
  and not run, as the brief allows.
- Two shared files changed beyond the brief's list, each only for this work:
  - `frontend/src/app/groups.ts` gained one line, "receiving-tolerances" in purchasing's Vendors group.
  - `apps/web/tests_load_demo.py`'s gate test now expects the demo's second inward lorry and its weighing. If the
    merge keeps another builder's version of the test, keep these expectations: an inward_order gate pass "out"
    twice, and weighings (19450, 9380, 10070) and (26050, 16020, 10030).
- Part 2 of this area was not started; it was not in this brief.
