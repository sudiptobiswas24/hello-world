# w1-gst, part 2: Rule 37, s.17(5), s.16(4), the monthly set-off, O535, the screens

Worktree /home/user/work/w1-gst, continuing from part 1's tip c4e7c68d. Calc folder
/home/user/work/calc_w1-gst (rule37.py, s17_5_s16_4.py, setoff.py).

The predecessor had left Rule 37 uncommitted (reversals.py, GstLedgers, the 3B's 4(B)/4(D)/4(C), the API,
roles, migration 0014, six tests). Kept as it was, after reading it through: its tests passed. One defect
in it was found by the gst suite and fixed before committing (4(C) was computed before 4(A)(3) was set, so
the 6.1 working lost reverse-charge credit), and two methods nothing called were removed (audit).

## Commits

1. `12effb5e depth: Rule 37 ...` CreditReversal (fact, never edited or deleted, with its entry and the
   month whose 3B reports it: the first open on its day). review() works Rule 37 again for every bill a
   filed 3B claimed, as payments stand, and books only the difference from what stands reversed: part
   payment reclaims its share, a voided payment reverses again (one function, forward and back). 3B:
   4(B)(2), 4(D)(1) (and 4(A)(5) again, circular 170/02/2022), 4(C), and a warning while a review would
   book something. GstLedgers (/api/gst/ledger-accounts/, Controller) set up once, accounts checked against
   the taxes that book to them. GET /api/gst/credit-reversals/due/, POST .../review/ (GST Officer).
   - Failed without the reordering of 4(C): tests_rcm_working `credit_of_the_period {'igst': 0, 'cgst':
     4500.00, ...} != {'igst': 500.00, 'cgst': 4600.00, ...}`. The Rule 37 tests themselves cannot run
     without reversals.py (ImportError); their numbers are rule37.py's (900.00, 450.00, 228.81, 1,342.38).
2. `e5a9e6e1 depth: section 17(5) ... section 16(4) ...` BlockedCredit on the bill line (clause, reason;
   GST Officer, /api/gst/blocked-credits/). Its tax is claimed in 4(A)(5) and taken back in 4(B)(1) of the
   same 3B; recording the filing books it from the kept figures (record_blocked, a filing follow-up after
   record_claims): Dr blocked-credit / Cr input. A debit note on a blocked line gives back its share in its
   own return (s17_5_reclaim, negative in 4(B)(1)). A flag set after the bill's claim was filed is taken
   back by the review in the next open return. The flag cannot be removed or re-claused once a filed return
   reported its bill; it goes on the bill's own line only. Rule 37 reverses only the credit 17(5) left.
   s.16(4): itc.credit now lists a lapsed document (3B `itc_lapsed`) instead of dropping it silently (part
   1's reported defect), until the review writes it off (Dr lapsed-credit / Cr input, 4(D)(2)); a debit
   note after that gives back its share. Bills claimed in a month filed before the ledger are not written off.
   - Failed without the 4(B)(1) beside the claim: `{'cgst': Decimal('0'), ...} != {'cgst': Decimal('180.00'), ...}`.
3. `2b62edf9 depth: the monthly GST set-off ...` setoff.py: utilise() (s.49(5), s.49A, Rule 88A), interest
   (s.50(1), 18% from the day after the 20th, on the cash), late fee (s.47, 25/day a head, 10 nil, ceiling by
   turnover band, notification 19/2021-CT). GstSetOff.make works it out again on its day from the 3B (as
   filed once filed) and the last standing set-off's closing (or GstLedgers.opening_*), keeps every figure,
   books Dr output / Cr input by credit head used, cash Dr cash ledger / Cr bank / Cr cash ledger, interest
   and fee to expense. A month that moves nothing books no entry and only carries the ledger forward. Void:
   latest standing only, entry reversed, month set off again; months in order. API: working/ (GST Officer),
   POST and void (AP Manager).
   - Tests: new module; numbers from calc setoff.py (15,487.48 late, 15,200.00 on time, 17.51/19.97, 125).
4. `9875856a depth: screens ...` ItcLedger (claims by month + the credit review with its Book button for
   gst.add_creditreversal), CreditReversals, BlockedCredits + form, GstSetOffWorking, GstSetOffs + form
   (figures by head, Void), GstLedgerAccounts + form; registry.ts with the server's permission; groups.ts.
   - Failed without it (apps.web.tests): `'accounts: itc-ledger is in no group'` (and four more) and
     `['/api/gst/ledger-accounts/'] != []` (a collection kept on no screen).
   - NOTE: commits 1-3 alone fail those two apps.web checks (their collections have no screen until 4).
     The tip is green; a gate bisecting by commit would see them red.
5. `0649460e O535: ...` gstr1_schema.py: the offline tool's GSTR-1 shape,
   every key per table, nesting and number forms, and problems(payload). gstr1_json: export items flat (not
   num/itm_det), hsn as hsn_b2b/hsn_b2c (2025 advisory), b2cs rows carry only their own heads, cdnur pos only
   for B2CL. /api/gst/gstr1/json/ refuses (400, the problems listed) a file that leaves the shape. A test per
   table (b2b, b2cl, exp, b2cs, cdnr, cdnur, nil, hsn, doc_issue, at/txpd, the header, the whole file
   round-tripped through the written text), and the shape's own refusals of each thing O535 named. The O535
   row is deleted from docs/RISKS.md.
   - Failed without it: `['b2cs[0]: a INTER row carries camt, samt'] != []`,
     `['gstr1.exp[0].inv[0].itms[0].itm_det: not ...'] != []`, `['gstr1.hsn.b2b: not a key the tool knows' ...] != []`.
   - Rewritten as encoding the defect: tests.py test_the_offline_tool_shape read data["hsn"]["b2b"].
   - Residual: the shape is GSTN's published schema as known here, not a run of the offline tool. Not
     verified: whether the tool wants `version`/`hash`, and the shipping bill (sbpcode/sbnum/sbdt) is not
     kept anywhere in sales, so it is left out (optional in the tool, added there).

## Driven through the API (in tests, as the role)
- GST Officer: GET /api/gst/credit-reversals/due/ (bill, rule37, 900.00), POST .../review/ 201; a
  Purchasing Clerk 403. POST /api/gst/blocked-credits/ 201, GET /api/gst/gstr3b/?period=2026-09 4B1 cgst
  "900.00", DELETE after the September filing 400 "GSTR-3B 2026-09 reported ...". Clerk 403.
- Controller: POST /api/gst/ledger-accounts/ 201 (opening_cgst "1500.00"), a second 400, PATCH output_cgst to a
  bank account 400 beside the field; GST Officer reads 200, may not create 403; Clerk 403.
- GST Officer GET /api/gst/set-offs/working/?period=2026-10&date=2026-11-20: cash cgst "9000.00", challan
  sgst tax "9000.00"; POST refused 403. AP Manager POST /api/gst/set-offs/ 201 cash_total "18000.00",
  void 200 voided true. Clerk 403 on the list.
- GST Officer GET /api/gst/gstr1/json/?period=2026-09: 200, the file in the shape; with the shape check
  made to find a problem, 400 with it.

## Not done / left
- Not driven in the browser on load_demo, and no set-off or return generated on the demo plant (fix_common
  "Done means used"): no browser test written for the six new screens. npm run build not run.
- GSTR-3B table 6.1 for tax other than reverse charge is still `not_built`; the set-off's figures are the
  PMT-06/6.1 working but the return does not read them yet.
- Interest under s.50(3) on credit wrongly availed and utilised (due with a Rule 37 reversal) is not
  computed; nor interest when a set-off pays a later-filed 3B's figures that differ.
- A set-off made before its 3B is filed is worked from the return as it stands; a later filing with other
  figures is not compared with it (it should warn, or refuse the filing).
- The late fee is reckoned to the set-off's day, taken as the filing day.
- 17(5) on an item (all its bill lines) is not built: the flag is per bill line only (Item is the stores
  builder's).
- Known limit 16 in docs/RISKS.md ("the credit set-off is the portal's ... no credit ledger is kept") is now
  partly built; it is not an L row, so it was not edited.
- The gst migration lane: gst --tag migration (default settings) passed after 0014 and again at the tip
  with 0015 and 0016 (1 test OK each). Not run for other apps (no other app's migrations changed).

## Defects seen and not fixed
- A month can show a negative 4(B)(1) (a debit note on a blocked line returned in a later month than its
  bill): the portal refuses negative figures. reversals.TABLE_OF s17_5_reclaim; returns._reversals.
- A debit note on a bill whose credit lapsed is held in itc_held for good ("it waits with it"), its
  credit never claimed or listed as lapsed. itc.credit, the is_note branch. Kind: reporting.
- review() walks every claim and every unclaimed old bill on each run and on every 3B compile of the open
  month (the dry run behind the warning): fine at one plant's volume, quadratic in documents over years.
- Part 1's race (month_reported_in read without a lock) stands; review() and GstSetOff.make lock the
  GstLedgers row, but no race() test was run on PostgreSQL for either.

## Suites run (fastsettings, --parallel 1)
- apps.gst (429) after Rule 37: 1 failure (tests_rcm_working, the 4(C) order), fixed, rerun green with
  tests_reversals; apps.gst.tests + tests_itc + e2e.tests_plant_month 122 OK.
- apps.gst + e2e.tests_plant_month after 17(5)/16(4): 483 OK.
- apps.gst + apps.web.tests + apps.core.tests_roles with the set-off: 504, 2 apps.web failures (the screens
  not yet grouped, ledger-accounts on no screen), fixed by commit 4; apps.web.tests then 26 OK.
- apps.gst + e2e.tests_plant_month + apps.web.tests at the tip (O535): 537 OK.
- audit_invariants: no findings, makemigrations --check: no changes, before every commit.
- frontend: tsc -b clean, vitest 96 passed.
