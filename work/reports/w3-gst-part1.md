# w3-gst part 1: the GSP adapter, and L14 (law as dated rows)

Worktree /home/user/work/w3-gst, made at ce0df551. Calculations: /home/user/work/calc_w3-gst/scenarios.py
(refusals first, then every expected figure the tests use).

One commit, 99cb0e77 (on ce0df551): "w3: L14 TDS thresholds and GST figures and rates as dated rows; e-invoice
and e-way bill through a GSP adapter". No O row closed; L14 cut down in docs/RISKS.md to what is left (not
struck: the B2CL and e-way bill limits are still settings, and the e-way bill's validity rule is code). Not
pushed. It is one commit rather than two because e-invoice.py, the browser test file and gst/models.py carry
both halves, and splitting meant a second full run of the touched suites on a machine at load 14.

## 1. What was built

### 1.1 The GSP adapter (apps/gst/gsp.py)

One interface to the e-invoice portal (IRP) and the e-way bill portal, whichever GST Suvidha Provider the plant
contracts:

| Call | What it does |
|---|---|
| `generate_irn(payload)` | register an invoice: IRN, acknowledgement, signed QR |
| `cancel_irn(irn, reason, remarks)` | cancel it (the portal's 24 hours) |
| `irn_by_document(type, number, date)` | what the portal holds for a document |
| `generate_eway_bill(payload)` | number and validity |
| `cancel_eway_bill(number, reason, remarks)` | within 24 hours of generation |
| `extend_eway_bill(number, request)` | a new validity, within 8 hours either side of expiry |
| `update_vehicle(number, request)` | Part B: the vehicle it now moves on |
| `eway_bill_by_document(type, number, date)` | what the portal holds for a document |

Each call answers an `Answer` (accepted, refused with the portal's codes and words, found, not found) or raises
`PortalTimeout` (no answer: the portal may have acted all the same).

- **Providers.** `fake` (`FakeProvider` over `FAKE_PORTAL`, the portal's behaviour in memory: IRN as SHA-256 of
  GSTIN, year, type and number; duplicate 2150; 24 hours; e-way validity a day per 200 km or part ending at
  midnight; duplicate 604; extension within 8 hours of expiry; scripted refusals, timeouts and
  accept-then-timeout for tests). Refused where `PRODUCTION` is set. `nic_json` (`NicJsonProvider`): the NIC
  request and response shapes over HTTPS through a GSP that passes them on as JSON, authenticated by headers; the
  transport is injectable, so the tests drive it with no network.
- **Credentials.** `settings.GSP = {...}` first, then `ERP_GSP_PROVIDER`, `ERP_GSP_BASE_URL`, `ERP_GSP_USERNAME`,
  `ERP_GSP_PASSWORD`, `ERP_GSP_CLIENT_ID`, `ERP_GSP_CLIENT_SECRET`, `ERP_GSP_GSTIN`, `ERP_GSP_TIMEOUT` in the
  environment. Never read from or written to a row. They go in request headers only; everything kept of an
  exchange passes `scrub()`, which drops keys that name a credential and blanks any secret's text wherever it
  appears. Nothing in gsp.py or portal.py logs. A test serialises the whole database after an exchange and finds
  no secret in it.
- **No provider named:** the adapter is off and the documents go by hand, exactly as before.

### 1.2 Every request and answer kept on the document (apps/gst/portal.py)

`PortalExchange`: one row per request, on its e-invoice or e-way bill (a check constraint says exactly one): the
operation, the provider, the request (scrubbed), the response as the GSP gave it (scrubbed), what was read from
it, the outcome (sent, accepted, found, not found, refused, timed out, lost, answered and not kept), the portal's
codes and words, and the times. Every field is set by the system (`editable=False`); an answered exchange is
never edited and never deleted. Serialized on both documents as `exchanges`, shown on both screens as "What went
to the portal".

The flow of every send: (A) under the document's row lock, the checks and an exchange "sent", committed; (B) the
call, holding nothing (a lock here holds the company's numbering row, so a slow portal would stop every posting);
(C) under the lock again, the answer kept. A refusal is raised only after the exchange is committed, so it stays.

### 1.3 Never two IRNs for one document (audit shape 5)

While the last generation of a document is unanswered (timed out, or lost: sent and never come back), the next
try does not generate: it asks the portal for what it holds by the document's type, number and date, and keeps
that. Only "nothing for that document" lets it generate. The portal's duplicate refusal (2150 for an IRN, 604 for
an e-way bill) is followed the same way. The same holds for cancelling, extending and changing the vehicle: an
unanswered one asks how the document stands first.

Proved at the worst case: the portal accepts the first call and the answer is lost (the fake's
`accept_then_timeout`). The first click is refused in words ("The portal did not answer in time. It may have
acted all the same: the next try asks it what it holds..."), the second asks by document, finds the IRN, checks
it against the payload as a hand answer is checked, and keeps it. The portal holds one IRN; the document has two
exchanges: generate_irn timed out, irn_by_document found. Also: timed out before the portal had it (asked, not
found, generated: three exchanges, one IRN), the question itself timing out, a send that never came back (taken
as lost after 5 minutes, then asked about, never resent blind), a click while one is in flight (refused in
words), and an answer that is another document's (kept on the exchange as "answered, not kept here", the IRN not
recorded). Rebuilding the payload while a generation is unanswered is refused: what the portal holds could no
longer be checked against it.

### 1.4 A refusal kept, said in words

The portal's codes and words are kept on the exchange and shown on the screen's panel ("2172 Buyer GSTIN is not
valid"); the request comes back refused in words ("The portal refused to register it: Buyer GSTIN is not valid
(code 2172).").

### 1.5 By hand or through the GSP, never both

The hand path stays as it was (build the payload, upload it on the portal, record the answer), for a plant with
no GSP and the day the GSP is down. A document that went through the GSP is not recorded, cancelled or recorded
as cancelled by hand (`refuse_by_hand`), and one done by hand is not then registered, cancelled or changed through
the GSP. `way()` says which way a document went (derived from its exchanges and what it holds, not stored); the
screens offer only that way's actions. An IRN generated by hand on the portal after a GSP timeout is found by the
adapter's own by-document question and kept.

### 1.6 Cancelling

Through the GSP, within the portal's 24 hours: refused in words past them, before anything is sent. The
cancelled IRN's invoice follows the existing credit-note path: `record_cancellation()` posts the full credit note
on the invoice's own date, at the time the portal stamped (its clock allowed PORTAL_CLOCK_AHEAD either way). A
cancellation whose answer was lost is asked about (irn_by_document, status CNL) and followed. One the portal made
that the books could not follow (something settled the invoice meanwhile) is followed by the next call without
asking the portal again. Cancelling posts a credit note, so it is whoever posts invoices (`sales.post_invoice`:
the AR Manager), not the GST Officer.

### 1.7 The e-way bill on the road

`EwayBillUpdate`: each change of vehicle (Part B) and each extension, as the portal made it, through the GSP or
recorded by hand; never edited or deleted. `vehicle_now()` and `valid_until_now()` read the latest, and the gate
check (`_bill_gap`) reads them: a truck changed on the road is the one the gate expects, and an extended bill is
not called expired. Refusals before anything is sent: an expired bill ("extend it first"), the same vehicle, no
reason, "first time" on a bill that has a vehicle, "others" without remarks, where the goods are now (place and
state code), the extension window (8 hours either side of expiry, said with both times), the distance still to go
(1 to 4000 km), the PIN (six digits), an extension that gives no later validity.

### 1.8 L14: TDS thresholds and GST rates as dated rows on the one DatedRate mechanism

- **TDS thresholds.** `TdsRate` carries `single_threshold` and `annual_threshold` from its `applies_from`
  (accounting migration 0052 carries today's values from each section onto its rows). `TdsSection.thresholds_on(
  day)` reads the row standing on the day; `owed()` takes them; purchasing's deduction works a bill at its own
  day's row. A row made without thresholds takes the section's and keeps them. A row something was worked at
  (a deduction at its rate, or one worked at its thresholds, including at a party's own rate) is not edited; a
  new budget is a new row from its day, confirmed by the accountant. statutory/tds_rates.csv already carried the
  thresholds per row; statutory_load now loads them onto the rows.
- **GST figures** (apps/gst/figures.py, statutory/gst_figures.csv, gst migration 0019): interest on tax paid late
  (18%, s.50(1)), the late fee a day (25, nil 10) and its ceilings by turnover band (5,000 to 1 July 2021, then
  1,000 / 2,500 / 5,000, nil 250, Notification 19/2021-CT), the e-invoice reporting window (30 days, from 100
  crore on 1 November 2023, 10 crore from 1 April 2025), each row with its source. The set-off works interest day
  by day at the rate standing on each day of the delay, and the late fee at the fee a day standing each day to
  the ceiling standing at the due date. The constants the set-off and the e-invoice held are gone.
- **GST rates** (apps/gst/rates.py): `GstRate`, the rate the law sets for an HSN (or a heading prefix) from a day;
  the longest prefix standing on the document's day decides. Nothing is seeded (the plant enters them, as TDS
  rates). The e-invoice is refused before its payload is built when a line carries another rate than the one
  standing on the invoice's day.
- **A rate dated after a document never applies to it:** tested for TDS (a bill on 31 March at the old row, on
  1 April at the new), for GST interest (split where the rate changes), and for GST rates (an invoice before the
  new rate's day is not refused at it).
- Screens: Settings > GST figures, Settings > GST rates (list and form, Confirm for the Controller, read-only for
  the GST Officer); the TDS rate screens show and take the two thresholds.

## 2. How to use it

- Turn the adapter on: `GSP = {"provider": "nic_json", "base_url": "https://..."}` in settings, credentials in the
  environment (`ERP_GSP_USERNAME`, `ERP_GSP_PASSWORD`, `ERP_GSP_CLIENT_ID`, `ERP_GSP_CLIENT_SECRET`, `ERP_GSP_GSTIN`).
  Rehearsal: `GSP = {"provider": "fake"}` (refused in production).
- E-invoice screen (Accounts > E-invoices): "Register through the GSP" (GST Officer); "Cancel the IRN through the
  GSP" with a reason (AR Manager, posts the credit note); the panel "What went to the portal" lists every request,
  its outcome, the portal's codes and the words. With no GSP: "Record the portal's answer", "Build the
  cancellation", "Record the portal's cancellation" as before.
- E-way bill screen: "Generate through the GSP", "Change the vehicle", "Extend it", "Cancel through the GSP"; by
  hand: "Record the number", "Record a change of vehicle", "Record an extension", "Cancel it". Panel "On the road".
- API: `POST /api/gst/e-invoices/{id}/register/ {}`, `.../cancel-on-portal/ {reason, remarks}`;
  `POST /api/gst/eway-bills/{id}/generate/ {}`, `cancel-on-portal/`, `extend/`, `update-vehicle/`,
  `record-extension/`, `record-vehicle/`; `/api/gst/figures/`, `/api/gst/rates/` (each with `confirm/`).
- Next budget: Settings > TDS rates, a new row from its day with its rate and thresholds, confirmed; Settings > GST
  figures / GST rates likewise.

## 3. Tests

All run after gate g135 left the machine, on the commit's tree, as
`PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1`:

| Run | Result |
|---|---|
| apps.gst (includes tests_gsp 33, tests_dated 19, tests_setoff's new figures class) | 553 tests OK (1 expected failure, there before) |
| TDS/TCS and roles: apps.purchasing.tests_tds, tests_tds_dated (13 new), tests_review_purch(_roles), apps.sales tds/tcs/brokers/screens_api/review tests, apps.accounting.tests_money_accounts, tests_setup_books, apps.e2e.tests_plant_month, tests_races, tests_review_purch_races, apps.hr.tests_setup_payroll, tests_statutory_seed, apps.imports.tests_cutover_columns, apps.core.tests_roles, apps.web.tests, apps.web.tests_load_demo | 764 tests OK (169 skipped: PostgreSQL-only) |
| Browser, GATE_BROWSER_SLOWDOWN=4: tests_browser_w3gst (3 new), tests_browser_review_purch, tests_browser_tds, tests_browser_tcs, tests_browser_sal2, tests_browser_lut | 21 tests OK |
| audit_invariants | No invariant findings |
| makemigrations --check | No changes detected |
| frontend: npx tsc -b; npx vitest run; npm run build | clean; 170 passed; built |
| scripts/gate/screenkeys.py | 847 writes checked, 0 refused, unread or stale |

Not run: the two new `@tag("migration")` tests (apps/accounting/tests_tds_threshold_migration.py: 0052 carries
194C's 30,000.00 / 1,00,000.00 onto its rows and 194Q's 50,00,000.00; apps/gst/tests_figures_migration.py: 0019
carries the figures, confirmed, interest 18, the 2021 ceilings). They use MigrationExecutor in a
TransactionTestCase, as the brief allows.

Two failures on the first run, both worked out before editing:
- tests_dated: two tests added a figure to a kind before it was seeded, so the kind's carried rows (seeded
  lazily where no migration ran) never came: the test's set-up was wrong, the code right (in production the
  migration carries every kind). Each now seeds first.
- tests_gsp: a portal answer that is another document's came back refused with the bare reason; the exchange
  kept "The portal answered, and it is not kept here: ...". The code was changed so the person is told the
  same words the exchange keeps.

Shown to fail without its step: with register_einvoice's ask-by-document step taken out, the worst-case test
(accepted, answer lost) fails: "ValidationError: The portal's answers went round without settling" (the fake
portal refuses the second generation as duplicate 2150 every time, and the IRN is never kept).

The browser tests drive: the GST Officer registering S2 (refused 2172, said in words and kept in the panel, then
registered, the hand path gone), the AR Manager cancelling (credit note 17,700.00 on the invoice's date; the
officer is not offered it); an e-way bill generated (181000000001), given another vehicle (Breakdown,
KA25CD5678, shown under "On the road") and cancelled (three exchanges); the Controller adding HSN 6305 at 5% from
1 April 2027, the GST Officer reading it without Confirm, the Controller confirming and deleting it. Not driven on
a running demo plant (load_demo): the demo loads in tests_load_demo, but no one opened its screens by hand.

## 4. What is left

Changes outside my files, exactly:
- apps/sales/brokers.py:392: `section.owed(rate, amount, year_before, sum((b.amount for b in untaxed), ZERO),
  thresholds=section.thresholds_on(bill_date))`, so a broker's 194H is worked at its bill day's row, not the
  section's template; and register a reader with `apps.accounting.tds.register_threshold_use` that says whether
  a standing commission bill fell in a row's days, so that row's thresholds are not edited after.
- apps/accounting/gst.py, refuse_untaxed_lines (or the posting hook beside it): call
  `apps.gst.rates.refuse_rates_not_in_force([(label, hsn, rate) ...], invoice_date, number)` through a hook
  registered from apps/gst/apps.py (accounting may not import gst), so a sales invoice is refused at posting, not
  only at e-invoice build, when a line carries another rate than the law's on its date.
- config/settings.py: an optional `GSP = {"provider": os.environ.get("ERP_GSP_PROVIDER", "")}` block is not
  needed (gsp.configuration reads the environment itself); document `ERP_GSP_*` in the deployment notes.
- frontend/src/api/hooks.ts useAct: re-read the record after a refusal too, so a refusal that is itself kept (a
  GSP exchange) shows in the panel without a reload (today the browser test reloads).
- Remove TdsSection.single_threshold / annual_threshold (now only the template a new row copies) once the tests
  that set them on the section set them on rows: tests_brokers.py:40, tests_browser_sal2.py:135,
  tests_plant_month.py:236, tests_races.py:618, sales tests_tcs*.py, tests_screens_api.py:387, purchasing
  tests_tds*.py. Then make the thresholds required confirm figures (now OPTIONAL_FIGURES) once
  tests_plant_month.py (~299) and tests_review_purch_roles.py send them.
- The gst migrations are numbered 0019 and 0020 (accounting 0052): a builder adding gst or accounting migrations
  at the same time will collide at merge; renumber the later one's dependency.

Files changed outside the literal list, for the reviewer: apps/accounting/statutory_load.py (load_tds puts each
row's thresholds on the row), apps/accounting/tds_api.py (thresholds on the rate serializer; confirm vouches for
them only when sent), frontend/src/modules/settings/TdsRateForm.tsx, TdsRates.tsx, TdsSectionForm.tsx (the
thresholds on the rate screens), apps/accounting/migrations/0052 and its test.

Statutory questions for the tax adviser:
- statutory | apps/gst/rates.py | the rate for HSN 6305 (woven polypropylene sacks) after the September 2025
  rate changes: no row is seeded for it; the plant enters it once confirmed | question for the tax adviser
- statutory | apps/gst/figures.py | the e-invoice 30-day limit is read against the turnover figure from 1 April
  2025 (10 crore); whether the plant is at or above it is not known here, so it stays a warning | question for
  the tax adviser
- statutory | apps/gst/setoff.py | the late-fee ceiling is read at the return's due date (Notification
  19/2021-CT "for the tax period June 2021 onwards"); confirm that reading | question for the tax adviser
- statutory | apps/gst/ewaybill.py | the extension window of 8 hours either side of expiry is the portal's
  practice, not Rule 138(10)'s text | question for the tax adviser
- statutory | apps/gst/gsp.py | the NIC-JSON paths, header names and the codes read as "not found" (2283) and
  "duplicate" (2150, 604) are NOT CONFIRMED with the plant's GSP; they are settings | question for the GSP

Defects seen and not fixed:
- minor | frontend/src/api/hooks.ts | useAct re-reads a record only on success, so a refusal kept on the record
  (a GSP exchange) shows in its panel only after a reload.
- rule | apps/sales/brokers.py:392 | a broker's 194H deduction is worked at the section's template thresholds,
  not the row standing on the bill's date. Today they agree (0052 copied the section onto its rows); they part
  at the next budget row: a row from 1 April 2027 with a yearly threshold of 25,000 while the section still
  reads 20,000, and a broker billed 22,000 in that year is deducted 2% of 22,000 = 440 where the row says
  nothing is due.
- minor | apps/purchasing/tds.py | a deduction at a party's own rate reads the thresholds of the row standing
  on its date even while that row is unconfirmed (the rate is the party's, so nothing refuses it).
- rule | apps/accounting/gst.py | posting does not ask the GST rate standing on the invoice's date; only the
  e-invoice build does.
