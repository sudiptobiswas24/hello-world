# w1-hr: review findings, fixed

Worktree /home/user/work/w1-hr. Tip c2ab27a3. Seven commits on dfde18d3. All seven findings were confirmed, by reading the code and by a test that fails without its fix. None was wrong.

## Commits

| Commit | Finding | Subject |
|---|---|---|
| 51914f5b | arrears.py:142 (withdraw past a paid new rate) | review: O720 a revision whose new rate a posted run paid is not withdrawn |
| f2a8a2af | arrears.py:117 (second revision) | review: O720 a second revision counts what the first already owes its months |
| 58bc3bef | payroll.py:2463 (one payment, slip and settlement) | review: L34 one payment settles one thing, asked the same on every pay path |
| 9ae7aa4e | settlement.py:119 (January leaver) | review: L34 a January leaver is settled after last year's leave is closed |
| 6c1315b7 | models.py:798 (reopen under a settlement) | review: L34 a closed leave year is not reopened under a settlement |
| 61468fcd | recruitment.py:226 (no_show cascade) | review: O734 a no-show is refused once anything is recorded against the hire |
| c2ab27a3 | models.py:649 (comp-off calendar year) | review: L35 comp-off is asked of its grants and their last days, not the calendar year |

No RISKS.md rows were touched: none of these findings had a register row.

## The fixes, and the test that failed without each

1. **Withdrawing a revision after a posted run paid its new rate.** `EmployeeCompensation.delete` no longer skips its check when `_revision` is set. It now asks `paid_to(besides=<the revision's month sources>)`. The months the revision keeps were paid at the old rate, so they are set aside; any other posted run over the new rate's dates refuses the withdrawal. One check now serves the direct delete and the withdrawal.
   - Test: `ARevisionWhoseNewRateWasPaidStandsTests` failed with "AssertionError: ValidationError not raised".
   - Voiding the June run lets the withdrawal through again; the test covers that too.
2. **A second revision before the first one's arrears are paid.** Each month is now read from what the slip actually paid on the component: its own lines (`base_lines`, which leaves out lines paying an earlier revision's arrears) plus the arrears that standing revisions already owe that slip. `due` is each line scaled to the new rate, total first, divided last.
   - Probe figures (calc_w1-hr/review_arrears.py): April and May owe 500 each under the second revision, and June's gross is 10,300 (owed 4,300).
   - Without the fix, a June already posted at 5,500 also counted its own arrears lines as the month's pay and gave 800. It now gives 500 a month for April to June, and July's gross is 7,500.
   - A revision with a later one entered on top of it is now refused withdrawal ("withdraw it first"). Before, it was refused only by accident, through a rate-overlap clash.
   - Test: `ASecondRevisionBuildsOnTheFirstTests` failed with "Lists differ: [] != [(4, Decimal('5500.00'), ..." and "Lists differ: [(6, Decimal('800.00'))] != ...".
3. **One payment settling both the last slip and the settlement.** There is now one check, `what_the_payment_settles(payment, besides)` in payroll.py. It looks at payslips, salary files, settlements, gratuity payouts, advances and allocations. `Payslip.pay`, `FullAndFinalSettlement.pay` and `SalaryTransferFile.mark_paid` all call it; the salary file had the same narrower check.
   - Test: `OnePaymentSettlesOneThingTests` failed with "'That payment already settles Full and final 1 of K - K' not found in '[\"This payment is 60576.92 and K - K's net pay is 15000.00 ...'".
   - Caveat: the K fixture's two nets differ (15,000 and 60,576.92), so without the fix the slip was still refused, by the amount check. The test proves the slip path now asks about the settlement. It does not build the exact equal-nets case from the probe.
4. **A January leaver settled before last year is closed.** The settlement is now refused while the year before the leaving year is open under any active policy whose close would write a row for this person: a policy that carries, with days left to carry, or one where the person already has a row for the leaving year. The refusal names the policy and the year to close. The wrong comment in `LeaveEntitlement.save` ("A close reads no leaver") is corrected.
   - Figures (calc_w1-hr/review_settlement_leave.py): once 2025 is closed, the settlement pays 15.41 days.
   - Test: `LastYearsLeaveIsClosedBeforeTheSettlementTests` failed with "AssertionError: ValidationError not raised".
5. **Reopening a closed year under a settlement.** `LeaveEntitlement.delete` now asks `refuse_under_a_settlement` before the `_by_close` return, as `save()` already did.
   - Test: `AClosedYearIsNotReopenedUnderASettlementTests` failed with "AssertionError: ValidationError not raised". Once the settlement is voided, the reopen goes through.
6. **`no_show` deleting cascaded rows.** `recorded_against(employee)` now asks every relation of the employee, cascaded or protected, before the delete, and the refusal names the row it found. The docstring now holds.
   - Test: `AHireIsReversedForANoShowTests.test_a_salary_row_or_a_leave_recorded_for_them_is_not_taken_off_with_them` failed with "ValidationError not raised" in both the salary and the leave subtest.
7. **Comp-off bucketed by calendar year.** `short_of_grants` (compoff.py) takes the pending and approved comp-off requests in date order. Each draws on standing grants earned before its first day and lapsing on or after it, the earliest-lapsing first. `LeaveRequest._check_balance` (run at approval) and `CompOffGrant.void` both use it. `take_by` is now read.
   - Test: `CompOffIsTakenWithinItsOwnMonthsTests`, with the plant's day mocked to 4 Jan 2027. A Sunday worked on 27 Dec 2026 is taken on 5 Jan 2027; a day after 28 Feb 2027 is refused; so is a day before the one that earned it.
   - Without the fix it failed with "ValidationError: ['W1 - W1 has 0.00 day(s) of Comp-off left in 2027 and this request is 1.00.']".
   - The unused `earned_in` was removed.

## Checks run

- `apps.hr` (fastsettings, `--exclude-tag migration`, `--parallel 1`):
  - OK, 783 tests, after commits 1 and 2.
  - OK, 785 tests, with commit 3's state.
  - OK, 789 tests, with commits 4 to 7 together.
- I ran the suite once for commits 4 to 7 together, then committed them separately by file and hunk. The suite was not run separately at each of those four intermediate commits. Their changes do not overlap, and the final tree equals the tested tree.
- `audit_invariants`: no findings. `makemigrations --check`: no changes. No migrations were added.
- No module outside apps/hr refers to the touched code (grep), so no other app was run.
- The frontend was not touched, and no API was added or changed.
- Not done: no browser or `load_demo` drive of these flows this round. They are refusals on existing model paths.

## Defects seen and not fixed

- **apps/hr/models.py:649, `entitlement_for` for comp-off.** It still reports the calendar year's grants. `leave_summary` for January 2027 shows comp-off entitled 0 and taken 1 (balance -1), although the request was rightly approved against a December grant. The figure people see disagrees with the rule a request is asked against. Kind: a derived figure out of step with the rule.
- **apps/hr/leave_year.py:60, closing a comp-off policy.** Nothing refuses it. With a carry limit above 0, it writes carry rows that `entitlement_for(comp_off)` never reads. Kind: a setting with no effect.
- **apps/hr/compoff.py, `short_of_grants`.** It checks a multi-day request against its first day only. A 2-day comp-off starting on a grant's last day (28 Feb) draws both days from that grant. Kind: a lifecycle edge.
- **apps/hr/arrears.py, `base_lines`.** It tells an arrears line from the month's own line by matching amount, rate and a null quantity, because `PayslipLine` keeps no pointer to the `ArrearsMonth` it pays. A stored marker would be exact. Kind: a fact recomputed where it could be recorded.
- **apps/hr/payroll.py, `paid_to(besides=...)`.** A posted slip over the new rate's dates that carries only an earlier revision's arrears lines, and no base line, counts as paid on the new rate, so the withdrawal is refused. That is conservative, not wrong money. Kind: an over-refusal.
- **apps/hr/gratuity.py and apps/hr/advances.py.** `GratuityPayout` and `SalaryAdvance` creation do not ask `what_the_payment_settles`. Each is held only by its own one-to-one link and its counterpart account. They book against other accounts than net pay payable, so they cannot collide with a slip today. Kind: mistake 5 risk if one is ever paid through net pay.
