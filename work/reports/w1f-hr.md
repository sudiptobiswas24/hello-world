# w1f-hr: browser-drive findings hr2, hr3, hr4, hr7, hr8, hr10 to hr14 (HR side)

Worktree /home/user/work/w1f-hr, based on 42e00fe8. Calc folder /home/user/work/calc_w1f-hr
(hr2_payslip.py, hr4_overtime.py, hr8_settlement.py). No push. No RISKS row closed: none of these findings
had an O row.

## Commits

Tip 1eb6840e on 42e00fe8, five commits:

1. aa0acebf `drive: hr2 hr3` a payslip opens from its run, and four lists draw New
2. b5781afc `drive: hr4` overtime nothing on the person's pay pays is said by the run
3. f4e8f9b4 `drive: hr7 hr8 hr14` three sentences the leave year, settlement and punch file got wrong
4. e6232925 `drive: hr11` the labour registers end in their totals, dates and hours written as elsewhere
5. 1eb6840e `drive: hr10 hr12 hr13 hr14` the payroll screens' own words, dates and lists

The suites ran on the final tree; the commits were then split out of it by hunk, so the intermediate commits
were not each run on their own.

## What each fix does, and the test that failed without it

**hr2** (dead-end). Each slip row on a pay run is now a link to a new payslip screen,
`/app/payroll/payslips/:id` (frontend/src/modules/payroll/PayslipForm.tsx; registry entry `payslips`, hidden,
read under hr.view_payslip, the list Payslips.tsx as its load). It shows the earnings, deductions and employer
lines (arrears lines included, as the PDF lists them: description, component, quantity, amount), the totals, a
PDF link to /api/hr/payslips/{id}/pdf/ and a link back to the run. `_slip()` in apps/hr/payroll_views.py now
returns run_number, run_name, run_status, period_start, period_end and pay_date.
Test: apps/web/tests_browser_payroll_drive.py APayslipOpenedFromItsRunTests, as the Payroll Officer: SAL 4,400
revised to 5,500 from 1 March with March to May paid; June's slip shows three arrears lines of 1,100.00, SAL
5,500.00, gross 8,800.00, the PDF answers 200 application/pdf. Without the fix:
`Locator.click: Timeout 30000ms exceeded. - waiting for get_by_role("link", name=re.compile(r"R1\s+R1"))`.

**hr3** (dead-end). LeavePolicies, LeaveEntitlements, LeaveYearCloses and PayRevisions pass ListView's
`create`, with the permission the registry declares. Test: TheNewButtonOnTheLeaveAndRevisionListsTests, the HR
Admin on the three leave lists and the Payroll Officer on pay revisions click New and land on /new; the Payroll
Officer sees no New on leave policies. Without the fix:
`Locator.click: Timeout 30000ms exceeded. - waiting for get_by_role("link", name="New", exact=True)`.

**hr4** (rule). `overtime_nothing_pays(start, end, employees=None)` in apps/hr/attendance.py: register overtime,
less hours taken as time off, on days no active overtime-basis row (overtime or ot_ordinary) of the person's is
in force. `PayRun.overtime_unpaid()` words it, one sentence a person ("W1 W1: overtime on the register
(20-10-2026 2 h) is paid by nothing on their pay. Add an overtime component to their pay, or the hours go
unpaid."); the calculate action returns it as `overtime_unpaid`; PayRunForm's toast appends it after the levies
not taken. The attendance form's hint no longer promises the overtime rate.
Tests: tests_attendance OnThePayslipTests.test_overtime_nothing_pays_is_said_by_the_run (through the API as the
Payroll Officer; the row ending on the 15th pays 4 h on the 8th, 500.00, and not 2 h on the 20th; a row from the
16th silences it). Without the fix: `KeyError: 'overtime_unpaid'`. Browser:
OvertimeNothingPaysIsSaidWhereTheRunIsMadeTests; without the toast change: `Locator expected to be visible ...
waiting for locator(".toast").filter(has_text="W1 W1: overtime on the register (20-10-2026 2 h) is paid by
nothing on their pay.")`.
The morning-check row is NOT built: apps/web/checks.py is not mine, and a helper in apps/hr with no caller is
an audit_invariants finding ("uncalled helper"), so I took it out. The exact change is in "Left" below.

**hr7** (wording). refuse_if_closed no longer appends " it"; LeaveRequest._check_year_open passes
`f"{doing} it"` itself. Test: tests_leave_year test_a_closed_years_leave_and_allowances_stand pins the
allowance sentence ending "...to change its allowances." through the API as HR Admin and the leave request's
"...to change leave in it.". Without the fix: `AssertionError: False is not true : ['EL leave for 2025 is
closed: ... Reopen 2025 under Leave year ends to change its allowances it.']`.

**hr8** (wording). settlement.ENCASHED / encashed(policy) is the one rule for what is paid out on leaving, read by
`_leave` and by the refusal. A policy not paid out says: "CL leave for 2025 is not closed. CL is not paid out on
leaving, but closing 2025 writes what J - J carries into 2026, and that close is refused once this settlement
stands. Close CL 2025 first." The EL sentence is unchanged. Test: tests_settlement
TheYearOpenRefusalSaysWhatIsPaidTests (and after closing CL the settlement pays EL alone, 15.41 days, calc
hr8_settlement.py). Without the fix: `... not found in "{'employee': ['CL leave for 2025 is not closed: what J - J
carries from it into 2026 is part of the leave they are paid for on leaving. Close CL 2025 first.']}"`.

**hr14** (wording). A half punch on a day already entered goes to `kept` ("...punched in only; the day is
entered already and is kept as entered.") instead of `to_enter`; the HalfPunch is still kept, so deleting the
day reopens it in the morning checks (the reverse path O734 relies on). Half punch times show to the minute.
Test: tests_o734 test_a_half_punch_on_a_day_entered_already_is_not_sent_to_be_entered. Without the fix:
`AssertionError: Lists differ: [(3, 'W1 - W1 on 2026-10-06 punched in only.')] != []`.

**hr11** (wording). Each register carries `totals` from the server (Decimal sums): muster present, leave,
absent, unmarked; wages gross, net and each earning and deduction by code; overtime hours, taken off and paid.
LabourRegisters.tsx draws a Total row, writes paid_on and the overtime day with date(), and hours at two places.
Test: tests_registers TheRegistersTests (muster 2.5 / 1.5 / 1; overtime 3 h, 0 off, 375.00 paid; wages totals equal
the run's gross and net). Without the fix: `KeyError: 'totals'`.

**hr10** (module side). PayComponentViewSet takes `?revisable=true` (components with an open rate,
effective_to null, on anybody's pay; declared in extra_params); PayRevisionForm asks for it, and writes its
heading date with date(). Test: tests_arrears ThePayrollOfficerRevisesThroughTheApiTests (BON, a fixed earning
nobody is paid, is left out and refused). Without the fix: `AssertionError: Lists differ: ['SAL', 'BON'] !=
['SAL']`.

**hr12** (module side). SalaryAdvance.label(): "Salary advance of 5,000.00, recovered from 01-12-2026"; the
settlement's recoveries panel (advance_label) and the worksheet preview's recoveries (new `label`) both read it.
The worksheet writes left_on and due_on with date(). Test: tests_settlement TheApiTests. Without the fix:
`AssertionError: Lists differ: [{'advance': 1, 'amount': '3702.74'}] != [{'advance': 1, 'label': 'Salary advance
of 5,000.00, reco[40 chars]74'}]`.

**hr13** (module side). models.days_said ("1 day", "1.5 days") in comp-off's __str__, its void refusal and the
comp-off leave refusal; comp-off's name writes its day dd-mm-yyyy. CompOffForm's badge ("1 day, take by 28 Feb
2027") and heading, AccidentForm's heading, badge and Form 18 days (date()) and due moment (dateTime(); the server
now returns the moment, not a preformatted string), SettlementForm's "Due" badge. The accident's "Returned to
work" toast says "Return to work entered" or "Return to work taken off". Form 18's ESI insurance number was read
from pay_details (no such field, always blank); it is Employee.esi_number now.
Tests: tests_registers CompOffIsTakenWithinItsOwnMonthsTests (pins "for 1 day of this request", the void sentence
and str(grant)); without the fix: `'for 1 day of this request' not found in "['W1 - W1 has no comp-off earned
before and still to be taken on 06-01-2027 for 1.00 day(s) of this request.']"`. tests_people_records
AccidentTests: without the fix `AssertionError: '' != '3110045672'`. frontend words.test.ts pins daysSaid and clock.

## Checks run (final tree)

- apps.hr whole app, fastsettings, --parallel 1: Ran 792 tests, OK. The only edit after it took out the unwired
  helper and its assertions; tests_attendance was run again afterwards: 16 OK.
- apps.web.tests + tests_browser_payroll_drive + tests_browser_sweep.PayrollSweepTests + tests_browser_people +
  tests_browser_attendance + tests_browser_leave, after a fresh `npm run build`, with Chromium: Ran 46 tests, OK.
  On the first run apps.web.tests caught my draft asking an absent link by role
  (NoAbsenceIsAskedOfWhatIsShownTests); it uses self.links() now. That first run hit the one-hour background
  limit inside the whole sweep and was stopped, not failed; I ran the payroll sweep again on its own, as listed.
- Each new browser test failed without its fix (quoted above) and passed with it.
- makemigrations --check: No changes detected. audit_invariants: No invariant findings (the first run found
  "uncalled helper: hr.overtime_unpaid_days()", which is why it was taken out; see Left 1).
- tsc -b clean; vitest run: 98 passed.
- Not done: the demo plant drive (load_demo) in a browser by hand. The flows were driven only by the browser
  tests above, as the Payroll Officer and the HR Admin. The payslip PDF was fetched only for status and
  content type.

## Left (not mine to change, or not done)

1. **Morning check for unpaid overtime (hr4): withdrawn after review.** The row proposed here called
   attendance.overtime_nothing_pays, which review commit 2e9df076 deletes: whether overtime is paid is known only
   when a slip is worked out (an ordinary-rate row in force pays nothing with no ordinary wages marked), and the
   run says it then. Do not build that row; a morning check could only guess from the rows.
2. **Settlement Pay**: the Accounts fixer's money side is not in this worktree. SettlementForm already has a Pay
   action that picks an existing posted payment out against net pay payable; making that payment from the
   settlement needs accounting code. Not done.
3. **Platform parts of hr10/hr12/hr13** (frontend/src/views, api, styles; the platform fixer): `.pill`'s
   text-transform: capitalize (re-cases the clerk's own void reason); ReportView's "All" option on non-required
   choices (the worksheet's "Notice, days" and "By") and ErrorPanel's "Try again" on a 400 refusal; labelFor()
   prefixing toasts with the server field name ("Effective from:" where the form says "Applies from").

## Defects seen and not fixed

- apps/hr/attendance.py `_punch`, message text: the punch file's messages write the day ISO ("on 2026-12-22")
  while the app's refusals write dd-mm-yyyy. Wording.
- apps/hr/models.py:1288 (leave balance refusal) and apps/hr/payroll.py:1519 still say "day(s)"; frontend
  PunchFile.tsx:55 "row(s) ... day(s) new". Wording; left because a test (tests_leave.py:549,
  tests_browser_attendance.py:58) pins them and they were outside these findings.
- SettlementForm.tsx `Number(row.net) > 0` in Pay's `when`: a money string through Number(), against the
  checklist (works for these figures). Kind: rule of the codebase.
- The run's overtime and levy warnings live only in the calculate response (a toast); reopening a calculated run
  shows neither. Kind: wording/visibility.

## Review round (hr4)

Commit 2e9df076 `review: hr4` overtime is said unpaid from the hours the slip's lines paid, not from a row in force.
Tip 2e9df076 on 1eb6840e. Calc: /home/user/work/calc_w1f-hr/review_hr4_ordinary.py.

**Finding confirmed.** Reproduced as tests_attendance OnThePayslipTests.test_overtime_a_row_in_force_pays_nothing_
for_is_said_by_the_run (the probe's numbers: OT row removed, OTX ot_ordinary at 1, SAL not ordinary wages, 2 h
on 20 Oct, calculated through the API as the Payroll Officer): before the fix `overtime_unpaid` was `[]`, gross
13,500.00, lines [SAL].

**Fix.** Each overtime line now carries the hours it paid as `quantity`: a per-hour line (quantity was None) its
hours; an ordinary-rate line only the hours of days on which some ordinary wages were in force (it carried every
hour before, so with the salary ending on the 15th its rate read 62.5000 for 125.0000). PayRun.overtime_unpaid()
compares each slip's register hours (attendance.paid_overtime, less time off) with the sum of its overtime
earning lines' quantity (by the line's frozen basis) and words the gap. The sentence states both causes:
"W1 W1: overtime on the register (20-10-2026 2 h) is paid nothing on their payslip. Overtime is paid by an
overtime component in force on the day, and one at the ordinary rate only while a component marked as ordinary
wages is in force too." When some hours were paid: "W1 W1: 2 h of the overtime on the register (08-10-2026 4 h,
20-10-2026 2 h) is paid nothing ...". The lines carry hours in total, not by day, so a partly paid slip lists
every register day and the hours short, not which day went unpaid. attendance.overtime_nothing_pays (the
row-coverage guess) is deleted. PayComponentForm now offers the basis "Overtime hours at the multiple of the
ordinary rate of wages" and the "Ordinary wages" mark: the screen offered neither, so the advice could not be
followed on screen and a wage made there could never be ordinary wages.

**Tests that failed without it.**
- test_overtime_a_row_in_force_pays_nothing_for_is_said_by_the_run: `Lists differ: [] != ['W1 W1: overtime on
  the register (20-10-2026 2 h) is paid nothing on their payslip. ...']`. After SAL is marked: OTX 250.00, 2 h,
  rate 125.0000, nothing said.
- test_overtime_at_the_ordinary_rate_carries_only_the_hours_it_paid (SAL ordinary, ends 15 Oct; 2 h on the 8th
  and 20th): `Lists differ: [] != ['W1 W1: 2 h of the overtime on the register (08-10-2026 2 h, 20-10-2026 2 h)
  ...']`; the line is 250.00 for 2.0000 h at 125.0000.
- test_overtime_nothing_pays_is_said_by_the_run (existing, rewritten for the new words; the per-hour line now
  carries 4.0000 h).
- Browser OvertimeNothingPaysIsSaidWhereTheRunIsMadeTests.test_overtime_a_row_pays_nothing_for_is_said_and_the_
  wage_is_marked_on_screen (Payroll Officer: Work it out, the toast, mark the salary "Ordinary wages" on its
  screen, Save, Work it out, no such toast, OTX 250.00 for 2 h). Without the server fix: `Locator expected to be
  visible ... has_text="W1 W1: overtime on the register (20-10-2026 2 h) is paid nothing on their payslip."`;
  without the form change: `Locator.check: Timeout 30000ms exceeded. waiting for get_by_label("Ordinary wages")`.
- vitest PayComponentForm.test.tsx "offers overtime at the ordinary rate and the mark of ordinary wages":
  `expected null not to be null` without the form change.

**Runs on the committed tree.** apps.hr 794 tests OK (fastsettings, --exclude-tag migration, --parallel 1);
apps.web.tests_browser_payroll_drive + apps.web.tests 30 OK, none skipped (fresh npm run build); audit_invariants
"No invariant findings."; makemigrations --check "No changes detected"; tsc -b clean; vitest 99 passed.

**Effects to know.**
- A run worked out before this change and posted after it is refused once by check_current ("its lines are not
  made up as they were"): its per-hour overtime lines carry quantity None and now work out with the hours. Work
  it out again and post. Posted runs are untouched.
- PayslipLine.quantity's help_text still says "On piece work, the units ..."; it now also holds overtime hours
  (ot_ordinary lines did before this change too). Changing help_text needs a migration; left.
- Two overtime components in force on one day both pay it, and the run says nothing (the lines' hours exceed the
  register's). Not silence about unpaid hours, so outside hr4; seen, not fixed.
- An ordinary-rate component with two rows whose first row's share rounds to 0 at the component's rounding (a
  rupee) drops that line, so its hours read as unpaid although the next line's rounding took the money. Needs
  under half a rupee of overtime on a row; seen, not fixed.
- Not driven on the demo plant by hand (load_demo); driven only by the browser tests as the Payroll Officer.

