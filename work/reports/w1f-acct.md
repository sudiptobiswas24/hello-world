# w1f-acct: drive findings, accounting and money

Worktree /home/user/work/w1f-acct, calc folder /home/user/work/calc_w1f-acct.

## Commits (7, tip 3287b3b7, on 42e00fe8)

| Commit | Closes |
|---|---|
| 488a272b drive: acct0 the day book's From and To keep the window typed in | acct0 |
| 08ae35be drive: acct2 O747 the cash flow opens on the books' opening, not on its entries | acct2, O747 (row deleted) |
| 75179578 drive: acct5 a bank rule proposes matching a line the books already carry | acct5 (+ the rules API's method-wrapper name) |
| ab931439 drive: acct6 Match the obvious matches a bounced cheque's deposit and return | acct6 |
| 465c02f6 drive: acct8 a reversal's ledger lines say why they take the entry back | acct8 |
| c90f1526 drive: acct9 the day book workbook and the backwards-window refusals read as the screens do | acct9 (+ management P&L backwards window) |
| 3287b3b7 drive: acct1 acct7 hr0 a held cheque deleted, its dates told apart, and staff paid from Money paid | acct1, acct7, hr0 (money side) |

## Tests that failed without each fix

- acct0: apps.web.tests_browser_money.TheDayBooksWindowTests: `Page URL expected to be 're.compile('from=2026-05-01')' - unexpected value "http://.../app/accounts/day-book"`. Vitest src/modules/accounts/Statement.test.tsx "keeps both of two writes made in one tick": `expected '2026-12-24' to be '2026-11-30'`.
- acct1: AHeldChequeOnScreenTests.test_a_held_cheque_handed_back_is_deleted_from_its_screen: `Timeout ... waiting for get_by_role("button", name="Delete")`.
- acct7: AHeldChequeOnScreenTests.test_the_cheques_two_days_are_told_apart: `waiting for get_by_label("Recorded on", exact=True)` not found.
- hr0: ALeaverPaidFromMoneyPaidTests: `waiting for get_by_label("Paid to")` (Money paid had no way to pay staff). With the fix the test makes the payment on Money paid as the Controller (staff, 2300 Net pay payable, 60,576.92), then pays settlement K on its own screen with it.
- acct2/O747: apps.accounting.tests_annual.AFirstYearOpensOnTheBooksOpeningTests: `Decimal('0.00') != Decimal('45000.00')` (opening cash). Figures in calc_w1f-acct/acct2_cash_flow.py.
- acct5: tests_bank_rules.ARuleForALineTheBooksCarryTests: `KeyError: 'entry'` (the proposal was still 'post').
- acct6: tests_reconciliation.AutoMatchTests.test_a_cheque_deposited_and_returned_in_one_statement_has_both_lines_matched: `Tuples differ: ([], []) != ([1, 2], [])`.
- acct8: tests_cheques.ChequeTests.test_the_returns_ledger_lines_say_it_was_returned_not_paid: `('Payment PAY-2026-00001', ...) != ('Cheque 004512 returned unpaid: Funds insu...', ...)`.
- acct9: tests_annual.AnnualAccountsApiTests: `'attachment; filename="day-book.xlsx"' != '...day-book-2026-04-01-2027-03-31.xlsx"'`; `'The day book starts on 2026-12-20, ...' != '... 20-12-2026 ...'`.

## What was checked
- On the tip: apps.accounting tests_bank_rules, tests_reconciliation, tests_cheques, tests_annual, tests_banking_api, tests_cut_off and apps.web.tests_browser_money, 129 tests OK (twice). The first run of that set, made while audit_invariants and four other agents' suites loaded the machine (load average about 8), failed ALeaverPaidFromMoneyPaidTests once; its output was filtered and the failure line not kept. It passed alone, in the module, in the set again, and with GATE_BROWSER_SLOWDOWN=4. Not reproduced; worth one more look if a gate lane shows it.
- Commits acct5 and acct6 were staged hunk by hunk; git placed already_booked() after post_to rather than before it (the same decorator line is context for both). The committed code is the tested code in another order; the tip was retested as above.
- apps.accounting + apps.assets (fastsettings, --parallel 1), apps.web.tests_browser_money (4 browser tests, fresh build), tsc -b, vitest (25 files, 96 tests).
- audit_invariants: the first run reported "unserialised state change: accounting.BankStatementLine.post_to": inserting already_booked() above post_to had moved post_to's @serialised onto it (mistake 8). Fixed before committing; rerun clean (see below).
- makemigrations --check: no changes.

## Not done
- Driving the flows on the demo plant (load_demo) and reading the cash flow there: not done in this round's budget. The browser tests drive each screen as the Controller on fixtures instead. Expected on the demo for 01-04-2026..24-12-2026: no "Increase in reserves and surplus" of 4,54,22,383.33, no fixed-asset outflow of -2,43,34,583.33, opening cash 45,00,000.00 more than before; worth one look by the integrator.
- hr0's settlement screen (owned by the HR fixer): see "left" below.

## Defects seen and not fixed
1. frontend/src/api/hooks.ts useAct (readAgainAfter before onDone): after a DELETE every active query is read again while the deleted record's page is still mounted, so its record, notes and trail ask for it and get 404s. RecordScreen's Delete (views/RecordScreen.tsx:478) has the same shape. PaymentForm works round it locally (stops reading the record while it goes). Kind: ui/noise; fix once in hooks.ts by removing the deleted path's queries before invalidating.
2. apps/accounting/bank_rules.py accept(), "record": the payment it creates takes Payment.save's default counterpart (trade receivables/payables), so a rule for a member of staff (or any party paid against another account) books to the wrong control account. Kind: books.
3. apps/hr/bank_file.py SalaryFile mark_paid needs payments against net pay payable: Money paid can make one per person now, but a pay run's whole net (November unpaid_net 5,35,322.00 in the demo) has no screen that makes the payments in one go. Kind: dead-end (HR).
4. frontend/src/forms/PartyPicker.tsx: PartyRole is typed customer | vendor only; PaymentForm uses RecordPicker directly for staff. Kind: shape.

## Left for other owners (exact changes)
- hr0, settlement screen (HR fixer; frontend/src/modules/payroll/SettlementForm.tsx, apps/hr/settlement_api.py):
  1. Expose on the settlement's serializer the employee's party id (`employee_party`) and the company's net pay payable account id (`net_pay_account`).
  2. Narrow the Pay action's PAYMENT picker to what pay() accepts: `/api/accounting/payments/?direction=disbursement&posted=true&party=<employee_party>&counterpart_account=<net_pay_account>` (counterpart_account is a payments filter as of 3287b3b7).
  3. Offer "Make the payment" from the settlement, a link to `/purchasing/payments/new?employee=<employee_party>&counterpart_account=<net_pay_account>&amount=<net>`: Money paid opens on "One of the staff" with the employee, Settles and Amount filled.
  4. pay()'s refusal shows as a toast only; show it beside "Paid by".
- frontend/src/api/hooks.ts (shared): after a DELETE, drop the deleted path's queries before readAgainAfter, so RecordScreen's Delete stops asking for what it deleted (PaymentForm works round it locally).

# Review round (review: commits)

## Commits
- 3a819b3f review: acct6 — Match the obvious offers a payment the bank never showed only for the pair of lines that shows both its movements.
- b78d9fcc review: hr0 — a payment is booked only against what its maker may settle, and staff are paid against what payroll owes (findings 2 and 3; the server half of finding 4).

## Findings
1. acct6 (apps/accounting/models.py auto_match): RIGHT. Reproduced with the probe's numbers as tests in apps/accounting/tests_reconciliation.py AutoMatchTests:
   - test_two_lines_the_books_never_had_are_not_explained_by_a_receipt_voided_as_keyed_twice (receipt 1,000.00 on 5 Jan voided 6 Jan; -1,000.00 ATM 8 Jan, +1,000.00 NEFT 9 Jan): failed at HEAD "Lists differ: [<BankStatementLine: 08 Jan 2026 ATM WDL -[66 chars].00>] != []"; now nothing matched and close() refuses "2 statement line(s) are still unexplained".
   - test_a_genuine_deposit_is_matched_beside_its_voided_duplicate: failed "Lists differ: [] != [<BankStatementLine: 06 Jan 2026 1000>]".
   - test_the_return_of_a_payment_the_bank_never_showed_is_not_matched_on_its_own, test_a_bounced_pair_whose_deposit_another_receipt_fits_is_left_with_why: failed "Lists differ: [<BankStatementLine: 09 Jan 2026 -1000.00>] != []".
   - test_a_payment_voided_before_the_bank_showed_any_deposit_was_not_sent_back_by_it (same lines, credit first): failed with the void-after-deposit condition removed.
   Fix: a never-shown voided payment is a candidate for neither line alone; _bounced_pairs offers it only with both lines open, return on/after deposit, void on/after deposit; matched only if nothing else fits either line, both in one savepoint, return first, both rows locked in key order (lock_rows; the first try tripped LockOrderViolation). The bounced-in-one-statement test from ab931439 still passes.
   Residual (not fixed, by design): match() by hand still accepts a return line for any voided payment (models.py BankStatementLine.match); a person choosing it is a person's decision. And auto_match still pairs a voided-by-mistake receipt with two unrelated lines when both fall after the void in the right order within 5 days (e.g. voided 6 Jan, +1,000 on 7 Jan, -1,000 on 9 Jan): the reviewer's "both movements" rule accepts that shape.
2. hr0 picker/server (PaymentForm.tsx, Payment API): RIGHT. Tests: apps/accounting/tests_payment_settles.py (as the AP Manager and the Controller, setup_roles), apps/web/tests_browser_money.py test_the_ap_manager_pays_vendors_against_what_they_are_owed_and_is_not_offered_staff.
   Rule (accounting.money.accounts_a_payment_may_settle, one place for picker and server): never income, expense, money or the books' opening account; trade accounts (balance sides' control accounts + company receivable/payable/vendor prepayment/customer deposit/claims recoverable) for anyone; anything else (net pay payable, staff advances, statutory dues) only for whoever holds accounting.post_journalentry. Who pays staff: the Controller (posts the pay run, pays settlements); "One of the staff" is offered only to post_journalentry holders. Asked by PaymentSerializer.validate on create and on a change of party or counterpart; the server's own model-level payments (payroll, bank rules, demo) are not asked.
   Failures at HEAD: picker "400 != 200 ... This list cannot be narrowed by settled_by_payment"; draft moved to 1400 "200 != 400"; browser: AP Manager offered 2300 "expected to have count '0'. Actual value: 1".
   Residual: the Controller can still book Dr Inventory / Cr Bank from Money paid (an asset account accounting cannot tell from staff advances without the inventory module); he can post that journal anyway. A trade account no setting and no posted document names (a company with no default receivable) counts as "anything else": apps.e2e.tests_default_accounts.test_no_default_bank_is_named now gets both refusals, bank_account and counterpart_account (still passes).
3. hr0 empty Settles for staff: RIGHT. Server refuses a payment to one of the staff (employee, neither customer nor vendor) with no counterpart or a trade one; the box reads "Choose what it settles". Tests: test_a_payment_to_one_of_the_staff_says_what_it_settles ("201 != 400" at HEAD) and the browser test test_a_payment_to_staff_left_without_what_it_settles_is_refused_beside_the_box ("expected to have attribute 'Choose what it settles'. Actual value: Net pay payable").
4. SettlementForm Pay picker: RIGHT (PAYMENT at frontend/src/modules/payroll/SettlementForm.tsx:7 has no query), but the file is the HR fixer's. Server half done here: GET payments ?net_pay=true (booked against the company's net pay payable), test test_a_settlements_pay_is_offered_only_payments_against_net_pay_payable. Screen change left (see below). The hr0 commit message's claim that the Pay is offered only net-pay payments was not true; the review commit says what is.

## Checks before the commits
- acct6: apps.accounting + apps.assets 782 tests OK (1887 s); apps.web.tests_load_demo 49 OK; audit_invariants "No invariant findings."; makemigrations --check "No changes detected".
- hr0: see the targeted run below; tsc -b clean; vitest run OK; browser apps.web.tests_browser_money 6 OK after npm run build.

## Left for other owners (exact changes)
- frontend/src/modules/payroll/SettlementForm.tsx (HR fixer): give PAYMENT `query: { direction: "disbursement", unapplied: "true", net_pay: "true" }` (unapplied=true is posted and standing). To narrow to the employee too, RecordScreen action fields need a pick query worked out from the record (frontend/src/views/RecordScreen.tsx FieldDef.pick.query is static): then add `party: <employee's party id>` (the settlement serializer would expose it). Offer "Make the payment" linking to `/purchasing/payments/new?employee=<party>&counterpart_account=<net pay id>&amount=<net>`; only the Controller (post_journalentry) is offered "One of the staff" there now.
- apps/hr (HR fixer), optional: register payroll's accounts as known to accounting if the AP Manager or the Payroll Officer should ever pay staff; today only post_journalentry holders may book against them.
- Money received (frontend/src/modules/sales/ReceiptForm.tsx, mine, not changed): it has no Settles, so a returned salary or a repaid shortfall from one of the staff cannot be recorded from a screen; the API now refuses it empty with "say what it settles" instead of booking it to receivables (before, the bank file or shortfall settlement refused it later). Pre-existing dead-end.
- hr0 checks: apps.accounting + apps.assets 787 OK (1230 s); targeted API/web/roles run (tests_cheques, tests_money_accounts, tests_payment_settles, tests_banking_api, e2e tests_api_lifecycle/tests_default_accounts/tests_plant_month, hr tests_pay_outputs, web tests_checks + tests, core tests_roles) 242 OK; apps.web.tests_browser_money 6 OK; audit_invariants "No invariant findings."; makemigrations --check "No changes detected"; tsc -b and vitest clean.
- Not done this round: driving the changed flows on the demo plant (load_demo) by hand; the browser tests drive them as the Controller and the AP Manager on fixtures. apps.web.tests_load_demo 49 OK with both changes.
