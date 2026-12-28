# w3-trade review fixes (A to D)

Worktree /home/user/work/w3-trade, on top of 1f3fbaf4. Four findings, all four confirmed, each by the reviewer's
probe (/home/user/work/calc_review_w3-trade/probe_w3trade.py: all five checks FAIL before the fixes) and then by a
test of my own that fails without the fix. Three are fixed in full. D is fixed except for one part I did not take
up, explained below. The figures are worked in /home/user/work/calc_w3-trade/review_scenarios.py, refusals first.

## Commits

| Commit | Finding | Subject |
|---|---|---|
| 50cd4126 | A | w3 review: a re-assessed bill of entry under an Advance Authorisation is not counted beside the one it replaces |
| 9a9b68d9 | D | w3 review: a licence's units, input caps and counted quantity stand once imports or exports are recorded under it |
| 57c706c7 | B | w3 review: a supplementary debit note's IGST on an export stays on the buyer, where no claim was ever possible |
| f2f6b95c | C | w3 review: what customs reject on an IGST refund claim is written off the line, and the write-off reversed |

No O or L ids: these are review findings, not register rows. Nothing was pushed and no RISKS.md row was changed.

## A. A re-assessment under an Advance Authorisation counted the old entry twice (confirmed, fixed)

**What was wrong.** BillOfEntry.post checked the licence's caps before it superseded the entry it re-assesses.
`Licence.imported()` counted every POSTED entry, and the old one still was. The receipt-clash check three lines
above left the old entry out; the licence check did not. Probe A: the AA allows 60,00,000.00 CIF and 52,000 kg.
BE 4417823 cleared 43,78,456.25 and 43,000 kg. Its re-assessment was refused with "4378456.25 is cleared under it,
and this bill of entry's 4378456.25 would take it past".

**Fix.** There is now one cap check, `Licence.refuse_past_its_inputs(lines, cif, replacing)` in
apps/purchasing/licences.py, with `imported(replacing=...)` / `imported_lines(replacing=...)` to leave out the entry
being replaced. `BillOfEntry._within_the_licence` calls it with `replacing=self.supersedes_id`. D's edit path calls
the same method, so the two paths cannot count different things.

**Test.** apps/purchasing/tests_licences.py `UnderTheLicenceTests.test_a_reassessment_is_not_counted_beside_what_it_replaces`:
- A re-assessment at 120.0000 (USD 52,062.50 = 62,47,500.00) is still refused, and now reads "0 is cleared".
- At 84.10 the re-assessment posts. The old entry is SUPERSEDED, and the licence counts 43,78,456.25, 43,000 kg and one entry.
- Without the fix it fails with: `"... 4378456.25 is cleared under it, and this bill of entry's 6247500.00 would take it past"` not found where 0 was expected.

## D. A licence's figures could be edited under what is recorded (confirmed, fixed in part)

**What was wrong.** Once anything was recorded, Licence.save refused only a change of kind or date of issue.
Probe D: with 43,000 kg imported and 1,000 kg discharged, both units could be set to nos, and position() then read
43,000 nos. A CIF cap of 10,00,000.00 also saved, under 43,78,456.25 already cleared.

**Fix.** `Licence._refuse_under_what_is_recorded(stored)` runs on every edit once `recorded_under()` is true:
- The units (import_unit, eo_unit) stand. Each refusal is given beside its field.
- Whether the obligation counts a quantity (eo_quantity set or blank) stands while exports are recorded. LicenceExport requires a quantity when the obligation counts one and refuses one when it does not, so flipping this would leave every recorded export breaking its own rule.
- When a cap changes, `refuse_past_its_inputs()` is asked with nothing added. Neither cap can go below what is cleared. A quantity cap added later is checked against the unit the goods were cleared in.
- Setting a cap exactly at what is cleared, or raising it, is allowed. Before anything is recorded, every field can be changed freely.

**Part not taken up, and why.** The finding also asked that the obligation (eo_value, eo_quantity) not be lowered
below what is already discharged. I did not add that. The forward path lets exports go past the obligation:
LicenceExport caps nothing at it, and exporting more than the licence requires is normal. So a licence with more
discharged than its obligation is a state the forward path already reaches. Refusing it only on the edit would make
the two paths disagree, which is the shape this fix removes. A typo in eo_value at any figure is a different
question: guarding that means freezing eo_value once recorded. That is stronger than the finding asked, and DGFT
does amend obligations.

**Tests.** `EditedUnderWhatIsRecordedTests` (three tests), plus an API leg in `LicenceApiTests`: the AP Manager's
PATCH of eo_unit gets a 400 beside eo_unit.
- Without the fix, `test_its_units_caps_and_counted_quantity_stand` and `test_a_quantity_cap_added_reads_the_unit_the_goods_cleared_in` fail with "ValidationError not raised".

## B. A debit note's IGST on an export was moved where nothing could clear it (confirmed, fixed)

**What was wrong.** `is_export()` admits a supplementary debit note, so `claim_as_it_posts` moved the note's IGST
to the refund receivable. A shipping bill refuses a note, and a refund claim line needs a shipping bill, so no claim
could ever carry it. Probe B: a note of USD 100.00 moved 1,485.00 (18.00 at 82.50) into the receivable, taking it
from 20,467.80 to 21,952.80. The part-1 report had said such a note "is not claimed under rule 96 here"; the code
had moved the money anyway.

**Fix (the reviewer's first option).** A debit note claims nothing as it posts, and `claim_back` refuses one in
words (`_NOTE_STAYS` in apps/sales/exports.py). Its IGST stays on the buyer's account, which is where the export
lists already show IGST still owed by a buyer:
- the note reads owed 118.00, of which 18.00 is IGST still on the buyer;
- the refund receivable stays at the invoice's 20,467.80;
- the invoice's own claim and shipping bill are untouched.

The export invoice API now returns `debits`, and the export screen (ExportForm.tsx) no longer offers "Claim IGST
back" on a note; its hint says why. This is the reading the text supports: rule 96(1) makes the shipping bill the
refund application, and a note has no shipping bill. How such IGST is refunded, if at all, is a question for the
tax adviser (see Left).

**Tests.**
- `DebitNoteTests.test_a_supplementary_debit_notes_igst_stays_on_the_buyer` (model).
- `ExportApiTests.test_a_debit_notes_igst_is_shown_on_the_buyer_and_not_claimed`, as the AR Manager.
- Browser test `ExportsInTheBrowserTests.test_a_debit_notes_igst_stays_on_the_buyer_and_no_claim_is_offered`, as the AR Manager: IGST still on the buyer 18.00, still owed 118.00, no Claim IGST back button.

Without the fix:
- The model test fails with `(118.00, 100.00) != (118.00, 118.00)`.
- With the screen change reverted and the frontend rebuilt, the browser test fails with "Locator expected to have count '0'".

## C. A refund claim had no way to close what customs reject (confirmed, fixed)

**What was wrong.** The incentives side has `write_off`; the refund claim, built in the same change, had nothing
like it. `void()` is refused while a receipt stands, so a part-paid claim could never be closed. Probe C: 20,000.00
of 20,467.80 is received, 467.80 stays left on the line and in the receivable, and no write-off path exists.

**Fix, sharing the incentives' clearing shape.**
- `IgstRefundReceipt` gains `kind` (the incentives' own `ClearingKind`, received or written_off, imported from apps/sales/incentives.py so there is one enum) and `reason`.
- `exports.write_off(line, account, reason, amount=None, on_date)` books Dr the account / Cr the claim's refund receivable, for `amount` or everything still left on the line.
- It is refused:
  - on a claim that is not lodged;
  - with no reason;
  - to an account that holds money;
  - to the refund receivable itself;
  - for more than is left, or when nothing is left;
  - on a day before the claim (correction_date).
- A write-off is reversed the way a wrong refund is: `IgstRefundReceipt.reverse`, the same row action.
- `line.left()` takes off both what was received and what was written off. `received()` counts refunds only; the new `written_off()` counts write-offs, on both the line and the claim.
- `igst_refunds_banked()` lists received rows only, because a write-off moves no money.
- `void()` is still refused while either kind stands, and now says so in words.
- Migration sales 0114 is schema only. It adds kind (default "received", so existing rows keep their meaning) and reason, and updates bank_account's help text. All three operations name igstrefundreceipt. No data migration.

**How to use.** On a lodged IGST refund claim (Sales, IGST refund claims), the receivables desk, which already books
refunds (AR Manager, Controller: `sales.add_igstrefundreceipt`), clicks **Write off**:
- choose the shipping bill;
- leave Amount blank to write off everything still to come, or type part of it;
- choose the expense account it is charged to, the date and the reason.

The claim then shows a Written off figure and Still to come drops. The panel, now "Refunds received and written
off", lists each write-off with its reason and a Reverse action. Over the API: `POST /api/sales/igst-refund-receipts/write_off/`
with `{line, account, amount, date, reason}`. The GST Officer can read all this but is not offered Write off and
gets a 403 over the API.

**Tests.**
- `RefundClaimTests.test_what_customs_reject_is_written_off_and_the_write_off_reversed`: every refusal, then the 467.80 write-off, the reversal, and a part write-off of 67.80 followed by 400.00 received.
- `RefundClaimTests.test_a_write_off_wants_a_lodged_claim`.
- `ExportApiTests.test_receivables_write_off_what_customs_reject_and_the_officer_cannot`.
- Browser test `ExportsInTheBrowserTests.test_accounts_write_off_what_customs_reject_and_reverse_it`, as the AR Manager and the GST Officer: 295.92 claimed, 200.00 paid, 95.92 written off to 5910, then reversed, with the figures on screen and in the ledger checked.

Without the fix, the export test module cannot import: `ImportError: cannot import name 'write_off'`.

## Tests run (gate absent throughout; GATE_RUNNING never appeared)

| Run | State | Result |
|---|---|---|
| apps.purchasing | A | Ran 1796, OK |
| apps.purchasing | A + D (B in tree) | Ran 1799, OK |
| apps.sales | B | Ran 1483, OK |
| apps.gst.tests, tests_einvoice | B | Ran 132, OK |
| apps.web.tests_browser_exports | B, after a build | Ran 4, OK |
| tsc -b, vitest | B | clean, 42 files / 170 tests |
| apps.sales.tests_exports, tests_incentives | C | Ran 55, OK |
| apps.web.tests_browser_exports | C, after a build | Ran 5, OK |
| apps.web.tests, apps.core.tests_roles | C | Ran 57, OK |
| tsc -b, vitest | C | clean, 42 files / 170 tests |
| apps.sales | C | Ran 1486, OK |
| apps.sales --tag migration (default settings) | C | stopped after 2 of 19 (one OK, one error not from this change, see Left); the test database build applied sales 0114 OK on SQLite |
| apps.sales.tests_b2cl_migration alone | C | 1 error: `no such table: sales_salessettings` while posting at sales 0078 |
| reviewer's probe_w3trade | A to D committed | 7 checks PASS (before: the 5 it printed all FAIL; A's two later checks run only once it posts) |

audit_invariants found nothing, makemigrations --check found no changes, and screenkeys reported 0 refused (873
writes for B, 875 for C). Each was run before each commit.

## What I did not do

- I did not run the rest of the sales migration-tagged tests (17 of 19). At about 20 minutes each on SQLite they
  are the gate's migration lane, and 0114 has no data step: two AddFields (the old meaning is the default) and a
  help text. The one I ran in full fails at the worktree base as well (see Left), not because of 0114.

- I did not drive the flows by hand on the demo plant (load_demo plus a server). The browser tests drive each
  changed flow as the role that does it.
- I did not run the PostgreSQL and Asia/Kolkata lanes.
- There is no race() test for write_off. It takes the same `lock_rows(claim, line)` as `receive` and re-reads both.

## Left

- statutory | apps/sales/exports.py | A supplementary debit note (or supplementary invoice) on an export of goods made on payment of IGST: is its IGST refunded, and how (RFD-01, and under which head), or is it the plant's cost, or recoverable from the buyer? Until this is settled it stays on the buyer's account and is never moved to the refund receivable | question for the tax adviser
- rule | apps/sales/exports.py proceeds() | A consequence of B: a debit note's IGST left on the buyer counts as export proceeds outstanding. If the buyer pays only the price, the note reads overdue under FEMA nine months after shipment for the 18.00 they were never asked for. It clears only once the route above is settled (a credit note of the IGST, or a refund route).
- race | apps/sales/exports.py receive() and write_off() | Both read `account.holds_money` on the account as loaded. The incentives' receive_drawback asks `refuse_as_money_account`, which reads the account held inside the transaction. A concurrent change to the flag could let one money move through, or be written off to, the wrong kind of account.
- minor | apps/sales/tests_b2cl_migration.py | Fails at the worktree base (ce0df551) and on every later tip. It migrates back to sales 0078 and posts invoices, but posting now asks `freight.refuse_at_posting` -> `SalesSettings.get()`, and that table comes in 0104: `no such table: sales_salessettings`. The squash survey marks the file GOES; until then the gate's sales migration lane reports it. Other tests that post at an old migration may stop the same way; I did not run them.
