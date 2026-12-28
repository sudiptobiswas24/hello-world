# w1g-plat: round 2 platform leftovers

Worktree /home/user/work/w1g-plat (from 2e75a55e). Calc folder /home/user/work/calc_w1g-plat (run logs, the
palette listing palette_before.txt, newtitles.txt). No migrations; no RISKS.md rows matched these items.

## Commits (tip 765392bb, on 2e75a55e; not pushed)

1. 20cf5cdf round2: a duplicate integration name's race asserts the refusal in words (apps/e2e/tests_races.py:3489)
2. 746f69f3 round2: O495 a picker keeps its rows while the next search is asked (Lines.test.tsx speed)
3. 8c4c6d95 round2: the palette's New entry names one record of every list in words (singular)
4. 765392bb round2: acct4 inv2 inv5 inv6 record screens: a refusal's box named and read, a fixed pick as its
   picker, a cleared box sent (toast labels, describedBy/time, nameBeside, bodyFor)

No RISKS.md "Open defects" row matched any item, so none was deleted.

## Each item

### 1. DRF English in tests (tests_races.py:3489)
Confirmed: PLAIN_WORDS turns "integration with this name already exists." into "Another integration already has
this name."; the race test (PostgreSQL only, not run here) still expected DRF's English. Fixed the string. Checked on
SQLite with a throwaway test through the same `answered()` helper: the second POST answers exactly
`400: {"name":["Another integration already has this name."]}`. Grepped apps/ (Python tests, PostgreSQL-only and
browser tests) and frontend tests for every PLAIN_WORDS sentence: the other hits are the application's own
sentences (imports' "'C-500' already exists.", a shift's "Shift NIGHT-2 already exists", draw-consignment's "...
are required."), which PLAIN_WORDS does not match, and docstrings. Nothing else to change.

### 2. Lines.test.tsx 'choosing a charge (O495)' (machine speed)
The component raced, not the test. RecordPicker emptied its list to "Searching..." whenever the search changed;
when the first answer came just after the 200 ms pause sent the typed search, the option the test found was
detached when clicked (probe: list answered at 201 ms -> `connected false, list now Searching..., box Fre`,
description ''). At 150, 199, 250, 600 ms it passed. Fix: keep the last rows while the next search is asked, same
endpoint and narrowing only. Test that failed without it: forms/RecordPicker.test.tsx "keeps the rows found so far,
and a click on one chooses it": `expected <li class="none"></li> to be null`. Under load: the machine was already at
load 17-25 on 4 CPUs (other lanes), well beyond the 4 `yes` hogs asked for; Lines + RecordPicker passed 3/3 there,
and the full vitest run passed (138/138) at load 22. A first full run with 4 hogs added on top (load ~20 before them)
could not start vitest workers at all ("Timeout waiting for worker to respond") and timed tests out at 5 s; that run
says nothing about the race. The new picker test waits on held answers, so only its time limits are about speed:
they are 15 s per wait and 30 s per test.

### 3. RecordScreen read-only time and describedBy
Read-only time: already hh:mm at HEAD (f9a1babc, with its test "writes a saved time to the minute"); it now uses a
shared lib/format `clock()`. describedBy: confirmed missing. Input, RecordPicker, FieldSection and ExtraFields now
pass Field's id as aria-describedby (and aria-invalid where refused). Failed without it: RecordScreen.render.test.tsx
"is read with the box..." (`expected '' to be 'This cannot be left empty.'`); browser, AP Manager's bill of entry:
`Locator expected to have accessible description`, actual ''.

### 4. Toast labels on custom forms
Confirmed: only RecordScreen's save passed labels; its own actions, panels and every hand-built form did not.
General fix in api/labels.ts: FormLabels context (RecordScreen provides its fields' labels and passes them to its own
actions) and a registry by which a Field showing a refusal names the sentences it shows (the form hands Field the very
list the server's answer carried for the key). The toast is a function worded as shown, keeping a name once found.
Failed without it: "is toasted under the box's own name..." (`'Indent date: This cannot be left empt...'`); "names
the record's box as the sheet does" (`'Repair warehouse: ...'`); browser, Stores Manager approving a gate pass with no
out-for-repair warehouse: `unexpected value "Repair warehouse: Open a warehouse marked out for repair..."`.

### 5. nameBeside() over the picker's label
Fixed in Picked: whoever is known to be allowed to read the list reads the record (the picker's cache) and sees the
picker's label; the name beside shows meanwhile and to whoever may not. A pick naming no permission still reads only
where no name is beside it (no new 403s). Failed without it: RecordScreen.test.tsx "reads as its picker did..."
(`expected 'Repairs and maintenance' to be '5400 · Repairs and maintenance'`); browser, Stores Manager on an approved
indent: actual 'Repairs and maintenance'.

### 6. bodyFor() on a new record
f6b1d85a handled a box that started with a figure; one that started empty and was typed in and cleared was still left
out. useDraft now keeps `touched` (every key set since the draft started or was reset, and keys restored from a kept
draft); bodyFor leaves out only an untouched null that started null. Failed without it: "is sent empty..." (`expected
{ entry_number: '2045671' } to deeply equal {..., cha_charges: null}`). Not driven in the browser: no record screen on
HEAD has a box with no `initial` whose server default would be put in silently and that another lane is not changing
(gst6's opening cess is being changed by the GST lane), so the render test against the real RecordScreen stands in.

### 7. singular() and the palette
Listed all 182 'New ...' entries (calc palette_before.txt) and read each against its form's own title
(newtitles.txt). 27 screens got a registry `singular` (only that field added to registry.ts; the three names words.ts
kept moved there). Failed without it: words.test.ts (`expected 'New call and visit' to be 'New call or visit'`) and the
general check over every entry; browser as a Sales Rep: "New call or visit" not offered on HEAD's build.

## Checks before each commit
Touched browser tests (apps.web.tests_browser_plat, 7 tests) green on a fresh build; `npx tsc -b` and the full
`npx vitest run` (138) green; audit_invariants "No invariant findings."; makemigrations --check "No changes detected".
The whole apps.web app (every browser test) was not run: the machine was at load 20-25 and the brief asked to keep
it low. Only refusal toasts change wording (to the form's label), and no other browser test asserts a refusal's
key-worded label (grepped).

## Driven / generated
Driven only through the browser tests above (Stores Manager, AP Manager, Sales Rep, HR Admin) on the test fixture,
not on load_demo by hand. No documents are produced by these items.

## Left (not mine, or not done)
- minor | frontend/src/modules/** (about 25 hand-built forms, e.g. sales/OrderForm.tsx:185-205, money/PaymentForm.tsx,
  sales/InvoiceForm.tsx) | Field's children take `(fid)` and drop the second argument, so their boxes are not tied to
  the refusal or hint under them. Change: `(fid, described) => <input id={fid} aria-describedby={described} .../>`
  (RecordPicker and DecimalInput take it as `describedBy` / `aria-describedby`).
- minor | frontend/src/modules/payroll/words.ts:10 | `clock()` duplicates lib/format.ts `clock()`; re-export it from
  there.
- minor | frontend/src/modules/parties/partyFields.ts:15, stores/CustomerReturnForm.tsx:43, gst/BlockedCreditForm.tsx:32,
  accounts/BankStatementForm.tsx:78, sales/SuppliedItemForm.tsx:19 (and any pick without `permission`) | a read-only
  pick that names no permission still shows the server's <key>_name where one is sent, which can lack the code the
  picker shows. Change: add the endpoint's view permission to each pick definition.
- minor | frontend/vite.config.ts | Testing Library's findBy/waitFor wait 1 s and vitest 5 s; at load ~20 a first,
  cold run failed Lines.test.tsx at `findByRole("button", { name: "Charge" })` (the sign-in answer took longer than
  1 s). Change: a setupFiles entry with `configure({ asyncUtilTimeout: 5000 })` and `testTimeout: 15000`.

# Review 2 (findings on 746f69f3 and 8c4c6d95)

Commits on /home/user/work/w1g-plat: e1d83926, 6da22f99 (tip). Both findings were right; both fixed.

## e1d83926 review2: O495 Enter in a picker chooses from what the search typed finds
Confirmed: with the kept rows, Enter chose rows[active] of the search before (probe: 'Cash' chosen for '5400').
The 200 ms pause had the same hole before 746f69f3. Now Enter chooses only when the rows answer what is in the box
(typed === search, answer not placeholder). Pressed earlier, it sends what was typed at once and chooses the first
row of that answer when it comes; typing again, blur and Escape call the wait off (a charge chosen after the person
moved on would overwrite the add row's description they are typing).
Failed without it (forms/RecordPicker.test.tsx, 4 new tests): "chooses nothing from the last search's rows ..." and
"asks what is typed at once when Enter comes inside the pause ..." `expected 'Freight' to be ''`; each wait-off
clear removed alone fails its test `expected 'Packing' to be ''`. Browser, HR Admin, new attendance, the 'W1' search
held until Enter: unfixed build `Locator expected to have Value 'W1'`, actual `A1 · Anil Kadam`; fixed, the day is
entered for W1. Passes at GATE_BROWSER_SLOWDOWN=4.

## 6da22f99 review2: the palette's New entry is found by its list's name
Confirmed: 'new output' gave New step count first and New production entry nothing. Wider than the review said:
159 lists found nothing for 'new <list name>' at HEAD, 144 before 8c4c6d95 too (a typed plural does not start the
singular label word) (calc_w1g-plat/review2_palette_compare.txt). Adding the label to keywords alone, as suggested,
left 'new bills' opening a bill of entry and 'new employees' a former employee's repayment (9 to 9, registry order
decides). So the commands are built in shell/commands.ts (testable), a New entry carries `list` (its list's name),
matched like a keyword, plus 1 when every word of it was typed (worked in calc_w1g-plat/review2_palette.py: 10 to 9).
Budgets exists in Purchasing and Accounts: told apart by the module typed after it.
Failed without it (shell/commands.test.ts): `expected '/production/step-counts/new' to be '/production/output/new'`;
the every-list check, 162 missed (2 without the whole-name +1). Browser, Production Supervisor: unfixed build's first
option for 'new output' was "New step count"; now Enter opens /production/output/new.

## Checks
tsc -b clean; vitest 37 files / 146 tests green; audit_invariants "No invariant findings."; makemigrations --check
"No changes detected". Browser: every apps.web browser module that uses a picker or the palette (29 modules, 139
tests, -v 2) OK on a fresh build, none skipped; tests_browser_plat 9 OK after the amend. A whole-apps.web run was
killed at the 90-minute limit (load 14-17) and its output lost to buffering; re-run split as above. The non-browser
apps.web modules: 8 errors, all load_demo (below), not from this change (no Python touched but the test file).

## Driven / generated
Driven only through the browser tests above (HR Admin, Production Supervisor), not on load_demo by hand (load_demo
fails today, below). No documents produced by these items.

## Left
- crash | apps/web/management/commands/load_demo.py:1573 | Lakshmi's demo leave runs day(5) to day(7): loaded on 25
  December 2026 that is 30 Dec 2026 to 1 Jan 2027, refused 'This leave crosses a year end...', so the demo loads only
  in part and every apps.web.tests_load_demo class and tests_audit2_stores_demo fail (8 errors) on any 25 or 26
  December (from the 27th the leave falls in a year its entitlement, year=TODAY.year, does not cover: not tried).
  Change: dates that cannot cross 31 December (e.g. day(-12)..day(-10), or clamp to the year).
- minor | frontend/src/shell/CommandPalette.tsx:86,121 | the palette keeps the last server search's records while the
  next is out, and Enter goes to found[active]: a record of what was typed before can be opened (navigation only).
  Same shape as the picker finding; change: keep the query each records list answers and list them only for it.
