# w1g-acct: round 2, accounting and money

Worktree /home/user/work/w1g-acct, from 2e75a55e. Calc scripts in /home/user/work/calc_w1g-acct.

## Commits

| Commit | Item | What |
|---|---|---|
| ea710042 | acct8 review (reversal descriptions) | `JournalEntry.write_lines_taking_back` is the one place reversed lines are written; the accrual's automatic reversal and a restatement's void negation use it; a test refuses any other code writing `debit=<x>.credit` |
| 5fa174b1 | acct9 review (windows) | `reports.window()` refuses a backwards window in dd-mm-yyyy; trial balance, P&L, costs by centre, annual year and day book, and the account ledger all ask it; the P&L view's check is gone; the Schedule III comparative date refusal reads dd-mm-yyyy |
| f2906294 | hr0 review: Money received Settles box; acct7 review: unique labels | see below |
| afa3aa20 | hr0 review: bank rule 'record' counterpart | see below |
| 4f3e0749 | hr0: settlement Pay money side | test only |

Tip: 4f3e0749. No push.

No docs/RISKS.md "Open defects" row matched any item, so none were deleted.

## Each item

### 1. Reversal lines (accruals.py automatic reversal, restatement.py void negation)
Still true at HEAD: both copied `line.description` unchanged. Fixed by sharing create_reversal's line loop as
`JournalEntry.write_lines_taking_back(entry)`. Guard: `OnePlaceWritesAReversalsLinesTests` scans apps/ (not tests,
not migrations) for `debit\s*=\s*\w+(\.\w+)*\.credit` and allows the one hit inside that method.
Failed without the fix (tests_reversal_lines):
- accrual: `{1: (..., 'Audit fee accrued'), ...} != {1: (..., 'Automatic reversal of JE-1: Audit fee for December (Audit fee accrued)'), ...}`
- restatement: `'... INV-2026-00001: 1000.00 USD at 84.1' != 'FXR-2026-00001 void (FXR-2026-00001 INV-2026-00001: ...)'`
- guard: `3 != 1 : ['apps/accounting/accruals.py:79', 'apps/accounting/models.py:704', 'apps/accounting/restatement.py:504']`

### 2. Window checks
Still true at HEAD: TB refusal in ISO; P&L check in the view only; costs-by-centre answered 200 with zeros. Also found
and fixed in the same shape: the account ledger took a backwards window, and the Schedule III comparative-date refusal
printed ISO dates. Test `tests_annual.AnnualAccountsApiTests.test_every_report_over_a_window_refuses_it_backwards_where_it_is_worked_out`
(as the Controller, through the API, and profit_and_loss/costs_by_centre called directly).
Failed without the fix: `(400, ['The period starts on 2026-12-20, after it ends on 2026-12-01.']) != (400, ['The period starts on 20-12-2026, after it ends on 01-12-2026.'])`.

### 3. Money received Settles box (and 4. PaymentForm labels)
Still true at HEAD: ReceiptForm had no Settles box and no staff option. Fixed in the shared PaymentForm: the words that
differ by direction are in one table (`SIDE`); `withStaff = can("accounting.post_journalentry")` for both directions
(the server's rule, accounting.money.accounts_a_payment_may_settle); 'Received from: A customer / One of the staff',
an Employee picker, and the Settles box (SETTLES / SETTLES_FOR_STAFF, as Money paid's). Empty for staff is refused
by the server beside the box; empty for a customer books the company's receivables, placeholder 'Trade receivables'.
Item 4: the placeholder half was already fixed at HEAD ('Choose what it settles' for staff, refused empty, with a
browser test). The label half was still true: on a saved payment the party now reads 'Paid to' / 'Received from' (it
may be a vendor, customer or staff) and the particulars field 'Their bank account'.
Browser tests (apps/web/tests_browser_money.py, MoneyFromStaffOnScreenTests), failed without the fix:
- Controller records 12,500.00 handed back by K against 2300 (refused empty first, beside the box; then posted;
  entry Dr 1010 12,500.00 / Cr 2300 12,500.00, both under K): `Locator.select_option: Timeout 30000ms exceeded.`
- AR Manager: offered 1100, not 1300, and no 'Received from': `Locator expected to have attribute 'Trade receivables' ... element(s) not found`
- a saved payment to K with particulars: `strict mode violation: get_by_label("Paid to") resolved to 2 elements`

### 5. Bank rule 'record' counterpart
Still true at HEAD. Chose "let the rule carry the counterpart" and tested the refusals too: a party rule's `account`
is now what the money settles (empty: the company's receivable or payable). `refuse_what_a_payment_may_not_settle`
gained `user=None` (what nobody may) and is asked by BankRule._check (re-keyed to `account`) and by accept() with the
accepting person (a rule kept before this, or a party since made staff, is refused in words, not booked). The rule
matches only a payment against what it settles; the proposal says "against <account>". BankRuleForm's hint says it.
No migration: BankRule.account's help_text is unchanged (see left).
Tests: tests_bank_rules.ARuleForOneOfTheStaffTests (Controller over the API; a Bookkeeper given post_payment for the
person who records payments but posts no journal). Figures in item5_bank_rule.py: -60,576.92 and +12,500.00 leave
2300 at 48,076.92 debit, SBI at -28,076.92 with the fixture's keyed 20,000.00, receivables at -20,000.00 (nothing of
Ganesh's).
Failed without the fix: every test, `ValidationError {'account': ['Money from or to a party settles its control account; it names no account of its own.']}`;
with only accept()'s check removed: `200 != 400` (Bookkeeper booked against net pay) and
`(400, {'counterpart_account': ['No payable account...']}) != (400, ['The rule Ganesh records no payment: ...'])`.

### 6. Settlement Pay money side
Confirmed: `GET /api/accounting/payments/?direction=disbursement&unapplied=true&net_pay=true&party=<employee party id>`
answers only posted, standing, unapplied disbursements against the company's net pay account to that party. Only
`net_pay=true` alone was tested; `test_a_settlements_pay_is_offered_the_employees_posted_unapplied_net_pay_disbursements`
now pins the combination (draft, voided, another employee's, an advance, a receipt all left out). Passes at HEAD: no
code change. Found while checking: FullAndFinalSettlement is not a taking field (left), so once a settlement takes a
payment, `unapplied=true` still lists it.

## Checks run
- apps.accounting + apps.assets, items 1+2 tree: 791 tests OK (2084 s).
- apps.accounting + apps.assets, items 3-6 tree: 797 tests OK (1860 s).
- apps.core.tests_exact_json, apps.web.tests (26) OK.
- Browser: tests_browser_money, tests_browser_banking, tests_browser_sales, tests_browser_discount,
  tests_browser_pilot_ui: 37 run, 36 OK; SalesInTheBrowserTests.test_with_two_warehouses_the_store_is_asked_which
  timed out waiting for the item option 'WDG-1' (order form, not touched) while audit_invariants and a suite ran
  beside it at load average 17; passed alone. Reported below.
- audit_invariants: "No invariant findings." on both trees. makemigrations --check: "No changes detected".
- frontend: tsc -b clean; vitest 34 files, 127 tests passed; npm run build before the browser tests.

## Not done
- Driving the flows by hand on the demo plant (load_demo): not done, the machine was at load average 17 with
  another tree's suite; the flows were driven in the browser tests as the Controller and the AR Manager on fixtures.
- BankRule.account help_text still reads "Posting: the account the line goes to." (a change is a migration; another
  fixer works in apps/accounting at the same time).

## Defects seen, not fixed
- rule | apps/hr/apps.py:76 | FullAndFinalSettlement's `payment` is not registered with register_taking_field (Payslip, SalaryAdvance, GratuityPayout, ShortfallSettlement are): a payment a settlement took still lists in Money paid ?unapplied=true and apps/web/checks.py's unapplied disbursements, and is offered to another settlement's Pay (refused there by what_the_payment_settles).
- minor | apps/accounting/serializers.py:247 | PaymentSerializer.get_unallocated counts invoice and bill allocations only: a payment a payslip, settlement or advance took reads "60,576.92 not yet applied" on Money paid's page (settlement.unapplied() knows TAKING_FIELDS; the serializer does not).
- minor | apps/web/tests_browser_sales.py:48 | take_order waited 30 s for the item option 'WDG-1' and timed out in a run beside two loaded processes; passed alone. A test the machine's speed decides.
- minor | apps/accounting/bank_rules.py:55 | BankRule.account help_text describes posting only; a party rule's account is now what it settles.

## Left for others (exact changes)
- HR fixer, frontend/src/modules/payroll/SettlementForm.tsx (+ apps/hr/settlement_api.py, + shared frontend/src/views/RecordScreen.tsx): the Pay action's PAYMENT picker asks `/api/accounting/payments/` with query `{ direction: "disbursement", unapplied: "true", net_pay: "true", party: <the settlement's employee party id> }`, i.e. `GET /api/accounting/payments/?direction=disbursement&unapplied=true&net_pay=true&party=<employee_party>` (pinned by apps/accounting/tests_payment_settles.py test_a_settlements_pay_is_offered_the_employees_posted_unapplied_net_pay_disbursements). The settlement serializer needs `employee_party = serializers.IntegerField(source="employee.party_id", read_only=True)` and RecordScreen pick queries worked out from the record (FieldDef.pick.query is static today). 'Make the payment' link: `/purchasing/payments/new?employee=<employee_party>&counterpart_account=<net pay account id>&amount=<net>`; for one who owes back, Money received takes the same presets now: `/sales/receipts/new?employee=<employee_party>&counterpart_account=<the recoverable account id>&amount=<owed>`. Only post_journalentry holders are offered 'One of the staff' on either screen.
- HR fixer, apps/hr/apps.py:76: add `(FullAndFinalSettlement, "payment")` (from .settlement import FullAndFinalSettlement) to the register_taking_field loop, so a payment a settlement took no longer lists as unapplied and is not offered to another settlement's Pay.
- Integrator, apps/accounting/bank_rules.py:55: BankRule.account help_text to "Posting: the account the line goes to. Money from or to a party: what it settles; blank, what customers or vendors owe or are owed." with its AlterField migration, once no other branch adds an accounting migration.
- Integrator, apps/core audit_invariants (optional): the "one place writes a reversal's lines" scan in apps/accounting/tests_reversal_lines.py could be a check there.
