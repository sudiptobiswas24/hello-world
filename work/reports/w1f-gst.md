# w1f-gst: GST drive findings (gst0, gst1, gst2, gst3, gst4, gst5, gst8)

Worktree /home/user/work/w1f-gst, base 42e00fe8. Calc folder /home/user/work/calc_w1f-gst.

## Commits

| Commit | Closes |
|---|---|
| drive: gst3 a month whose 4(C) is below nil is set off, the shortfall paid as tax | gst3 |
| drive: gst0 gst5 GSTR-3B shows every table 4 row and the credit held; the set-off's challan is in 6.1 and the cash ledger | gst0, gst5 |
| drive: gst4 O742 a GSTR-3B is recorded filed in its order and after its month's set-off | gst4, O742 (row deleted) |
| drive: gst1 gst8 gst2 a bill dated in a filed month is posted late from its screen, a draft is deleted, a bill line is found | gst1, gst8, gst2 |

1dc09054 (gst3), 19ea9652 (gst0 gst5), 918201a0 (gst4 O742), 437a9b79 (gst1 gst8 gst2, tip). Not pushed.
scripts/gate/registercheck.py 42e00fe8 HEAD: 0 rows named fixed and still open.

## What each fix is, and the test that failed without it

Every test below was run against a copy of the worktree with the fix's sources put back to what they were
(/home/user/work/calc_w1f-gst/revert_copy, frontend rebuilt there); logs run_revert_api.log and
run_revert_browser.log in the calc folder.

### gst3: December's set-off refused for good (apps/gst/setoff.py)
- A 4(C) below nil under a head no longer refuses. What it is below nil (`taken_back`) adds nothing to the
  credit ledger and is added to the tax payable other than reverse charge, as the portal adds a negative 4(C)
  to 6.1 (rules 37(1), 42(1)(m), 42(2)(a), 43(1)(h): "added to the output tax liability"). It is paid in the
  order of s.49(5)/s.49A/Rule 88A, IGST first, not netted against the head's own credit brought; the rest in
  cash with s.50(1) interest; the return is then not nil for the late fee. Entry: Dr input account by what was
  taken back (the review left it below nil), Cr input by credit used, cash through the cash ledger as before.
- make() asks "set off once the month is over" before working anything out.
- The refusal stays only where 3.1(a)+(b) is below nil (the portal carries that forward).
- Hand working: calc_w1f-gst/setoff_negative_4c.py. Demo December: 0 brought, 4(C) 0/-7,560/-7,560:
  15,120.00 in cash, closing 0. With 1,000/500/500 brought and 900/900 taken back: IGST pays 600 CGST and
  400 SGST, CGST 300, SGST 500, 200 CGST left (netting would have left 200 IGST).
- Failed without: CreditTakenBackBeyondTheLedgerTests x3 `ValidationError: ['2026-11 takes back more credit
  than the ledger holds ...']`; the month-over test `'once the month is over' not found in "['2026-11 takes back
  more credit ..."`; SetOffThroughTheApiTests.test_the_ap_manager_sees_the_shortfall... `400 != 200`.

### gst0: GSTR-3B screen (frontend/src/modules/accounts/GstReturns.tsx, apps/gst/returns.py)
- Table 4 drawn in the portal's order 4(A)(1)..4(D)(2); 4(A)(2) and 4(A)(4) say "Not compiled here" with
  the reason from not_built (4(A)(4) added to NOT_BUILT). Credit held and credit lost (s.16(4)) listed by
  bill (linked where the person may read bills), supplier, date, heads, reason.
- 6.1 row renamed "Net ITC of the month, 4(C)"; 4(C) below nil shown as payable; reverse-charge rows say so.
- Warning: "carry 10,76,220.00 of input credit ... Each is listed under Credit held, with its reason."
- NOT_BUILT no longer claims 6.1's set-off, interest and late fee are not built (setoff.py works them).
- Failed without: tests_itc CreditWaitsForGstr2bTests `'... carry 1,800.00 ...' not found in "... carry
  1800.00 ..."`; browser Gstr3bInTheBrowserTests.test_every_table_4_row... `Locator expected to contain text
  '4(A)(1) Import of goods' ... element(s) not found`.

### gst5: the set-off's challan (apps/gst/reverse_charge.py, apps/gst/setoff.py, returns.py)
- cash_ledger() counts each set-off challan by head (tax+interest+fee deposited and set off at once; a void
  takes both back); cash_ledger_accounts()/ledger_accounts() include set-offs' cash ledger accounts.
- gstr3b()["6.1_working"]["set_off"]: what the standing set-off paid through ITC and in cash, interest, fee,
  CPIN, read from its kept figures (setoff.paid_by). The screen shows it, links the set-off, or says none stands
  (and says nothing for figures kept by a filing recorded before this existed).
- Hand working: calc_w1f-gst/cash_ledger_6_1.py (October 5 days late: 7,242.51 + 8,244.97 = 15,487.48;
  ITC 1,900 CGST, 900 SGST).
- Failed without: SetOffTests.test_its_challan_is_in_the_cash_ledger... `KeyError: 'set_off'`;
  SetOffThroughTheApiTests `Lists differ: [] != ['9000.00']`; CreditTakenBackBeyondTheLedgerTests
  `KeyError: 'taken_back'`; browser `Locator expected to contain text '900.00' ... element(s) not found`.

### gst4 and O742: filing order and the set-off (apps/gst/returns.py, setoff.py, apps.py)
- refuse_filing_out_of_order (filing follow-up, asked first): a return is recorded only once the month before's
  return of the same kind is (s.39(10) GSTR-3B, s.37(4) GSTR-1). The first one recorded may be any month whose
  month before reports no posted document here. The returns' invoice and bill selections are now shared
  querysets (_invoice_queryset, _bill_queryset), so the count is what the returns report.
- refuse_filing_off_the_set_off: once a set-off stands for an earlier month, a GSTR-3B is recorded only with
  its own month's set-off standing (s.39(7)). The first month set off here may still follow its filing.
- O742: the set-off keeps 3.1(d) by head; moved_from_the_set_off compares it where kept.
- tests_filed_month.test_late_has_no_month_to_go_to... filed September then December; its fixture now files
  the months between in order (the test is about the late post, not the order).
- Failed without: FiledInTheirOrderTests x3 `AssertionError: ValidationError not raised`; O742 test
  `AssertionError: '' != "2026-10 is set off from other figures th[149 chars]urn."`.

### gst1, gst8, gst2: the bill screen and the line picker
- BillSerializer: `reported_in` (read only) and `late_into` (a draft's month a late post reports it in, asked as
  posting asks it). BillForm: "Post late, into 2026-12" with a hint under the date, one question, sends late;
  a posted-late bill says "Posted late: reported in GSTR-3B ...".
- BillForm: "Delete draft" for a draft, to whoever may delete bills; the screen is drawn gone (flushSync) before
  the DELETE so neither the record nor its trail is read again into a 404 (the window refocus after the question
  re-read live queries).
- BillLineViewSet: search_fields (bill number, reference, supplier code/name, description, item sku/name, charge
  name), filter_fields, ordering_fields. BillLineSerializer: bill_number, bill_date, vendor_name. Picker label
  "BILL-... · supplier: line", detail with date and tax.
- Failed without: tests_drive BillLineSearchTests `KeyError: 'bill_number'`, LateIntoTests `KeyError:
  'late_into'`; browser BillsInTheBrowserTests: late post `Locator expected to contain text 'Its month's
  GSTR-3B is filed: posted late, it is reported in 2026-12.'`, draft `Locator.click: Timeout 30000ms exceeded`,
  picker `Locator expected to have count '1' Actual value: 8`.

## Runs
- apps.gst at the gst3 commit: 480 tests OK (expected failures=1).
- Tip (before its last fixture change): apps.gst + apps.purchasing + apps.web.tests, 2178 tests, one error:
  tests_gstr2b_imports.test_its_void_is_refused_once_a_filed_return_claimed_it_in_a_later_month recorded
  November with October's import bills unrecorded, which the new order rule refuses. Fixture fixed (October first;
  the claim check asserted directly, since O739's be_date check now answers the void first); that module re-run
  OK (4 tests). apps.purchasing.tests_imports, which records October, passed.
- The gst0/gst5 commit's own state, in a copy: tests_setoff, tests_itc, tests_rcm_working, tests_filed_month,
  tests_reverse_charge, tests_rcm_cash 84 OK; its two browser tests OK. The gst4 state is the tip less the
  purchasing and bill-screen files, which no apps.gst test but tests_drive reads.
- audit_invariants: no findings; makemigrations --check: no changes (at the gst3 commit and at the tip).
- Browser: apps.web.tests_browser_gst_drive 5 OK, and 5 OK again with GATE_BROWSER_SLOWDOWN=4.
- Frontend: tsc -b clean, vitest 25 files / 96 tests passed, npm run build OK.

## What I drove and generated
Each flow was driven in the browser by the tests above, as the role: AP Manager posting late and the
Purchasing Clerk deleting a draft; the GST Officer on the picker, GSTR-3B, cash ledger; the AP Manager on the
set-off working. I did not drive the demo plant (load_demo) in a browser by hand, and generated no PDF or
JSON: none of these fixes changes a document or file (GSTR-1 JSON is untouched).

## Could not do / left for others (files I do not own)
1. gst1 wording: the late refusal names a number the draft does not have ("BILL-2026-00014"): Bill.post takes
   the next DocumentSequence number before month_reported_in refuses. Change: in apps/purchasing/models.py
   Bill.post, ask `self.month_reported_in(late)` (or the record_taxes month check) before the number is
   assigned; or in apps/accounting/mixins.py month_reported_in name an unnumbered document by its party and
   reference ("Loomtech Spares invoice SPAR/2610/031 is dated ...").
2. gst8 wording: apps/purchasing/models.py BillLine.posting_account's refusal ("... has no expense account and
   the company has no default purchase expense account configured.") should say who fixes it and where:
   "Give SP-6205 an expense account on its item, or set Default purchase expense account in Settings >
   Company (Accounts)". The bill-line editor (frontend/src/forms/Lines.tsx) has no expense-account field.
3. gst4 wording: frontend/src/modules/settings/GstReturnFiledForm.tsx builds the heading with
   return_name.toUpperCase() ("GSTR3B 2026-10"); frontend/src/modules/settings/GstReturnsFiled.tsx shows the
   raw "gstr3b". Use the choice label (GSTR-1/GSTR-3B), best sent by GstReturnFiledSerializer
   (apps/accounting/lut_api.py) as `return_label = get_return_name_display()`.
4. The settings filing form now meets two refusals (order, set-off first); their sentences say what to do. No
   form change is needed for them.

## For the tax adviser (statutory points decided by the Act and Rules as read here)
- A negative 4(C) is added to 6.1 tax payable other than reverse charge and paid from credit in the Rule 88A
  order, then cash (rules 37(1), 42, 43; the portal's handling). Not netted head by head against credit brought.
- A month whose only tax payable is that shortfall is not a nil return for the late fee (notifications 76/2018,
  19/2021-CT: "tax payable ... nil").
- Interest on the shortfall paid late is s.50(1) on the cash; s.50(3) interest on credit wrongly availed and
  utilised is still not computed (O743).
- A filing is refused while the month before's return of the same kind is unrecorded (s.39(10), s.37(4)); the
  first recorded may be any month whose month before has no document here.
- Once set-offs are made here, a GSTR-3B is recorded filed only after its own month's set-off (s.39(7)).

## Defects seen and not fixed
- O738 (open): the held total in the warning nets a held debit note's negative figure; unchanged by the new
  wording (apps/gst/itc.py). Seen again: a 10,000 bill with its whole note held reads 0.00 held.
- A 6.1 working kept by a filing recorded before this change carries no taken_back or set_off; the screen shows
  those cells empty and says nothing about the set-off (by design; figures kept are not recomputed).
# w1f-gst: review round

Worktree /home/user/work/w1f-gst, tip 2fee5413 (one commit on 437a9b79). Calc: /home/user/work/calc_w1f-gst/review/.

## Finding 1 (apps/gst/setoff.py, gst4 + working's 3.1-below-nil refusal): right, fixed
Reproduced with the reviewer's probe (copied to calc_w1f-gst/review/probe_gst_review.py): working(2026-11) refused
"take it to the tax adviser", file(2026-11) refused "No set-off stands", file(2026-12) refused by the order rule;
filings end at ['2026-10'].

Fix (commit 2fee5413, "review: gst4 ..."): the cause is working()'s refusal, not gst4's rule. Exempting such months
from gst4 would not have reached December (December cannot be set off after an unset-off November either). Now 3.1 is
cleared at nil under the head and the excess is carried against that head's output tax of the months after
(s.34(2); the portal's negative liability statement). Kept on the set-off as `brought` / `output` / `carried`; next
working opens from `last.carried()` (nil for set-offs made before). Entry debits `output` (cleared), not `liability`;
the carried amount stays in the output account as a debit. Void unchanged (latest only).
Scenario (negative_output.py): Oct 9,000 x3 paid; Nov -9,000 CGST/SGST carried, 3,600 IGST paid; Dec carries
-3,600/-4,500/-4,500, nil, no entry; Jan pays 5,400/4,500/4,500 = 14,400; output accounts nil. Void of Jan puts CGST
back at a 4,500 credit; Dec's void refused while Jan stands; Jan made again pays 14,400.
Failed without the fix:
- apps.gst.tests_setoff.OutputTaxBelowNilIsCarriedTests: ValidationError "2026-11's output tax is negative under a head ..."
- apps.gst.tests_setoff.SetOffThroughTheApiTests.test_the_ap_manager_sets_off_a_month_whose_output_tax_is_below_nil_and_sees_what_it_carries: 400 != 200
- apps.web.tests_browser_gst_drive ...test_a_month_whose_output_tax_is_below_nil_is_worked_and_carries_the_excess:
  "Locator expected to contain text 'Output below nil, carried'" (screen showed Refused + the adviser words)
- frontend/src/modules/gst/setoff.test.ts: brought/carried undefined
Checks: apps.gst 489 tests OK (1 expected failure, as before); apps.web.tests_browser_gst_drive 6 OK; audit_invariants
no findings; makemigrations --check no changes; tsc -b clean; vitest 26 files / 98 tests passed.
Two expected values in my first draft of the test were my arithmetic, not the code (mistake 7): the fee on time
is {cgst: 0, sgst: 0}, not {}; after January's void the CGST output account is a 4,500 credit (-4500.00 debit
minus credit), not a debit. Both worked again by hand before changing the assertion.

## Finding 2 (apps/hr/payroll_views.py PayslipViewSet, no search_fields): right, not mine to fix
Reproduced with calc_w1f-gst/review/probe_payslip_search.py (not committed): 10 slips in run 1, the leaver's in run 2;
GET /api/hr/payslips/?search=P10&page_size=8 -> 200, X-Total-Count 11, runs [1], employees P02..P09; the leaver is
never listed. apps.core.api.Search returns the queryset unchanged when a view has no search_fields
(apps/core/api.py:550). apps/hr and frontend/src/modules/payroll belong to another fixer: change listed in 'left'.

## Left / seen and not fixed
- apps/hr/payroll_views.py:334 PayslipViewSet: add `search_fields = ["employee__employee_number",
  "employee__party__name", "run__number"]`; frontend/src/modules/payroll/ShortfallSettlementForm.tsx:6 SLIP label
  should show the name and the run (`Slip ${id} · ${employee} ${name} · run ${run}`). Test: API as Payroll that
  ?search=<leaver number> finds the slip in a later run; browser test in apps/web/tests_browser_*.py driving
  /app/payroll/owed-back/new as Payroll, typing the leaver's number in Final slip.
- apps/gst/returns.py:711 (6.1_working): `credit_may_set_off` and `payable` are 3.1(a)+(b) as compiled, so a month
  below nil shows -9,000.00 there while the set-off cleared nil and carried it; the set-off panel beside it is right.
  Kind: display. Fix: read the carry from the month's standing set-off (paid_by) and show it, nil below.
- GSTR-3B 3.1(a) itself is compiled below nil for such a month (-9,000.00); the portal takes nil there. Kind:
  statutory display/export. The JSON (if one is built for 3B) would be refused by the portal.
- GstLedgers has no opening negative liability: a plant whose portal held one before the first set-off made here
  overpays it in that first set-off. Kind: opening balance gap (apps/gst/models.py GstLedgers.opening).
