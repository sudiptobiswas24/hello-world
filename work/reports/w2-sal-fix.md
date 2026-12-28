# w2-sal: review fixes

Worktree /home/user/work/w2-sal (detached, from a75aeb40 plus the w2-sal parts 1-3). Figures:
/home/user/work/calc_w2-sal/review_fix.py (plain Python, refusals first). The reviewer's probe
(/home/user/work/calc_review_w2-sal/probe_w2sal.py), run in this worktree before any fix, failed its
14 checks A, B, C, D, E, F, G, J, K, P, T, Z (10 passed), which confirmed every finding below before
any code changed. Each fix keeps the probe's numbers in a regression test. I proved each test by putting
the pre-fix source back and running it; the failing line is quoted.

## Commits (subjects start "w2 review:")

| Commit | Findings | What is true now |
|---|---|---|
| c6e8c15e | freight.py (A, P) | On 'paid' terms the freight line is asked for only where the invoice bills goods sent (not a price-clause variation) and the order (the order the invoice names, or one its lines name) has had no freight billed yet, net of notes. Freight credited back in full is asked for again. |
| 700441c8 | tenders.py (C, D), tenders_api.py (E) | A rate contract restates the bid rate per stocking unit (120.00 a dozen becomes 10.00 an each). A rate that two places cannot hold exactly (100.00 a dozen, 8.3333 an each) is refused in words. Cancelling an order made from a tender frees the tender (reopen_what_it_closed). Taking back asks for sales.delete_salesorder or sales.delete_pricelist; the screen splits the button by permission. |
| fe75d931 | brokers.py (B, T, J, G, F) | Per-unit commission is counted in the stocking unit. Mixed kinds of unit are refused. Commission accrues on any invoice whose goods lines bill a brokered order's lines (the take-back reads the same lines), and one invoice billing two brokered orders is refused. When more is taken back than accrued, the bill becomes a recovery: Dr broker payable / Cr brokerage accrued. A bill dated before a standing bill of the same year is refused. Broker terms are fixed once the order is confirmed. Typing a basis or rate needs sales.change_brokerscheme, and the order screen shows a rep the scheme's rate as read-only. Migration 0109: constraint swap and help text on brokerbill. |
| e3600499 | models.py (Z) | A credit note raised as goods come back names its return (Invoice.settles_return). Delivery.is_credited() reads those notes. A posted note refuses a replacement. A draft refuses it with "post it, or delete it to replace the goods instead". With no note, the goods are replaced. The API's `credited` reads is_credited. Migration 0110: AddField settles_return on invoice, AlterField help text on delivery.credited. No data moves. |
| f1e7d5fd | artwork.py (W, part) | When a customer's bag has no standing artwork, a retired one closes the gate ("was retired ... record the artwork it prints now and have the customer approve it"). Before, it opened it. |

## Each finding

1. **freight.py, paid terms (A, P): right, fixed (c6e8c15e).** Test A: invoice 1 = 2,000 + 1,200 + 168 =
   3,360.00, then invoice 2 = 2,100.00 posts, and freight revenue holds 1,200.00 once. Test P:
   bill_variation drafts 264.00 (277.20 with tax), which posts. Tests:
   tests_freight.PaidFreightBilledOnceForTheOrderTests, tests_price_variation.PaidFreightOrderVariedTests.
   Without the fix: "This invoice is on 'paid' freight terms ... Add the freight line."
2. **brokers.py, per-unit in the line's unit (B): right, fixed (fe75d931).** 10 dozen + 30 each = 150
   sacks gives 22.50; 10 bales of 500 gives 5,000 sacks and 750.00. Lines in two kinds of unit (each and
   kg) are refused. Without the fix: "(Decimal('40.0000'), Decimal('6.00')) != (Decimal('150.0000'),
   Decimal('22.50'))" and "(Decimal('10.0000'), Decimal('1.50')) != (Decimal('5000.0000'),
   Decimal('750.00'))".
3. **tenders.py, rate contract ignores the uom (C): right, fixed (700441c8).** 120.00 a dozen gives 10.00 an
   each, so 12 each cost 120.00. Without the fix: "Decimal('120.00') != Decimal('10.00')".
4. **tenders.py, a cancelled order strands the tender (D): right, fixed (700441c8).** After cancel the
   tender reads "still won", makes a new order (900.00), takes that back, and has its result undone.
   Without the fix: "'TN-2026-00001 is still won' not found in ''".
5. **tenders_api.py, take back widens a permission (E): right, fixed (700441c8).** As a rep (setup_roles):
   DELETE on the price list returns 403, and take back now also returns 403 ("you may not delete price
   lists"). The manager's take back returns 200. Without the fix: "200 != 403". In the browser test the
   rep sees the rate contract and is offered no button to take it back.
6. **models.py, credited set on drafts (Z): right, fixed (e3600499).** 20 shipped and invoiced, taken back
   damaged with post_notes=False, draft deleted: the replacement is drafted for 20. Without the fix:
   "ValidationError: ['RET-2026-00001 was credited; what is credited is not sent again.']". The flag
   `credited` stays for returns credited before notes named their return (migration 0103 set those),
   so older data reads the same.
7. **brokers.py, accrued never clears (J): right, fixed (fe75d931).** 3 x 833.33 = 2,499.99 accrues 50.00,
   billed 50.00. The note for 1 of the 3 takes back 16.67. The bill on 31 Mar is now a recovery of
   -16.67: accrued 0.00, payable 33.33 (credit) of the 50.00 billed. Voided, it puts back accrued 16.67
   and payable 50.00. A bill of nothing is refused. Without the fix: "is owed -16.67 (more taken back
   than accrued)".
8. **brokers.py, back-dated bill dodges the threshold (G): right, fixed (fe75d931).** The bill dated 15 June
   after the 20 June bill is refused. The same accrual billed on 20 June deducts 2% of 24,000 = 480.00
   (base 24,000.00, catching up the 19,000). Without the fix: "ValidationError not raised". I chose
   refusal over counting later bills: the void already refuses voiding before a later bill, and a later
   bill's deduction was worked on the year as it stood, so counting it backwards would deduct twice.
9. **brokers.py, hand invoice accrues nothing (T): right, fixed (fe75d931).** An invoice with no
   sales_order whose line bills the brokered order's line (100 at 10.00) accrues 20.00. A note for 50
   of it takes back -10.00. The "terms fixed" check now also sees invoices whose lines name the order.
   Without the fix: ERROR, no BrokerCommission row.
10. **brokers.py, a rep types any commission onto a confirmed order (F): right, fixed (fe75d931).** As
    rita: PATCH on a confirmed order's broker terms returns 403. On a draft she may pick a scheme, and a
    typed rate that is not the scheme's returns 403 ("pick one. You may not type a basis or a rate of
    your own."). The sales manager (sales.change_brokerscheme) may type one. Without the fix: "200 !=
    403" and "ValidationError not raised" (terms changed on a confirmed order). Not done: the order's
    approval policy still counts no commission in margin (see left).
11. **brokers.py, 194H never reaches a challan, 26Q or the close check (K): right, not fixed here.** All
    three readers are purchasing's (TdsChallan.pay, tds_return, tds_deposited in apps/purchasing/tds.py),
    and sales may not import purchasing. Confirmed by probe test_K: tds_return(1 Apr, 30 Jun) lists 0
    rows while TDS payable holds 440.00. The exact change is under Left.
12. **artwork.py, inert gate (W): right. Partly fixed (f1e7d5fd), the rest left.** Retiring an artwork no
    longer opens the gate. Test:
    tests_artwork.ArtworkGateTests.test_a_bag_with_no_artwork_on_record_passes_and_a_retired_one_closes_the_gate.
    Without the fix: "ValidationError not raised". Not fixed (manufacturing's): WorkOrder.release
    still calls nothing, and the register duplicates PrintDesign (see left).

## Checks

- Before each commit: that finding's test modules plus the modules near them. Brokers: tests_brokers,
  tests_screens_api, tests_approvals, tests_billing, tests_freight, tests_partial_returns,
  tests_credit_notes_twice: 213 OK. Returns: tests_return_inspection, tests_partial_returns,
  tests_credit_notes_twice: 50 OK. Artwork: tests_artwork, 10 OK. Tenders: tests_tenders,
  tests_reopen, tests_rate_contracts OK. Freight: tests_freight, tests_price_variation OK.
  `audit_invariants` reported "No invariant findings." and `makemigrations --check` reported "No changes
  detected" before each commit.
- Frontend (tenders, brokers, artwork commits): `npx tsc -b` 0, `npx vitest run` 0, `npm run build` 0.
  Browser tests: tests_browser_sal2.TendersInTheBrowserTests and BrokersInTheBrowserTests OK (run with
  PLAYWRIGHT_CHROMIUM_EXECUTABLE, not skipped). FreightInTheBrowserTests OK.
- At the tip (f1e7d5fd): `apps.sales apps.web.tests` ran 1442 tests, OK, exit 0
  (calc_w2-sal/rf_full_sales.txt). The commits before the tip were checked with the focused modules
  above, not the whole of apps.sales each time.
- The reviewer's probe at the tip (calc_w2-sal/rf_probe_tip.txt): A, B, C, D, E, F, J, P, T and Z
  print PASS. K still prints FAIL ("the April-June 26Q lists the 440.00 -- 0 rows"), which is left to
  purchasing. test_G now errors where its back-dated bill is refused ("BB-2026-00002 is dated 20 Jun
  2026, and its deduction counted the year to then ..."). That refusal is the fix; the probe expected
  the bill to go through and the year to deduct, which the regression test checks on the 20 June bill.
- Not run: PostgreSQL and the Kolkata zone (the brief forbids them). Migrations 0109 and 0110 are schema
  only (no data migration, so no MigrationExecutor test is needed). I read both from the
  makemigrations output files (calc_w2-sal/rf_mig_brokers.txt, rf_mig_z.txt); every operation names
  brokerbill, invoice or delivery as meant.

## Left (outside apps/sales, with the exact change)

- statutory | apps/purchasing/tds.py | 194H deducted on BrokerBill reaches no challan, 26Q or close check. Exact change:
  (a) add a link model in purchasing, `BrokerBillDeposit(challan=FK(TdsChallan, PROTECT, related_name="broker_bills"), broker_bill=OneToOneField("sales.BrokerBill", PROTECT))`,
  since purchasing depends on sales and the dependent side holds the pointer.
  (b) in `TdsChallan.pay`, add to `waiting` the `sales.BrokerBill` rows with section=section,
  bill_date in the month, tds_amount>0, voided_entry null, and no link to a live challan. Total them
  with the TdsDeduction rows, and in make_challan create one BrokerBillDeposit for each.
  (c) in `tds_return`, append `apps.sales.brokers.broker_tds_rows(start, end)` mapped to the same keys
  (deduction None, bill=number, certificate "", challan/paid_on from the link, reverses None). Also add
  a negative row for a bill of an earlier quarter voided in this one, as the deductions do.
  (d) in `tds_deposited`, add the same unlinked broker bills past `deposit_due(bill_date)` to `overdue`.
  Test: probe test_K's 440.00 listed in the April-June return, paid by the 194H June challan, and the
  close held until it is paid.
- rule | apps/manufacturing (WorkOrder.release) | the artwork gate is called by nothing. Exact change:
  in WorkOrder.release, call `apps.sales.artwork.refuse_unapproved_artwork(self.item, customer)`, where
  customer is the customer of the sales order the work order is made for, or None for a stock run.
  Test: a v2 sent and not approved refuses the release; once approved it releases.
- rule | apps/manufacturing/tooling.py | PrintDesign (approved_on, approved_by) and sales.Artwork are two
  registers of one approval. Exact change: give PrintDesign an `artwork = FK("sales.Artwork", null=True,
  PROTECT)` and have its approval read the artwork's latest version, retiring its own approved_on and
  approved_by. Or drop PrintDesign's approval fields in favour of the sales register.
- rule | apps/sales/approvals (order policy) | margin_percent and cost_total count no broker
  commission, so a high commission set by the sales manager on a draft is not a breach. Typed rates
  are now the manager's only, so this is a policy gap, not a permission hole.
- minor | apps/sales/models.py | a return taken back without credit and later credited by hand from
  the invoice names no return, so it reads not credited and a replacement can still be drafted (as
  declared in part 1).
