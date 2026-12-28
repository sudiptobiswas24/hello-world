# w3-gst part 3: Form 26AS matched to TDS received; O833 (194H on brokers' bills); O848 (free samples, s.17(5)(h))

Worktree /home/user/work/w3-gst (made at ce0df551; parts 1 and 2 are 99cb0e77 and cd0e7172). Calculations, refusals
first: /home/user/work/calc_w3-gst/part3_26as.py and part3_26as_v2.py (26AS), part3_o833.py, part3_o848.py. Run
outputs: /home/user/work/calc_w3-gst/runs4/.

## 0. Resuming

Three builders in turn worked on this part, and all of it was left uncommitted. The first was stopped by a usage limit
at about 00:30 UTC on 27 December. The machine restarted at 02:37, and a second builder worked from about 02:40 to
03:07 (26AS: the TAN register screens, the tsc fixes, the 26AS browser test). The machine restarted again at about
03:27 while that builder's app-test run was going (calc_w3-gst/runs/p3_apps1.txt, cut short). I read all of it, kept
all of it, and re-ran every test myself on this tree. None of their earlier runs counted. On resuming I fixed:

- audit_invariants: one finding. DeductorTan.save took a plain FOR UPDATE (gst/form26as.py:178), which O257 forbids
  outside delete(). It now takes FOR NO KEY UPDATE.
- The 26AS browser test errored in setUp: the fixture's helper `invoice(customer)` was shadowed by
  BrowserMixin.invoice(day, price) through the MRO. It is renamed `invoice_for`.
- apps.web.tests NoAbsenceIsAskedOfWhatIsShownTests failed on tests_browser_w3gst_samples.py:59-60, which asked a link
  absent with get_by_role (vacuous for a screen folded into a closed menu). It now uses BrowserMixin.links(), and first
  shows the GST Officer is offered both links through the same locator, so the Sales Rep's count of 0 asks a real link.

Commits (each named in its subject; not pushed):
- 79a2f7c5 w3: O833 194H deducted on brokers' bills paid over by the TDS challan, listed in 26Q and held at the close
  (closes O833; its RISKS row removed in the commit)
- 1d187503 w3: O848 credit on goods given away as free samples taken back under s.17(5)(h) in GSTR-3B 4(B)(1)
  (closes O848; its RISKS row removed in the commit)
- 3d9fd179 w3: Form 26AS from TRACES kept and matched to TDS customers deducted, by TAN, section and amount
  (part 3's feature; no register id)

Neither register row was a decision for the owner, so no recommendation is needed.

## 1. Form 26AS matched to the TDS customers deducted (apps/gst/form26as.py, form26as_api.py; gst 0023)

What it does:
- Keeps the year's Form 26AS as TRACES gives it: the text download ('^' between fields), or the same layout saved as
  CSV. The file is kept whole (text, SHA-256 digest), with its Part I transactions as Form26ASEntry rows. These are
  read from the file and never typed.
- Refusals, each in words naming the line:
  - not Form 26AS (no PAN heading or PART-I);
  - another PAN (the company's is read off its GSTIN);
  - another year, or a transaction outside the year asked;
  - a TAN or an amount that is not one;
  - a deductor's total its lines do not make;
  - nothing in Part I;
  - the same file twice;
  - a file made before the year's current one.
- Matches each credited entry to a deduction (sales.tds.CustomerTds):
  - By the deductor's TAN (a customer's in the TAN register, gst.DeductorTan), the section (any name the deduction's
    section goes by: the plant's code, the 1961 Act's, the 2025 Act's, its day's) and the tax deducted.
  - Of two deductions that fit, the nearest day takes the entry.
  - Only entries booked F or P are credited. U and O are listed with TRACES' reason and never matched.
- A match never claims one entry twice. The code checks for it, and under it two partial unique constraints (one live
  match per entry, one per deduction) are the floor.
- A match confirms the deduction where it was not confirmed already, and records that it did (`confirmed_here`).
- The reverse, in words: a match is undone with a reason, the day and who, and is never deleted. The deduction is
  unconfirmed only if this match confirmed it, and the entry is free again. A deduction matched is neither unconfirmed
  by hand (sales.tds.CustomerTds.unconfirm asks the keepers gst registers at startup) nor reversed.
- A hand match pairs an entry with a deduction a person names. It is refused with what differs (section, tax, a TAN
  that is another customer's). An unknown TAN is learned for the deduction's customer.
- A later 26AS of the year:
  - carries each live match to the same entry of its own (TAN, section, day, tax, credited);
  - undoes a match with no such entry in words ("Not in the Form 26AS made on ..."), unconfirming its deduction where
    the match confirmed it;
  - is then matched.
  The superseded statement is matched against no more. A statement is deleted only while nothing was matched or undone
  on it.
- The TAN register: a TAN is not moved to another customer or deleted while live matches go through it.
- The reconciliation lists:
  - matched pairs;
  - entries matched to nothing, each with why: not credited, TAN no customer's, or no free deduction of that customer,
    section and tax;
  - the year's deductions in no live match, with why: not in the 26AS, or confirmed by hand;
  - matches undone, with why;
  - totals: credited, matched, in the books not in 26AS, in 26AS not in the books, not credited.

How to use it:
1. Accounts > TDS and TCS > Deductor TANs (AR Manager or Controller): name each customer's TAN. A hand match learns
   one too.
2. Accounts > TDS and TCS > Form 26AS (Controller): pick the TRACES text file, then Keep this 26AS. The toast says how
   many matched.
3. Read the tiles and the four sections. Match a line by hand from "In Form 26AS, not matched" (choose the deduction,
   then Match). Undo a wrong match from "Matched" (Undo, say why, then Undo the match). Use "Match again" after
   recording a deduction or naming a TAN.
4. A later 26AS of the year is kept the same way. The matches carry, and what does not carry is listed under "Matches
   undone" with why.

Roles: Controller keeps, matches and undoes (gst.add_form26as, add/change_form26asmatch, plus
sales.change_customertds, which the API also asks, since a match confirms). AR Manager reads the reconciliation and
keeps the TAN register. Sales Rep: none of it (403 over the API).

API: /api/gst/form26as/ (list, upload, {id}/match, {id} DELETE, reconcile?financial_year=2026-27),
/api/gst/form26as-matches/ (list, hand, {id}/undo), /api/gst/deductor-tans/.

Demo (apps/web/demo_w3gst.py, already called from load_demo by one line): Sahyadri Cement Works' TAN in the register.
No 26AS is kept: the demo's customers deducted no TDS, and a made-up TRACES file would read as the plant's own.

## 2. O833: 194H on brokers' bills reaches the challan, the 26Q and the close (purchasing/tds.py, accounting/challans.py; purchasing 0110)

The register row was right. Probe K reproduced: with 440.00 deducted on a broker's bill (22,000 at 2% on 10 June
2026), tds_return(1 Apr, 30 Jun) listed nothing and June closed with it undeposited.

The fix follows reports/w2-sal-fix.md, with one change. BrokerBillDeposit is a ForeignKey per challan rather than a
OneToOne, so a voided challan keeps its row and the next challan adds its own.

- The month's 194H challan pays the month's broker bills with the deductions, through pay_over's new `beside`. pay_over
  locks the bills after the deductions, re-reads them under the lock, totals them and checks them against the
  counterfoil.
- A bill paid over is not voided until its challan is (a pre_save of sales.BrokerBill registered by purchasing, inside
  the void's transaction).
- The 26Q lists each broker bill as a 194H row with its challan. A bill voided after its quarter stays listed, and its
  void is a negative row of the quarter it was voided in.
- The s.234E ceiling counts the broker's tax, since it reads the return.
- The close check (tds_deposited) and the calendar's TDS deposit row count the broker bills not paid over.
- The TDS return screen shows the bill column.

Figures (part3_o833.py): a broker bill of 440.00 and a vendor bill of 500.00 make June's challan 940.00, TDS payable
reads 0.00 after it, and the 26Q ceiling is 940.00.

Failed without the fix (the return, challan and close changes taken out, in a throwaway worktree):
BrokerTdsPaidOverTests.test_the_probe_june_challan_pays_the_440_over_and_the_quarter_lists_it, "AssertionError: Lists
differ: [] != [('broker-bill-1', '194H', 'Shah Brokers', ..."; BrokerTdsBeforeTheCloseTests, "AssertionError:
ValidationError not raised".

Browser: the AP Manager pays June's 194H challan of 440.00 on screen. The Controller reads the April-June TDS return:
BB- row, 194H, Shah Brokers, 22,000.00, 440.00, 0510001/00001. The AP Manager voids the challan, and the return reads
"Not paid over".

## 3. O848: free samples' credit taken back under s.17(5)(h) (gst/reversals.py; gst 0022)

The register row was right: CreditReversal named only a bill, and nothing reversed the credit on goods given away.

- The credit review (Input credit ledger > Credit review) takes the credit on a free sample's posted delivery back
  (s17_5h, GSTR-3B 4(B)(1), Dr blocked-credit expense, Cr input tax). It gives back the share of goods that came back
  (s17_5h_reclaim, 4(B)(1) negative) to the accounts it was taken from. Both go through the one difference path the
  other kinds use.
- Each line is worked on the cost it booked less what posted returns brought back, at the goods' own GST taxes. The
  whole cost is taxed first and each head is rounded once per line.
- The rates are kept on the first reversal (`worked`), so a later change to the item's taxes moves nothing booked.
- It is reported in the first open 3B from the delivery's day, or from its latest return's.
- CreditReversal names a bill or a delivery, never both or neither (check constraint).

Figures (part3_o848.py): 800.00 of widgets give 72.00 a head. 40 come back, giving 14.40 a head back. At today's 2.5%
the give-back would be 4.00; the kept 9% gives 14.40. 7 sacks at 12.35 give 7.78 a head.

Failed without the fix (the review's free-sample step taken out):
FreeSampleTakenBackTests.test_a_free_sample_shipped_takes_its_goods_credit_back_in_4b1, "AssertionError: Lists differ:
[] != [(1, None, 's17_5h', Decimal('72.00'), Decimal('72.00'))]".

Browser: the GST Officer sees 72.00 due on the delivery, books the review, and finds the delivery and Acme in Credit
reversals. Forty come back, and the review gives 14.40 back. The GST Officer is offered both screens; the Sales Rep
is offered neither.

## 4. Tests (all on this tree, the mandated command, read by me; load 10 to 26 from the other builders throughout)

| Run | Result | What |
|---|---|---|
| apps.purchasing.tests_tds_brokers, apps.gst.tests_samples_credit, apps.gst.tests_form26as | 52 OK | the three new modules: refusals, forward and reverse paths, figures from the calc scripts, as the roles over the API |
| purchasing tests_tds, _close, _dated, _names, _charges, _challan_cin, _review_statutory, _audit; sales tests_brokers, _tcs, _tcs_challan_cin; hr tests_salary_tax; accounting tests_restatement | 392: 389 OK, 2 skipped, 1 failure | pay_over's other callers (TDS, TCS, salary TDS) and the broker bill. The skips are races on SQLite. The failure is accounting.tests_restatement EveryEventAsksTheRestatementTests (sales.brokercommission). Part 2 reported it failing on ce0df551, and the files it reads (sales/brokers.py, accounting/restatement.py, the test) are unchanged since then |
| apps.gst (whole), sales tests_tds, _tds_kept, _tds_booked_kept, _samples, core tests_roles | 672 OK (1 expected failure) | |
| apps.web tests, tests_load_demo, tests_export; browser tests_browser_w3gst_26as, _brokers, _samples, _tds, _annual | 100: 98 OK, 1 error, 1 failure | the error was the 26AS setUp helper clash and the failure the absence asked by role (section 0); both fixed |
| apps.gst.tests_form26as, apps.web.tests NoAbsenceIsAskedOfWhatIsShownTests, browser 26as and samples, after those fixes | 34 OK | |
| browser 26as, samples, brokers with GATE_BROWSER_SLOWDOWN=4 (load 16) | 3 OK, 1 failure | the 26AS test's second sign-in hit the shared sign_in helper's fixed 15 s wait for nav.rail ("Opening..." still shown). Re-run alone at slowdown 4: OK. See 5 |
| the fixes taken out (throwaway worktree) | fail as they must | O833: the probe's empty 26Q and the close not held; O848: nothing taken back (lines in sections 2 and 3) |
| each intermediate commit on its own (throwaway worktrees) | clean, 115 OK, 86 OK | 79a2f7c5: makemigrations --check no changes, manage.py check clean, purchasing tests_tds_brokers, tests_tds and gst tests_duedates 115 OK. 1d187503: the same checks, gst tests_samples_credit, _reversals, _review_rcm, _advances, _setoff 86 OK (1 expected failure) |
| frontend tsc -b; npm run build; vitest | clean; OK; 172 of 172 | |
| screenkeys | 864 writes checked, 0 refused, unread or stale | |
| audit_invariants | 1 finding (DeductorTan's plain FOR UPDATE), fixed; then "No invariant findings." | |
| makemigrations --check, manage.py check | No changes detected; no issues | |

The migrations (purchasing 0110, gst 0022, gst 0023) are schema only, so no MigrationExecutor test is needed. I read
each makemigrations output (calc_w3-gst/runs/o848_mm.txt and p3_mm_26as.txt; 0110 by reading the file): every
operation names the model meant (brokerbilldeposit; creditreversal; deductortan, form26as, form26asentry,
form26asmatch).

Not run: PostgreSQL (no race() test was written for these paths; see 5), the Kolkata zone, `--tag migration`, and
the whole of apps.purchasing, apps.sales, apps.accounting and apps.core. Targeted modules were run instead at load 10
to 26. I did not drive the flows on the demo plant (load_demo) in a browser. The browser tests drive each flow on
fixtures as the roles that do the work, and tests_load_demo passed with the TAN register row in the demo.

## 5. Left

Statutory questions (the code takes the reading the text supports):
- statutory | apps/gst/reversals.py _gst_rates | s.17(5)(h) blocks the credit "in respect of" goods given away as free samples. The code works it as the goods' own GST rate (the item's sales taxes, the intra-state pair) on the cost the delivery booked. For goods bought in, the purchase taxes are what the credit came in at; for goods made here, the inputs' credit is what was taken, possibly as IGST. Which measure and which head should the reversal use? | question for the tax adviser
- statutory | apps/gst/form26as.py STATUSES | entries booked P (provisional, a government deductor's, until its PAO verifies) are treated as credited and matched, as TRACES' legend credits them. Should a P entry confirm a customer's deduction, or wait for F? | question for the tax adviser

Changes needed outside these files (the exact change):
- apps/sales/brokers.py:27: drop the sentence "until it reads broker_tds_rows ... a 194H challan pays only bills'". It is no longer true (O833), so it is mistake 1. Also drop broker_tds_rows (lines 472-481): nothing reads it, since purchasing/tds.py _broker_rows lists the bills with their voids and challans.
- apps/web/tests_browser.py BrowserMixin setUp (line 226): scale the expect timeout by the slowdown, `expect.set_options(timeout=15_000 * int(os.environ.get("GATE_BROWSER_SLOWDOWN") or 1))`, so a second person's sign-in at slowdown 4 is not decided by the machine's speed.
- docs/RISKS.md limitation 15: "and Form 26AS is matched by hand" should read "and Form 26AS (TRACES' text) is kept and matched to the customers' TDS, one entry to one deduction (gst.form26as)". It is a limitation, not an O or L row, so I left it.
- apps/sales/brokers.py BrokerCommission (pre-existing, from part 2): ask refuse_behind_a_restatement(), or list it in apps/accounting/tests_restatement.py NEED_NOT_ASK with its reason.

Defects seen and not fixed:
- statutory | apps/purchasing/tds.py charges_owed | 194H deducted on a broker's bill and deposited late owes s.201(1A) interest (1.5% a month or part), but interest_owed and charges_owed read only TdsDeduction, so it is neither shown nor booked: 440.00 deducted 10 June and paid 8 July owes 1.5% of 400 = 6.00 that no screen lists.
- rule | apps/gst/form26as.py | one 26AS line matches one deduction. A customer that deducted once on a payment covering three invoices (one 26AS line of 3,000.00, three CustomerTds of 1,000.00) is left unmatched on both sides, and the hand match refuses the amount.
- race | apps/gst/form26as.py, apps/accounting/challans.py | no PostgreSQL race() test for two hand matches of one entry at once (the partial unique constraint is the floor), or for a broker bill voided while a challan pays it. Both take the bill's lock after the numbering row (O382), so the order holds by reasoning, not by test.
- minor | apps/web/tests_browser.py sign_in | the fixed 15 s wait for nav.rail failed the 26AS test's second sign-in once at load 16 with GATE_BROWSER_SLOWDOWN=4 (passed on the rerun); change above.
- minor | apps/sales/brokers.py:27 | stale docstring and an unread function (above).
- rule | apps/sales/brokers.py | BrokerCommission books against an invoice without asking refuse_behind_a_restatement(); accounting.tests_restatement fails on ce0df551 already (part 2's, seen again).

Notes for the merge:
- Migration numbers purchasing 0110, gst 0022 and gst 0023 may collide with the other builders'. gst 0022 depends on purchasing 0110.
- Shared files changed, own lines only: setup_roles.py (the Controller and AR Manager's 26AS rights), registry.ts and groups.ts (two screens in the existing TDS and TCS group, so no new Hindi group name), demo_w3gst.py (one TAN), docs/RISKS.md (O833 and O848 rows removed in their commits).
- apps/sales/tds.py (mine) gained CONFIRMATION_KEEPERS, which gst registers from its ready(). sales imports nothing of gst.
