# w1-gst, part 1: the input-tax-credit ledger, O534, O726, O727, O728

Worktree /home/user/work/w1-gst, from d5f9b1e4. Calc folder /home/user/work/calc_w1-gst
(itc_ledger.py, o728.py).

## Commits

1. `depth: an input-tax-credit ledger ...` (e9a08fea). apps/gst/itc.py: CreditClaim (bill, filing,
   period, table 4A1/4A5, four heads), written when a GSTR-3B filing is recorded (record_claims,
   a filing follow-up registered after keep_filed_figures, reading the kept figures' `itc` list, so
   the ledger and the return filed are one list). Never edited or deleted. A filed month reads its
   claims back; an unclaimed document is claimed in the first open month from its own. A month filed
   before the ledger (its kept figures have no `itc`) keeps what it claimed then: its own documents
   posted before the filing are not claimed again; one posted after is. GET /api/gst/itc/?from=&to=
   (gst.compile_returns).
   - Failed without it: tests_itc late bill `{'cgst': Decimal('0'), ...} != {'cgst': Decimal('180.00'), ...}`
     (before O727 reworked that test, see below); filing writes claims `KeyError: 'itc'`; API `KeyError: '2026-09'`.
2. `O534: ...` (b67d7296). itc.credit pairs bills with 2B lines through gstr2b.reconcile; a bill in no
   2B, marked not available, or with other figures is held (3B `itc_held`, reason each, and a warning
   with the total); claimed from max(its month, its 2B month), first open. A debit note takes back in
   its own month once its bill's credit is claimed (at once on an old-system supply), else waits.
   - Failed without it: `Decimal('900.00') != Decimal('0')` (bill in no 2B), `Decimal('1080.00') != Decimal('0')`
     (not available / other figures), `[] != [(1, Decimal('900.00')), (2, Decimal('-900.00'))]` (note waits).
   - Rewritten, as encoding the defect: tests.py September credit test, tests_rcm_working setUp, and
     e2e/tests_plant_month (the GST Officer now uploads October's 2B through /api/gst/gstr2b/upload/
     before the 3B; 4(A)(5) stays 176400.00 / 66150.00 / 66150.00).
3. `O726: ...` (1e9f0cb2). 4(A)(1) = IGST of each standing bill of entry, through the ledger by its
   duty bill, gated on 2B's IMPG rows. Duty bills, their void notes and overseas suppliers' invoices
   are out of table 5. BE void refused once any filed 3B claimed its IGST (accounting.gst
   refuse_taking_back_claimed_credit, a check the gst app registers).
   - Failed without it: table 5 `{'inter': Decimal('0'), 'intra': Decimal('1214364.00')} != {..., 'intra': Decimal('0')}`;
     the void test errored (no claim was ever written for a BE).
4. `O727: ...` (34238703). PostedTaxDocumentMixin.record_taxes (accounting/mixins.py, the one post
   path both Invoice.post and Bill.post reach) asks month_reported_in first and keeps `reported_in`
   (migrations sales 0098, purchasing 0103, AddField blank). Sale into a month whose GSTR-1 or 3B is
   filed: refused. Bill into a month whose 3B is filed: refused unless `late` (Bill.post(late=True),
   post_bill {"late": true}); then reported and claimed in this month (timezone.localdate), refused if
   this month's 3B is filed too. Opening balances, advances and their plain notes are not asked.
   GSTR-3B reads bills by reported month (`_bills(reported=True)`). BE duty bills post late when
   their month is filed. IRN cancellation refused once its month is filed (einvoice._refuse_cancelling),
   asked before anything goes to the portal.
   - Failed without it (tests_filed_month): `ValidationError not raised` (sale into GSTR-1, into 3B
     alone, bill without late); `TypeError: Bill.post() got an unexpected keyword argument 'late'`;
     API as AP Manager `200 != 400`.
   - Rewritten, as encoding the defect: tests_einvoice's IRN cancellation after September was filed
     (now asserts the refusal and the filed figures standing); tests_itc's late-bill ledger test
     (now: a bill whose filed month went without it, its 2B kept after filing, claimed in October).
   - Fixtures that back-date a note after posting (tests.py x2, tests_reverse_charge, tests_rcm_cash
     x4) now set reported_in with the date; without it they read the note in the posting month
     (December), which is the new rule working.
   - Deviation from the brief's wording: a BILL is refused only when its month's GSTR-3B is filed,
     not GSTR-1 (GSTR-1 reports no purchase; refusing would block a bill the open 3B can still take).
     Tested: test_a_bill_whose_month_has_only_its_gstr1_filed_is_reported_in_its_own_month.
5. `O728: ...` (c4e7c68d). gstr1_json keeps Decimals (money as kept, rates and quantities without trailing
   zeros, never exponent form); gstr1_json_text writes them as exact JSON numbers; /api/gst/gstr1/json/
   returns that text (an HttpResponse: the API renderer would send strings, json floats).
   - Failed without it: `(<class 'float'>, 1456790.0) != (<class 'decimal.Decimal'>, Decimal('1456790.00'))`.

## Driven through the API (in tests, as the role)
- GET /api/gst/itc/?from=2026-04&to=2026-12 as GST Officer: September's claim, 900.00 / 900.00, table
  4A5; 403 for a Purchasing Clerk; 400 for from=2026-4.
- POST /api/purchasing/bills/<id>/post_bill/ as AP Manager into filed September: 400 "is posted as
  late"; with {"late": "true"}: 200, reported_in = this month.
- GET /api/gst/gstr1/json/?period=2026-09 as GST Officer: text carries "val": 1456790.00,
  "txval": 1234567.80, "camt"/"samt": 111111.10, "rt": 18.
- e2e plant month: GST Officer uploads October's 2B through /api/gst/gstr2b/upload/, then the 3B
  through /api/gst/gstr3b/: 4(A)(5) 176400.00 / 66150.00 / 66150.00 as before.

## Not done / left
- Not driven in the browser on load_demo, and no generated return read back on the demo plant
  (fix_common "Done means used"): part 2.
- The office screens: GstReturns.tsx (frontend/src/modules/accounts, the Accounts builder's) shows
  neither 4(A)(1) nor itc_held; no screen for the credit ledger (/api/gst/itc/); the bill screen
  offers no "post as late" and the bill serializer does not list reported_in. Part 2 / the owners.
- The migration lane for sales, purchasing and gst (--tag migration, default settings) was started
  after O727; its result is at the end of this report.

## Defects seen and not fixed
- Race (kind: check before lock): month_reported_in reads GstReturnFiled without a lock, so a filing
  recorded at the same moment as a post into that month lets both through. accounting/mixins.py
  month_reported_in; GstReturnFiled.save takes no lock either. Needs a race() test on PostgreSQL.
- itc.credit drops a document whose credit lapsed under s.16(4) without listing it in itc_held
  (itc.py, `credit_lapsed(...)`: continue): a 2025-26 bill never shown in 2B disappears from the
  3B's held list after 30 November 2026 with no line saying its credit was lost (the 2B match does
  say so in its notes).
- A debit note held because its bill's credit is held is listed in itc_held as a negative figure, so
  the held total in the 3B warning nets it (10,000 bill held 1,800.00 with its full note held reads
  0.00 held). Kind: wording/reporting.
- BillOfEntry.void still also asks refuse_in_a_filed_return by be_date (purchasing/imports.py): a
  BE whose month's 3B is filed but whose IGST no return claimed (held, never in 2B) cannot be voided.

## Migration lane
`manage.py test apps.sales apps.purchasing apps.gst --tag migration --parallel 1` (default settings)
was started after the O727 migrations (sales 0098, purchasing 0103: AddField reported_in, blank). On
this shared machine it had passed 2 of 34 tests, none failed, after about 75 minutes, and it ends with
this session: it did NOT complete. gst's own migration test passed after the ledger's migration
(gst 0013, 1 test OK). The gate's mig lane must run sales and purchasing.

## Suites run (fastsettings, --parallel 1)
- gst + purchasing at O726: 2074 tests OK.
- gst + purchasing + sales with O727: 3340 tests, 4 gst failures, all fixed and rerun green (the
  back-dated note fixtures and the IRN cancellation test, above); purchasing and sales all green.
- gst + e2e.tests_plant_month at O728: 468 tests OK. audit_invariants clean, makemigrations --check
  clean before every commit.
