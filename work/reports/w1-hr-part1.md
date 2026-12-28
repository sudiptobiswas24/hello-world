# w1-hr, part 1 (HR builder)

Worktree /home/user/work/w1-hr, from d5f9b1e4. Calc folder /home/user/work/calc_w1-hr.

## O719 — commit 136d1bb3
Leave policies and allowances made on screens and in the admin; leave year end (carry and lapse) with its reverse;
leave kinds maternity, ESI benefit, half pay. Row O719 deleted in the same commit.

- Built: apps/hr/leave_year.py (LeaveYearClose, LeaveYearCloseLine, refuse_if_closed shared by every request and
  entitlement path), apps/hr/leave_api.py (policies, entitlements, year closes), admin for LeavePolicy (with the
  kept years read-only), LeaveEntitlement and LeaveYearClose (read-only). LeaveEntitlement.days may be blank (the
  policy's). Payslip.half_paid_days: half of each half-pay day off the paid days, none off the ECR/ESIC days.
- Screens: Leave policies (now editable), Leave allowances, Leave year ends (Close, Reopen, lines panel); leave
  types shared with the leave form. Registry and groups lines added.
- Roles: HR Admin makes policies, allowances, closes and reopens; Payroll Officer reads them.
- Driven through the API as the roles (apps/hr/tests_leave_year.py): HR Admin POST/PATCH policies and allowances,
  POST a close, PATCH a closed carry (400), POST reopen; Payroll Officer reads closes and is refused a close (403);
  Employee Self Service reads policies, refused a policy and a close (403).
- Failed without the fix: test_hr_makes_a_policy_and_an_allowance_through_the_api, "405 != 201" on POST
  /api/hr/leave-policies/ (the viewset was read-only); the close tests had no endpoint.
- Figures (o719_year_end.py): EL 18, carry 10. Asha 13 left: 10 carried, 3 lapsed, next year 28. Bimal 3/0, 21.
  Chitra (joined 1 July) 9.07 carried, 27.07. Reopen after Asha took 20 next year: refused, leaves -2.
  Half pay: 4,400 with 5 half-pay days of 22: 3,900.00, NCP 0.
- Lanes: apps.hr 732 OK; apps.web.tests 26 run, the two failures were the then-untracked O720 screens (not in
  the commit), the group failure fixed in the commit; apps.core.tests_roles + tests_leave_year 41 OK;
  audit_invariants: no findings on the committed files (two on the untracked arrears.py, fixed before O720);
  makemigrations --check clean; tsc and vitest 96 OK.

## O720 — commit b4c5aa94
A pay revision dated back into paid months; arrears per month paid on the next run; section 89 data; withdraw.
Row O720 deleted in the same commit.

- Built: apps/hr/arrears.py (PayRevision, ArrearsMonth, arrears_owed), arrears lines in Payslip.work_out (a line
  of the component, so PF/ESI/tax take it), months linked to the paying slip at calculate, settled when its run
  posts, owed again when it is voided. EmployeeCompensation's paid-to rule steps aside only for the revision.
  PayRun.void refuses a run whose months' arrears another posted run paid. Screen: People > Pay revisions
  (Withdraw action, arrears by month panel with the tax year it relates to and the year received).
- Driven through the API as the Payroll Officer: POST /api/hr/pay-revisions/ (201, three months 1,100 each, tax
  years 2025 and 2026), POST withdraw (200); Employee Self Service refused the list (403).
- Failed without the fix: closing the old rate inside its paid months is refused by EmployeeCompensation.save
  ("... was paid on it to 2026-05-31; it cannot end before that."); the tests import the new model.
- Figures (o720_arrears.py): 4,400 to 5,500 from 1 March, March-May paid: June 8,800.00, July 5,500.00.
- Lanes: apps.hr 737 OK, apps.web.tests + tests_roles 57 OK, tsc + vitest 96 OK, audit no findings after the
  delete() hold fix, makemigrations --check clean.
- Limits (not built): a revision only of a fixed earning, only upwards, only from a paid period's first day. A
  rate revised downwards, or into the middle of a paid period, is refused with words. PF on arrears is taken in
  the month paid, under that month's ceiling (to confirm with the accountant: EPFO wants arrears' PF against the
  months they belong to, via a supplementary ECR). Form 10E itself is not generated; the data is on each month.

## L33 — commit 0c486a5c (L33 not struck: see "Not built")
- Built: apps/hr/minimum_wages.py. PayRun.post holds each slip of a person under a notification (work state,
  scheduled employment, skill) to the confirmed minimum on the period's last day, for the run's share of a month
  and the days it pays: basic and DA (components marked ordinary wages; a plant that marks none, the slip's
  earnings), less arrears of earlier months. ContractWorker carries state, employment, zone, skill; its daily wage
  is held to the month over 26 on joining and on any change; ?below_minimum=true lists who a later revision left
  short. The worker adder on the contractor screen sends the four fields.
- Failed without the fix: test_it_is_refused_at_post_with_the_shortfall_named, "ValidationError not raised".
- Figures (l33_minimum_wage.py): 9,500 vs 10,000 short by 500; 17 of 22 days, 7,340.91 vs 7,727.27 short by
  386.36; fortnight 1-15 Oct held to 4,596.77; daily 384.62, 380 short by 4.62, 300 short by 84.62.
- Test changed (mistake 7, decided): tests_statutory_seed's bonus-ceiling test posted a worker at 9,000 under a
  10,558 minimum. The wage is illegal, so that person's run is now calculated and its post asserted refused
  ("short by 1558"); the bonus figures asserted are unchanged. The first version of the check held a fortnight's
  run to a whole month (p18 failed): that was the code, fixed by the run's share of the month.
- Not built / to confirm: the 26-day divisor for daily rates (the accountant to confirm per notification); a
  person with no scheduled employment set is not checked, and a contract worker with no skill set is not checked
  (existing rows and fixtures carry none; making them required is a data step for the plant); the plant-wide
  listing of payslips below a later-revised minimum is not built (a posted slip is a fact, the next run is held).
- Lanes: the four affected hr modules 53 OK after the two fixes; the full apps.hr lane before them 743 with the 9
  errors named above and nothing else; apps.web.tests + tests_roles + apps.imports 163 OK; hr --tag migration 3
  OK (0049-0051); audit_invariants no findings; makemigrations --check clean; tsc + vitest 96 OK.

## Commits
- 136d1bb3 O719 (row deleted)
- b4c5aa94 O720 (row deleted)
- 0c486a5c L33 (row kept: not complete)

## Not done in this part
- Not driven in the browser on load_demo, and no browser test written: the screens (Leave policies, Leave
  allowances, Leave year ends, Pay revisions, the worker adder) are covered by tsc, the registry/group/link tests
  and the API tests as the roles only. Part 2 should drive them as HR Admin and Payroll Officer.
- No race() test on PostgreSQL for the year close or the revision (both hold the people and lock rows in key
  order; SQLite proves nothing about it).
- Leave: maternity counts working days like any leave (the Act counts 26 weeks of calendar days); a policy's
  accrues_monthly or carry limit edited after a close would restate nothing (the close kept its figures) but the
  closed year's balance screen would read the new rule.

## Defects seen, not fixed
- apps/hr/payroll.py work_out / statutory registers: arrears lines are lines of the component, so a register or
  ECR that sums the component per month files the arrears as that month's wages (PF on arrears under the paying
  month's 15,000 ceiling). EPFO expects arrears filed against their own months. Kind: rule, to confirm.
