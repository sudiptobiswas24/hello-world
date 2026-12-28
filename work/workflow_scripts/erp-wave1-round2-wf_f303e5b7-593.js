export const meta = {
  name: 'erp-wave1-round2',
  description: 'Round two: close what the first fix round handed across areas or left half done, each area reviewed adversarially then corrected',
  phases: [
    { title: 'Fix', detail: 'one fixer per ownership area' },
    { title: 'Review', detail: 'independent reviewer tries to break each set' },
    { title: 'Correct', detail: 'confirmed review findings fixed' },
  ],
}

const OWN = {
  plat: 'frontend/src/views/*, frontend/src/api/*, frontend/src/shell/*, frontend/src/styles/*, frontend/src/forms/*, frontend/src/lib/*, apps/core/api.py, apps/core/renderers.py, apps/e2e/tests_races.py',
  gst: 'apps/gst/*, apps/accounting/gst.py, frontend/src/modules/gst/*, frontend/src/modules/accounts/GstReturns.tsx, frontend/src/modules/settings/GstReturn*.tsx, apps/purchasing/* (bill posting wording, bill line account wording), frontend/src/modules/purchasing/BillForm.tsx, frontend/src/modules/sales/InvoiceForm.tsx and apps/sales views/serializers for invoice draft delete',
  acct: 'apps/accounting/* except gst.py, apps/assets/*, frontend/src/modules/accounts/* except GstReturns.tsx, frontend/src/modules/money/*, frontend/src/modules/sales/ReceiptForm.tsx',
  inv: 'apps/inventory/*, frontend/src/modules/stores/*, plus the purchasing return-to-vendor line in classification if O761 needs it (read purchasing, edit only inventory)',
  hr: 'apps/hr/*, frontend/src/modules/payroll/*, apps/web/checks.py for payroll rows only',
}

const ITEMS = {
  plat: `- apps/e2e/tests_races.py:3489 still asserts DRF's old English for a duplicate integration name; apps/core/api.py now says 'Another integration already has this name.' Fix the assertion (the code is right). Search apps/ for every other test asserting DRF default English that PLAIN_WORDS now rewords (grep 'already exists', 'may not be null', 'must make a unique set', 'This field is required') - PostgreSQL-only and browser tests too - and fix them all.
- frontend/src/forms/Lines.test.tsx 'choosing a charge (O495)' tests: the result depends on machine speed (chooseFreight reads/retypes the description before the chosen charge fills the row). Fix the test (await the filled row) or the component if the component races; prove under load (run vitest with 4 parallel CPU hogs, e.g. 'yes > /dev/null' x4 for the duration, then kill them).
- RecordScreen: a read-only 'time' field shows seconds (String(value)); show hh:mm like the rest of the app. Input takes no describedBy, so a box is not linked to the refusal or hint under it (forms/fields.tsx Field provides the id) - link it.
- Toast labels (acct4/inv6): custom document forms call act.run without labels, so refusals still start with the server key (e.g. 'Indent date:' where the box is 'Date', 'Repair warehouse:' where the box is 'Out for repair at'). Make the label lookup reach custom forms generally (e.g. the act hook reads labels the screen registers, or DocHeader/Field register their labels) rather than per form.
- nameBeside() prefers the server's <key>_name over the picker's own label, so a read-only field loses its code ('Repairs and maintenance' where the editable picker said '5400 · Repairs and maintenance'). Make the read-only text match what the picker shows.
- RecordScreen bodyFor() on a new record drops every null: check whether the correct-phase commit already distinguishes untouched from cleared; if not, a box the person cleared must still be sent as null so a required figure is refused, while an untouched box with no value is left out.
- singular() in lib/words.ts: check the palette 'New ...' entries for every registry label and make each read right (a registry 'singular' name per screen is fine - registry.ts is shared: add only that field).`,
  gst: `- gst1 wording: the late-post refusal names a bill number the draft does not have yet (BILL-2026-00014), because the number is assigned before the filed-month check. Check the filed month before the number is taken (Bill.post / month_reported_in), so a refused post consumes no number either (audit shape 5: a failed attempt must not consume a sequence number) - check the same on invoices, credit notes and debit notes.
- gst4 wording: GstReturnFiledForm heading 'GSTR3B 2026-10' and the list's raw 'gstr3b': send and show the choice label.
- gst8 wording: BillLine.posting_account refusal should say who fixes the missing account and where ('give the item an expense account, or set the default purchase expense account in Settings > Company'); and the sales invoice screen (InvoiceForm) offers no Delete for a never-posted draft though Invoice.delete allows one - add it as BillForm now does, with a browser test.
- gst6: clearing 'Opening cess credit' on a saved GST ledgers record is refused; a defaulted opening left empty means 0 - take null as 0 in GstLedgersSerializer for those openings, create and edit alike.
- gst0: other warnings built in gstr3b() (reverse charge owed, etc.) still quote raw Decimals; format every amount in every warning the way grouped(waiting) now does.
- 3.1(a)/6.1 below nil: a month whose credit notes exceed its invoices compiles 3.1(a) below nil (-9,000.00) and the 6.1 working shows credit_may_set_off/payable negative, while the set-off panel beside it is right. The portal takes no negative in 3.1(a). Work out from the CGST Act/Rules and the GSTN advisory what 3.1(a) and 6.1 show for such a month (cite it in code), make GSTR-3B, its JSON if any, and the 6.1 working agree with the set-off, with the expected figures worked by hand first. If the law is genuinely unclear, keep the current figures, show a warning naming the issue, and list it for the tax adviser.
- O738 (held debit note's negative figure netted into the held-credit warning total) and O739 (BillOfEntry.void checks the date before the claim) if each is small: fix and delete its row.`,
  acct: `- The two other places that write a reversal by hand still copy each line's description unchanged (accruals.py automatic reversal ~line 79, restatement.py void negation): make them read as reversals the way create_reversal now does - share one helper so the next one cannot be written without it.
- Trial balance refusal (reports.py ~85) still prints ISO dates; and the P&L backwards-window check sits in the view only - put window checks where every caller meets them.
- Money received (ReceiptForm) has no Settles box, so a returned salary or a repaid shortfall from a staff member cannot be recorded from a screen (the API refuses 'say what it settles'). Add it, mirroring Money paid's, with the same permission rule, and a browser test as the role that does it.
- PaymentForm: an existing payment's party is labelled 'Paid to' beside another 'Paid to'/'Vendor' - make each label unique and right; the empty Settles box's placeholder 'Net pay payable' must match what an empty box actually books (the server's default) or the box must be filled for staff.
- bank_rules 'record' action creates a payment at the default counterpart (trade receivables/payables) - a rule for a staff member or any party paid against another account books to the wrong control. Let the rule carry the counterpart, or refuse a rule whose party is not a trade party, and test both.
- The settlement Pay (hr0) money side: confirm what the settlement screen must call (the Payments filters for a posted, unapplied net-pay disbursement to the employee) exists and is tested; write in 'left' the exact query the HR fixer must use (the HR fixer is working in parallel and reads the merged tree only later).`,
  inv: `- inv0: a store issue filling an indent now refuses any change to Store, Department, Cost centre or Charged to, but StoreIssueForm still offers all four as editable on such a draft (offered then refused): make them read-only there. The line adder sends no indent_line, and answers_to_the_indent refuses a line beside 'indent_line' when the indent asks for the item on more than one line - give the adder a way to say which indent line, or pick it when unambiguous, with a browser test as the stores role.
- docs/RISKS.md: O757 (line ~342) and any other row describing halves these commits fixed: correct the row's text to what is still open, or delete it if nothing is (name the id in the commit subject).
- inv14: get_total_value calls worth_now() for every draft on the list endpoint too, and for readers HidesStockMoney then strips: compute it on detail only, or only for readers who see money; avoid an N+1.
- inv10: the movement summary's Item parameter reads one page of 500 items: use the searchable picker the other item choices use.
- Item.on_hand_at is not rounded, so on SQLite it can carry float noise into refusals (adjustments.py ~963, transfers.py ~702 and callers): quantize it at its source like Lot.on_hand_at now is; check every caller still works.
- movement_summary picks its window by occurred_at__date, not booked_on: a movement booked on a later day lands in the wrong window. Use the field the ledger reports by (check stock_value_at and the other reports for which one is the plant's day).
- O761 return-to-vendor half: a return to vendor (purchasing GoodsReceipt is_return) books an ISSUE movement and is counted as consumed in ABC/XYZ. Make consumption tell it apart (read how purchasing marks it; edit only inventory) and delete the O761 row if nothing remains.
- StockTransfer.cancel accepts a received transfer but the screen offers Cancel only in transit: decide from the model's reverse path which is right (CLAUDE.md: posted is immutable, corrections are reversals); make the screen and model agree.`,
  hr: `- hr5: the Advances and loans list shows employee '9' and kind 'advance': add employee_number/employee_name/kind_label to AdvanceSerializer (select_related) and use them in Advances.tsx; browser test as the payroll role.
- Settlement Pay (hr0): the settlement's Pay picker (SettlementForm PAYMENT ref) has no query and offers every payment, drafts included. Narrow it to posted, unvoided, unapplied disbursements to this employee against net pay payable (read apps/accounting views for the filters the Accounts fixer added - e.g. direction, unapplied, net_pay - and add employee party narrowing if the ref supports a query from the record), and make the whole leaver flow work from screens: settlement worksheet -> post -> Money paid to the employee settling net pay -> Pay. Browser test end to end as the roles.
- PayslipViewSet ignores ?search (no search_fields), so the shortfall settlement's 'Final slip' picker cannot find a slip: add search_fields and narrow that picker's query; test.
- hr12: the worksheet row reads 'recovered' twice and the date in server form; 'Notice, days' offers 'All' beside 'None' (the server reads missing as 0) - make the param required with its default, or drop 'All' for it.
- hr13: LeaveRequest's balance refusal (models.py ~1295) still says 'day(s)'; other 'day(s)' at models.py:1288, payroll.py:1519, PunchFile.tsx:55 (update the tests that pin them); Form 18 reads esi_number from pay_details instead of Employee so it always shows '-'; AccidentForm 'Returned to work' says 'Entered' even when the action takes the return off; badges and Form 18 print ISO dates; punch-file messages print ISO dates.
- hr4: the overtime-unpaid warning shows only in the calculate toast; whoever posts the run never sees it - carry it on the run (serializer field) and show it on PayRunForm before Post.
- hr10: the Component ref asks revisable=true and RecordScreen uses that list to label saved revisions, so one whose component has no open rate shows '#<id>'.
- SettlementForm puts a money string through Number() in Pay's 'when' (CLAUDE.md: never Number() a money string).
- Test coverage: no test fails if the screen-side halves of hr10-hr13 are reverted; add browser tests that open labour-registers (with totals), comp-offs, accidents/Form 18, the settlement worksheet and half-punches as kiran's roles and pin the words.`,
}

const COMMON = (k) => `You are fixing what the previous fix round of a Django 5.2 + DRF + React ERP (an Indian woven-sack plant) left half done or handed across areas. CLAUDE.md is in your context: its 11 mistakes and pre-flight checklist bind you. /home/user/hello-world/docs/handoff/fix_common.md binds you too, with these changes:
- Your worktree: /home/user/work/w1g-${k} (made at 2e75a55e, .venv and frontend/node_modules linked). Work only there. Calc folder: /home/user/work/calc_w1g-${k}. Report: /home/user/work/reports/w1g-${k}.md.
- You own: ${OWN[k]}. Four other fixers work at the same time in their own worktrees on the rest. A change outside your files goes in 'left' with the exact change, not into the code. frontend/src/app/registry.ts and apps/core/management/commands/setup_roles.py are shared: add or change only lines for your own screens.
- Background on each item: /home/user/work/drive/round2_all.md holds every note the previous round's fixers and reviewers wrote (search it for the item). Some review notes there were already corrected in the commits up to 2e75a55e: first confirm each item is still true at HEAD by reading the code and, where cheap, a failing test.
- A full test suite is running on this machine in another tree; keep load low. Tests: PYTHONPATH=scripts/gate nice -n 15 .venv/bin/python manage.py test <labels> --settings=fastsettings --exclude-tag migration --parallel 1. Never the whole suite, never PostgreSQL. Browser tests need (cd frontend && npm run build) first and PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium; read the "Browser tests" section of the CLAUDE.md checklist first.
- Each item: fix the cause, not the symptom; write a test that fails without the fix (revert, watch it fail, restore) - a browser test as the role for anything on a screen. Work every figure by hand in a calc script before asserting it.
- Before each commit: the touched apps' tests and touched browser tests green; audit_invariants clean; makemigrations --check clean (redirect makemigrations to a file and read it); (cd frontend && npx tsc -b && npx vitest run) when you touched the frontend.
- One commit per item or closely related set; subject starts "round2:" plus the finding id where one exists; if a fix closes a docs/RISKS.md "Open defects" row, delete that row in the same commit and name its O id in the subject. Do not add rows. Message ends with "Gate: {GATE}", a blank line, then exactly:
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01XQiMmxK5wWbnQzkh2yM2yK
Commit with: git -c user.name=Claude -c user.email=noreply@anthropic.com commit -F <file>. No push. Never git stash.
- Defects you see and do not fix: in your report and in 'left', each as one line "kind | file | defect" (kind: crash, books, race, rule, minor, statutory) so the integrator can register it.`

const OUT = { type: 'object', properties: { commits: { type: 'array', items: { type: 'string' } },
  done: { type: 'array', items: { type: 'string' } }, left: { type: 'array', items: { type: 'string' } } },
  required: ['commits', 'done', 'left'] }
const REVIEW = { type: 'object', properties: { findings: { type: 'array', items: { type: 'object', properties: {
  file: { type: 'string' }, summary: { type: 'string' }, scenario: { type: 'string' }, severity: { type: 'string' } },
  required: ['file', 'summary', 'scenario', 'severity'] } } }, required: ['findings'] }

const KEYS = ['plat', 'gst', 'acct', 'inv', 'hr']
const results = await pipeline(KEYS,
  k => agent(`${COMMON(k)}\n\nYour items:\n${ITEMS[k]}`, { label: `fix:${k}`, phase: 'Fix', schema: OUT }),
  (fix, k) => agent(`You are an independent reviewer. Worktree /home/user/work/w1g-${k}; review every commit in 2e75a55e..HEAD (git log, git show). They close these items:\n${ITEMS[k]}\nCLAUDE.md is in your context. Read-only: no edits, no commits; you may run tests (PYTHONPATH=scripts/gate nice -n 15 .venv/bin/python manage.py test <labels> --settings=fastsettings --exclude-tag migration --parallel 1) and probes in /home/user/work/calc_review_w1g-${k}/. A full suite runs elsewhere on this machine: keep load low.\nFor each item: really fixed at its cause, on every screen and path with the same shape, with a test that fails without the fix? Then try to break it: a reverse path missing, a permission widened, a figure now wrong (work it by hand), a refusal removed that the law or the books needed, a shared component changed so another screen breaks (find its other users), a test a slow machine could fail, an item silently skipped. Report only what you can back with a concrete scenario. Severity: important or nit.`,
    { label: `review:${k}`, phase: 'Review', schema: REVIEW }).then(r => ({ fix, review: r })),
  (prev, k) => {
    const important = (prev.review?.findings || []).filter(f => f.severity !== 'nit')
    if (!important.length) return { ...prev, correct: null }
    return agent(`${COMMON(k)}\n\nYou are correcting your own area after review. For each finding below, confirm it with a test; if it is wrong, say why in your report and change nothing; if right, fix it with a test that fails without the fix and commit (subject starts "review2:").\n\n${JSON.stringify(important, null, 1)}`,
      { label: `correct:${k}`, phase: 'Correct', schema: OUT }).then(c => ({ ...prev, correct: c }))
  })
return results.map((r, i) => r && ({ area: KEYS[i], fix: r.fix, review: r.review, correct: r.correct }))