# w3-trade, part 3: the wave 2 register rows of sales and purchasing

Worktree /home/user/work/w3-trade, made at ce0df551. Parts 1 and 2 (L20, O853, L37) are the first three commits
after it. Calc folder /home/user/work/calc_w3-trade; the scenario table for this part is
calc_w3-trade/p3_scenarios.py (refusals listed first in each section; every expected number in the tests below was
read from its printout).

The builders of part 3 before me were stopped twice by usage limits, the second time at about 03:25 UTC on
27 December, with one fix committed (O834) and the rest written but uncommitted (one commit staged, the rest in the
working tree). I finished their work rather than starting again: I re-ran every test myself, found and corrected two
wrong consignment tests and one browser test that still encoded the O839 defect, split the work into one commit per
register id or per pair of ids sharing a file, and verified each commit on its own (below). Nothing is pushed.

## Commits

Part 3's commits, oldest first (O834, 59085878, was committed by the previous builder before the stop; part 1 and 2 commits are c969597e, 593c4894 and d002130c):

| Commit | Subject |
|---|---|
| 42511756 | w3: the pending reports replay their day, read each line's figures once and write quantities at their places (O829, O837, O838, O839) |
| 04fed0b9 | w3: a draft moved to another vendor takes that vendor's tolerance, and an order is not cancelled out from under a split truck (O826, O827) |
| 209e620c | w3: a purchase order keeps the exchange rate it was confirmed at, and the scorecard reads it (O825) |
| 5fecf59e | w3: a consignment draw made in error is put back on consignment in the vendor's bay (O828) |
| 9fd496d2 | w3: the reorder row shows on hand, so its figures add up to the projection (O830) |
| c65c1f46 | w3: freight the customer pays is not carried on the transporter's bill, and part of a freight bill is debited on the screen (O831, O832) |
| 6d3bf1fa | w3: a drop-shipped sample's cost goes to samples, and comes back with the goods (O845) |
| a9e194f2 | w3: a return credited by hand is not replaced too, and returned goods wait only in an inspection bay (O836, O851) |
| 44c8ca57 | w3: the deliveries list drops the ever-charged freight filter (O835) |
| 53dc1efa | w3: a reprinted tax invoice draws the logo it was issued under, and a free sample's challan says the goods go free (O841, O849) |
| f0d9b8d1 | w3: a quotation accepted past one of two approval stages leaves its order a draft for the next stage (O842) |
| 13028023 | w3: a sales debit note accrues brokerage on the raise, and a note on it takes that back (O844) |
| ce0c695a | w3: a tender's confirmed order is not offered a take-back the server refuses (O850) |
| edd91a35 | w3: a rate contract in no currency clashes with one in any currency over the same item (O852) |
| 1f3fbaf4 | w3: a draft order's lines choose on screen how each bills and ships (O840) |

Each commit removes the register rows it names from docs/RISKS.md, in the same commit.

## What changed, and how to use it

### Purchasing

- **O826, a draft moved to another vendor.** Change the vendor of a draft order (screen or API): each line whose
  receiving tolerance is the one the old vendor's terms gave takes the new vendor's (`tolerance_for`). A tolerance
  typed on the line, differing from the old vendor's, stays. 10,000 kg moved from a 2% vendor to a 0.5% one is
  receivable to 10,050, not 10,200.
- **O827, one truck for two orders.** Cancelling an order whose draft receipt shares a weighed truck with another
  order's receipt is refused, in words that say what to do: once the other receipt has posted, post this one as it
  stands and return what did not come, then cancel; before that, take it off the truck or delete it first.
- **O825, the order keeps its rate.** `PurchaseOrder.exchange_rate` (8 places, set by the system, read back by the
  API) is written by `confirm()`: 1 in the base currency, else the currency's rate on the order date as the table
  stands at confirmation. The vendor scorecard reads it before the rate table, so correcting a past day's rate no
  longer re-values past scorecards. Migration 0112 gives orders confirmed before it the rate the table gives their
  day now (the figure every reader was already taking); drafts and cancelled orders stay blank.
- **O828, a consignment draw put back.** Purchasing > Draw consignment now lists "Drawn, and still ours to put back":
  each draw's order, date, item, the bay it came from, what was drawn and what is still ours. Put back asks a
  quantity (empty: all still ours) and a day. The draw's receipt is returned (the goods leave our warehouse at
  `cost_of_removing()`, any difference to price variance; the return's debit note takes the bill back for them), and
  the vendor's bay takes the goods back off the books, at nothing, as the draw took them off. Part can go back, and
  the rest later. The day is `correction_date()`'s (not before the draw, not in the future).
  - API: `GET /api/purchasing/purchasing-reports/consignment-draws/`, `POST .../put-back-on-consignment/`
    `{"order", "quantity", "on_date"}`; both need `purchasing.post_bill`, as the draw does (AP Manager, yes;
    Purchasing Clerk, 403).
  - The order keeps the bay it drew from (`PurchaseOrder.drawn_from`, set by the draw alone); migration 0113 finds it
    for earlier draws from the issue that took their goods off a bay of the vendor's at nothing.
  - Lock order: the bay's position is held with the return's own shelves in one `lock_positions` call
    (`GoodsReceipt.create_return(also_holding=...)`).
- **O830, the reorder row.** The reorder screen and the night's requisition note show On hand as `on_hand_at()`, the
  figure `projected()` starts from (`ReorderRule.on_hand()`, nothing on a shelf nobody picks from), so On hand + On
  order + Requisitioned - Committed is the Projected shown. With 150 on hand and 140 reserved: 150 + 0 + 0 - 140 = 10.
- **O832, freight the customer pays.** A delivery whose sales order is ex works or to pay is no longer listed in the
  freight bill's picker (`unbilled_freight`), and carrying it is refused in words: the customer pays the
  transporter. Both ask `apps.sales.freight.borne_by_the_plant` (one list, `CUSTOMER_PAYS_THE_TRANSPORTER`).
- **O831, part of a freight bill debited on the screen.** A posted bill (not a prepayment) offers **Debit part** to
  whoever may post and change bills: it drafts a debit note of all that is left and opens it. Cut its lines to what
  goes back; on a freight bill, name the deliveries it takes back in "Deliveries taken back"; then Post. The API
  takes `{"draft": true}` on `debit_note`. The old **Debit note** button still debits the whole and posts at once.

### Sales

- **O845, a drop-shipped sample.** The vendor's receipt that raises and posts the drop-ship delivery passes what it
  booked to cost of sales for the goods; a sample's cost then moves to samples (Dr Samples / Cr Cost of sales) as an
  ordinary sample's does. A return to the vendor gives each sales delivery's return its share of the cost (each part
  at the line's frozen unit cost, the last part what is left, so the parts add to the paisa), and the sample's
  return moves it back.
- **O836, a return credited by hand.** The invoice's Credit note action (API `credit_note`) takes `settles_return`:
  the customer return the goods came back on. Such a note may credit only what that return brought back, counting
  notes already naming it, and the return then reads credited and is never replaced. A replacement is refused while
  a credit note naming no return has credited the line by quantity and leaves it billed for less than it would have
  shipped with the replacement; the refusal names the note. A claim (credit by amount) moves no goods and stops
  nothing.
- **O851, where returned goods wait.** A customer return's `into` must be a quarantine bay of the company's own: not
  in transit, out for repair, a vendor's consignment bay or a customer's held bay.
- **O835.** `?freight_charge__isnull=` on the deliveries list is gone (it meant "ever charged"); asked for, it is
  refused in words. No screen used it.
- **O841, the logo on a reprint.** A tax invoice keeps the logo it was issued under in its frozen particulars (None
  when issued without one) and a reprint draws that one. Invoices issued before this keep printing the current logo,
  as they always did.
- **O849, a free sample's challan.** The delivery challan of a free sample says "Sent: Free sample: no consideration"
  in its details, and a block: goods sent free of cost as samples, not for sale, no tax invoice, not a supply, moved
  under rule 55(1)(c) of the CGST Rules, 2017. The wording is the tax adviser's to confirm (left).
- **O842, a quotation needing two approval stages.** Accepting a quotation whose order still awaits an approval stage
  leaves the order a draft beside the accepted quotation; the next stage's role approves it, then it is confirmed.
  Before, the whole acceptance was refused and no later stage ever had an order to approve.
- **O844, brokerage on a debit note.** A sales debit note on an order paying a percentage brokerage accrues it on
  the raise (10,000.00 at 2%: 200.00); a credit note on that debit note takes it back. A per-unit broker earns
  nothing on a debit note (no goods).
- **O850.** The tender screen offers "Take back the order" only while that order is a draft, as the server allows;
  the tender reads back `sales_order_status`.
- **O852.** A rate contract in no currency (as `Tender.make_rate_contract` makes one) clashes with one in any
  currency carrying the same item over overlapping windows; EUR beside INR is still allowed.
- **O840, line terms on the order screen.** A draft order shows "How each line bills and ships": for each goods line
  a Bills choice (as the order does, as ordered, as delivered) and a Ships choice (in parts, complete), saved through
  the line's own endpoint, whose refusals stand. Offered to whoever may change the order; Warehouse Staff read the
  terms with nothing to choose; a confirmed order offers no choice.

## Rows decided by the owner (left open, as worded)

- **O824 (blanket agreement and receiving tolerance).** Recommendation: yes, the agreement should absorb what its
  call-offs actually received. The agreement is a volume committed at a price; 0.5% over on each call-off is goods
  received and billed at the agreement's price, and 100.5 MT drawn on a 100 MT agreement is 0.5 MT the vendor never
  agreed to supply at that price. Make `volume_called_off` count `max(quantity, received)` per call-off, and cap a
  call-off line's `most_receivable` at what the agreement has left, read under the agreement's lock when the receipt
  posts. That is a lock-order change (the agreement's row before the receipt's shelves) and wants a `race()` test on
  PostgreSQL. Until the owner decides, the agreement counts what was ordered.
- **O843 (broker commission against the margin floor).** Recommendation: yes, count it. The floor exists to stop an
  order that does not pay; a broker's commission is a cost of that order exactly as freight the plant bears is, and
  it is known at order time (the order keeps its broker, basis and rate). Show gross and net margin, and let the floor
  read the net: `margin_percent` less the order's commission at its kept terms (percent of goods value, or rate x
  quantity). An order at 12% gross paying 10% brokerage would then show 2% net and stop at a 10% floor.

## Not fixed

- **O846 (a registered broker's GST).** Not fixed: the input-tax side belongs to another builder's files. The GST
  ledger is bill-only (`apps/gst/itc.py`: `CreditClaim.bill` is a one-to-one to `purchasing.Bill`, and `credit_of`
  reads bill documents), so GST taken on a broker's bill could reach the books but no GSTR-3B. The change, both
  halves together:
  - sales (this area): `BrokerBill` gains the broker's GST invoice: GSTIN, the place of supply, and the tax by head
    on the commission billed. Commission agents' services (SAC 9961/9962) are taxed at 18%, intra-state 9% + 9%,
    inter-state 18% IGST; the rate should be dated statutory data. Posting adds Dr input tax (by head) and credits
    the broker's payable with the tax as well (the broker is owed it). TDS under 194H stays on the commission alone
    (CBDT Circular 23/2017, GST shown apart), and the void reverses the whole entry. A broker with no GSTIN charges
    none (refused, not guessed). From p3_scenarios.py: 10,000.00 commission intra-state is Dr accrued 10,000.00,
    Dr CGST 900.00, Dr SGST 900.00, Cr TDS 200.00, Cr broker 11,600.00.
  - gst (the GST builder): `CreditClaim` takes a broker bill as its source (a nullable one-to-one `broker_bill` beside
    `bill`, exactly one set), and the ITC readers (`credit_of`, the documents a compile reads, GSTR-2B matching) read
    broker bills as they read purchase bills.
- **O847 (freight on an invoice with goods at two rates).** Left open, as the row asks the tax adviser. The code takes
  the reading the text supports: freight charged by the supplier with the goods is part of a composite supply taxed
  at the principal supply's rate (CGST Act s.8(a), s.15(2)(c)); the principal is the largest goods line by value.
  The alternative is apportioning it by value. p3_scenarios.py: goods of 2,000.00 at 18% and 1,000.00 at 12% with
  3,000.00 of freight: 540.00 at the principal's rate, 480.00 apportioned.

## Tests

### Each test that failed without its fix

The previous builder ran the new tests on ce0df551's successor without the fixes (worktree w3-trade-proof; output
kept as calc_w3-trade/p3_proof.txt): 24 of 26 failed, each for the defect it names. The failure lines are in each
commit message. The consignment put-back tests were not in that run; without the fix they fail at
`from .models import put_back_on_consignment` (ImportError). Two tests that encoded the O839 defect (the money
style, `<v>600.00</v>`) were rewritten to the quantity's own places (mistake 7: the test was wrong, not the code).

### Corrected this session

- `tests_consignment` PutBackOnConsignmentTests: one test made its "order that drew from no bay" with `deliver("10")`,
  which receives 10 kg into the vendor's bay, so the bay read 710, not 700 (my arithmetic check: 1,000 in, 500
  drawn, 200 back = 700; the code was right). It now makes an order that received nothing. The other changed a bay's
  consignment vendor after stock had moved through it, which `Warehouse.save` refuses; it now asserts that refusal
  (the guarantee the put-back relies on) and plants the state past it to exercise the put-back's own refusal.
- `tests_browser_pur2` PendingOrderLinesInTheBrowserTests asserted `<v>600.00</v>` in the workbook (O839's defect).
- `apps/sales/tests_reservations.py` ReorderSeesReservationsTests (two tests) asserted On hand 5 for 30 on the
  shelf with 25 reserved: O830's defect, found by the whole-app sales run at the tip. They now assert On hand
  30, Committed 25, Projected 5 and a row that foots; folded into the O830 commit.

### Each commit verified on its own

Every state was put in a scratch worktree from its prepared tree (no commit made before it passed), and there:
its tests, `makemigrations --check` (no changes) and `audit_invariants` (no findings); for a frontend change also
`npm run build` (which runs `tsc -b`) and `vitest run` (42 files, 170 tests). Counts are what each run printed.

| Commit | Tests run at that state | Result |
|---|---|---|
| O829 O837 O838 O839 | sales tests_pending_orders, purchasing tests_pending_lines, sales tests_tolerance; browser PendingOrderLines and PendingOrders | 37 OK; 3 OK |
| O826 O827 | purchasing tests_receiving_tolerance, tests_weight_claims, tests_lifecycle, tests_blanket | 112 OK |
| O825 | purchasing tests_scorecard_by_value, tests_vendor_performance, tests_imports | 43 OK |
| O828 | purchasing tests_consignment, tests_returns_and_landed, tests_return_to_vendor_dated_and_batched, browser DrawConsignmentInTheBrowserTests | 175 OK; build, vitest OK |
| O830 | purchasing tests_reorder, tests_reorder_nightly | 43 OK |
| O831 O832 | purchasing tests_freight, sales tests_freight, browser FreightBillInTheBrowserTests | 42 OK; build, vitest OK |
| O845 | purchasing tests_drop_ship, sales tests_samples | 35 OK |
| O836 O851 | sales tests_return_inspection, tests_returns, tests_credit_notes_twice, tests_credit_after_settlement | 43 OK |
| O835 | sales tests_freight, web tests (the list fields every view declares) | 46 OK |
| O841 O849 | sales tests_documents, tests_samples | 68 OK |
| O842 | sales tests_approvals, tests_lifecycle, tests_reopen, tests_audit_fixes, core tests_approval_stages | 159 OK |
| O844 | sales tests_brokers | 26 OK |
| O850 | sales tests_tenders, browser TendersInTheBrowserTests and ATendersConfirmedOrderInTheBrowserTests | 22 OK; build OK; vitest OK on the second run (see left) |
| O852 | sales tests_rate_contracts, tests_tenders | 41 OK |
| O840 | browser tests_browser_sal (all 7) | 7 OK; build, vitest OK |

### At the tip

Run in the main worktree on the final tree (the code of 1f3fbaf4):

- `apps.purchasing` whole: 1795 tests, OK.
- `apps.sales` whole: 1481 tests, 2 failures, both in `tests_reservations` ReorderSeesReservationsTests and both
  asserting O830's defect (On hand 5 for 30 on the shelf with 25 reserved; worked by hand in
  calc_w3-trade/o830_reservations.py: 30 + 0 + 0 - 25 = 5 = projected, while 5 + 0 + 0 - 25 = -20). Corrected in
  the O830 commit (9fd496d2); `tests_reservations` with `tests_reorder` and `tests_reorder_nightly` at that commit's
  tree: 82 OK, and `tests_reservations` again at the tip.
- `apps.web.tests_load_demo` (the whole-plant load and its books): 1 OK.
- `apps.web.tests_demo_pur`, `apps.core.tests_rules_hold`, `apps.core.tests_report_endpoints`,
  `apps.planning.tests_inbound`, `apps.planning.tests_base` (the reorder figures' other readers): 80 OK.
- Every browser test touched (pur2, pur3, sal, sal2, receiving): 50 OK on the working tree before it was cut into
  commits, then again per commit as above.
- `screenkeys.py`: 873 writes checked, 0 refused, unread or stale.
- `registercheck.py ce0df551 HEAD`: 0 rows named fixed and still open.
- Not run: `tests_kept_on_the_order_migration` (tagged migration; the brief allows it), and nothing on PostgreSQL
  or under `DJANGO_TIME_ZONE=Asia/Kolkata`.

## Left

Each also in the structured result's `left`.

- rule | apps/purchasing/models.py PurchaseOrderLine.volume_called_off (O824) | decision for the owner, row left
  open: recommendation above (absorb what the call-offs received; a lock-order change with a race() test).
- rule | apps/sales/models.py SalesOrder.margin_percent (O843) | decision for the owner, row left open:
  recommendation above (count the order's broker commission against the floor).
- statutory | apps/sales/brokers.py BrokerBill (O846) | not fixed, row left open: the input-tax half is in
  apps/gst/itc.py (CreditClaim is bill-only), another builder's file; the two-sided change is written above.
- statutory | apps/sales/freight.py principal_line (O847) | freight on an invoice with goods at two rates takes the
  principal line's rate (s.8(a) composite supply), row left open; question for the tax adviser: apportion by value
  instead?
- statutory | apps/sales/documents.py render_delivery_pdf (O849, fixed) | the free sample challan's wording ("Free
  sample: no consideration"; "Goods sent free of cost as samples, not for sale: no consideration is charged and no
  tax invoice is issued. Not a supply; moved under this delivery challan, rule 55(1)(c) of the CGST Rules, 2017.");
  question for the tax adviser: is this the wording wanted, and is rule 55(1)(c) the clause to cite?
- minor | apps/sales/tolerance.py MetWithinItsTolerance (O834) | the shared tolerance rule's natural home is
  apps/accounting/mixins.py (accounting's file, which both trading modules may import): move it there and import it
  from both sides.
- minor | frontend/src/shell/commands.test.ts "the palette's New entry" | timed out at vitest's 5000 ms once on the
  loaded machine (passed on the re-run and on every other run): a test the machine's speed decides.
- migration | apps/purchasing/tests_kept_on_the_order_migration.py | the MigrationExecutor test of 0112 and 0113
  (tagged migration) was not run in this lane, as the brief allows; the gate's migration lane runs it.
