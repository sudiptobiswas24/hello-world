# w2-plat, part 1: Excel everywhere, pivot and chart, shared views, notifications, sign-in history

Worktree /home/user/work/w2-plat (from a75aeb40). Calc folder /home/user/work/calc_w2-plat.
A predecessor built most of this and was stopped by a usage limit before committing; the machine then
restarted twice. Its work was kept as the first commit's files in the worktree and both halves in
calc_w2-plat/final. I checked it against the brief and CLAUDE.md, ran each half's checks, and committed
it as two green commits. Nothing was started over. Then I drove every flow on the demo plant in a
browser, found one defect in the grouped view (amounts in two currencies not named row by row), and
fixed it in a third commit.

## Commits

| Commit | What | Register |
|---|---|---|
| 8e125b6a | Excel from every list and report through one server path; grouped by two fields (pivot), totalled on the server, charted; kept views shared with a role | L8 in part (the owner's dashboard is not done, so L8 stays open) |
| 8eafc8a4 | Notification centre (notify(), bell, page; the morning checks tell it); sign-in history (each person's own, the login keeper's log of everyone) | none |
| 7a13934b | A grouped list in two currencies names each amount's currency ("18,240.00 USD"), and the grouped workbook gets a Currency column | none (found driving the demo) |

No push. Message ends "Gate: {GATE}" and the attribution lines.

## What was built, and how to use it

### Excel from every list and report (L8, part)
- Every ListView and every ReportView has an **Excel** button beside CSV; so has the grouped table.
  A list downloads every row its narrowing finds (read page by page, as CSV does), up to 20,000; a
  report the rows it drew, with its foot of totals.
- One server path: `POST /api/web/export/` (apps/web/export.py). The screen sends its title, its
  columns (each with a kind), its rows as typed cells (`{"n": "1250.50"}` a figure as the exact text
  the server gave, `{"d": "2026-03-01"}` a day, `{"t": ...}` a moment, a string text), its foot, and
  its narrowing in words. Before writing a byte the path reads the list or report the screen names,
  as the person, with the screen's narrowing; refused (403), not found (404) or a narrowing it does
  not take (400) is answered as the list would answer it. So the download takes exactly the
  permission of reading the list, through one path for every screen.
- apps/core/xlsx.py writes the workbook without a library: a Decimal is a number at its own places
  (never through a float), an int a number, a day Excel's day number shown dd-mm-yyyy, a moment the
  plant's clock reading, a code that looks like a number ("0012", a GSTIN) stays text, header row
  frozen with filter buttons. A second "About" sheet says how the list was narrowed, the row count,
  who downloaded it, when, and from which endpoint. A list with rows in a non-base currency gets a
  Currency column (O611).
- Frontend: lib/excel.ts (cells typed from the column's kind and what its render draws; never
  `Number()` of money), views/useExcel.ts, api/client.ts `download()`.

### Pivot and chart on the generic list (L8, part)
- On any list: **Group**, pick *Group by*, optionally *then by* a second field, *Showing* (count or
  any money/quantity column), *Chart* (bars or a line). All of it is kept in the address
  (`group`, `then`, `show`, `chart`), so a kept view or a link keeps the pivot.
- Server: `GET /api/web/summary/?endpoint=...&by=...&then=...` (apps/web/summary.py) returns rows,
  columns, cells, column totals and the grand total, every total added on the server and sent as
  exact text, and each group's `share` of the largest at two places; the browser draws the bar's
  height from that text. A cell, row or column head opens the rows behind it (a month is its first
  to last day).
- **Amounts in two currencies are never added**: a money total is given for a group, column, cell or
  the whole only where its rows share one currency; elsewhere it is null (shown "—", empty in Excel)
  with its count standing, and the screen says why ("These rows are in INR and USD: ... Group by
  currency to total each."). A chart of a money figure is offered only when the whole list is in one
  currency; a chart of the count always.
- **Each amount names its currency in a two-currency list** (commit 3): every group, column and cell
  whose rows share one currency carries `currency`, and the table shows "18,240.00 USD" beside
  "13,43,359.20 INR". The grouped workbook keeps amounts as numbers and adds a Currency column; a
  pivot cell whose currency differs from its line's goes as its words with the code.

### Shared views
- *Keep this view* has *Share with*: Only me, or Everyone in one of the keeper's roles. People in
  that role see it as "☆ name, from Asha" and open it with a click. Only the keeper renames it
  (PATCH name), stops sharing it (*Stop sharing*, the reverse) or forgets it (×, the delete); a member
  gets 403 in words, an outsider 404. A view's narrowing cannot be changed once kept (another
  narrowing is another view). A keeper taken out of the role (from either side, or all roles cleared)
  stops sharing with it; a keeper switched off shares nothing.
- Model: `SavedFilter.shared_with` (FK to Group, migration core 0056, schema only).

### Notification centre
- `apps.core.notifications.notify(who, text, link="", key="")`: `who` a login, a role (name or
  Group: each active login told) or a list. With a `key`, an unread notification under the same key
  is brought up to date instead of repeated; `withdraw(user, keys)` takes back unread ones. A link
  must be a place in the application (site_paths.same_site_path).
- The bell in the top bar shows the unread count (asked every minute with the session-check header,
  so it never keeps an idle session alive); its panel lists the latest unread, opening one goes to its
  link and marks it read, *Mark all read*. *Every notification* opens /app/notifications: mark read,
  mark unread (reverse), mark all read, put away (delete). Each person's own only.
- Hooked to the existing morning checks, not duplicated: `morning_checks` (06:00 in the nightly
  schedule) calls `checks.tell(user, inbox(user))`: one notification per check under `check:<key>`,
  an unread one from yesterday updated, a quiet check's unread one withdrawn, a read one kept. A dry
  run tells nobody.
- API: /api/core/notifications/ (list, ?unread=true), unread/ (count), {id}/read/ (POST read,
  DELETE unread), read-all/, DELETE {id}/. Model Notification, migration core 0057 (schema only).
  `Notification.user` is listed in audit_invariants as set by the system.

### Sign-in history
- Every sign-in (password; password and code), the half-made one (password right, code asked), every
  failure with why (wrong password, no login has this name, locked after too many failures, an
  integration given a password, wrong code, code step locked), every sign-out and every session its
  limits ended (idle, too long), with time, address (the proxy-aware client address) and device
  (User-Agent). A lock is written once per lock, not per guess.
- Each person: avatar menu, *My sign-ins* (/app/sign-ins, /api/core/sign-ins/). Everyone's:
  Settings, People, *Sign-ins* (/api/core/sign-in-log/, core.view_signinevent): HR Admin (who keeps
  logins), Auditor and Director (who read every record), and the superuser. Read only: no change or
  delete through the API, for anyone; the model is kept as made (WRITTEN_AFTER empty, enforced by
  the kernel's pre_save/pre_delete rule).

### Demo
- apps/web/demo_plat.py, called from a step of its own, load_demo's last: Rohit's posted invoices
  shared with the AR Managers and his drafts for himself, Anita's bills to post shared with the
  Controllers, every login told its morning checks, seven sign-ins over two days (one failed).

## Review findings fixed in this part
1. **books | apps/web/summary.py | grouped totals added amounts in different currencies** (predecessor,
   commit 1). The existing Group and the new pivot summed every row's `total` whatever its currency;
   on the demo the grouped Total added Gulf Bulk Packaging's 18,240.00 USD to the rupees. Test
   apps.web.tests_summary.AmountsInTwoCurrenciesTests; without the fix
   `AssertionError: Tuples differ: (3, '1800.00') != (3, None)`.
2. **rule | apps/core/sign_ins.py | the code step's lock wrote a failure for every guess while it
   held** (predecessor, commit 2). Test `test_a_locked_code_step_is_a_failure_written_once_in_its_lock`;
   without the fix one row too many.
3. audit_invariants: `core.Notification.user` was unsettable and unlisted; listed as set by the system.
4. **books (display) | apps/web/summary.py, frontend/src/views/Grouped.tsx | a grouped list in two
   currencies showed each group's amount with no currency** (this session, commit 3, found driving the
   demo): grouped by customer, Gulf Bulk Packaging's 18,240.00 (dollars) stood among the rupee totals
   with nothing on its row to say so, and the grouped workbook had no currency. Tests:
   `test_each_group_column_and_cell_names_its_currency_where_the_list_has_two` failed without the fix
   with `KeyError: 'currency'`; the browser test `test_amounts_in_two_currencies_are_counted_not_added`
   (now also reading the grouped workbook's Currency column) failed without the screen's half with
   `Locator expected to contain text '1,000.00 USD'` (it read "Acme11,000.001,000.00"). Scenario W5 in
   calc_w2-plat/pivot_currencies.py.

## Tests
All runs: `PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1`; browser runs after `npm run build`, with
`PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium GATE_BROWSERS=1`. Logs in calc_w2-plat/runs/.

| Commit | Run | Result |
|---|---|---|
| 8e125b6a | tsc -b; vitest; npm run build | clean; 155 tests in 38 files passed; built |
| 8e125b6a | apps.core + every apps.web non-browser module | 1085 tests OK (22 skipped) |
| 8e125b6a | browser: tests_browser_excel, _grouped, _shared_views, _office, the sales "grouped and kept as a view" test, the accounts annual-workbook download | 10 tests OK |
| 8e125b6a | audit_invariants; makemigrations --check | no findings; no changes |
| 8eafc8a4 | tsc -b; vitest; npm run build | clean; 155 passed; built |
| 8eafc8a4 | apps.core + every apps.web non-browser module (tests_load_demo included) | 1101 tests OK (22 skipped) |
| 8eafc8a4 | browser: tests_browser_bell_sign_ins, _logins, _session, the sign-out test, _excel, _grouped, _shared_views | 14 tests OK |
| 8eafc8a4 | audit_invariants; makemigrations --check | no findings; no changes |
| 7a13934b | tsc -b; vitest; npm run build | clean; 155 passed; built |
| 7a13934b | every apps.web non-browser module | 245 tests OK (6 skipped) |
| 7a13934b | browser: tests_browser_grouped | 3 tests OK |
| 7a13934b | audit_invariants; makemigrations --check | no findings; no changes |
| 7a13934b (tip) | every browser test, in three parts (tip_browser_h1, _h2a, _h2b) | 101 OK, 88 OK, 59 OK: all 248 (the last 12 run again alone while the long sweep ran: 12 OK) |

The full browser suite was started for commit 1 but stopped after 55 of 248 tests: under the gate's load
it could not finish inside the two-hour background limit and would have ended with no verdict. Each
commit was therefore checked with its touched browser tests, and the whole browser suite was run on the
tip afterwards (row above).

Migrations 0056 (AddField savedfilter.shared_with) and 0057 (CreateModel SignInEvent, Notification) are
schema only: no data migration, so no MigrationExecutor test; the `migration`-tagged tests were not run
(the brief allows this). Not run on PostgreSQL or under Asia/Kolkata (the brief forbids PostgreSQL here).

## Driven and generated on the demo plant
Demo built in the worktree's SQLite (`migrate`, `load_demo --password ...`), served by `runserver`, driven
by calc_w2-plat/drive_demo.py (Playwright, /opt/pw-browsers/chromium) as the people who do the work.
Expected figures come from the models (Invoice.total(), Notification and SignInEvent rows), never from the
summary or export code. Last run calc_w2-plat/runs/drive8.log, EXIT 0; files in calc_w2-plat/drive/.
- **Imran (Sales Rep), refusals:** GET /api/core/sign-in-log/ 403; a download of it through
  /api/web/export/ 403; not offered Rohit's AR Manager view on the invoices list. His bell read
  "Notifications, 2 unread", his own count in the database.
- **Imran and Priya (Sales Reps), shared view through the screen:** Imran kept "Orders with an a" on
  the orders list and shared it with Sales Rep; Priya was offered "☆ Orders with an a, from Imran",
  opened it and landed on /app/sales/orders?search=a; Imran stopped sharing it (Priya's saved-views
  answer then empty and nothing offered), then forgot it.
- **Rohit (AR Manager, second factor), Excel:** the posted invoices downloaded as posted-invoices.xlsx:
  17 rows for 17 posted invoices; every Total a number with format `#,##0.00` equal to Invoice.total()
  (largest INV-2026-00001, 20,81,520.00, in the file as 2081520.00); every Date Excel's day number
  with dd-mm-yyyy; the two Gulf rows carry USD in the Currency column; the About sheet says "Narrowed
  by: Posted", "Downloaded by: Rohit Bhosale", "Read from: /api/sales/invoices/" and the currency note.
- **Rohit, grouped and pivot:** by customer each one-currency customer's total equals the sum of its
  invoices and names its currency (Sahyadri Cement Works 73,18,950.00 INR; Narmada Sugar Mills
  13,43,359.20 INR; Gulf Bulk Packaging Trading LLC 18,240.00 USD), with the INR-and-USD note. By
  customer then month: September 45,45,006.00 INR (20,81,520.00 + 7,04,460.00 + 12,83,250.00 +
  4,75,776.00) and November 33,24,060.00 INR (17,52,300.00 + 6,11,712.00 + 6,03,216.00 + 3,56,832.00),
  checked by hand; October, December and the whole withheld ("—") because Gulf's dollars fall in them.
- **Rohit, bell:** after `morning_checks` ran on the demo (as at 06:00), "Notifications, 3 unread";
  opening "Invoices the e-invoice portal has not registered: 17" went to
  /app/sales/invoices?without_irn=true and the count fell to 2; on the Notifications page *Mark unread*
  brought it back to 3, *Mark all read* left "Notifications" and none unread in the database.
- **Rohit, My sign-ins:** the list's count equals his SignInEvent rows (the demo's two and each drive's
  code asked and signed in), newest first, with address and device.
- **Kiran (HR Admin, second factor), everyone's sign-ins:** the log's count equals every SignInEvent;
  *Failed* narrows to the failures: the demo's "Wrong password" for rohit from 10.0.0.35, and one
  "Wrong code" from a drive that reused a code inside its thirty seconds (the replay guard; see the
  minor defect below).

## Not done / left
- L8's owner's dashboard (production, sales, cash, stock and quality, each figure opening its records)
  is not built; L8 stays open (part 2).
- Defects seen and not fixed:
  - rule | apps/web/export.py | the download checks the person may read the list with the screen's narrowing, then writes the rows the browser sent; nothing compares them with what the list holds, so a workbook's About sheet ("Read from", "Downloaded by") vouches for rows the server did not produce (nothing unreadable leaks, but the file is not evidence of the books).
  - race | apps/core/notifications.py | notify() with a key reads for an unread notification and then makes one, unlocked: two calls for one person and key at once both make one (only the 06:00 morning run uses keys today, once a day).
  - minor | apps/core/notifications.py | a keyed notification marked unread again beside a newer unread one under the same key leaves two unread under it; notify() brings only the newest up to date.
  - minor | apps/core/notifications.py | read notifications are never pruned: each morning a read check leaves its row and the next is new, about one row per check per person per day until put away.
  - minor | frontend/src/views/Notifications.tsx | the page reads the newest 200 with no paging, so with the row above a person who reads every morning cannot reach older ones after about six weeks.
  - minor | apps/core/second_factor.py | a right code used a second time inside its thirty seconds is refused, as it should be, but kept in the sign-in history as "Wrong code", not as a code already used (check() answers False for both).
  - minor | apps/web/demo_plat.py | the demo's two shared views have nobody else to pick them: Rohit is the only AR Manager and Anita the only Controller (driven instead with Imran sharing a view with Priya through the screen).
