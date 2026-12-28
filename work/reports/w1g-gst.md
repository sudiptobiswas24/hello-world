# w1g-gst report

Worktree /home/user/work/w1g-gst, from 2e75a55e. Calc folder /home/user/work/calc_w1g-gst.

## Commits (subject, what it closes)

The worktree is a detached HEAD at 84ced89d, on top of 2e75a55e. Nothing is pushed.

1. 10b2e151 `round2: gst1`: a post refused for its filed month names the draft as it is, before it takes a number.
2. d472a6a3 `round2: gst8`: a draft invoice is deleted from its screen, and a bill line with no account says who mends it.
3. dbfa28f2 `round2: gst4`: a recorded filing is headed and listed by its return's name.
4. 2e94d8ea `round2: gst6`: an opening credit cleared on a saved GST ledger record is nil.
5. 29c148df `round2: gst0`: every amount in a GSTR-3B warning reads as the screen's money.
6. 917d99cf `round2: O738`: a held debit note is said apart in the held-credit warning, not netted. Row O738 is deleted.
7. 794ccd87 `round2: 3.1(a) below nil`: GSTR-3B's 6.1 works the carry as the set-off does, and the question is said.
8. 84ced89d `round2: O739`: a bill of entry's void is refused by its IGST's claim, not its own month's filing. Row O739 is deleted.

## Each fix, and the test that failed without it

Each was reverted and run again to watch it fail, then restored.

- gst1. Both `Bill.post` and `Invoice.post` now ask `month_to_report_in()`, a new mixin method in accounting/mixins.py, before `DocumentSequence`. `record_taxes` asks it again.
  - Without the fix, apps.gst.tests_filed_month.ARefusedPostIsNamedAsTheDraftItIsTests failed in 4 tests (bill, debit note, invoice, credit note), for example: `'BILL-draft-1 VREG' not found in '["BILL-2026-00001 VREG - VREG is dated 15-09-2026, in GSTR-3B 2026-09 ...'`.
  - The browser test (AR Manager posts a draft invoice dated in a filed GSTR-1 month) did not show the `INV-draft-N BUY` toast.
  - A refused post already took no number in the database, because the post's savepoint rolled the series back. The real harm was the wording, plus the in-memory draft keeping the number after the rollback. The tests check both.
- gst8 (invoice Delete).
  - New shared hook frontend/src/forms/deleteDraft.ts, used by both BillForm and InvoiceForm (mistake 5).
  - Without it, the browser test as AR Manager failed: `Locator.click: Timeout 30000ms` (no "Delete draft" button).
  - The bill's own browser test passes on the shared hook.
- gst8 (wording). The `BillLine.posting_account` refusal now names who sets the account and where (Settings > Company, Default purchase expense account). Test: apps.purchasing.tests_audit3 `test_a_line_that_really_expenses_still_says_so`, which now asserts the whole sentence.
- gst4.
  - `GstReturnFiledSerializer.return_label`; the heading and the list show it.
  - Without it, the browser test as GST Officer failed: `Locator expected to contain text 'GSTR-3B'`.
- gst6.
  - `NilWhenEmpty` on the four opening fields of `GstLedgersSerializer`.
  - Without it, the API test as Controller failed: `400 != 201 {"opening_igst":["Write a number, like 12.50."],"opening_cess":["This cannot be left empty."]}`. The browser test as Controller got no "Saved" toast.
- gst0.
  - `grouped()` applied to every amount in gstr3b()'s reverse-charge warnings, the footing warning, and setoff.moved_from_the_set_off.
  - Without it: `'18000.00 owed for the period, 0 paid in cash' != '18,000.00 ... 0.00 paid in cash'`.
  - Two assertions in tests_reverse_charge and tests_setoff held the raw `0`. They encoded the defect and now read `0.00`.
  - Calc: calc_w1g-gst/gst0_rcm_warning.py.
- O738. Without the fix: `2 purchase document(s) carry 0.00 of input credit not claimed this month` (tests_itc).
- 3.1(a)/6.1.
  - `setoff.carry()` is now the one rule for `working()` and for the 6.1 working, with new rows brought and carried.
  - Without it, tests_setoff: carried and credit_may_set_off read cgst `-9000.00` where `0` was due. The browser test as GST Officer failed: `Locator expected to contain text '-9,000.00'` in the carried row.
  - Calc: calc_w1g-gst/below_nil_61.py.
- O739.
  - Without the fix, tests_gstr2b_imports failed: `BOE-2026-00001 is not voided: its credit is in GSTR-3B 2026-10, filed on 2026-11-20` for an IGST no return claimed.
  - apps.purchasing.tests_imports `test_not_voided_once_a_filed_return_claimed_its_credit` failed on the first cut of the fix. It was right: GST is off there and the filing kept no claims, so under the pre-ledger rule (Filings.claimed_before_the_ledger) the month's documents count as claimed. `refuse_taking_back_a_claim` now applies that rule too, and the test passes unchanged.
  - `refuse_in_a_filed_return` was left with no caller (audit_invariants: uncalled helper) and is removed.

## The 3.1(a) question

What I found:
- s.34(2) CGST Act: a credit note declared in the return reduces the tax liability.
- GSTN's FAQ on GSTR-3B: negative values arise in table 3.1 from credit notes, and a negative GSTR-2B value is filled in as nil.
- Secondary sources: the portal's Negative Liability Statement lets a regular taxpayer enter a negative liability in GSTR-3B and carries it. From the July 2025 period, 3.1 is auto-filled and cannot be edited.
- The GSTN advisory itself could not be fetched; the host is not allowed from this machine.

This contradicts the review's "the portal takes no negative in 3.1(a)", so the law and portal behaviour are not clear from here. I followed the brief's fallback:
- 3.1(a) keeps the documents' net figure.
- A warning names the issue for the tax adviser.
- 6.1 and the set-off now agree.

There is no GSTR-3B JSON in this code.

For the tax adviser:
- Does the return show a month whose credit notes exceed its supplies below nil, or at nil?
- Is a 3.1(a) excess under IGST netted against the same month's 3.1(b) IGST (as `carry()` nets 3.1(a)+(b) by head), or carried on its own?

## Test runs

All runs used fastsettings, --exclude-tag migration and --parallel 1, at nice 15.

- At the tip:
  - apps.gst and apps.accounting: 1089 tests, OK (one expected failure). Log: calc_w1g-gst/run_tip_gst_acct.log.
  - apps.purchasing: 1665 tests, OK. Log: run_tip_purchasing.log.
  - apps.sales: 1259 tests, OK. Log: run_tip_sales.log.
- The gst1-state run of all four apps hit the two-hour background limit after about 4,000 tests, with no failure printed (run_gst1.log). The tip runs above replace it.
- Browser tests (built bundle, PLAYWRIGHT_CHROMIUM_EXECUTABLE set):
  - Every module that opens a touched screen was run.
  - A first combined run of 97 tests hit the time limit on a machine loaded by the other suite. It printed one E, which it never named, before the limit.
  - Re-run by module, verbose:
    - sales, accounts, tds, grouped, health, admin_only, pilot_ui, plat and tests_browser: 58 tests, OK (run_browser2.log).
    - gst_round2, gst_drive, purchasing, gstr2b, reverse_charge, lut, review_purch, and the payroll sweep: 36 tests, all ok (run_browser3.log).
    - The sales, buying and books sweep (every role, every screen, the invoice, bill and GST screens among them): OK in 1,911 s (run_browser_sweep.log).
    - The planning-and-floor sweep was stopped unrun to stay under the time limit. It opens none of the screens changed here.
  - The unnamed E from the combined run did not come back in any module re-run.
- npx tsc -b: clean. npx vitest run: 34 files, 127 tests, passed.
- makemigrations --check --dry-run: "No changes detected".
- audit_invariants: "No invariant findings." This is after removing refuse_in_a_filed_return, which had been left with no caller.
- The intermediate commits were not each run on their own. They were split from one tree by hunk. Each commit's Python files compile, and the runs above are at the tip.

## Not done

- I did not drive the flows on the demo plant (load_demo) by hand. They were driven by browser tests on fixtures, as AR Manager, GST Officer and Controller.
- No document or file changed by these fixes was generated.
- No PostgreSQL run (forbidden by the brief).

## Seen, not fixed

- statutory | apps/gst/returns.py | whether 3.1(a)/(b) below nil is filed below nil (negative liability statement) or at nil, and whether a 3.1(a) excess nets against 3.1(b) of the same month: for the tax adviser. It is warned on screen.
- minor | frontend/src/forms/Lines.tsx | the bill-line editor offers no expense-account field, so a non-stocked line's account can only come from Settings > Company's default. The new refusal says so (shared file, not mine).
- minor | apps/gst/setoff.py | carry() brings nothing when the month before is not set off, so 6.1 for a month after an unset month shows the month's own output only until that month is set off. working() refuses such a month anyway.

## Review 2 (25 December 2026)

### Finding: apps/gst/returns.py, the 3.1(a) below-nil question was not on the adviser's list. Confirmed and fixed.

**Confirmed at 84ced89d:**
- grep finds no "below nil", "negative liability" or `_below_nil` in docs/RISKS.md.
- docs/STATUTORY_REVIEW.md mentions 3.1(a) only in the September figures (lines 83-84) and in a 6.1 note (line 361).
- The question existed only in the warning returns._below_nil builds, in 794ccd87's message, and in my round-2 report's "Seen, not fixed".

**Commit 2b76dcf7** "review2: 3.1(a) below nil is on the tax adviser's list, by the function that asks it".
- **docs/STATUTORY_REVIEW.md, section 15, new entry:** a month whose credit notes exceed its sales.
  - Figures are November's, from calc_w1g-gst/below_nil_61.py (re-run today): 3.1(a) taxable value -80,000.00, IGST 3,600.00, CGST and SGST -9,000.00 each, with 9,000.00 carried under each head.
  - It names returns._below_nil and setoff.carry, and says no GSTR-3B file is built (checked by grep).
  - *Decide:* is 3.1(a) entered below nil, or at nil with the excess in the negative liability statement?
  - *Confirm:* the excess is set first against the same month's 3.1(b) under the same head (setoff._worked_from sums 3.1(a) and 3.1(b)), then carried head by head ahead of credit and cash.
- **No RISKS.md row:** the brief forbids adding rows. It is in 'left' for the integrator.
- **New guard, apps/gst/tests_setoff.py, EveryQuestionLeftToTheTaxAdviserIsOnTheirListTests:**
  - It scans every non-test function in apps, docstrings and nested functions excluded.
  - Any function whose code leaves something "for the tax adviser to say/decide/confirm" must be named as module.function in STATUTORY_REVIEW.md.
  - At HEAD exactly one function asks: returns._below_nil.
- **Failed without the fix** (STATUTORY_REVIEW.md reverted to HEAD): "AssertionError: Lists differ: ['returns._below_nil'] != []". It passes with the entry restored.

**Checks:**
- apps.gst (fastsettings, --exclude-tag migration, --parallel 1): 501 tests, OK (expected failures=1). Log: calc_w1g-gst/run_review2_gst.log.
- audit_invariants: "No invariant findings."
- makemigrations --check --dry-run: "No changes detected".
- No frontend or browser change.

**Left for the integrator:**
- statutory | apps/gst/returns.py | whether GSTR-3B 3.1(a)/(b) below nil (credit notes more than sales under a head) is entered below nil or at nil with the excess in the portal's negative liability statement; returns._below_nil warns, setoff.carry carries by head after netting 3.1(a) with 3.1(b). Now in STATUTORY_REVIEW.md section 15. Register as decide if wanted on RISKS.md too.
