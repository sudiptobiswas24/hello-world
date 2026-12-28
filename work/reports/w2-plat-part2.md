# w2-plat, part 2: Hindi and help, the logo on every PDF, bulk update, the plant's rules, approval in stages

Worktree /home/user/work/w2-plat (from a75aeb40; part 1's three commits on top). Calc folder
/home/user/work/calc_w2-plat/part2 (scenario table `scenarios.py`, every case worked in plain Python and
printed before any test was written, refusals first). Part 1 had left nothing uncommitted.

## Commits

| Commit | What | Register |
|---|---|---|
| f7e7762a | Hindi for the shell and shared screens, the language kept on the server; help on each screen, kept with its registry entry | none |
| 2ac0b98b | The company's logo, uploaded once, at the head of every PDF the system prints, through one shared head | none |
| 7cb29ad8 | Bulk update on lists: choose rows, set one field the screen allows on all, each row as its own edit | none |
| a8cfec36 | L10, rules: when a record is made, posted or a field changes and its conditions hold, tell a role, set a field or plan a follow-up | L10 (in part) |
| eeecd716 | L10, approval in stages: each stage a role, asked from an amount or on a condition, set up on screen | L10 (in part; stays open for BOM change orders) |

No push. Each message ends "Gate: {GATE}" and the attribution lines. L10 is not struck: its last
clause, BOM change orders in stages, needs a BomChangeOrder to be an approvable document, which is
manufacturing's (see Left).

## What was built, and how to use it

### Hindi for the shell, the language kept on the server (commit f7e7762a)
- `t(text, values)` in frontend/src/lib/i18n.ts: the English is the key, so a word with no Hindi yet
  reads in English rather than as a code; values go in by name (`t("Notifications, {n} unread", {n: "3"})`).
  Catalogue frontend/src/lib/i18n.hi.ts covers every word the shell and the shared components say: the
  rail, module and group names, the avatar menu, the session clock, the error panel, the bell, the
  command palette, and the list, record, report, history and notifications screens' own words (Search,
  New, Group, Excel, Keep this view, the bulk bar...). lib/i18n.test.ts fails a `t()` literal with no
  Hindi or with different placeholders.
- Each person chooses in the avatar menu, *Language*: English or हिन्दी. Kept on the server
  (apps/core/preferences.py, `Preference`, core 0058; `PATCH /api/core/me/ {"language": "hi"}`), read
  once when the application opens, so every browser the person signs in on opens in it; a language
  the application does not speak is refused in words beside "language". One's own only: the model has
  no default permissions and nobody sets another's.
- A screen's own text (its field labels, its column heads, its server messages) stays English for now
  (see Left).

### Help on each screen (commit f7e7762a)
- The "?" in the top bar opens the help of the screen on show: *what it is* and the *steps*, kept with
  the screen's registry entry (`help: {what, steps}` in frontend/src/app/registry.ts). Closed with Esc,
  Close, or by going to another screen.
- Every Settings screen has written help (36 entries, the three new screens of this part included). A
  screen without it says so and shows what every list does, offering "New makes one." only to whoever
  may make one (shell/Help.tsx `helpFor`, Help.test.ts).

### The company's logo on every PDF (commit 2ac0b98b)
- Settings, Company, *Logo and letterhead* (views/Letterhead.tsx): whoever keeps the company (the
  Controller) uploads a PNG or JPEG of up to 1 MB and 4,000 pixels a side; the screen shows the head as
  every page prints it and opens a sample page; another upload replaces it; *Take the logo off* prints
  without one. Whoever reads the company sees it.
- apps/core/company_logo.py: `CompanyLogo` keeps each picture as uploaded (kind, size, SHA-256, who,
  when), never edited; `Company.logo` names the one printed, set only through
  `POST/DELETE /api/core/company/{id}/logo/` (GET serves it). A file that is not a PNG or JPEG, too large
  or too wide is refused in words beside "logo". Upload and take-off hold the company row (`lock_rows`).
- One shared head: `render_document` (apps/core/documents.py), which every PDF the system prints goes
  through (invoice, PO, challan, payslip, statements...), draws the logo above the letterhead inside
  40 x 18 mm with its shape kept. `issuer()` keeps the logo's id with the letterhead it freezes, and
  `printed_letterhead()` of a kept issuer reprints the logo it was issued with.
- audit_invariants `pdfs_outside_the_shared_head` reports a PDF built anywhere but render_document.

### Bulk update from a list (commit 7cb29ad8)
- On a list whose endpoint the allow-list names (apps/core/settable.py: invoices their sales rep and
  reference; sales orders their sales rep; leads their owner, source and campaign; CRM activities their
  owner, due day and kind), whoever may change its records sees a checkbox on each row and one in the
  head for the page. The bar over the chosen rows offers only those fields: *Field to set*, *New value*
  (a choice, a day, a text, or a picker of the plant's employees for a rep or owner; "Nothing" where the
  field may be empty), *Set on N*.
- `POST /api/web/bulk/ {endpoint, ids, field, value}` (apps/web/bulk.py) sends each row, in order of id,
  through the record's own PATCH: the same viewset, serializer, permission, row scoping, row lock and
  save(), each in its own savepoint. A posted invoice is refused in its own words, a row the person may
  not see answers "Not found, or not one you may change", each changed row has its own history line by
  the person through "api: bulk". The answer lists what changed and each refusal; the screen toasts
  "2 changed, 1 refused", lists the refused rows and keeps them chosen. Refused before any row: a field
  the list does not allow, no rows or more than 200, a list with no allow-list.
- `GET /api/web/bulk/?endpoint=...` says what the list offers this person (nothing for a list with no
  allow-list or a person who may change none of its records).

### L10, the plant's rules (commit a8cfec36)
- Settings, System, *Rules* (views/Rules.tsx), the Controller's: a rule watches one kind of record (any
  list's records the edit log keeps); is set off when one *is made*, *is posted*, or *has a field
  changed* (optionally to a value); holds only where each condition does (a record's own values: is, is
  not, at least, at most, more than, less than, contains, empty, set, amounts as decimals; or which
  record a field points at: is, is not, empty, set); and then:
  - *Tell a role*: each login in it is notified with the message and a link, after the change commits,
    never for a change rolled back;
  - *Set a field*: only one the lists set on many rows at once (the same allow-list), through the
    record's own save(), inside the change's transaction in a savepoint of its own; its history line
    reads "rule: <name>" with nobody as its author (so it makes nobody a raiser of what they approve);
  - *Plan a follow-up* on the record for one of its people (created_by...) or a named login, due some
    days on (the person must be able to open the record, as for any follow-up).
- apps/core/rules.py: the edit log (`history._write`) tells the rules of each line it keeps, so a save,
  a QuerySet.update() and the bulk paths all reach them. A rule's own change sets off no rule, so two
  rules that would chase each other each run once. Every run is kept (`RuleRun`, the rule's *What it
  did* panel), a refusal too: a set the record refuses ("This invoice is posted ...") is kept refused,
  the change that set it off stands, and the record in the caller's hands does not keep the refused
  value. A rule that has run is switched off, not deleted, and what it watches and does is not changed
  under its runs. Which kinds are watched is kept per process and read again within 15 seconds of a
  rule saved in another; a save of a kind nothing watches asks nothing more of the database.
- Refused in words beside each box: a field no list sets in bulk, a value naming a record that is not
  there, a change with no field, "posted" on a kind never posted, no role to tell, a condition on a field
  the record does not have or a pointer compared as a number, a follow-up for nobody.
- API: /api/core/rules/ (kinds/ describes what each kind offers), /api/core/rule-runs/?rule=<id>
  (read only). Models Rule, RuleRun (core 0060, schema only). Roles: Controller `*full("core", "rule")`,
  `*view("core", "rulerun")`.

### L10, approval in stages (commit eeecd716)
- Settings, System, *Approval stages* (views/ApprovalStages.tsx), the Controller's: for a kind of
  document approved today (sales order, purchase order, stock adjustment), each stage's turn, name,
  the role that approves it (one holding the document's approve right, or refused in words), from what
  amount in the base currency, and conditions on the document's own values.
- apps/core/approval_stages.py, through apps/core/approvals.py's one `approve()`: a document's approval
  reasons carry each stage that applies ("Stage 2, Credit (AR Manager) (from 5,00,000.00 USD): awaits
  approval." in the tests, whose plant counts in USD), so confirm refuses it and its own screen shows where it stands, with no screen of the
  trading modules changed. Each *Approve* gives the next stage: by someone in its role, never by whoever
  raised or changed the document (`check_not_raised_by`, as every approval), never two stages of one
  document by one person; the last gives the document's approval under its own policy's authority
  (`check_approver`). A stage approval covers the document as read (a fingerprint of it and its lines): a
  line added after stage 1 asks stage 1 again; withdrawing the approval withdraws the stages. Switched
  off, a stage is asked of nothing new; one that has approved anything is switched off rather than
  changed or deleted.
- Which kinds have an active stage is kept per process like the rules' kinds: a kind with none asks
  nothing more of the database for its approval reasons.
- API: /api/core/approval-stages/ (kinds/). Models ApprovalStage, StageApproval (core 0061, schema only).
  Roles: Controller `*full("core", "approvalstage")`.

### Demo (apps/web/demo_plat.py)
- The plant's logo uploaded by Anita; the rule "Exhibition leads rung in two days" (a lead from an
  exhibition gets a call planned for whoever entered it); two sales-order stages (a Sales Manager, then
  from 5,00,000.00 an AR Manager) set up switched off, so the demo's orders and every test that loads
  the demo are approved as their policy says until someone switches them on.

## Review findings fixed before committing
Found reading my own code against CLAUDE.md before each commit, or by its tests:
1. **rule | apps/core/rules.py | a set the record refused left the refused value on the record in the
   caller's hands** (its next save would have carried it). Restored on refusal; R14 now asserts on the
   posted invoice in hand as well as on the row.
2. **rule | apps/core/rules.py | a rule setting a rep or owner that is not there would be refused only at
   commit**, by the foreign key, taking the person's own change with it. Refused when the rule is set up
   ("No party has the id 999999."), scenario R1b; a refusal by the database inside a rule's savepoint is
   kept refused like any other.
3. **crash | apps/core/rules.py | a condition on a yes-or-no field as the screens send it ("true") was
   refused, and a condition could not ask which record a field points at** ("sales rep is empty").
   Caught by R10 and R12 when the tests first ran in the tree; booleans read as sent, pointers asked by
   is, is not, empty, set (compared as a number refused in words). The same run showed two fixtures that
   did not match the plant (a follow-up for a login who cannot open the lead, a lead owner who is not a
   sales rep): the rule was right to refuse both and the fixtures were changed, not the rule.
4. **minor (performance) | apps/core/approval_stages.py | every approval_reasons() call read the
   stage approvals and fingerprinted the lines even where no stage exists**, on every confirm, post and
   screen of every approvable document. Now a per-process set of staged kinds: a kind with no active stage
   asks nothing more (1799 tests of the approving modules green after it).
5. **rule (mistake 1) | apps/core/settable.py | its docstring named a test file that did not exist**; it
   now names apps/web/tests_bulk.py TheAllowListTests, which holds what it says.
6. **minor | apps/core/rules.py | "a invoice"** in refusals: a kind is named with its article.
7. audit_invariants on commit C: four core helpers used only by apps/web/bulk.py were reported uncalled;
   listed in CALLED_FROM_OUTSIDE with the reason, as the existing apps/web callers are, and
   `settable_on` (the rules' use) held back to commit D, where it is called.

## Tests
All runs: `PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1`; browser runs after `npm run build`, with
`PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium GATE_BROWSERS=1`. Logs in calc_w2-plat/part2/.
Scenario table: calc_w2-plat/part2/scenarios.py (L language, H help, G logo, B bulk, R rules, S stages;
refusals first, every figure worked in plain Python).

| Commit | Run | Result |
|---|---|---|
| f7e7762a | apps.core.tests_preferences; browser: plat2 language and help, the sign-out test | 4 OK; 3 OK |
| f7e7762a | audit_invariants; makemigrations --check; tsc -b; vitest; build | no findings (after 9 first: helpers of later commits then in the tree, set aside; three plain FOR UPDATEs made `update_or_create_held`/`lock_rows`); no changes; clean; 165 tests in 40 files; built |
| f7e7762a | apps.core + every apps.web non-browser module, before the part was split into commits (run_a.log) | 1106 run, 1 failure: `/api/web/bulk/` asked by the bulk bar then in the tree with no route; the bar was set aside to commit C, which routes it |
| 2ac0b98b | apps.core.tests_company_logo and every module's PDF and letterhead tests (sales, purchasing, hr, gst, accounting, inventory, manufacturing, e2e, web, core) | 466 OK |
| 2ac0b98b | apps.core + apps.web.tests + apps.web.tests_load_demo | 954 run, 1 failure: the new screen in no menu group; put in Settings, Company; that test again OK |
| 2ac0b98b | browser LogoInTheBrowserTests; audit; makemigrations; tsc; vitest; build | 2 OK; no findings; no changes; clean; 165; built |
| 7cb29ad8 | apps.web.tests_bulk; apps.web.tests with it | 10 OK; 36 OK |
| 7cb29ad8 | browser: plat2, tests_browser, _sales, _crm, _crm_board, _excel, _grouped, _shared_views, _sweep (all three sweeps: every role opens every screen it is offered), _plat, _pilot_ui, _phone, _trail | 69 OK (5,253 s) |
| 7cb29ad8 | audit; makemigrations; tsc; vitest; build | no findings (after the 5 in finding 7); no changes; clean; 165; built |
| a8cfec36 | apps.core.tests_rules; browser RulesInTheBrowserTests | 11 OK; 2 OK |
| a8cfec36 | apps.core + apps.web.tests + _load_demo + _bulk | 975 run, 1 failure: the Rules screen's role picker, untyped, read as a screen keeping /api/core/roles/; typed as a picker (`FieldDef["ref"]`), that test again OK |
| a8cfec36 | browser: plat2, _bell_sign_ins, _admin_only | 13 OK |
| a8cfec36 | audit; makemigrations; tsc; vitest; build | no findings; no changes; clean; 165; built |
| eeecd716 | apps.core.tests_approval_stages; browser ApprovalStagesInTheBrowserTests | 14 OK; 2 OK |
| eeecd716 | apps.core, apps.web.tests, _load_demo, _bulk, and every sales, purchasing, inventory, manufacturing, planning and e2e module that approves a document (35 labels) | 1799 OK (203 skipped: the PostgreSQL race tests) |
| eeecd716 | browser: plat2 (all ten), _to_quote, _stores_drive, _sales, _admin_only | 39 OK |
| eeecd716 | audit; makemigrations; tsc; vitest; build | no findings; no changes; clean; 165; built |
| eeecd716 (tip) | browser SalesBuyingAndBooksSweepTests (every role opens every screen it is offered, New included: Rules and Approval stages for the Controller) | 1 OK (1,552 s) |

Every new screen is driven in a browser test as the role that does the work, the forward action and
its reverse, with its figures read, and a role that must not is refused: Language (Controller in Hindi
and back; a Sales Rep's stays English), Help (Controller, Sales Rep, Auditor), Logo and letterhead
(Controller uploads, prints a sample, is refused a non-picture, takes it off; Auditor sees it and is
offered no upload), Bulk (AR Manager: 2 changed, 1 refused, then set back to nothing; Auditor offered no
checkboxes), Rules (Controller sets up a rule with a condition; AR Manager posts 100.00 and 300.00 and is
told of the second alone; switched off, a 400.00 posting tells nobody; AR Manager refused the screen),
Approval stages (Controller sets up two; Sales Manager then AR Manager approve order B of 6,00,000.00 from
its own screen; stage 2 switched off asks a new order stage 1 alone; Sales Manager refused the screen).

Migrations 0058 to 0061 (Preference; CompanyLogo and Company.logo; Rule, RuleRun; ApprovalStage,
StageApproval) are schema only: no data migration, so no MigrationExecutor test; the `migration`-tagged
tests were not run (the brief allows it). Not run on PostgreSQL or under Asia/Kolkata (the brief forbids
PostgreSQL here); the whole browser suite was not run (the C run took 88 minutes for 69 tests under the
gate's load).

## Left
- Screens' own text stays English: t() and the Hindi catalogue cover the shell and the shared components
  (views/*, shell/*); each module's screens (frontend/src/modules/*, the other areas') call no t(). To
  translate one: wrap its labels in `t()` from lib/i18n.ts and add each string to lib/i18n.hi.ts
  (lib/i18n.test.ts then holds it).
- Help is written for every Settings screen only. The other areas' screens show the general help until
  their registry entries carry `help: { what: "...", steps: ["..."] }` (frontend/src/app/registry.ts,
  each area's own lines).
- L10 stays open for BOM change orders in stages: apps/manufacturing/changes.py `BomChangeOrder` is not an
  ApprovableMixin document. Manufacturing's change: make it one (approved_by/approved_at, an
  `("approve_bomchangeorder", ...)` permission in its Meta, approval_reasons(), can_be_approved(), its
  approve path through ApprovableMixin.approve); approvable_models() then offers it and the stages apply
  to it unchanged. Strike L10 in that commit.
- L8's owner's dashboard (from part 1) is not built; L8 stays open.
- The company form (frontend/src/modules/settings, not mine) could link to Settings, Logo and letterhead.
- Defects seen and not fixed:
  - rule | apps/sales/documents.py | the tax invoice freezes its own supplier block at issue (`particulars["supplier"]`) without the logo, and render_invoice_pdf passes no `logo`, so render_document prints today's logo on a reprint (one issued before the logo prints it; a changed logo reprints the new one): add `**({"logo": company.logo_id} if company.logo_id else {})` to the frozen supplier and pass `logo=printed["supplier"].get("logo")` to render_document.
  - minor | frontend/src/modules/sales/OrderForm.tsx | Approve toasts "Approved" when one stage of several was given (the order still reads pending with the stage lines in its reasons); the PO and stock adjustment screens likely the same: read the answer's status and say "Stage approved; the next awaits its role" while it is pending.
  - minor | apps/core/rules.py | a rule or an active stage made inside a transaction that is rolled back (a test that loads the demo) leaves its kind counted as watched or staged in that process until the next save or approval of that kind asks once and drops it: one extra query, once (apps/core/approval_stages.py the same).
  - minor | apps/core/rules_api.py | the approval stages list counts each stage's approvals with a query per row (`approvals.count`).
  - minor | apps/web/bulk.py | up to 200 rows are 200 PATCHes inside one request with no progress shown; a slow save path makes the person wait with nothing moving.
  - minor | apps/core/rules.py | a follow-up for a person who cannot open the record is refused at each run and kept as refused (FollowUp.save), but setting the rule up does not warn that its person may not see such records.
  - minor | apps/core/rules.py | conditions ask a record's own values and which record a field points at, not that record's values (an order whose customer is in Gujarat cannot be asked).
