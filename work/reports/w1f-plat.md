# w1f-plat: app-wide screen defects found by driving (fix_plat.json)

Worktree /home/user/work/w1f-plat, from 42e00fe8. Calc and scratch: /home/user/work/calc_w1f-plat.

## Commits

- 8e6e25a0 drive: inv5 gst7 acct3 hr5 a read-only pick field names the record, not its id
- 02ad700a drive: inv6 hr1 a new record sends no "" for a time and nothing for what was left empty
- 406f0915 drive: hr9 the palette offers "New leave policy", and finds a list by its singular
- 877a43a6 drive: hr12 a report's choice offers All only once, and Try again only where it could help
- 5d5dcc56 drive: hr13 a badge capitalises its first letter, not every word
- b5639180 drive: gst6 hr6 inv6 hr1 DRF's own refusals are said in words
- a57e8f71 drive: acct4 hr10 inv6 a refusal's toast names each box as the form does
- 074c5b33 drive: inv13 gst9 a delete goes back to its list without reading the record again

No row of docs/RISKS.md "Open defects" is closed by these (none names these screens' defects).

## Each fix and the test that failed without it

- **inv5 gst7 acct3 hr5** (read-only pick showed the raw id). `RecordScreen.shown()` now has a `pick` case
  (`Picked`): the name the server sends beside the id (`<key>_name`, `_label`, `_display`) where there is one, else
  the picker's own label read once with the picker's cache key, only by whoever may read the list; else `#id`. A
  saved time reads `10:30`, not `10:30:00`. `DataTable` no longer wraps a row whose `href` is `""` in a link to the
  same page (acct3's unposted releases).
  Failed without: `frontend/src/views/RecordScreen.test.tsx` "is named as its picker names it": `expected '32' to be
  '5400 · Repairs and maintenance'`; the empty link: `expected [ 'Dec 2026', 'Jan 2027' ] to deeply equal
  [ 'Dec 2026' ]`.
- **inv6 hr1** (new forms). `blank()` starts a time as null (it fell to `""`, which DRF refuses: a dead end for an
  absent day and an accident nobody stopped work for). `indent_date` and `moved_on` start at today. `bodyFor()` leaves
  out of a new record whatever is null, so the server's own default applies (movement dated today by save(), cess
  opening 0) and otherwise the server asks for it in words.
  Failed without: `apps.web.tests_browser_plat` `test_a_day_with_no_times_is_entered_from_the_form` (HR Admin; the
  Create was refused and `wait_for_url` timed out: `TimeoutError: Timeout 30000ms exceeded.`).
- **gst6 hr6 inv6 hr1** (DRF English). `apps/core/api.py` `exception_handler` now passes every DRFValidationError
  through `in_plain_words()`: null/required/blank -> "This cannot be left empty."; time/date/datetime format ->
  "Write a time as hours and minutes, like 09:30." etc.; number, digits, places, min/max, length, choice, pk;
  "<model> with this <field> already exists." -> "Another leave policy already has this code."; "The fields a, b
  must make a unique set." -> "Already entered for 501 - Mahesh Jadhav, 22 Dec 2026: open that one to change it."
  (values read from the request: a related record's str, a date as dd Mon yyyy, a choice's words; by the fields'
  verbose names where a value cannot be read). Sentences of the codebase's own are untouched (exact-template match).
  Failed without: `apps.core.tests_plain_words`, all four, e.g. `['The fields employee, on must make a unique set.']
  != ['Already entered for 501 - Mahesh Jadhav, 22 Dec 2026: open that one to change it.']` and
  `['This field may not be null.'] != ['This cannot be left empty.']`.
- **acct4 hr10 inv6** (toast prefix). `ApiError.general` keeps what is about no one box; `sentences()`/`toldAs()` in
  `client.ts` say each field line under the form's label; `useAct` takes `labels` and RecordScreen's save and
  ActionForm pass `labelsOf(fields)`.
  Failed without: `apps.web.tests_browser_plat` `test_a_refusal_names_the_box_as_the_form_does_in_words`: `Locator
  expected to contain text 'Who: This cannot be left empty.'` (the toast said "Employee: ...").
- **inv13 gst9** (delete re-read). `ActOptions.away`: `readAgainAfter(..., leaving=true)` invalidates with
  `refetchType: "none"`, then the screen navigates; the list reads itself again as it mounts.
  Failed without: `test_a_deleted_record_is_not_read_again_on_the_way_back`: `['404 .../api/hr/attendance/2/', ...,
  '404 .../api/core/follow-ups/?model=hr.attendanceday&id=2', ...] != []`; and `hooks.test.ts` "asks nothing again
  for a page leaving what it shows".
- **hr9** (palette). `frontend/src/lib/words.ts` `singular()`/`singularWord()`; Shell uses it; `score()` lets a word
  typed in the singular find a plural word (not the reverse: "pas" read as "pa" would put Pay runs before Gate
  passes). Failed without: `CommandPalette.test.ts`: "leave policy" found only `[ '/payroll/leave-policies/new' ]`.
- **hr12** (shared part). `ReportView` `choiceOptions()`: "All" only where no choice of its own has the value "";
  `ErrorPanel` `mayTryAgain()`: "Try again" only for offline, server and conflict. Failed without:
  `src/views/ReportView.test.ts` (neither existed; "By" offered All and No notice short, both "").
- **hr13** (shared part). `.pill` loses `text-transform: capitalize`; `.pill::first-letter` is upper-cased instead.
  Failed without: `src/styles/app.test.ts`: `expected '.pill { display: inline-block; ...' not to contain
  'capitalize'`.

## Checks run

- `apps.core` (fastsettings, --exclude-tag migration, --parallel 1): 840 tests OK (16 skipped), with api.py final.
- `apps.web.tests_browser_plat`: 3 OK on the tip's build (PLAYWRIGHT_CHROMIUM_EXECUTABLE set, fresh `npm run build`).
- `npx tsc -b` clean; `npx vitest run`: 29 files, 115 tests pass, except the pre-existing load-decided
  `src/forms/Lines.test.tsx` (below), which passes alone (5/5) and fails 1 run in 2 under load at 42e00fe8 too.
- `audit_invariants`: "No invariant findings." (run at 42e00fe8+commit 1 and again with the final Python);
  `makemigrations --check`: "No changes detected". Both take about ten minutes; run on the final Python, which
  only commit b5639180 changes.
- Not run: apps.hr and the other modules' browser tests. The server rewording is global; a grep of every test for
  DRF's default sentences found only `apps/e2e/tests_races.py:3489` (PostgreSQL lane, below).

## What I could not do, and why

- OWN_DATE is still a list (two keys added), not a general rule. A day wrongly started at today is saved without a
  word (a "returned on" would say it came back), where one left out is only asked for; every naming rule I tried
  either needed a deny-list longer than the allow-list or would have started windows and "done on" days at today.
  The general part is server-side: a new record now leaves out what was left empty, so any date the model or its
  save() fills (pass_date, moved_on) is filled there whether or not it is named.
- No drive of the demo plant by hand: the browser tests drive the HR Admin's attendance create, refusal and delete.

## Defects seen and not fixed

1. **apps/e2e/tests_races.py:3489** (not mine; test wording). It expects DRF's old sentence: `'refused: 400:
   {"name":["integration with this name already exists."]}'`. With b5639180 the answer is
   `{"name":["Another integration already has this name."]}`; the expected string needs that change. PostgreSQL
   race lane only; not run here.
2. **frontend/src/forms/Lines.test.tsx:43-62,84-85** (test decided by the machine's speed). `chooseFreight()` presses
   the charge option and the tests read or retype the description at once, before the chosen charge has filled
   the row: "expected <input> to have property value 'Freight'", or the retyped "Freight from Vapi" overwritten.
   Fails about 1 full `vitest run` in 2 while the machine is loaded, at 42e00fe8 too; passes alone. Not in my list.
3. **frontend/src/modules/payroll/Advances.tsx** (hr5's module part): the list's columns use key `employee` (the
   id, '9') and the raw `kind` ('advance'); should show `employee_name` and the kind's words.
4. **gst6, apps/gst serializers / GstLedgersForm**: a saved ledger's "Opening cess credit" cleared and saved sends
   null on a PATCH, now refused "Opening cess credit: This cannot be left empty." rather than taken as 0. Either the
   serializer takes null as 0 for these defaulted openings, or the form sends "0". GST owner.
5. **hr10 module part** (PayRevisionForm.tsx): Component offered as basis=fixed, kind=earning lists BONUS-PAID,
   LEAVE-ENC, NOTICE-PAY that the server then refuses; heading prints effective_from as ISO.
6. **hr12 module part**: SettlementWorksheet.tsx labels a recovery `Advance ${row.advance} recovered` (the id) and
   prints left_on and due_on raw; apps/hr/settlement_api.py advance_label is SalaryAdvance.__str__ with a raw
   Decimal ("12000.00").
7. **hr13 module part**: CompOffForm/AccidentForm badges and Form 18 print ISO dates; apps/hr/compoff.py refusal
   writes '28-12-2026' and 'day(s)'; AccidentForm "Returned to work" says "Entered" when it takes the return off;
   apps/hr/people_records.py Accident.form_18 reads esi_number from pay_details (the field is on Employee), so
   the ESI number is always '-'.
8. **Picked, any form** (risk, not seen): a read-only pick with no `pick.permission`, no `<key>_name` beside it in
   the serializer, and a reader who may not read the picker's endpoint is read anyway and 403s (the picker itself
   has the same gap when open). Forms should declare `pick.permission`, or serializers send `<key>_name`.
9. **Palette names** (wording): labels whose noun is not first come out oddly in the singular: "New TDS by
   customers", "New owed back by former employees", "New call and visit". A registry field naming one row would
   settle them; registry.ts is shared, so not added.
10. **inv6**: Indent.indent_date (apps/inventory/issues.py:81) has no default, so an API caller that leaves it out
    is refused; the form now starts it at today. moved_on's save() takes today; the two differ.

## Review round (three findings)

### 1. apps/core/api.py: a PostgreSQL-only race test still asserts DRF's English (right; fix is in a file I do not own)
Confirmed. The race test `apps/e2e/tests_races.py:3489`
(`ASecondMadeWhileTheFirstIsUncommittedRaceTests.test_a_second_integration_of_one_name_is_refused_in_words`) validates
the second integration behind the numbering row, so DRF's UniqueValidator sees the first, committed, and refuses it;
`in_plain_words()` now says that "Another integration already has this name.". Reproduced on SQLite with a throwaway
API probe (two POSTs of `{"name": "Tally"}` to `/api/core/integrations/` as a superuser): `201`, then
`400 {"name":["Another integration already has this name."]}`. The code is right and the assertion is stale (mistake 7).
Not changed: `apps/e2e/tests_races.py` is not mine, and this round may not run PostgreSQL. The exact change, for its
owner or the integrator, is one line at 3489:

    self.assertEqual(outcomes, ["done", 'refused: 400: {"name":["Another integration already has this name."]}'])

### 2. frontend/src/views/RecordScreen.tsx: bodyFor() dropped a cleared box with a figure (right; fixed)
Confirmed: the bill of entry starts SWS at `initial: "10"`; cleared, the null was left out and the model's 10 saved.
`bodyFor()` now leaves out a null only where `blank()`'s own start for the field is null (a box that started empty and
was left empty). A box that started with a figure (an `initial`, or an own date started at today) and was cleared is
sent as null and refused beside the box, "This cannot be left empty.", as an edit of a saved draft already was.
Commit: f66cc126 `review: inv6 a figure a new form started with and was cleared is refused, not put back`.
Failed without the fix:
- `apps.web.tests_browser_plat`
  `test_a_figure_the_new_form_started_with_and_was_cleared_is_refused_not_put_back` (AP Manager, new bill of entry,
  SWS cleared, Create): `Locator expected to have text 'This cannot be left empty.' Actual value: None`.
- `frontend/src/views/RecordScreen.test.tsx` "sends a box that started with a figure and was cleared...":
  `expected { bcd_rate: '7.5' } to deeply equal { bcd_rate: '7.5', sws_rate: null }`.
Checks: vitest 117/117, tsc -b clean, audit_invariants "No invariant findings.", makemigrations --check "No changes
detected", `apps.web.tests_browser_plat` 4/4 OK on a fresh build.
Whole `apps.web` (419 tests, parallel 1): the first run hit its 90-minute limit (exit=124, not a result) with one F,
which by position was `tests_browser_sales.SalesInTheBrowserTests.test_a_rep_notes_an_order_plans_a_call_and_closes_it_from_home`.
That test drives the Notes and Follow-ups panels (Chatter.tsx), which use neither bodyFor() nor blank(), and it ran
while audit_invariants and makemigrations shared the machine; in a second run (-v 2 --failfast) it passed, and the
first 208 tests were ok when the run was stopped at the end of my turn (log: /home/user/work/calc_w1f-plat/web_review2.log); tests 209-419 of that run are unverified.
The first F's message was never printed, so whether the machine's speed decides that test is open: run it with
GATE_BROWSER_SLOWDOWN=4.

### 3. frontend/src/modules/payroll/Advances.tsx: hr5's list part is lost (right; not mine to fix or register)
Confirmed by reading: `AdvanceSerializer` (`apps/hr/pay_api.py:335`) sends `employee` as an id and `kind` as its code,
with no name or label beside them, and the list's columns are `{ key: "employee" }` and `{ key: "kind" }` with no
render, so the list reads "9" and "advance". My commit 8e6e25a0 fixed the record screen only and said the list was
"left to its owner", but no brief carries hr5 and no register row exists. Both files are outside what I own, and my
brief says a defect seen and not fixed goes in the report and 'left', not the register; so it is here, for the
integrator to register (suggested id next free O; kind: a list shows a raw id and a raw choice code) or hand to the
hr/payroll owner. The exact change:
- `apps/hr/pay_api.py` `AdvanceSerializer`: add
  `employee_number = serializers.CharField(source="employee.employee_number", read_only=True)`,
  `employee_name = serializers.CharField(source="employee.party.name", read_only=True)`,
  `kind_label = serializers.CharField(source="get_kind_display", read_only=True)` to the fields (as
  `attendance_api.py:19-20` does), and `select_related("employee__party", ...)` on `AdvanceViewSet.queryset`.
- `frontend/src/modules/payroll/Advances.tsx`: `{ key: "employee_name", label: "Employee", render: (row) =>
  `${row.employee_number} · ${row.employee_name}` }` and `{ key: "kind_label", label: "Kind" }`.
- A browser test as the payroll role (kiran's) opening `/app/payroll/advances` and reading "W1 · Rohit Bhosale" and
  "Salary advance".

### Seen in this round and not fixed
- `frontend/src/views/RecordScreen.tsx:316` `Input` takes no `describedBy`, so a record screen's box is not tied to
  the refusal or hint drawn under it (`Field` in `forms/fields.tsx:22` offers it): a screen reader announces
  "Social welfare surcharge % of duty" with no "This cannot be left empty.". `Ask.tsx` passes it; RecordScreen does
  not. Kind: accessibility. Mine to fix in a later round; not in this round's findings.
