# w1-acct: review findings on the Accounts area

Worktree /home/user/work/w1-acct, from 085f43fd. Calc: /home/user/work/calc_w1-acct/review_fix.py (every expected
number in the new tests is printed there). All six findings were confirmed by a test that fails without the fix;
none was wrong.

## Commits

| Commit | Finding | Subject |
|---|---|---|
| c3ac9e58 | 1 (assets/models.py:874) | review: O729: a disposal paid into a bank is matched on its statement, and not reinstated once it is |
| 3abcaad1 | 6 (annual.py:191) | review: L30: a money account kept as a liability is cash net of overdrafts in the annual accounts |
| 21d4bb03 | 2 (assets/models.py:941) | review: O729: reinstating a sale asks what the buyer still owes uninvoiced, not invoices netted against other sales |
| aaecbecf | 3 (annual.py:416) | review: L30: the cash flow shows the income tax and interest paid, not the expense |
| bec995da | 4 (annual.py:417) | review: L30: a fixed asset sold for cash is an investing receipt in the cash flow, its gain out of operating |
| ae86a1a8 | 5 (annual.py:55) | review: L30: trade payables split into micro and small enterprises' dues and the others' |

## What each fix does, and the test that failed without it

1. Disposal paid into a bank. `assets.models.disposals_banked()` (every disposal and reinstatement entry) is
   registered with `register_bank_movements` in assets/apps.py, so a statement line is matched to the disposal
   and an unmatched one is listed as unpresented. `reinstate()` asks
   `disposal_entry.refuse_reversing_what_a_statement_shows()` before reversing. audit_invariants
   `bank_movements_unregistered` now also sees a class that reads `.holds_money` itself (FixedAsset did), with
   `MOVES_NO_MONEY_THROUGH_A_BANK` naming Restatement and why; test `TheAuditSeesAnUnregisteredDisposalTests`
   reports FixedAsset when the registration is removed.
   - `DisposalTests.test_a_sale_paid_into_the_bank_is_matched_on_its_statement` (driven through
     `/api/accounting/bank-statements/<id>/match/` as Controller): `AssertionError: 400 != 200 : b'["JE-10 is not
     money moved through 1200 - Bank by hand or by a challan or a claim: ..."]'`
   - `DisposalTests.test_an_unmatched_sale_is_unpresented_and_reinstating_a_matched_one_is_refused`:
     `Tuples differ: (16000, 16000) != (16000, 0)` unregistered; `ValidationError not raised` with only the
     reinstate check removed.
2. Reinstate while invoiced. `_refuse_while_invoiced` now reads the buyer's balance on the proceeds account and
   refuses unless at least this sale's proceeds are still uninvoiced there.
   - `DisposalTests.test_an_older_invoiced_sale_does_not_hide_this_ones_invoice` (the reviewer's B/A scenario):
     `AssertionError: ValidationError not raised`.
3. Taxes and interest paid. `annual._accounts_settling()` finds from the ledger the working-capital accounts that
   hold only what tax (or interest) owes: those sharing posted entries with the expense (transitively) whose
   every entry holds nothing but those accounts, the expense and cash. Their change leaves working capital and
   goes into taxes paid / interest paid. tests_annual `test_the_working_capital_lines` encoded the defect
   (income_taxes_paid -35,000, provision +15,000); rewritten with the reason (20,000 paid, 0 last year).
   - `CashFlowTests.test_the_working_capital_lines`: income_taxes_paid -35000.00 and a short_term_provisions line.
   - `CashFlowTests.test_interest_paid_is_what_was_paid_and_the_accrual_is_not_working_capital`:
     `(-58000.00, -108000.00, ...) != (-18000, -68000, 140000, 58000)`.
   - `test_an_account_that_takes_more_than_interest_stays_working_capital` guards the pruning (a payable a
     vendor's interest is booked to stays working capital).
4. Disposals in the cash flow. `annual._disposals()`: an entry dated in the year whose fixed-asset lines net to a
   credit, with a non-depreciation gain or loss, and whose other lines are cash only; or the reversal of one
   (reinstatement, whichever year the sale was). Gain/loss is the operating adjustment `fixed_asset_disposals`;
   its cash is the investing line `fixed_asset_proceeds`; the purchase line is the rest.
   - `ADisposalInTheCashFlowTests.test_the_gain_is_out_of_operating_and_the_proceeds_are_investing`:
     `KeyError: 'fixed_asset_disposals'`.
   - `...test_through_the_api_as_the_controller`: `[(..., '-90000.00')] != [(..., '-100000.00'), (..., '16000.00')]`.
   - assets `DisposalTests.test_the_cash_flow_shows_the_sale_as_received_and_takes_its_gain_out_of_operating`
     (a real `dispose(paid_into=bank)`).
5. MSME trade payables. `annual._micro_and_small_dues()` reads, per account under trade payables (others), what
   parties whose PartyTaxProfile.msme_category is micro or small are owed; the balance sheet and the cash flow's
   working capital split it to `trade_payables_msme`. A medium enterprise stays among the others.
   - `MicroAndSmallEnterprisesDuesTests.test_the_balance_sheet_shows_them_apart`: `StopIteration` (no heading).
   - `...test_the_cash_flow_shows_the_change_in_each`: `KeyError: 'working_capital:trade_payables_msme'`.
6. Liability money accounts. `Classification` treats every money account as cash (inferred heading cash and
   cash equivalents; `is_cash` whatever the type); overdrawn it is a short-term borrowing, in credit it is cash.
   - `AMoneyAccountThatIsALiabilityTests.test_drawn_on_it_is_a_borrowing`: `[('1250', 90000)] != [('1250',
     90000), ('2450', 90000)]`.
   - `...test_its_drawings_are_a_fall_in_cash_not_working_capital`: `(140000.00, -28000.00, 400000.00) !=
     (50000, -118000, 310000)`.

Runs: apps.assets (197 tests) OK after 1-2; apps.accounting (569) OK after 1-4; tests_annual (28),
tests_screens_api, core.tests_exact_json, core.tests_report_endpoints, core.tests_roles + assets.tests (106) OK after 5; audit_invariants no findings
and makemigrations --check no changes before each commit. No migration, no frontend change.

## Not done

- Not driven in the browser on load_demo and no workbook download read back: the cash-flow and balance-sheet
  screens render the API's labels generically; the new lines were checked through the API only.
- No PostgreSQL or Asia/Kolkata run (the brief forbids PostgreSQL here).

## Defects seen and not fixed

- apps/assets/models.py `dispose()` / `reinstate()`: the asset keeps only its latest disposal_entry and
  reinstatement_entry. Disposed (JE-a), reinstated (JE-b), disposed again (JE-c): JE-a and JE-b are kept by
  nothing, so they read as entries keyed by hand (hand_movements) and the journal's own guards are all that stop
  a reversal of JE-a by hand. Kind: a posted fact not kept (the O164 shape, as ExpenseClaim.bank_entries fixed it).
  Plausible from the code; not reproduced.
- apps/assets/models.py `_where_the_proceeds_go`: `paid_into.holds_money` is read unlocked, not through
  `hold_money_account` (O16 shape): an account unmarked as money at the same moment can take the proceeds.
  Using refuse_as_money_account there would take the numbering row after the asset's row (lock order), so it
  was left. Kind: check before the lock.
- apps/assets/models.py `_refuse_while_invoiced`: reads the proceeds account's lines for the buyer without
  `lock_rows`; a sale invoice posted at the same moment as a reinstate can let both through. Kind: decision
  reading other rows without a lock. Needs a race() test on PostgreSQL.
- apps/accounting/annual.py `_accounts_settling`: interest accrued onto the loan account itself (Dr Interest /
  Cr Term loan, a borrowing heading) stays in financing as a loan change, so 'Interest paid' reads the expense,
  e.g. 10,000 accrued unpaid shows as -10,000 paid and +10,000 loan. Kind: classification limit, totals tie.
- apps/accounting/annual.py `_disposals`: a sale on credit (proceeds awaiting the invoice) is not split out; its
  gain stays in operating and the book value nets against purchases, the cash arriving later through
  receivables in operating. AS 3 15(b) would put that receipt under investing. Kind: classification limit.
- apps/accounting/annual.py `_micro_and_small_dues`: reads the vendor's category as it stands today, so a
  comparative year's balance sheet uses today's Udyam category; purchasing keeps the category each bill was
  booked under (Bill.msme_category). Kind: a setting read live where a fact is kept.
