# w1-acct, part 1: L30 annual accounts and O729

Worktree /home/user/work/w1-acct, from d5f9b1e4. Calc folder /home/user/work/calc_w1-acct.

## Built

### L30 (part): Schedule III statements, cash flow, day book, Excel downloads

- `apps/accounting/annual.py`
  - `Account.schedule_heading` (migration accounting 0047, one AddField on `account`, default "" so existing rows
    compute as before). The 39 Schedule III Division I headings (balance sheet, statement of profit and loss,
    exceptional and extraordinary items, current and deferred tax). `Account.save()` refuses a heading from the
    other side of the statements (an asset under Revenue from operations), on create and on edit.
  - An account without a heading reads its nearest parent's, else one worked out from what it is used for: a bank
    or cash account is Cash and cash equivalents; the company's receivable, payable, inventory, revenue, cost of
    goods and purchase accounts; and what other modules register (`register_heading_hint`; assets registers its
    categories' asset, accumulated and expense accounts at ready()). Else by type. Every account reported under a
    worked-out heading is listed in `inferred`, on the screen and in the workbook, for the accountant to confirm.
  - `balance_sheet(as_of, previous)`: Equity and liabilities / Assets, each by group (shareholders' funds,
    non-current and current liabilities; non-current and current assets), heading and account, with the end of the
    year before beside it. An overdrawn bank or cash account is a short-term borrowing. The accumulated profit is
    derived and stands in Reserves and surplus as the surplus in the statement of profit and loss. `balanced` asks
    both columns.
  - `profit_and_loss(start, end)`: steps I to XI of Schedule III, each heading with its accounts, the year before
    beside it. `ties` checks the profit against every income and expense line in the ledger.
  - `cash_flow(start, end)`: indirect method (AS 3). Profit before tax, depreciation and finance costs added back,
    one working-capital line per current/other heading, income taxes paid; fixed assets net of disposals and
    investments; capital, borrowings and interest paid. Every balance-sheet heading but cash has exactly one line
    (a test asks), so the sections add up to the change in cash by double entry; `ties` checks it against cash and
    bank read directly. Cash is bank and cash net of overdrafts.
  - `day_book(from, to)`: posted entries in date order with their lines; the API pages it (X-Total-Count) and gives
    the window's debits and credits.
- `apps/accounting/xlsx.py`: openpyxl is not a dependency, so a small .xlsx writer (zip of five XML parts).
  Decimals are written as their exact text (no float), two places where two say all of it; dates as dd-mm-yyyy text.
- `apps/accounting/annual_workbooks.py` and `?download=xlsx` on: trial-balance, accounts/{id}/ledger (whole window,
  oldest first, running balance), schedule-iii-balance-sheet, schedule-iii-profit-and-loss, cash-flow, day-book.
  (`download=`, not `format=`: DRF reads `format` as a renderer and answers 404.) The plain profit-and-loss and
  balance-sheet endpoints have no download; their Schedule III forms do.
- `financial-statements/headings/`: the heading list the account form offers, filtered by the account's kind.
- Sums are quantized to the column's two places in annual.py (SQLite returned `1110000` where PostgreSQL returns
  `1110000.00`).
- setup_indian_books seeds a heading on each account it makes (an account already there keeps its own).
- Screens (frontend/src/modules/accounts): ScheduleBalanceSheet, ScheduleProfitLoss, CashFlow, DayBook (registry,
  `accounting.view_journalentry`, as the server checks), an Excel button on each and on TrialBalance and Ledger, and
  the Schedule III heading on the account form.

Reverse/edit/delete paths: nothing here posts. A heading changed later re-classifies every year shown, which is
what a reclassification is; a heading on the wrong side is refused on edit as on create.

Tests: apps/accounting/tests_annual.py (21), figures from calc_w1-acct/l30_annual.py: two financial years, a machine
each year, a term loan, tax provided and paid, salaries paid from a cash-credit account. All new; they fail without
the code (there was no endpoint, no heading). The API is driven as the Controller; a Sales Rep is refused every new
endpoint and download (403).

### O729: an asset disposal books its proceeds and gain or loss

- `FixedAsset.dispose(..., buyer=None, paid_into=None)`: the proceeds are debited to `paid_into` (a bank or cash
  account: money in hand) or, owed by `buyer`, to the category's new `proceeds_account` against the buyer; the gain
  or loss goes to the disposal account whole. Proceeds with neither are refused in words, as is a category with no
  proceeds account, a `paid_into` that is not money, and a bank as a proceeds account.
- The buyer and the account are kept on the asset as booked (`buyer`, `proceeds_account`; assets migration 0009:
  AddField assetcategory.proceeds_account, fixedasset.buyer, fixedasset.proceeds_account).
- The link to the sale invoice is read from the ledger (`sale_invoices()`, on the API as `sale_invoices`): a sale
  invoice raised to the buyer with the proceeds account on its line posts a credit there with the customer as party
  (sales/models.py:3389), which clears it; its credit note debits it back.
- Reverse: `reinstate()` is refused while an invoice stands against the proceeds ("credit the invoice first"). Where
  the buyer has other assets sold with proceeds in the same account, it is refused only when more is invoiced than
  those others' proceeds. After the credit note it reinstates to exactly where the asset stood.
- Screens: Dispose takes "Sold to" or "Or paid into"; the asset shows sold for, sold to and the invoices; the
  category has its proceeds account.
- Tests rewritten that encoded the defect (apps/assets/tests.py DisposalTests: the disposal account was asserted to
  hold the whole book value, 6,000, until someone invoiced): figures from calc_w1-acct/o729_disposal.py.
  tests_tax.py and e2e/tests_races.py (the disposal race, PostgreSQL only, not run here) now pass `paid_into` a bank.
- Failed without the fix (proceeds line put back on the disposal account):
  `test_selling_above_book_value_is_a_gain ... AssertionError: Decimal('6000') != Decimal('-1000')`.

## Driven and generated

- Demo plant (load_demo in a SQLite test database, scratch test in calc_w1-acct/drive, not committed), as the
  Controller through the API: Schedule III balance sheet balanced at 5,74,80,366.72 both sides; profit and loss
  ties (profit 11,81,186.04); cash flow ties (opening 0.00, net 44,07,860.00, closing 44,07,860.00 = HDFC bank);
  day book paged. Each of balance sheet, P&L, cash flow, day book, trial balance and the bank's ledger downloaded
  as .xlsx (200, the spreadsheet content type) and read back: 64, 52, 23, 99, 45 and 40 rows. Files kept in
  calc_w1-acct/drive/*.xlsx and *.json.
- Browser (apps/web/tests_browser_accounts.py, new test, run with Chromium after npm run build, 7 OK, none
  skipped): the Controller reads the Schedule III balance sheet ("Balances", 12,50,000.50 under Cash), the P&L
  (XI. Profit 12,50,000.50), the cash flow ("Ties to cash and bank"), the day book, and downloads the workbook.
  apps/web/tests_browser_assets.py: 2 OK with the new Dispose dialog.

## Gate runs

- L30 tree: accounting + assets 695 OK; apps.web 414 run, one failure (the four new screens were in no menu group,
  fixed in frontend/src/app/groups.ts before the commit; that test then OK); audit_invariants no findings
  (after moving the xlsx read-back helper into the tests); makemigrations --check no changes; tsc and vitest
  (96) OK. The --tag migration lane for accounting and assets passed 3 of 4 and was stopped by the two-hour
  background limit while the fourth ran (the machine was at load 6 with other builders); it is re-run after O729,
  see below.

## Left

- L30 is not struck: GSTR-9 and 9C, and past-year credit notes flagged after 30 November, are not built here
  (GST builder's ground). 
- Trade payables are not split MSME / others by vendor: Schedule III asks it; the split is by heading, so it needs
  a separate MSME control account. The vendor's MSME status lives in purchasing, which accounting may not read.
- Changes in inventories is a heading, but nothing computes it: the perpetual stock books cost of goods sold, which
  the seed maps to Cost of materials consumed.
- The plain profit-and-loss and balance-sheet endpoints have no Excel download; their Schedule III forms do.
- setup_indian_books seeds no "asset sale proceeds awaiting invoice" account: a category needs one set before a
  sale on credit can be disposed of (cash sales use paid_into).

## Defects seen, not fixed

- apps/web/management/commands/load_demo.py: the demo's accounts carry no Schedule III heading; 20 are reported
  under worked-out headings, among them 2470 Gratuity provision as Other current liabilities (a long-term provision).
  Kind: minor.
- apps/accounting/annual.py cash flow: the opening position posted against 3900 Opening balances in the first year
  reads as a financing inflow (demo: 4,54,22,383.33 "Increase in reserves and surplus"). An opening import is not a
  cash flow; the statement should start from the books-opening date. Kind: books.
- assets reinstate() vs a sale invoice posted at the same moment: reinstate is serialised on the asset's status but
  the invoice's post does not lock the asset, so both can pass the "invoiced?" read together (PostgreSQL only).
  Needs a lock_rows on the proceeds account's lines or the asset from the invoice side. Kind: race.

## Commits

- 32483919 L30: Schedule III balance sheet and profit and loss, cash flow, day book, Excel downloads (L30 in part;
  not struck).
- fbbd0bee O729: an asset disposal books its proceeds and the gain or loss, linked to the sale invoice (row deleted
  from RISKS.md in the commit).

O729 tree before its commit: accounting + assets 703 OK; audit_invariants no findings; makemigrations --check no
changes; tsc and vitest 96 OK; browser assets 2 OK. The --tag migration lane over both migrations (accounting 0047,
assets 0009) was started after; its result is below if it finished in this session.
- Migration lane (apps.accounting apps.assets --tag migration, default settings, --parallel 1) on the O729 tree, which
  holds both migrations: Ran 4 tests in 5472s, OK.
