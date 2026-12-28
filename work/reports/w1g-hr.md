# w1g-hr: round 2 payroll fixes

Worktree /home/user/work/w1g-hr, from 2e75a55e. Calc folder /home/user/work/calc_w1g-hr. Nothing pushed.

## Commits

- 6536bcd4 round2: hr5 the Advances and loans list names the person and the kind
- 1082ae37 round2: Owed back's Final slip finds the leaver's slip by number, name or run
- 8bc9b24d round2: hr0 hr12 a settlement's Pay offers what can pay it, and a leaver is paid from the screens
- 2b0a0925 round2: hr4 the run carries the overtime it paid nothing for, and the Controller reads it before Post
- 9aad2786 round2: hr10 a saved pay revision names its component when its rate has ended
- c366660e round2: hr13 the payroll screens' words, days and times, pinned in the browser as kiran

No docs/RISKS.md row is closed by these commits, so none was deleted. Each commit's frontend type-checks on its own (tsc -b at each commit), and each commit's Python compiles.

## Each item: what was still true at HEAD, the fix, the test, what failed without it

- **hr5, the Advances and loans list.** Still true at HEAD. The list showed "9" and "advance": it printed the employee id and the kind code. AdvanceSerializer now carries employee_number, employee_name and kind_label, and the viewset does select_related("employee__party", ...). The list shows "W1 · Rohit Bhosale" and "Salary advance".
  - Browser test as kiran (HR Admin and Payroll Officer): TheAdvancesListNamesThePersonAndTheKindTests.
  - Without the fix: "expected to contain text 'W1 · Rohit Bhosale'. Actual value: 15advance12,000.00...".

- **The payslips list ignored ?search.** Still true at HEAD: there were no search_fields.
  - PayslipViewSet now searches employee number, person's name and run number.
  - New `?owed_back=true`: posted final slips that still owe something back, worked out with `shortfalls.owed_back`, the same rule the settlement uses.
  - Owed back's "Final slip" picker asks owed_back and labels each slip "EMP-0300 · Weaver · PAY-2026-00003".
  - API test TheFinalSlipIsFoundByWhoseItIsTests covers: search by number, by name and by run; owed_back; a write-off takes the slip off; voiding it puts the slip back. Without the fix: "Lists differ: [1, 2, 3] != [1, 3]".
  - Browser test OwedBackPicksTheLeaversFinalSlipTests (Controller): the picker offers exactly one option, then the write-off is created. Without the fix it timed out waiting for the option.

- **hr0, the settlement's Pay picker and the leaver flow.** Still true at HEAD: PAYMENT had no query.
  - Pay now asks direction=disbursement, unapplied=true, net_pay=true and party=<employee's party>. These are the accounting payment filters already at HEAD, and they match what FullAndFinalSettlement.pay accepts. The settlement serializer now answers employee_party and net_pay_account.
  - A "Make the payment" link opens Money paid with the employee, net pay payable and the net filled in. Only people holding add/post payment, post journal entry and view account see it.
  - Found on the way: FullAndFinalSettlement was not registered as a taking field. A payment that paid a settlement therefore still read as unapplied (offered again by the next Pay, and counted as money on account). It is now registered in hr/apps.py.
  - API test PayOffersOnlyWhatCanPayTheSettlementTests. Without the serializer change: KeyError 'employee_party'. Without the apps.py line: "Lists differ: [2] != []".
  - Browser test ALeaverSettledFromTheScreensTests drives the whole flow as the Controller: create the settlement from the screen (net 60,576.92), Make the payment, Money paid prefilled, record and post, back to the settlement, Pay offers that payment and no other (a draft of the same amount and the advance's payment are not offered), Paid by <number>, and the link is gone.

- **SettlementForm put a money string through Number() in Pay's `when`.** Now `positive(String(row.net))` from lib/decimal. Part of the hr0 commit.

- **hr12.**
  - The worksheet's advance row said "recovered" twice and showed the date in server form. Both the worksheet and the settlement's recoveries panel now say "Salary advance of 5,000.00 from 01 Dec 2026" (", recovered" on the worksheet). The server sends kind, given and recover_from in figures() and SettlementRecoverySerializer.
  - "Notice, days" is now required, so the "All" option is gone.
  - The summary line reads "Leave 8.73 days; notice served 25 days, short 5 days; gratuity for 7 years."
  - Without the fix the worksheet browser test read "... notice served 25, short 5; gratuity 7 year(s)".

- **hr4, the overtime warning lives on the run.**
  - PayRunSerializer now carries overtime_unpaid and not_taken on a single run's read, and None in the list.
  - PayRunForm shows them in a note ("Not paid or taken") above the slips while the run is not voided. The Controller reads it before Post.
  - Without the fix: the API test raised KeyError 'overtime_unpaid', and the browser test TheRunSaysWhatItDidNotPayTests timed out on the note.
  - The full apps.hr run caught a problem with the first version: tests_pay_outputs test_the_run_list_asks_whether_each_slip_is_paid_in_one_query_for_them_all failed "26 != 20". The run's own read was asking each person's register and comp-off grants one at a time, so its query count grew with the run.
  - Now attendance.paid_overtime_by and compoff.hours_taken_off_by read everyone in two queries. paid_overtime and hours_taken_off are the same functions asked for one person, so the payslip, the registers and the run all use one rule.

- **hr10, the pay revision's component label.** Still true at HEAD: a revision whose rate had ended read "#19". The revision now answers component_name, and the form shows "SAL · Salary". Browser test ARevisionNamesItsComponentTests; without the fix: "Actual value: #19".

- **hr13.**
  - Fixed here:
    - the leave balance refusal: "has 25 days of Annual leave left in 2026 and this request is for 65 days.";
    - payroll's unmarked-days refusal: "1 working day in this period is not marked, the first 20-10-2026";
    - punch-file messages, a half punch's name and the attendance "inside a posted run" refusal now print dd-mm-yyyy;
    - the PunchFile screen: "2 rows: 1 day new";
    - the half punch and attendance day headings, and the attendance list's times.
  - Already fixed at HEAD by 6556f2b7, now pinned by the browser tests: Form 18's ESI number (read off Employee), the AccidentForm "Return to work taken off" message, and the accident badge and Form 18 dates.
  - Pinning tests updated: tests_leave, tests_attendance, tests_o734, and apps/web/tests_browser_attendance.py. That last file is outside my listed files; I edited it only because it pins the PunchFile wording I changed.

- **Coverage.** As kiran, the browser tests now open:
  - the labour registers for November 2026: overtime rows "02 Nov 2026" and "07 Nov 2026", total "3.00 0.00", "Overtime paid by the month's posted runs: W1 375.00."; muster total "2.5 1 1.5"; wages "OT 375.00";
  - a comp-off: "0.5 days, take by 31 Jan 2027";
  - an accident and its Form 18;
  - the settlement worksheet;
  - a half punch: "23 Oct 2026", "05:52";
  - an attendance day: the list shows "08:00" and "16:30", and the day's own heading "· 22 Oct 2026". It was added last and watched fail on HEAD's screens: "22 Oct 2026W1W1present08:00:0016:30:00".
  - With the screens taken back to HEAD (and to before e4a40e5e and 6556f2b7 for the registers, comp-offs, accidents and half punches), all 11 browser tests failed, each at the words it pins. The 12th test in that run is an API test whose server half was not reverted, and it passed. Figures: calc_w1g-hr/screens.py and hr13_leave_refusal.py.

## Checks on the final tree

- Browser: apps.web.tests_browser_payroll_screens, tests_browser_attendance, tests_browser_payroll_drive and tests_browser_money.ALeaverPaidFromMoneyPaidTests: 19 tests OK, run after npm run build.
- apps.hr: 796 tests. The one failure was the query count above, fixed afterwards. After the fix, these were re-run and are OK: BankFileTests, tests_attendance, tests_registers, tests_dated_figures, tests_review_people, apps.e2e.tests_plant_month, tests_browser_payroll_drive, and the hr4 browser test (87 + 40 + 33 tests).
- apps.web.tests, tests_checks, tests_load_demo and apps.accounting.tests_payment_settles: 62 tests.
  - NoAbsenceIsAskedOfWhatIsShownTests failed on my own `get_by_role("link", ...).to_have_count(0)`. It now counts `a` by text once the page shows Paid; re-run OK.
  - Seven tests_load_demo classes error on the date alone, not on this change: on 25 Dec the demo's leave request runs 30 Dec to 1 Jan, and it is refused for crossing the year end. It is in the defects below.
- vitest (payroll): 13 passed. tsc -b: clean.
- audit_invariants: "No invariant findings."
- makemigrations --check: "No changes detected".

## Defects seen, not fixed

- rule | frontend/src/modules/payroll/ShortfallSettlementForm.tsx | Owed back has no Advance field. An advance or loan a leaver's final pay could not take all of (O262) can be paid back or written off only through the API, although ShortfallSettlementSerializer accepts `advance`.
- books | apps/hr/settlement.py:571 | pay() checks the payment against the company's net pay payable as it is now, not the account post() credited (settlement.py:505). The settlement keeps no posted net pay account. If the setting changes between post and pay, the payment against the account that holds the debt is refused and one against the new account is accepted. The serializer's net_pay_account (which Make the payment fills in) reads the same live setting.
- crash | apps/web/management/commands/load_demo.py:1573 | Lakshmi's earned leave runs day(5) to day(7) from today. Loaded on 25 or 26 December it crosses the year end and LeaveRequest refuses it ("This leave crosses a year end..."), so load_demo fails, and so do the seven tests_load_demo classes, on those days (seen 25-12-2026).
- Note, not a defect: apps/web/tests_browser_attendance.py is outside my files. I changed two of its expected sentences in c366660e because it pins the PunchFile and punch-file wording that commit changes. The test is green with the change.
- Note: the hr4 morning-check row for apps/web/checks.py that the previous round proposed was withdrawn by its author in 2e75a55e (overtime_nothing_pays was deleted). The run now carries the warning, so nothing was added to checks.py.

## Review 2: the sibling payment pickers (hr0's shape)

The finding was still true at 2e75a55e and at c366660e. Four pickers asked /api/accounting/payments/ with no query:
- Owed back's "Paid back by" (ShortfallSettlementForm.tsx:12);
- the advance's "Paid by" (AdvanceForm.tsx:7);
- the bank file's "Paid by" and "Received back by" (SalaryFileForm.tsx:7).

With HEAD's forms, each picker in the new browser tests listed 5 payments where 1 could be taken.

**Why the forms could not just add the filters.** The forms hold hr ids only (slip, employee, component, file). The payments list wants a party id and an account id. RecordScreen does not pass the picked row on to the other fields, and that file is shared, not mine.

**The fix: commit 656abdb3, "review2: the pay side's payment pickers offer what the record's own check takes, through one shared rule".**
- New read-only endpoint `/api/hr/payments/` (apps/hr/pay_api.py PayingPaymentViewSet, a subclass of accounting's PaymentViewSet).
  - It keeps the payments list's own filters and lists the base currency only.
  - It adds filters that take hr ids: ?employee, ?recovered_by, ?owed_back_on, ?paying, ?returning.
  - A filter that is named but left empty offers nothing.
  - Only the list is narrowed. Reading one payment by id (what the picker does to show a chosen payment's label) is not.
  - get_extra_actions() returns []: the payment's PDF, email and void stay on accounting's list.
- New shared helper `frontend/src/modules/payroll/payments.ts` paymentPick(), which always asks unapplied=true.
  - Used by Owed back, the advance, the bank file (both pickers) and the settlement's Pay (hr0's picker now goes through it too).
  - Label: "number · amount · date · party".
  - The advance form now asks "Recovered by" before "Paid by".

**Tests, each watched failing without the fix:**
- Browser tests as the Controller, in apps/web/tests_browser_payroll_screens.py:
  - OwedBackPaidBackFromTheScreenTests
  - AnAdvanceIsOfferedWhatGivesItTests
  - ABankFileIsOfferedWhatPaysItAndWhatCameBackTests (uses tests_browser_people's fixture)

  With HEAD's forms rebuilt, each failed with "Locator expected to have count '1'. Actual value: 5".
- API tests:
  - OwedBackIsOfferedWhatPaysItBackTests
  - apps.hr.tests_settlement.PayingPaymentsAreWhatEachPaySideCheckTakesTests (two tests)

  With the account narrowing taken out of the endpoint: "Lists differ: [4, 1] != [1]" and "[4, 2] != [2]".

Figures: calc_w1g-hr/review2_payment_pickers.py.

**Checks on this tree:**
- Browser: the three new tests, ALeaverSettledFromTheScreensTests, OwedBackPicksTheLeaversFinalSlipTests and tests_browser_people.PayrollScreensInTheBrowserTests (which drives the bank file and the advance as before). All green after npm run build.
- apps.web.tests, apps.web.tests_checks and apps.core.tests_roles: 73 OK.
- apps.hr: 798 tests OK. apps.web.tests_browser_payroll_screens: 16 tests OK, none skipped.
- audit_invariants: "No invariant findings."
- makemigrations --check: "No changes detected".
- tsc -b: clean. vitest (payroll): 13 passed.

**Defects seen, not fixed:**
- rule | frontend/src/modules/payroll/RemittanceForm.tsx:5 | The remittance's "Paid by" asks only direction=disbursement and posted=true.
  - It offers voided payments, payments against accounts other than "Owed into", and payments a slip or file already took. The server refuses only after the pick.
  - It cannot just ask unapplied=true. StatutoryRemittance is registered as a taking field (apps/hr/apps.py:80), yet one payment may cover several remittances (payroll.py:2823 counts what is "already accounted"). So a payment one remittance took partly reads as applied, and a second remittance could no longer pick it.
- minor | frontend/src/views/RecordScreen.tsx:373 | The pick editor drops the row RecordPicker hands to onChange (`onChange={(next) => set(next)}`).
  - So no later field can narrow by an attribute of a picked record (its party, its account). That is why the pay side needed a server endpoint taking hr ids.
  - Suggested change: keep the picked row per field key and pass it to a `fields` function as a second argument. Shared file, so not changed here.
