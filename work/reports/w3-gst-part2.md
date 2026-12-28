# w3-gst part 2: TDS interest and the s.234E fee, GSTR-9 and 9C, the statutory calendar

Worktree /home/user/work/w3-gst (made at ce0df551; part 1 is 99cb0e77). Calculations, refusals first:
/home/user/work/calc_w3-gst/part2.py (TDS interest, the fee, due dates, the calendar) and
/home/user/work/calc_w3-gst/gstr9.py (every GSTR-9 and 9C figure the tests use, worked from the documents by hand),
/home/user/work/calc_w3-gst/fees_other_forms.py (the 24Q and 27EQ fees and their caps).

This part was built by three builders in turn. The first two were stopped by usage limits (15:19 and 18:35 UTC on
26 December), and the machine restarted at 20:37 with all of it uncommitted. I resumed it as they left it and did
not start over. I re-ran every test myself (their last runs had been on an earlier tree, and two of them had failed).
I closed the gaps listed in section 4 and committed it as one commit on 99cb0e77: cd0e7172. Not pushed.
No O row closed. L30 is cut down to what is left (see 6).

## 1. TDS interest (s.201(1A)) and the s.234E fee, paid through the challan path

### 1.1 Figures and days as dated rows (apps/accounting/dated_rates.py, apps/accounting/tds.py; accounting 0053)

- `DueDateRule`: obligation, region (for professional tax), first period it applies to, month of the period it
  is for (0 for every month), months after the period, day (31 reads as the month's last day), the advance-tax
  share, authority, confirmed by. Seeded from statutory/due_dates.csv (each row with its source) the first time an
  obligation is read, then kept and confirmed on Settings > Due dates. An extension by notification is a new row
  from its period: the calendar moves without a release. `statutory_due(obligation, period_start, region="")`
  reads the day. GSTR-3B's due day (setoff.due_date) and the TDS deposit day (purchasing deposit_due) read it now:
  the constants are gone.
- `TdsFigure`: interest a month for late deduction (1%), for late deposit (1.5%), the fee a day (200). Seeded from
  statutory/tds_figures.csv, each with its section. Confirmed as the TDS rates are; a row a charge was worked at
  is not edited.
- `TdsStatement`: a quarter's 24Q/26Q/27Q/27EQ recorded as filed, with its 15-digit receipt. Recorded once, after
  the quarter ends and not on a day to come; never edited or deleted (a correction statement is the portal's).
  The day it was filed decides the fee.
- `months_or_part(from, to)`: the law's months, counted from the start day (31 Jan to 28 Feb is one month), part of
  a month a month (rule 119A(b)). TRACES counts calendar months; the screen shows what TRACES would ask beside it
  where the two differ (a question for the tax adviser, section 5).

### 1.2 What is owed, booked, paid and taken back (apps/purchasing/tds.py; purchasing 0109)

- `interest_owed(deduction, as_of)`: (i) deducted late, from the bill's day (the vendor credited) to the day it
  was deducted, at 1% a month or part; (ii) deposited late, from the day deducted to the day a live challan paid
  it over, at 1.5% a month or part. The base is the tax with any part of a hundred ignored (rule 119A(c)): 1,234
  works as 1,200. Unpaid past its deposit day the interest is shown running to the day asked, and cannot be booked
  until the tax is paid.
- `fee_owed(form, quarter)`: 200 a day from the day after the due date to the day filed (or the day asked), capped
  at the tax the quarter's statement deducted or collected: 26Q from the deductions, 24Q from payroll's slips and
  settlements, 27EQ from the collections net of what credit notes gave back. 27Q is not kept and says so.
- `TdsCharge`: one booking of interest or a fee. It keeps what it was worked from (days, months, rate, base, due
  date and its rule, the figure row, the payable account), Dr the chosen expense account and Cr the section's TDS
  payable. A later booking books only the difference (a fee booked before filing and topped up after). Reversed
  at `correction_date()`, refused while a live challan pays it. A deduction with interest booked on it is not
  reversed before the interest is. Never edited or deleted.
- Paid by `TdsChallan.pay_charges` through `challans.pay_over`, the counterfoil checked as for tax. Voiding the
  challan frees the charges, so they read as owed again.

Dates in the tests (part2.py): deductions on 31 Jan (a February of 28 days), 30 Apr (a month of 30) and 31 May (a
month of 31), each paid on its due day (nothing owed) and one day late (one month: 18.00, 75.00, 30.00), and into
the month after (36.00, 150.00, 60.00); March due 30 April (paid then, nothing; 1 May, two months, 300.00); late
deduction 10 Jun to 20 Aug, three months, 90.00. The fee filed on the due day (nothing), one day late (200), at the
cap (61 days, 12,200, capped at 10,000) and as a top-up (200 booked unfiled, filed two days later: 400 more).

### 1.3 Screens

| Screen | Path | Who |
|---|---|---|
| TDS interest and fees owed | /accounts/tds-charges-owed | AP Manager books from it; Controller reads (not offered Book) |
| TDS interest and fees | /accounts/tds-charges | AP Manager books and reverses; Controller reads |
| Pay TDS interest and fees | /accounts/tds-charge-challans/new | AP Manager |
| TDS statements filed | /accounts/tds-statements | AP Manager records; Controller reads |
| Due dates | /settings/due-dates | Controller keeps and confirms; AP Manager, GST Officer, Payroll Officer read |
| TDS figures | /settings/tds-figures | Controller keeps and confirms; AP Manager reads |

## 2. GSTR-9 and GSTR-9C (apps/gst/annual.py, annual_api.py; gst 0021)

### 2.1 GSTR-9, compiled

`gstr9(start)` is refused until the year has ended. It reads the twelve months through returns.reported (as filed
where the filing is kept with its figures, else from the books) and says which for each month.

- Table 4 (from GSTR-1): B2C, B2B, exports and SEZ with payment, advances; credit and debit notes in 4I and 4J;
  notes against B2C netted into 4A as the portal nets them.
- Table 5: exports and SEZ without payment, nil, exempt and non-GST with their notes; 5N = 4N + 5M - 4G.
- Tables 6 to 8: 6A is 3B's 4A; 6B inputs; 6D reverse charge; 6E imports; 6H reclaimed; 7A rule 37, 7E s.17(5);
  8A GSTR-2B; 8B = 6B + 6H; 8C this year's bills claimed in the next year's returns; 8F s.16(4) lapsed.
- Table 9: what each month's set-off kept as used and paid in cash, with interest and late fee.
- Part V, each row flagged "Next year's": tables 10 and 11 are debit and credit notes on this year's invoices dated
  from 1 April to the cut-off; 12 reversals of this year's credit in those months; 13 this year's bills claimed in
  them. The cut-off is 30 November after the year, or the day GSTR-9 was filed if earlier (s.16(4), s.34(2) as the
  Finance Act 2022 amended them). A credit note on this year's invoice dated after the cut-off is flagged in the
  warnings as reducing no tax and is in no table.
- Tables 14 (differential tax), 16A (from composition dealers), 17 and 18 (HSN outward and inward), 19 (late fee).
- What these books do not keep is listed in `not_kept` and those figures stay at nothing (4E/5C, amendments, the
  6B split, 6F/6G/6K-6M, 7B-7D/7F/7G, 8E, 15, 16B/16C).

### 2.2 GSTR-9C, reconciled

`gstr9c(start)` reads GSTR-9 as filed (or compiled) and the annual accounts (accounting.annual.profit_and_loss):
5A revenue from operations; 5C advances; 5E credit notes after the year that the return reflects; 5O debit notes
after the year and revenue booked by journal with no invoice behind it, each by its entry; 5P adjusted, 5Q the
return's, 5R the difference. Table 6 lists each difference with its cause. Table 7 taxable turnover; table 9 tax
by rate from the books against table 9 paid (P, Q, R); table 12 input credit from the books (regular suppliers,
no RCM or nil) less next-year claims against 7J; table 13 the reasons.

GSTR-9 reads 32 months (twelve GSTR-1, twelve GSTR-3B and up to eight of the next year's 3B for Part V); it calls
`reported(..., compare=False)`, which returns the same figures without compiling each filed month again for the
warnings GSTR-9 does not show (about 9 s to under 2 s in the test year).

### 2.3 Filing record, JSON, screen, Excel

- `AnnualReturnFiled`: return (GSTR-9 or 9C), year, filed on, ARN; the figures as compiled at that moment are kept
  (`figures`, set by the system), so the return reads as filed from then on (mistake 4: a later note moves a fresh
  compile, 6,000 in table 11, not the filed one's 5,000). Refused: a year not starting 1 April; a day to come or not
  after the year; GSTR-9 before all 24 monthly returns are recorded (the first four missing named, then "and N
  more"); 9C before 9. Never edited or deleted.
- API: GET /api/gst/annual/return/?year=2025-26 (the tables and the screen's rows), /api/gst/annual/return/json/
  (the portal's JSON: GSTN field names, fp "032026", every amount exact), /api/gst/annual/reconciliation/,
  GET/POST /api/gst/annual-returns/. The returns take gst.compile_returns, as the monthly ones do.
- Screens: Accounts > GST > GSTR-9 annual return (table by table, a "Next year's" column, warnings, not kept, the
  JSON link), GSTR-9C reconciliation, Annual returns filed (recorded by the GST Officer, read by the Controller).
  Excel for both through the shared export path (ReportView's Excel button).

## 3. The statutory calendar (apps/gst/duedates.py; GET /api/gst/calendar/?start=&end=)

Every due in a span (at most a year), in date order, each with its state (done, open, late with its days, or not
kept), what is left, the amount outstanding and the screen to act on. Nothing is stored: each row reads the record
that already says so.

| Obligation | Day (dated rows) | Reads |
|---|---|---|
| GSTR-1, GSTR-3B | 11th, 20th | filings recorded; 3B also its standing set-off |
| GSTR-9, 9C | 31 December | annual filings recorded |
| TDS deposit | 7th; 30 April for March | bill deductions of the month not paid over, or paid by a challan since voided; salary TDS from payroll |
| TCS deposit | 7th, March included (rule 37CA: within a week of the month's end) | collections not paid over |
| 24Q, 26Q, 27Q / 27EQ | 31 Jul, 31 Oct, 31 Jan, 31 May / the 15th | statements recorded filed |
| PF, ESI | 15th | payroll's liabilities by account and month, less remittances |
| Professional tax | per state row (Maharashtra: the month's last day) | the same |
| Advance tax | 15 Jun, Sep, Dec, Mar | not kept here: said so, with the year's share due by the day (15/45/75/100%) |

A due whose month is not over reads so and is never late. For PF, ESI and PT, a month with no posted pay run reads
open once payroll has ever owed it. Read by the AP Manager, GST Officer, Payroll Officer and Controller
(accounting.view_duedaterule) at Accounts > Period end > Statutory calendar.

## 4. What I changed on resuming

- The owed report offered "Book" to whoever could read it, the Controller included, who may not book (the API
  refused, but the screen offered it). Book is now shown only with purchasing.add_tdscharge.
- A fee's Book opened the form with nothing but the charge: the statement and quarter had to be typed again, and a
  new form's fee fields could not take a value from the address at all (the blank was built before any charge was
  picked, so it had no fee fields). The form now falls back to the link's charge, and the link carries the
  statement and the quarter.
- Browser test StatementFeeInTheBrowserTests (apps/web/tests_browser_w3gst_tds.py): the AP Manager records 26Q
  for April to June 2026 filed on 2 August (2 days late, no Delete), books the fee from the owed report (400.00 on
  a ceiling of 1,000.00, two days; the form arrives with the quarter filled), and reverses it (expense back to
  nothing); the Controller reads the same row with no Book, while the AP Manager is offered it again. Second test:
  the Controller keeps a TDS figure (1.75% from 1 April 2027), the AP Manager reads it without Confirm, the
  Controller confirms it (1.75 from that day, 1.5 the day before) and deletes it (1.5 stands again).
- The s.234E fee for 24Q and 27EQ: the ceiling registry's own comment said the statutory calendar's module read
  what those statements deducted, but nothing registered them, so their fee was refused in words (mistake 1). apps/gst
  now registers both (duedates.statement_24q from payroll's salary_tds_return, statement_27eq from sales' tcs_return,
  net of give-backs), at startup in gst's apps.py, since accounting may read neither module. The change the
  predecessor's draft asked of hr and sales is therefore not needed. 27Q is not kept and still says so.
- Two races on PostgreSQL (apps/purchasing/tests_tds_charges.py ChargeRaceTests): a fee booked twice at once is
  booked once, and a charge is not reversed while a challan pays it over. The first passed at first even with
  book_fee's lock taken out: 26Q's due dates and the fee's figure were first read inside the race, and seeding them
  takes the company's numbering row, which held the second booking back by accident. The fixture now reads the fee
  once before the race; with the lock taken out the race then fails (both booked), and with it, passes.
- docs/RISKS.md L30 cut down to what is left.

## 5. Tests

Every run below was on this tree, with the mandated command (fastsettings, --exclude-tag migration, --parallel 1),
read by me. The machine carried 11 to 15 test processes from all builders on four cores (load 15 to 23) throughout.

| Run | Result | What |
|---|---|---|
| apps.purchasing.tests_tds_charges, apps.gst.tests_annual | 54 OK, 2 skipped (the races, on SQLite) | refusals; both interests at months of 28, 30 and 31 days and in March, on the due day and one day late, accruing unpaid; top-up; reverse and void; the fee and its cap; as the roles through the API. GSTR-9 tables 4 to 9, 17, 18, Part V, the late credit note, JSON, 9C, kept against fresh, the GST Officer and a clerk |
| apps.gst.tests_duedates | 10 OK | refusals; November (TDS 5 days late, paid, voided, late again; GSTR-1 filed); December; 26Q late and 27EQ's day; PT from a posted run (late, remitted, bounced); the API as four roles and a clerk; the 24Q fee (11,700.00 cap; 2 days, 400.00) and the 27EQ fee (796.00 cap net of a give-back; 1 day, 200.00); 27Q not kept |
| ChargeRaceTests on PostgreSQL (own test database, test_w3gst2) | 2 OK | as section 4; the fee race also run against book_fee without its lock: fails, as it must |
| apps.gst tests_setoff, tests_dated, tests_filed_month, tests_itc, tests_itc04; apps.accounting tests_money_accounts, tests_restatement, tests_setup_books; apps.core tests_roles, tests_review_core_audit, tests_audit_dates, tests_kernel, tests_installments | 284: 283 OK, 1 failure | the failure is accounting.tests_restatement EveryEventAsksTheRestatementTests: sales.BrokerCommission never asks refuse_behind_a_restatement. It reads only files unchanged since ce0df551 (apps/sales, accounting/restatement.py, the test), so it fails on the base as well; see 6 |
| apps.purchasing tests_tds, tests_tds_close, tests_tds_dated, tests_tds_names, tests_challan_cin, tests_review_purch, tests_review_purch_roles, tests_review_statutory, tests_audit; apps.e2e tests_plant_month, tests_races, tests_review_purch_races, tests_probe_review_race; apps.sales tests_tcs, tests_tds, tests_brokers, tests_settlement, tests_audit_round2; apps.web tests, tests_load_demo, tests_export | 749: 564 OK, 185 skipped | the skips are the PostgreSQL race modules (164 + 6 + 16 tests); not run on PostgreSQL here |
| apps.gst + apps.accounting whole, apps.purchasing whole | stopped at 124 and 241 OK, nothing failed | at this load they would have taken six hours or more; replaced by the two targeted runs above |
| apps.web.tests_browser_w3gst_tds, tests_browser_w3gst_annual | 7 OK | AP Manager: interest owed, booked 18.00, paid by challan, voided, reversed; the 26Q fee (above). Controller: a due date and a TDS figure kept, confirmed, deleted; GST Officer and AP Manager only read. GST Officer: GSTR-9 and 9C figures, JSON, Excel, GSTR-9 recorded filed; a clerk not offered it. AP Manager: the calendar's TDS row late, paid, voided |
| StatementFeeInTheBrowserTests with GATE_BROWSER_SLOWDOWN=4 | 2 OK | at load 22. Two earlier runs failed at the second person's sign-in at load 20 to 23 (nav.rail not shown within sign_in's 15 s); the same test passes now with nothing changed, and the pattern is the one TdsInterestInTheBrowserTests already uses |
| frontend tsc -b, npm run build | clean, OK | build after the last TSX edit |
| vitest | 171 of 171 at load 11 to 15, on this tree | an earlier run at load 15 had two 5 s timeouts, in src/forms/Lines.test.tsx (passes alone) and src/shell/commands.test.ts (5.5 s even alone then); neither file is touched here; see 6 |
| screenkeys | 858 writes checked, 0 refused, unread or stale | |
| audit_invariants | No invariant findings | on the committed tree (run after the last edit) |
| makemigrations --check, manage.py check | No changes detected; no issues | |

No data migration, so no MigrationExecutor test was needed.

Demo (apps/web/demo_w3gst.py, already called by load_demo by one line): seeds the due dates and TDS figures, so the
calendar and the TDS screens read them at once. No annual return is recorded filed.

## 6. Left

Statutory questions (the code takes the reading the text supports; each figure is a dated row, so another answer is
a new row, not a release):
- statutory | apps/accounting/tds.py months_or_part | s.201(1A) says "every month or part of a month"; the code counts the law's months from the start day (31 Jan to 28 Feb is one month) and shows TRACES's calendar-month count beside it; which count does the department's demand follow? | question for the tax adviser
- statutory | statutory/tds_figures.csv, due_dates.csv | the Income-tax Act 2025 renumbers the sections from 1 April 2026; the rows keep the 1961 Act's numbers as their source; which numbers should a challan and the screens name from that day? | question for the tax adviser
- statutory | apps/purchasing/tds.py book_fee | the s.234E fee is booked to a TDS section's payable and paid on that section's challan, as the tax is; should it carry its own payable account and minor head? | question for the tax adviser
- statutory | apps/gst/annual.py gstr9_json | the GSTR-9 JSON field names follow the offline tool's published schema as read; they need checking against the current offline tool before the first upload | question for the tax adviser
- statutory | apps/gst/annual.py gstr9c | 9C table 5C (unadjusted advances at the start and end of the year) needs advances split by year, which is not kept; it is listed under "not kept" | question for the tax adviser
- statutory | statutory/due_dates.csv | ESI by the 15th: the date the regulation 31 amendment took effect is read from the row's source and needs confirming | question for the tax adviser
- statutory | statutory/due_dates.csv | professional tax in Maharashtra: monthly payment applies above a yearly liability band; the band is read as the source row states it | question for the tax adviser

Changes needed outside these files (the exact change):
- apps/core/management/commands/audit_invariants.py: changed here, one line, outside the list (kept from my
  predecessor after checking it). POSTS_AN_ENTRY_EVERY_TIME gains "hr.PayRun": the calendar in apps/gst reads
  hr.statutory_liabilities, and the check "reported without the period" takes every model gst reads as a return's
  input. PayRun.post refuses an empty run and always posts its entry through JournalEntry.post, and void() posts a
  reversal, so the period is asked both ways. The coordinator may move the line or ask for the calendar elsewhere.
- docs/RISKS.md L30: what is left is the flag where the note is raised. sales.CreditNote's post (or its screen's
  warning) should say, for a note on an earlier year's invoice dated after the 30 November cut-off, that it
  reduces no tax (CGST s.34(2)). GSTR-9 already flags such a note in its warnings.
- apps/sales/brokers.py: BrokerCommission must ask refuse_behind_a_restatement() where it books against an invoice
  (as the other settling models do through AsksTheRestatement), or be listed in
  apps/accounting/tests_restatement.py NEED_NOT_ASK with its reason. accounting.tests_restatement
  EveryEventAsksTheRestatementTests.test_every_path_that_settles_a_document_asks_it fails on ce0df551 already.
- frontend/src/shell/commands.test.ts: the test "comes first for 'new' and the name of every list a record is made
  on" ranks every command once per create screen, so its time grows with the registry; give it its own timeout
  (`it("comes first ...", () => { ... }, 30000)`) or rank each typed text once.
- The audit's rule-asker matching keys module functions by bare name: a purchasing `_book` that asks
  correction_date() made gst.reversals._book look like it asks it too, so the helper here is `_book_tds_charge`.
  Keying askers by module would remove the trap.

Notes for the merge:
- Migration numbers accounting 0053, purchasing 0109 and gst 0021 may collide with the other builders'.
- Shared files changed, own lines only: setup_roles.py, registry.ts, groups.ts, demo_w3gst.py (new, called by one
  line), docs/RISKS.md (L30 only). Also apps/gst/urls.py, returns.py (`reported(..., compare=False)`, default
  unchanged) and apps.py (the 24Q and 27EQ readers). The TDS endpoints sit under /api/gst/ (statutory_api.py), where
  part 1 put the TDS dated rows.
- The PostgreSQL race modules (apps.e2e tests_races and its siblings) were not run on PostgreSQL here; only
  ChargeRaceTests was.

Defects seen and not fixed:
- rule | apps/sales/brokers.py | BrokerCommission books against an invoice without asking refuse_behind_a_restatement(); accounting.tests_restatement fails on the base ce0df551 for it.
- minor | frontend/src/shell/commands.test.ts | "comes first for 'new' ..." takes 5.5 s alone at load 15 and times out at vitest's 5 s: the machine's speed decides it, and it grows with every create screen.
- minor | frontend/src/forms/Lines.test.tsx | "adds freight at the price typed, named by its charge, with no taxes named" took 5.18 s in a full run at load 15 and timed out (passes alone): decided by the machine's speed.
- minor | apps/web/tests_browser.py sign_in | at load 20 to 23 with GATE_BROWSER_SLOWDOWN=4, a second person's sign-in on a new page twice exceeded the helper's 15 s wait for nav.rail ("Opening..." still shown); the same tests passed at load 22. The wait is fixed in the shared helper.
- minor | apps/purchasing/tds.py charges_owed | the owed report lists 26Q quarters only: a late 24Q or 27EQ's fee is worked (the fee action) and bookable on the form, but not listed, and a 27EQ fee is booked against a TDS section, since a TCS section cannot be chosen.
- rule | apps/gst/annual.py | table 9's paid column comes from the set-offs only; the carry of a credit note below nil (s.34(2)) can leave table 9's payable different from 4N's tax, and the screen does not explain the difference.
- minor | apps/gst/duedates.py | PF, ESI and PT rows read only components marked statutory on the slip line (kept_statutory); a component never marked owes nothing on the calendar. PF admin charges need the PF month charges.
- minor | apps/gst/duedates.py | advance tax is kept nowhere, so its four rows read "not kept" with the share due.
- minor | apps/web/tests_browser_w3gst_annual.py CalendarInTheBrowserTests | it reads the calendar as of the real today; its days are fixed (deducted 15 Oct 2026, the November 2026 calendar), so the TDS row reads Late on every day after 7 November 2026, but the day is not pinned as the API test pins it.
