# w3-portal, part 3: the wave 2 platform rows (core and web)

Worktree /home/user/work/w3-portal (built on ce0df551; parts 1 and 2 are 6e7f1b67 and 600521c1). Part 3 was begun
by a builder stopped by a usage limit at about 18:35 UTC on 26 December, with every edit uncommitted, no report and
no test result seen; the machine restarted at 20:37. This sitting read those edits, kept them, finished them, ran
their tests and committed them. Detached HEAD in the worktree, not pushed. Scenario tables:
/home/user/work/calc_w3-portal/part3_scenarios.py (the builder before: notifications, prune, stages, rules, bulk),
part3_counters.py (O875) and part3_demo.py (O876, O877).

## Commits

| Commit | Rows | What |
|---|---|---|
| cdbcb546 | O873 | reorder_nightly scheduled at 02:00, after plan_nightly |
| edd4c56c | O856 O857 O858 O859 O867 | one unread notification a key (constraint, migration 0063), mark-unread refusal, nightly prune, paged list, a check read today not told again |
| c6a5c13d | O864 O866 O868 O869 | rules: follow-up login asked at setup, people asked again at each run, list filtered by kind, counts by annotation |
| 267157ce | O870 O871 | a confirmed order's header change asked of the policy and stages; confirmed before a stage reads not required |
| a040a79f | O860 | a replayed second-factor code kept as "Code already used" |
| 89559019 | O855 | the Excel download compared with the list it names |
| be48085b | O865 | bulk changes 25 a request, in turns, with progress |
| 2515a457 | O872 | the warehouse choice closes after Confirm |
| 508f5f99 | O875 O876 O877 | demo: counter readings, RC-SAHY rate contract, shared views someone can pick up |

Each commit removes its rows from docs/RISKS.md. scripts/gate/registercheck.py ce0df551 HEAD: 0 rows named fixed
and still open. Rows of mine left open: O854, O861, O862, O863 (see What is left).

## What was built, row by row

### Notifications (O856, O857, O858, O859, O867)

- **O856** One unread notification a person and key is held by the database: a partial unique constraint
  `one_unread_notification_a_key` (user, key) where unread and the key is not empty. notify() takes the waiting rows
  FOR NO KEY UPDATE in key order inside its own transaction; a create refused by the constraint (another notify()
  made one between our read and our insert, and committed) re-reads that one, locked, and brings it up to date.
  Migration 0063 first puts away the older of any unread pairs (keeps the newest by created_at, id), then adds the
  constraint. Proved on PostgreSQL with race() (apps/web/tests_notification_race.py; apps/e2e is not mine): with the
  fix one row; without it `AssertionError: 2 != 1 : [('Invoices overdue: 4', None), ('Invoices overdue: 5', None)]`.
  The migration's MigrationExecutor test (tests_notifications.OlderUnreadPutAwayTests, tagged migration) was written
  and not run, as the brief allows.
- **O857** Marking an old notification unread beside a newer unread one under its key is refused (400) in words:
  `"Invoices overdue: 4" is unread and says what this one said, as it stands now: read that one.` Reverse of read is
  DELETE .../read/; read stays as it was; delete of a notification is unchanged (one's own only).
- **O858** `manage.py prune_notifications` removes notifications read more than 90 days ago (KEPT_READ_DAYS),
  counted from the plant's midnight; unread ones stay however old. Scheduled nightly at 03:20 (apps/core/schedule.py).
  Worked case: today 30 Jun 2026, read 31 Mar 23:00 removed, read 1 Apr 00:00 kept.
- **O859** The notifications page (frontend/src/views/Notifications.tsx) reads 50 a page with Newer and Older and
  "1–50 of 60"; the unread count comes from the server's total, not from the page. Hindi for the three new strings.
- **O867** checks.tell does not hand back, unread, a check a person has already read since the plant's midnight: a
  second morning_checks the same day (a retry, by hand) leaves it read.

### Rules and stages (O864, O866, O868, O869)

- **O866** A follow-up rule naming a login (follow_up_login) is refused when saved if that login no longer signs in
  or may not read the kind the rule watches, beside the field, naming the login.
- **O868** What is asked of a rule's people when it is saved (maker's rights on the kind and the field it sets, the
  notified role, the follow-up login) is asked again each time it acts (rules.refused_now, in carry_out). A rule whose
  maker lost sales.change_lead keeps its run, recorded "Refused: ...", and sets nothing; a notified role that lost the
  right to read the kind is told nothing.
- **O869** The rules list shows only rules on kinds the reader may read (readable_kinds(), shared with the rule runs
  list).
- **O864** The rules and approval stages lists count runs and approvals by annotation; the query count for one row
  equals that for three.

### Approvals (O870, O871)

- **O870** A confirmed sales or purchase order's own save is asked of the policy and the stages when it changes a
  field that can move what they weigh (all but approved_*, approval_note, approved_figures, updated_*, status): the
  order as stored is weighed against the order as saved, in one transaction, and refused with the stage's words.
  Worked case: 4,000 at 100.00 EUR = 4,00,000.00 EUR; at 1.20 (from 1 Mar) 4,80,000.00, under stage 2 at
  5,00,000.00; redated to 16 Mar, at 1.30 (from 15 Mar) 5,20,000.00, refused: "Stage 2, Credit (AR Manager) (from
  5,00,000.00 USD) is asked of it now, and has not approved it."; redated to 10 Mar it stands. The sales and
  purchasing approval tests (408) pass with it.
- **O871** An order confirmed before a stage from an amount was set up reads "not required", not "Awaiting
  approval": a confirmed (or cancelled) order is decided (approval_decided), and its panel lists only the stages it
  was given. A draft over the same amount still awaits both stages (Sales head, Credit): a stage with no amount
  applies whenever a stage from an amount does (stages_for).

### Second factor (O860)

second_factor.refused() says why a code fails: CODE_LOCKED, WRONG_CODE, or CODE_USED ("Code already used") for a
right code given again within its thirty seconds. check() is refused() is None. Both count towards the lock; the
step page says "That code has been used already. Wait for the next one your app shows."

### Excel download compared with what it names (O855)

POST /api/web/export/ read the named list as the person, then wrote whatever rows the browser sent. Now a list (an
answer that is a list with X-Total-Count) is read whole, page by page as the person (at most 20,000 rows); the screen
sends each row's id (ListView sends `ids`); the ids must be exactly the list's rows, and every figure, day, moment
or yes-or-no in a row must be one that row holds. Words are the screen's ("Draft") and are not compared. Anything
else is a report: its figures are looked for in its answer, and the columns holding any it does not hold are named
on the About sheet under "Worked out on the screen". The grouped totals (views/Grouped.tsx) now name what they are a
download of, /api/web/summary/ with the grouping, not the list. Refusals: rows not the list's (count, ids, a figure
not held), with "The list may have changed since the screen read it: download again."

### Bulk changes in turns (O865)

web/bulk.py takes at most 25 rows a request (was 200): "26 rows in one request is more than one takes (25); send
them 25 at a time, so each answer says which were changed." The list's bulk bar sends its rows 25 at a time, shows
"25 of 30 sent", and on a turn cut off says "Stopped after 25 of 30: the rest were not tried, and stand as they
were."

### Warehouse choice closes (O872)

forms/WarehouseChoice.tsx closes after Confirm (setAsking(false), choice cleared), so a screen that stays put
offers its button again.

### The demo (O875, O876, O877)

- **O875** demo_mfg.counters(), called by one line of load_demo after the runs are released: LOOM-05's picks
  1,204,000 then 1,250,000 (46,000 picks, 116.84 m of FAB-50-87 at 10 picks an inch, 10.222226 kg at 87.4891 g/m)
  and EXT-1's kilogrammes 58,210.500 then 58,630.250 (419.750 kg). The two machines are posted in key order: the
  step is one transaction and a reading holds its machine's row (the lock-order sentinel refused the other order).
- **O876** apps/web/demo_w3portal.rate_contract(): RC-SAHY for Sahyadri Cement Works, valid 1 Apr to 31 Mar of the
  current financial year, SACK-CEM50 at 9.70 from 1, and Imran's draft order for 20,000 priced on it: 1,94,000.00,
  CGST and SGST 17,460.00 each, 2,28,920.00. The dealers' list test reads the lists with no customer.
- **O877** demo_plat: "Posted invoices" is kept by Imran and shared with Sales Rep (Priya picks it up); "Bills to
  post" is kept by the administrator and shared with AP Manager (Ravi picks it up); Rohit keeps "Drafts to post" to
  himself. A view is shared only with a role its keeper holds (the administrator with any), and Rohit and Anita were
  the only holders of the roles they had shared with.

## How to use it

- Notifications: the bell's page has Newer and Older; an old one cannot be marked unread while a newer one under its
  key is unread (read that one). Nightly prune at 03:20, or `python manage.py prune_notifications`.
- Rules: a rule whose people lost a right shows "Refused: ..." in its runs; give the right back or change the rule.
- Orders: changing a confirmed order's date or currency may now be refused naming the stage it would need.
- Excel: unchanged on the screen; a download that no longer matches the list asks to be downloaded again.
- Bulk: unchanged on the screen; large selections go in turns of 25 with progress.

## Tests

Every run: `PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1`; outputs in /home/user/work/calc_w3-portal/p3_*.txt. The gate file was absent
throughout this sitting (checked before each run).

On the working tree that became the tip:
- apps.core and apps.portal (p3_core): 992 tests, 2 failures, both there at ce0df551 and not mine (see What is
  left): tests_permissions (BillSerializer's `released`, `releasable`) and tests_plant_name (demo_sal.py).
- sales and purchasing approval, currency and money tests for O870 (p3_sp): 408, OK.
- apps.web: tests_export, tests_checks, tests_bulk, apps.web.tests, tests_load_demo (61), and the browser tests
  grouped, excel, bell_sign_ins, plat2, shared_views, plat, pur3, sales, with the notification race (skipped on
  SQLite) (p3_web2): 191, 2 failures, both the bulk bar's: its last toast was worded before the last turn's answer
  was counted (fixed in BulkBar.tsx) and the turns test expected a progress line on a bar that closes once every row
  is changed (test corrected). Re-run: BulkInTurnsTests and BulkInTheBrowserTests, 3, OK (p3_plat2b); the other
  eight plat2 tests passed on the same build (p3_plat2).
- PostgreSQL, own database, test databases dropped first: TwoNotifyAtOnceTests with FOR NO KEY UPDATE, OK (p3_race2).
- Frontend: npm run build (tsc -b and vite) OK; npx vitest run 171, OK (p3_vitest4). One earlier full run had two
  timeouts at vitest's 5 s with the load average at 27 (Lines.test.tsx, RecordScreen.render.test.tsx); both pass
  alone (p3_vitest3): left as a speed-decided test.
- audit_invariants: the first run found two plain FOR UPDATE locks in notify() (O257's deadlock shape); both now
  take no_key=True, amended into edd4c56c. On the tip (508f5f99): "No invariant findings." (p3_audit2).
- makemigrations --check: No changes detected. screenkeys.py: 847 writes checked, 0 refused, unread or stale.

Each commit's own tree, from git archive (p3_c1 to p3_c8): c1 tests_schedule 24 OK; c2 tests_notifications,
tests_schedule, tests_checks 52 OK and tsc -b OK (c2b, after the lock fix: tests_notifications 9 OK); c3
tests_rules, tests_whatsapp, portal tests_told, tests_approval_stages 82 OK; c4 tests_approval_stages, inventory
tests_adjustment_approval, sales tests_approvals, purchasing tests_approval_tiers 126 OK; c5 tests_sign_ins,
tests_second_factor, tests_users_api 94 OK; c6 tests_export and TheTradingListsShowTheDemoTests 18 OK, tsc -b OK;
c7 tests_bulk 10 OK, tsc -b OK; c8 tsc -b OK, vitest src/forms 20 OK. The last commit's tree is the tree the web
lane ran. Browser tests ran once, on the tip's build.

Fails without the fix (the new tests run on an archive of 600521c1, p3_unfixed*.txt):
- O856 `AssertionError: IntegrityError not raised`; on PostgreSQL `AssertionError: 2 != 1 : [('Invoices overdue:
  4', None), ('Invoices overdue: 5', None)]`
- O857 `AssertionError: 200 != 400 : b'{"id":1,"text":"Invoices overdue: 3",...`
- O858 `ImportError: cannot import name 'KEPT_READ_DAYS'` and `KeyError: 'prune_notifications'`
- O867 `Lists differ: [(4, 'Invoices past due: 1'), (2, 'Invoices past due: 1')] != [(2, 'Invoices past due: 1')]`
- O873 `'reorder_nightly' not found in ['plan_nightly', 'prune_api_key_uses', ...]`
- O864 `AssertionError: 5 != 3` (queries for three rows against one)
- O866 `AssertionError: 201 != 400` (the rule was saved)
- O868 `AssertionError: True is not false` and `AssertionError: 3 is not None`
- O869 `Lists differ: ['Exhibition leads', 'Posted invoices'] != ['Posted invoices']`
- O870 `AssertionError: PolicyRefusal not raised`
- O871 `AssertionError: ApprovalStatus.PENDING != 'not_required'`
- O860 `Couldn't find 'That code has been used already.'`
- O855 `AssertionError: 200 != 400` (typed rows written)
- O865 `KeyError: 'ids'` in tests_bulk test_b2: 26 rows in one request were taken, with no refusal of `ids`
- O872 vitest `AssertionError: expected <select>…(3)</select> to be null`
- O875 `Lists differ: [] != [('LOOM-05', '1204000.000', '0.000'), ...]`
- O876 `ValueError: not enough values to unpack (expected 1, got 0)` (no rate contract)
- O877 `Lists differ: [] != [('Posted invoices', 'Imran Shaikh', False)]`
- O859 (paging) was not run against the old screen: its browser test asks for an Older button the old screen lacks.

Not run: the migration-tagged MigrationExecutor test of 0063 (OlderUnreadPutAwayTests), as the brief allows.

## What is left

- **O854** (broker role) stays open: the change spans files not mine. Exact change as part 1's report gives it:
  core PartyRole gains `BROKER = "broker", "Broker"` with an AlterField of PartyRoleAssignment.role;
  apps/sales/brokers.py:82 `require_role(order.broker, PartyRole.BROKER)`; apps/sales/tests_brokers.py gives the
  broker that role and reads "does not have the Broker role"; frontend/src/modules/sales/brokerRefs.ts:7 queries
  `role_assignments__role: "broker"`; tests_browser_sal2.py and demo_sal.py give their broker the role; a sales data
  migration gives BROKER to every party already named as an order's broker, with its MigrationExecutor test.
- **O861** (Hindi on module screens) stays open: frontend/src/modules/* is not mine. Recommendation: each module's
  owner wraps its screens' labels in t() with their Hindi in lib/i18n.hi.ts, module by module, and a vitest ratchet
  counts the literal labels left per module so the number only falls.
- **O862** (per-screen help) stays open. Recommendation: one owner adds `help` to the registry entries of the
  screens used daily (orders, quotations, invoices, deliveries, bills, receipts, payments, work orders, issues),
  in one sitting since registry.ts is shared, and a ratchet test in frontend/src/shell counts entries with help.
- **O863** (Approved after one of several stages) stays open: modules/sales/OrderForm.tsx:143 and
  modules/purchasing/OrderForm.tsx:145 are not mine. Exact change: each order viewset's approve (apps/sales/views.py
  approve, and purchasing's) answers `{**serializer.data, "approval_status": order.approval_status(), "awaiting":
  [r for r in order.reasons_told_to(request.user) if r.endswith("awaits approval.")]}`; the Approve button calls
  `act.run("POST", ".../approve/", {}, { done: (r) => r.approval_status === "approved" ? "Approved" : "Your stage is
  approved. " + (r.awaiting[0] ?? "The next stage awaits its role."), onDone: () => void approval.refetch() })`,
  and a browser test approves a two-stage order as the first role and reads the second awaited.
- **O873** docstring: apps/purchasing/management/commands/reorder_nightly.py lines 4-7, "Meant to be run each night
  ... only once it is scheduled." becomes "Run each night by the scheduler at 02:00, after plan_nightly
  (apps/core/schedule.py); a failing night shows on the Health screen the next morning."
- The notification race test is apps/web/tests_notification_race.py: apps/e2e is not mine; it may move to
  apps/e2e/tests_races.py.

Defects seen and not fixed:
- minor | apps/purchasing/serializers.py | BillSerializer's method fields released and releasable return lists not
  named in apps/core/tests_permissions (test_every_method_field_returning_a_list_today_is_named fails, at
  ce0df551 too)
- minor | apps/web/demo_sal.py | names the demo company in a live source: apps/core/tests_plant_name
  test_no_page_template_or_screen_names_the_demo_company fails (at ce0df551 too)
- minor | frontend/vite.config.ts | vitest's 5 s default per test: forms/Lines.test.tsx (O495) and
  views/RecordScreen.render.test.tsx (inv6) timed out once with the machine loaded and pass alone, a test the
  machine's speed decides
- rule | apps/web/export.py | a list download's words are not compared with the list (they are the screen's own,
  "Draft"), so a name typed into a text column still reaches a workbook headed "Read from" the list; row count,
  ids, figures, days, moments and yes-or-no are compared. Whether text columns should be matched to some value of
  their row is for the owner.
