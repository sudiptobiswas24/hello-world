# Accounts builder, part 2 (worktree w1-acct)

Tip: 085f43fd, on fbbd0bee (part 1). Six commits, one per item, in the brief's order:

| Commit | Item |
|---|---|
| d815e9ed | depth: auto-reversing journals (accruals) |
| ccc7e892 | depth: prepaid expenses and deferred income schedules |
| 7ecc4836 | depth: close checks: bank reconciled, year-end restatement, overdue TDS deposited |
| cb3f3de2 | L19: post-dated cheques (L19 struck in RISKS in this commit) |
| 688c9899 | depth: scheduler: nightly MRP, payment reminders, monthly statements, only with mail set up |
| 085f43fd | depth: bank reconciliation rules, proposed and accepted |

Migrations: accounting 0048 (journal auto-reverse), 0049 (prepaid schedules), 0050 (payment cheques), 0051 (bank rules).
I read each makemigrations output: every operation names the model meant (journalentry; prepaidschedule and prepaidrelease; payment; bankrule).

## What was built

1. **Auto-reversing journals.**
   - A journal entry marked `auto_reverse` sets `reverses_on` to the first day of the next period. It takes itself back on that day: through `generate_recurring`, or at once if posted after the day.
   - The reversal points to its accrual (`accrual`, one-to-one).
   - Voiding the accrual voids its reversal (`accruals.void_accrual`). Reversing the automatic reversal by itself is refused.
   - Close check `reversals_owed`.
   - Screen: a "Reverses itself" box on the journal form, links both ways, and a Reverse/Void dialog with a date.
2. **Prepaid and deferred schedules.**
   - `PrepaidSchedule`: insurance or AMC paid once, or income received ahead.
   - Released monthly from the holding account to the release account (total first, divide last). The months already ended are posted on start, and `generate_recurring` posts each new one.
   - Void reverses every posted release. Only a draft can be deleted.
   - Close check `releases_owed`. API `prepaid-schedules` with start/void. Screens Prepaids and PrepaidForm.
3. **Close checks.**
   - `bank_reconciled`: closed statements cover every day of the period, from `reconciled_from`, and none is left open.
   - `restatement_made`: a restatement stands at the financial year end when anything foreign is open that day.
   - `tds_deposited` (registered from purchasing, which keeps the deductions): TDS past its rule-30 deposit day and in no live challan. TDS not yet due does not hold the close.
4. **L19 post-dated cheques.**
   - Payment gains instrument, cheque number and date, drawn on, and received on.
   - Register of cheques held (draft cheque payments): `?held=true`, plus the Cheques screen.
   - Morning check "Post-dated cheques due for deposit", scoped.
   - `deposit()`: never before the cheque date and never on a day to come. Payment.post refuses an early cheque on every path.
   - `bounce()`: voids on the return day and books the bank's charges, Dr expense / Cr bank, recorded on the payment. The existing returned-cheque matching is kept, and the charges entry is registered as a bank movement so a statement line matches it.
   - The PaymentForm has instrument fields, a Deposit action and a "Returned unpaid" action.
5. **Schedule.**
   - `plan_nightly` at 01:30 (planning's `plan()` per store that is picked from; nothing firmed).
   - `send_payment_reminders` at 10:15 daily (`run_dunning`).
   - `send_customer_statements` at 10:30 on the 1st (`Job.monthly_on`).
   - Without mail, both mail jobs print why and send nothing, and the morning checks show "Mail is not set up" to `core.check_health`.
   - A monthly job runs only on its day of the month. A missed day is named on Health.
6. **Bank reconciliation rules.**
   - `BankRule`: narration text, amount range, direction, bank, and either an account to post to or a party.
   - The statement's panel "What the rules propose" changes nothing. Accept goes through the line's own `post_to` / `match` / `Payment.post` and asks the person for the right the action needs. A party's line is matched to their one posted payment of that amount, or a receipt is recorded for the part amount.
   - Reverse: `reverse_posting`, `unmatch`, or voiding the payment.
   - Screens: BankRules and BankRuleForm, and the panel on BankStatementForm. Roles: Controller and Bookkeeper have CRUD on bankrule.

## Tests that failed without each change

The same tests were run with each guard removed by hand; the file was restored and compared afterwards.

| Item | Guard removed | Result |
|---|---|---|
| Accruals | void path off | 4 failures, e.g. `Decimal('2500.00') != Decimal('47500.00')` |
| Prepaid | void reversals removed | 3 failures, e.g. `Lists differ: [] != [datetime.date(2026, 4, 30)...]` |
| Close checks | `bank_reconciled` not registered | `test_an_open_statement_refuses_it`: `ValidationError not raised` |
| L19 | `refuse_before_the_cheque_date` not called in Payment.post | `test_not_deposited_before_its_date_and_not_posted_early_by_any_path`: `ValidationError not raised` |
| Schedule | mail check skipped in send_payment_reminders | `WithoutMailTests.test_the_runs_say_so_and_raise_nothing`: `'Payment reminders not sent. Email is not set up' not found in '0 reminder notice(s) raised and mailed, ...'` |
| Bank rules | the person's right not asked in `accept` | `test_over_the_api_as_the_controller_and_what_a_bookkeeper_may_not_accept`: `200 != 400` |

A test whose setup changed, without its assertion changing: `tests_restatement.test_a_closed_period` now marks March closed directly, because its close asks for the very restatement it refuses.

I found one e2e conflict and decided it on the domain rule (mistake 7). `e2e.tests_plant_month` closes October with 784.00 of TDS due on 7 November. The TDS check therefore refuses only TDS past its deposit day; the e2e test was left as it was.

## What was driven through the API, as people in roles

- Journal reverse and void as the Controller (tests_accruals).
- Prepaid create, start and void as the Controller; refused to a sales rep (tests_prepaid).
- Period close refused as the Controller, with the bank check's sentence (tests_closing).
- Cheque create, deposit, bounce with charges as the Controller; refused to a sales rep. The morning check was read as the Bookkeeper (tests_cheques).
- Bank rule create, proposals and accept as the Controller. A Bookkeeper was refused accepting a rule that would post a payment (400, "not yours to do"). A sales rep got 403 on the rules (tests_bank_rules).
- The scheduler jobs were run as the scheduler calls them on an empty plant (tests_schedule `test_the_real_jobs_run_on_an_empty_plant`). The mail-missing check was read as the Controller, and was absent for a sales rep.

## Checks run on the tip's tree (before splitting into commits)

| Check | Result |
|---|---|
| `apps.accounting apps.purchasing` (fastsettings, --parallel 1) | Ran 2226, OK |
| `apps.core apps.sales apps.e2e.tests_plant_month apps.web.tests apps.web.tests_health` | Ran 2187, OK (skipped=16) |
| tests_cheques, re-run after its 9th test was added | Ran 9, OK |
| audit_invariants | No invariant findings |
| makemigrations --check | No changes detected |
| frontend tsc -b | clean |
| frontend vitest | 96 passed |

The four commits 7ecc4836 to 085f43fd were split out of one tested tree by staging parts of the shared files. The tip is exactly the tree that was tested. Each intermediate commit was not tested by itself.

`apps.accounting --tag migration` (default settings, --parallel 1) on the tip: Ran 3 tests in 5060s, OK (covers 0048 to 0051).

## Left, and defects seen and not fixed

- RecurringJournal has no `auto_reverse`: a monthly accrual from a template does not take itself back.
- A prepaid schedule has no "stop from a month" path (a policy cancelled midway). Today it is void-and-new.
- TCS collected and salary TDS have no deposit close check. Salary TDS is the HR builder's ground; only the vendor TDS check was built.
- A bounced cheque presented again has no "present again" action; it is keyed as a new receipt by hand.
- On the statement, a bounced cheque's return line must be matched before its deposit line. `match()` refuses a voided payment until its return is matched; the order is unchanged from before, and the test follows it. A screen hint would help.
- Bank rules on a foreign-currency bank: a "record" proposal keys the payment at the line's amount. It is not tested with an EEFC account, and an FX receipt may need a rate the rule cannot know. It should be refused or asked for.
- A payment reminder already mailed cannot be withdrawn (DunningNotice has no withdraw). That is consistent with before, but it means a reminder sent in error stays as the customer's last level.
- The scheduler's monthly job missed on its day is not run later in the month. That is deliberate, as for daily jobs; Health names it.
- No browser test drives the new screens (Cheques, Prepaids, Bank rules, the proposals panel). Only tsc, vitest and the API tests cover them.
