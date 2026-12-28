# w3-gst: review fixes

Worktree /home/user/work/w3-gst (detached HEAD, as the build left it), from 3d9fd179. Calc:
/home/user/work/calc_w3-gst/review_fix.py (every case below worked in plain Python first, refusals first).
All five findings were right. Each is fixed by its own commit, with a test that fails without the fix.

| # | Commit | Finding | Verdict |
|---|---|---|---|
| F3 | 6171a068 | apps/sales/brokers.py: broker 194H worked at the section's template thresholds (L14 half done) | right, fixed |
| F5 | abd37b0c | apps/gst/reversals.py: s.17(5)(h) heads from the item's sales taxes, not the input tax claimed | right, fixed |
| F4 | d501fcb9 | apps/gst/views.py: cancel-on-portal let the AR Manager cancel an IRN alone | right, fixed |
| F1 | e97ddc93 | apps/gst/reversals.py: drop-shipped free samples left out of s.17(5)(h) | right, fixed |
| F2 | 9a772d32 | apps/purchasing/tds.py: no s.201(1A) interest on brokers' 194H | right, fixed |

## F3: a broker's bill reads the 194H thresholds standing on its day (L14)

Confirmed: with a confirmed 194H row from 1 Apr 2027 (yearly threshold 25,000, the section's template still 20,000),
a 22,000 bill on 10 May 2027 deducted 440.

- `BrokerBill.bill` now passes `thresholds=section.thresholds_on(bill_date)`. `TdsSection.owed()` takes the
  thresholds as a required keyword, so nothing can fall back to the template again.
- The rate row a standing broker's bill was worked at counts as taken (`broker_bills_at_its_thresholds`, registered
  as a threshold use in purchasing/tds.py), so nobody can change its figures while a bill stands on it. Once the bill
  is voided, the row can be corrected.
- `broker_tds_rows` was removed. Nothing has called it since O833 moved the broker's tax into `tds_return`, and
  audit_invariants reported it as an uncalled helper once the stale docstring no longer named it.
- Tests: `apps/purchasing/tests_tds_brokers.py` BrokerTdsAtTheDatedThresholdsTests.
  - 22,000 is under 25,000, so nothing is deducted.
  - A further 5,000 on 20 May takes the year to 27,000, so 540.00 is deducted and the first bill is caught up.
  - A bill before the row reads the old thresholds and deducts 440.00.
  - The row cannot be edited while a bill stands on it.
- Without the fix: `(..., Decimal('22000.00'), Decimal('440'), <TdsRate>) != (..., Decimal('0'), Decimal('0'), ...)`
  and "ValidationError not raised".

## F5: s.17(5)(h) takes back the input tax the purchase claimed, in its heads

Confirmed with the finding's case: the widget bought inter-state, 200 at 4.00 with IGST 18% (144.00), and given
away within the state. The review booked CGST 72 and SGST 72, and 4(B)(1) showed IGST 0.

- The rates now come from the input tax recorded on the latest posted purchase bill that brought the item in on or
  before the delivery's day: its `recorded_taxes`, in their heads, leaving out reverse charge and zero rates. The
  working names that bill in a new `from` entry.
- A purchase that claimed no GST takes nothing back.
- Goods no purchase bill brought in (made here) still take the item's GST taxes, and the working says so.
- Once worked, the rates are kept for the delivery, so a return gives back in the heads the credit was taken in.
- Tests: `apps/gst/tests_samples_credit.py` TakenBackInTheHeadsClaimedTests.
  - The IGST case puts 144.00 in 4(B)(1), and all three input accounts end at 0.
  - 40 back gives IGST 28.80 back.
  - A no-GST purchase takes nothing back.
  - The latest bill on or before the day decides.
  - With no bill, the item's taxes are used.
- Without the fix: `[(1, 's17_5h', 0, 72.00, 72.00)] != [(1, 's17_5h', 144.00, 0, 0)]`.

## F4: an IRN is cancelled through the GSP by two people, as by hand

Confirmed: the AR Manager got 200 on cancel-on-portal and the GST Officer got 403. It now takes the same two steps
as the hand path:

- **The officer cancels on the portal.** `cancel-on-portal` needs `gst.change_einvoice`, the same right as building
  a cancellation by hand. The books follow in the same call only if the caller may also post invoices (a superuser,
  for example).
- **The AR Manager posts the credit note.** Otherwise the e-invoice reads "Cancelled on the portal"
  (`awaiting_books` on the serializer). `follow-cancellation` needs `sales.post_invoice` and `gst.view_einvoice`,
  the same rights as recording a cancellation by hand. It posts the full credit note through
  `portal.follow_einvoice_cancellation`.
  - It locks the record.
  - It is refused before the portal has cancelled the IRN, and refused once the cancellation has been followed.
- **The portal is asked once.** Asking cancel-on-portal again never asks the portal again. It says the books wait
  for whoever posts invoices.
- **The screen.** EInvoiceForm.tsx offers "Cancel the IRN through the GSP" to the officer, then "Post the credit note
  for the cancelled IRN" to whoever posts invoices.
- **Tests.**
  - `apps/gst/tests_gsp.py` test_the_officer_cancels_the_irn_and_whoever_posts_invoices_posts_the_credit_note. It
    replaces the test that encoded the defect.
  - `apps/web/tests_browser_w3gst.py` drives both roles in the browser. The AR Manager is not offered the cancel and
    the officer is not offered the credit note. The credit note is 17,700.00.
- Without the fix: `AssertionError: 200 != 403`.

## F1: a drop-shipped free sample's credit is taken back

Confirmed with the probe: FREE, 10 widgets drop-shipped at 6.00. `free_sample_due` returned zeros and
`review(dry_run=True)` returned [].

- `_free_samples()` now includes drop-ship deliveries.
- A drop-ship delivery is worked from the vendor's receipt it was posted from (`_made_by`, through the delivery's
  reference):
  - Cost: what that receipt booked to cost of sales (`drop_ship_cost()`), less what the vendor's posted returns of
    it took back.
  - Rates: the input tax claimed by the vendor's posted bill for that order line, in its heads.
- Nothing is due until that bill is posted. The next review reads it.
- Tests: `apps/gst/tests_samples_credit.py` DropShippedFreeSampleTests.
  - Unbilled, nothing is due.
  - Billed, CGST/SGST 5.40 each go into January 2026's 4(B)(1), 10.80 is blocked, the input accounts end at 0, and
    a second review takes nothing.
  - From another state with IGST, 10.80 IGST is taken back.
  - 4 of 10 returned on 25 Jan gives 2.16 each back on 31 Jan.
  - A BILLED sample takes nothing back.
- Without the fix: `[] != [(1, 's17_5h', 0, 5.40, 5.40)]`.
- O845 is the cost side of the same sample (sales/samples.py leaves its cost in cost of sales). It is not my file
  and stays open.

## F2: s.201(1A) interest on brokers' 194H

Confirmed with the probe: June's 194H paid on 8 Jul 2026 (due 7 Jul) owes 6.00, and `charges_owed` listed nothing.

- **One working for both.** `_interest_rows` now works a deduction's interest and a broker's bill's
  (`broker_interest_owed`).
  - A broker's tax is deducted as the bill credits the broker, so it is never deducted late.
  - It is deposited late when the live challan that paid it (`broker_bill_paid_by`) paid past the due date.
  - Unpaid past the due date, it is shown running and not bookable.
- **Listing and booking.** `charges_owed` lists standing brokers' bills after the deductions. `book_interest` takes
  either a deduction or a broker's bill.
- **The model.** `TdsCharge.broker_bill` is new (editable=False, set by the system), in migration
  purchasing 0111. It is a schema migration only, with no data step. The check constraint now asks for exactly one
  of deduction or broker_bill on interest.
- **Paying and reversing.**
  - The charge is paid over by `TdsChallan.pay_charges`, like any other charge.
  - A broker's bill cannot be voided while interest booked on it stands. This mirrors the refusal to reverse a
    deduction while its interest stands.
- **API and screens.**
  - `/api/gst/tds-charges/book/` takes `broker_bill`, and is refused when both or neither are named.
  - The serializer lists `broker_bill`.
  - The owed screen's Book opens TdsChargeForm on the broker's bill.
- **Tests.**
  - `apps/purchasing/tests_tds_brokers.py` BrokerTdsInterestTests:
    - Paid on the due day, nothing is owed.
    - It is never deducted late.
    - Unpaid, it shows 6.00 and cannot be booked.
    - The probe books at 6.00 and is paid by a challan.
    - The bill's void is refused while the charge stands and allowed once it is reversed.
    - The AP Manager books it over the API; a Sales Rep is refused.
  - `apps/web/tests_browser_w3gst_brokers.py`: the Controller reads the row with no Book link; the AP Manager books
    it and reverses it, and the row can be booked again.
- Without the fix: `[] != [(1, Decimal('6.00'))]`, and no interest row for the bill.

## Checks run (the gate file was absent at every check)

- Tests (fastsettings, --parallel 1):
  - F3 set: apps.purchasing.tests_tds, tests_tds_brokers, tests_tds_dated, tests_tds_charges, tests_review_purch,
    tests_review_purch_roles; apps.sales.tests_brokers, tests_tds, tests_tcs; apps.hr.tests_statutory_seed,
    tests_salary_tax. 370 OK.
  - F5 set: apps.gst.tests_samples_credit, tests_reversals, tests_review_rcm, tests_advances, tests_setoff,
    tests_itc; apps.sales.tests_samples. 108 OK.
  - F4: apps.gst.tests_gsp and tests_einvoice. 97 OK.
  - F1 and F2 on the full tree: apps.purchasing.tests_tds_charges, tests_tds_brokers, tests_tds, tests_drop_ship;
    apps.gst.tests_samples_credit, tests_reversals, tests_review_rcm; apps.sales.tests_samples, tests_brokers. 268
    OK. (A mistyped label, apps.gst.tests_calendar, reported "module not found", which is not a failure.)
- Browser, after `npm run build`: ThroughTheGspInTheBrowserTests, tests_browser_w3gst_brokers,
  tests_browser_w3gst_samples, tests_browser_w3gst_tds. 10 OK.
- Frontend: `npx tsc -b` clean; vitest 44 files and 172 tests passed.
- screenkeys: 865 writes, 0 refused.
- audit_invariants: "No invariant findings." on the F3+F5+F4 tree and again on the full tree.
- makemigrations --check: "No changes detected".
- The proofs reversed each fix's source change and re-ran the new tests; the failures are quoted above.

## Left

- merge | apps/purchasing/migrations/0111_tds_charge_on_a_broker_bill.py | If another builder adds a purchasing 0111,
  merging needs a renumber or a merge migration. It depends on accounting 0053, purchasing 0110 and sales 0110.
- merge | apps/sales/brokers.py | Outside my listed files, but the finding named it. Changed: the `section.owed(...)`
  call in `BrokerBill.bill`, the module docstring's paragraph on what was still to come, and the removal of
  `broker_tds_rows`. The trade builder's edits were at lines ~125-260.
- books | apps/sales/samples.py | O845, the drop-shipped sample's cost left in cost of sales, stays open for its owner.
  The credit side is fixed here (F1).
- statutory | apps/gst/reversals.py | For stock bought from several purchases at different heads or rates, the latest
  bill on or before the delivery's day decides the rates. Goods made here take the item's GST taxes, not the inputs'
  credit. Which measure should s.17(5)(h) use for mixed and manufactured stock? | question for the tax adviser
- statutory | apps/gst/reversals.py | A drop-shipped sample billed by the vendor in part, or at a quantity other than
  shipped, is reversed at the bill line's rates on the receipt's full cost. Should the reversal follow the bill's
  quantity instead? | question for the tax adviser
- statutory | apps/purchasing/tds.py broker_interest_owed | Interest on a broker's 194H runs from the broker bill's
  day, taken as the day the sum is credited. Under the s.194H Explanation, a credit to a "brokerage payable" account
  as each invoice accrues the commission may count as the credit. If so, deducting at the bill is late from the
  invoice's day, and late-deduction interest would run from there. | question for the tax adviser
