# w3-portal, part 1: the customer portal

Worktree /home/user/work/w3-portal, built on ce0df551. One commit: 6e7f1b675c9673dbdaf0b03400bb2913af898324 (detached HEAD in the worktree, not pushed). Scenario table: /home/user/work/calc_w3-portal/portal_scenarios.py.


## What was built

### Who may sign in, and where they may go (apps/core/outside.py, apps/core/second_factor.py)

A portal account is a Django login that belongs to one customer party. Core cannot import the portal, so the portal
registers itself with core when it starts (`register_outside(PortalKind())` in apps/portal/apps.py). Core then
treats every login that kind holds as an outside login:

- **The fence.** Before any view runs, the core Gate middleware (second_factor.Gate, already in MIDDLEWARE) asks
  `outside.fence(request, user)`. An outside login reaches only views that carry `outside_accounts = "portal"`,
  plus Django's sign-in pages (SIGN_IN_PAGES: login, logout, second factor, password change and reset). Every
  other address refuses it: an /api/ address or any write gets 403, and a page fetched with GET redirects to
  /portal/. An address that resolves to no view is refused too. The fence goes by address, not by each view's
  permissions, so the views that let in anyone signed in (/api/core/me/, notifications, saved filters, endpoints,
  record notes and files) do not let a customer in. A view added later is refused until it names the portal.
  The fence reads the session's user before the second factor, so a half-signed-in customer is fenced as well.
- **A password alone never signs one in.** `second_factor.required()` is True for every outside login, so it
  always needs a code. HTTP basic and API keys refuse it.
- **Enrolment from outside the plant** is allowed only while the account's invitation stands (`enrol_by`: as
  long as the mailed link, Django's PASSWORD_RESET_TIMEOUT, 3 days by default). Office logins still enrol only at
  the plant.
- **No role, no permission, no admin standing.** Signals in apps/core/roles.py refuse any group or permission
  for an outside login, and refuse is_staff or is_superuser. The office's list of logins
  (/api/core/users/) leaves portal logins out.
- **Sign-in throttling** (apps/core/auth.py LockoutModelBackend) is unchanged and applies to them as to everyone.
  There is a test for it.

### The account (apps/portal/models.py, office.py)

`PortalAccount`: party (holds the Customer role), user (one-to-one, set by the system), name, email (also the
username), phone, status, invited_at, enrol_by, closed_on, closed_reason, reopened_reason.

| Action | Who (setup_roles) | What happens |
|---|---|---|
| Make (POST /api/portal/accounts/) | Sales Manager (portal.add_portalaccount) | Makes a login with no usable password and mails a link to set one. Refused when the party is not a customer, the address already has an account ("reopen it"), or the address belongs to an office login. |
| Edit name and phone (PATCH) | Sales Manager (change) | Party and email are refused: "an account is one person's mailbox". Close it and make another. |
| Invite again | Sales Manager (change) | A fresh link and a fresh enrolment window. Refused while closed. |
| Reset their phone (reset-second-factor) | Sales Manager (change) | The factor goes, sessions end, and the person is invited again. Refused when there is no factor ("invite them again instead"). |
| Close (reason) | Sales Manager (portal.close_portalaccount) | The login is switched off and every session ends at once. The second factor goes with it. It takes effect from that moment and is never back-dated. |
| Reopen (reason) | Sales Manager (close) | The login is switched on and the person invited again, to enrol afresh. |
| Delete | nobody | 405 from the API, and refused in the model. What the person did stays signed by them. |
| Read | Sales Manager, AR Manager (view) | |

Each step is recorded in the account's history (made, each invitation mail with its address, close and reopen
with the reason, reset), with who did it. The office screen is **Sales > Customers > Portal accounts**
(frontend/src/views/PortalAccounts.tsx, PortalAccountForm.tsx).

### What the customer's person sees (apps/portal/api.py, /api/portal/)

Every read is filtered by the account's party (`PortalScopedMixin`, registered with audit_invariants' scope
check). A record of another party's answers 404, as does a draft or unposted one. The portal never answers 403 to
a valid portal person: it uses 404 for scoping and 400 for refusals, because the shared client treats a 403 as
"signed out". The office (any office login, superusers included) gets 403 from every portal address.

| Address | What |
|---|---|
| summary/ | Party, company, amount due (sales.outstanding_balance), overdue, open orders, open complaints, artwork waiting |
| orders/, orders/{id}/, orders/{id}/pdf/?kind=acknowledgement or proforma | Confirmed orders (not samples): lines with shipped and to come, deliveries, invoices. Nothing of the broker or rep. |
| samples/ (same shape) | Sample orders |
| deliveries/, {id}/, {id}/pdf/ | Posted deliveries, the batches each line came off, LR and vehicle |
| invoices/, {id}/, {id}/pdf/ | Posted invoices and credit or debit notes: total, amount due, overdue, due date |
| statement/?since=&as_of=, statement/pdf/ | sales.customer_statement. Dates that cannot be read, or a start after the end, are refused in words. |
| complaints/ (GET, POST), {id}/reopen/ | Raised through Complaint itself (manufacturing.complaints): customer and received_on set by the server, batches named by the code on the bag's label, accepted only if a posted delivery shipped that batch to them. Any other batch gets the same words, whoever had it. The Quality Manager is notified. Reopen goes through Complaint.reopen. |
| artwork/, {id}/approve/, reject/ (note), withdraw/ (note), {id}/files/{file}/ | Versions sent to them (never drafts), through ArtworkVersion.decide and withdraw_decision, signed "Name (portal)". The Sales Manager is notified. |
| tenders/ | Their tenders. Our bid is hidden while a tender is open, and nothing of other bidders is shown. |

### The portal application (frontend/src/portal/)

A separate Vite entry (src/portal/index.html), built to web/src/portal/index.html and served at /portal/ by
apps/portal/api.page with the office's CSP. A customer's browser downloads none of the office's code. It uses the
shared api/client.ts and lib/format.ts. Pages: Your account (tiles), Orders, Order, Samples, Deliveries,
Delivery, Invoices (PDF per row), Statement (between dates, with PDF), Complaints (raise and reopen), Artwork
(approve, reject, take back, files), Tenders. Each list asks for its latest 500 rows. A person signed in at
/accounts/login/?next=/portal/ lands there, and an office login that opens /portal/ is sent to /app/.

### Demo

apps/web/demo_w3portal.py (one line in load_demo): Narmada's buyer, Sanjay Patil, sanjay@narmada.example, with
the demo password. He signs in at /portal/ and enrols a phone on first sign-in.

## How to use it

1. As the Sales Manager: Sales > Customers > Portal accounts > New. Choose the customer, give the person's name
   and email, and Create. The person receives a link to set their password.
2. The person sets a password, signs in at /portal/, and sets up an authenticator app (within the invitation's
   3 days). From then on they need the password and a code each time.
3. A lost phone: open the account and choose **Reset their phone**. A person who has left: **Close**, saying why.
   Back again: **Reopen**.

## Tests

All run with `PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1` after the gate released the machine.

| What | Result |
|---|---|
| apps.portal (27) | OK |
| apps.web.tests_browser_portal (5), Chromium | OK, and OK again at GATE_BROWSER_SLOWDOWN=4 |
| apps.web.tests + apps.web.tests_load_demo (83) | OK |
| apps.core (918) | 2 failures, both already failing at ce0df551 and outside this work: tests_permissions expects BillSerializer.read_back_lists == ["carried"] (it names three), and tests_plant_name finds the demo company in apps/web/demo_sal.py |
| Route walkers and query-count tests elsewhere (364): sales tests_tcs, tests_screens_api, tests_brokers; purchasing tests_tds, tests_msme, tests_msme_interest, tests_review_gate, tests_screens_api; accounting tests_banking_api; manufacturing tests_review_o376, tests_review_sechr_o348; planning tests_screens_api | OK |
| audit_invariants | No invariant findings (the first run found the portal's artwork serializer not naming `artwork`, now listed read-only) |
| makemigrations --check | No changes detected (0001_initial read from calc_w3-portal/mm_portal.txt: one CreateModel, PortalAccount) |
| npm run build, tsc -b, vitest (170) | OK |
| scripts/gate/screenkeys.py | 842 writes checked, 0 refused, unread or stale; the portal's six writes and the office screen's are read |

What the tests prove, refusals first:
- **Scoped by party**: B's person asks each of A's records at every detail address of the portal's router (16
  requests: each read, each PDF, reopen, the three artwork answers, the files). Every one answers 404, and A's
  artwork is unchanged. Lists hold only their own records. B's draft order and unposted delivery are not shown to B.
- **The office refuses a portal login everywhere**: every address the resolver routes, by GET, POST, PATCH and
  DELETE (over 2,000 requests). /api/ and writes answer 403, and pages redirect to /portal/. The test also covers
  the views open to anyone signed in, basic auth, half signed in (password but no code), roles and admin standing
  refused, and the users list.
- **Sign-in**: wrong passwords lock a portal login (with a control showing the password alone gets as far as the
  code). Enrolment from outside is allowed while the invitation stands and refused after it; an office login still
  enrols only at the plant.
- **Figures** (calc_w3-portal/portal_scenarios.py): amount due 600.00, overdue 600.00, invoice 1,000.00 due
  2026-03-31 with 600.00 left, statement Invoice 1,000.00 then Payment 400.00 closing 600.00 (and 1,000.00 to 5
  March), order 10 sent and 0 to come, second order 3 sent and 5 to come, B 500.00.
- **Office**: make (mail and the link sets the password), the refusals (not a customer, an office login's address,
  an existing account, a Sales Rep, delete), close, reopen with history, name changes but email refused, reset of
  a lost phone.
- **In the browser**, as Acme's buyer: account tiles, invoice row and its PDF, order, delivery batch, statement,
  tenders, samples; a complaint refused for a batch never sent, then raised; artwork approved, taken back, a
  rejection refused without a note, then rejected; an office address sends them back to the portal, another
  customer's order is "Not found", and they sign out. As the Sales Manager: make, close and reopen an account
  (two mails). A Sales Rep is offered no Portal accounts link.

A browser run found a real fault, now fixed: the reason typed for taking an artwork answer back was carried into
the next rejection's note, so a rejection with no note of its own went through with the withdrawal's reason. The
note is now cleared when each answer succeeds, before the page reads the new state.

## What is left

- **frontend/vite.config.ts is not my file.** The portal's own entry needs, in `build`:
  `rolldownOptions: { input: { main: "index.html", portal: "src/portal/index.html" } }`. It is in this commit,
  because without it the portal can be neither built nor tested. Keep it when merging.
- **O854 is not fixed.** Changing the role check in brokers.py alone breaks apps/sales/tests_brokers.py (not
  mine), so no green commit could hold it. The exact change:
  core PartyRole gains `BROKER = "broker", "Broker"`, with an AlterField of PartyRoleAssignment.role in core;
  apps/sales/brokers.py:82 becomes `require_role(order.broker, PartyRole.BROKER)`, docstring to match;
  apps/sales/tests_brokers.py `party(..., vendor=True)` gives the broker PartyRole.BROKER, and its assertion
  reads "does not have the Broker role"; frontend/src/modules/sales/brokerRefs.ts:7 queries
  `role_assignments__role: "broker"`; apps/web/tests_browser_sal2.py and apps/web/demo_sal.py give their broker the
  role; a data migration in apps/sales gives BROKER to every party already named as an order's broker, tested with
  MigrationExecutor in a TransactionTestCase tagged migration.
- **Hindi**: the portal's pages are English only. They use no t(), because every literal t() must have its Hindi
  in i18n.hi.ts. The office screen's label, like its neighbours', has no Hindi entry.
- **No data migration** was written (0001_initial is a schema migration), so there is no MigrationExecutor test.
- **Lists ask for their latest 500 rows** (`page_size=500`). A customer with more orders than that sees the latest
  500, with no pager yet.
- **The customer's language, time zone and notification preferences** are the plant's.
- **A cost to know about**: for a signed-in session, the fence and second_factor.required each ask once a request
  whether the login is a portal account (an indexed EXISTS). kind_of caches the answer on the user object, but the
  session's user and request.user are two objects. The query-count tests are unaffected because they sign in with
  force_authenticate.
- Defects seen and not fixed:
  - minor | apps/core/tests_permissions.py | EverySerializerRefusesWhatItReadsBackOnlyTests expects BillSerializer.read_back_lists ["carried"]; the serializer names ["carried", "released", "releasable"] at ce0df551, so the test fails on the base tree
  - minor | apps/web/demo_sal.py | names the demo company, so apps.core.tests_plant_name.NoLiveSourceNamesTheDemoTests fails at ce0df551
