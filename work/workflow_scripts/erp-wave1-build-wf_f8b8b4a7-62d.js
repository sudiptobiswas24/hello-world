export const meta = {
  name: 'erp-wave1-build',
  description: 'Wave 1: four builders (GST/ITC, annual accounts, stores, HR) in separate worktrees, each reviewed adversarially then corrected',
  phases: [
    { title: 'Build', detail: 'one builder per area, in two parts, in its own worktree' },
    { title: 'Review', detail: 'an independent reviewer tries to break each area' },
    { title: 'Correct', detail: 'confirmed findings fixed and committed' },
  ],
}

const BASE = 'd5f9b1e4'
const COMMON = `You are a builder on a Django 5.2 + DRF ERP for one Indian woven-sack plant. Read, before anything else:
- /home/user/hello-world/CLAUDE.md, the whole of "Mistakes this project keeps making" and the "Pre-flight checklist".
- /home/user/hello-world/docs/handoff/fix_common.md: its rules bind you, with these changes for this round:
  * Your worktree already exists (named below), at ${BASE}, with .venv and frontend/node_modules linked. Do not create another. Work only in it.
  * This round builds features as well as fixing register rows. A feature commit's subject names its reach row (e.g. "L19: ...") or, if it has none, starts with "depth:". A register fix names its O id. One commit per item.
  * You may edit docs/RISKS.md only to delete a row your commit fixes (in that commit) or strike an L row your commit completes. Defects you find and do not fix go in your report, not the register.
  * Run tests with: PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <app labels> --settings=fastsettings --exclude-tag migration --parallel 1 . Other builders share this 4-core machine: never --parallel above 1, never the whole suite, never PostgreSQL (no DATABASE_URL), never load_demo into a database other than SQLite test runs.
  * If you add a migration: redirect makemigrations output to a file, read it, check every operation names the model you meant; then run your app's --tag migration tests (default settings, --parallel 1).
  * Before each commit: audit_invariants (no findings), makemigrations --check (no changes), your apps' tests green, frontend: (cd frontend && npx tsc -b && npx vitest run) when you touched it.
  * Every new screen goes in frontend/src/app/registry.ts with the permission the server checks; every new API is tested as a person in the role (apps/core/tests_roles.py), not a superuser; money and quantities stay exact strings in the frontend.
  * Expected numbers are worked in a plain-Python script in your calc folder, never typed from memory.
  * Every flow you build names its reverse path and builds it in the same commit (mistake 2).
- Never touch files owned by another builder (listed below). Never push. Never git stash.
Other builders working at the same time own: GST builder: apps/gst, apps/accounting/gst.py, apps/accounting/mixins.py, apps/purchasing/imports.py, frontend/src/modules/gst. Accounts builder: apps/accounting (all other files), apps/assets, apps/core/schedule.py, frontend/src/modules/{accounts,money}. Stores builder: apps/inventory, frontend/src/modules/stores. HR builder: apps/hr, frontend/src/modules/payroll. frontend/src/app/registry.ts and apps/core/setup_roles.py are shared: add only your own lines, never reorder.`

const AREAS = [
  { key: 'gst', name: 'w1-gst', owner: 'GST builder', parts: [
    `Part 1 of 2. Build an input-tax-credit ledger in apps/gst (new itc.py): for each purchase document the month its credit is claimed in, kept as a fact at claim time. Gate GSTR-3B 4(A) on what GSTR-2B shows for the period (fixes O534): credit not in 2B is held and claimed in the month it appears. Fix O726 (import IGST from a bill of entry claimed in 4(A)(1), not read as exempt in table 5). Fix O727: posting any sale or purchase document dated in a month whose GSTR-1 or 3B is filed is refused, in the one shared post path (accounting/mixins.py or accounting/gst.py), with a dated correction path for late bills (claimed in the current month, not the filed one). Fix O728 (GSTR-1 JSON amounts exact, no float).`,
    `Part 2 of 2. In the same worktree, continuing from part 1's commits: rule 37 (credit reversed when the supplier is unpaid 180 days after the invoice, reclaimed when paid), section 17(5) blocked credit (a flag on the ITC ledger line or item, never claimed), section 16(4) time limit. Then the monthly GST set-off: output tax against input credit in the statutory order (IGST, CGST, SGST rules of section 49 and rule 88A), the cash balance as a challan (PMT-06 figures), section 50 interest on late payment and late fee, posted as journals with their reversals. Fix O535: check the GSTR-1 JSON against the GSTN offline tool schema shape (keys, nesting, number formats) with a test per table. Screens in frontend/src/modules/gst for the ITC ledger and the set-off.` ] },
  { key: 'acct', name: 'w1-acct', owner: 'Accounts builder', parts: [
    `Part 1 of 2. L30 annual accounts: Schedule III balance sheet and statement of profit and loss (Division I, a heading per account, current and non-current split, previous-year comparative column), a cash-flow statement (indirect method, AS 3) that ties to the change in cash and bank, and a day book. Excel (.xlsx) download for trial balance, ledger, P&L, balance sheet, cash flow and day book (add openpyxl only if it is already a dependency; otherwise write a small xlsx writer or use CSV with a clear note in your report). Screens in frontend/src/modules/accounts. Fix O729 (asset disposal books its proceeds and gain or loss, linked to the sale invoice if one is made, with its void).`,
    `Part 2 of 2, same worktree. Year-end: auto-reversing journals (an accrual reverses itself on the next period's first day; voiding one voids its reversal), prepaid and deferred schedules (insurance, AMC: paid once, released monthly, with void), close checks registered for bank reconciled, foreign-currency restatement made, TDS deposited. L19 post-dated cheques on Payment: instrument, cheque number and date, a PDC register, deposit reminder in the morning checks, bounce with bank charges posted (the existing bounced-cheque matching kept). Schedule in apps/core/schedule.py: nightly MRP run (planning.mrp's run, results only proposed, never auto-confirmed), payment reminders (run_dunning) and monthly customer statements, each only when mail is configured and saying so in the morning checks otherwise. Bank reconciliation rules: a rule table (narration text, amount range, account) that proposes matches for bank charges, interest and partial receipts, never posting without a person accepting.` ] },
  { key: 'inv', name: 'w1-inv', owner: 'Stores builder', parts: [
    `Part 1 of 2. Fix O735: a general store issue against a department, cost centre (accounting's CostCentre), machine and receiver, filled from an internal indent (a request slip a department raises, approved, filled from stock in part or full, the rest passed to a purchase requisition), with its return reversing the issue line at its posted cost via cost_of_removing; the cost goes to the cost centre's expense. Fix O732: a whole-warehouse count sheet, the uncounted-items list before posting, and an optional freeze of the warehouse during the count. Screens in frontend/src/modules/stores, including the existing API-only reports with no screen: stock ageing, movement summary, lots expiring, consignment on hand.`,
    `Part 2 of 2, same worktree. Fix O730: a returnable gate pass moves the goods to an out-for-repair location (not pickable), a damaged return goes to a reason or quarantine, a pass not coming back is closed as lost with the loss posted at cost_of_removing; each with its reverse. Fix O731: a transfer received short can be closed short with the loss posted. Returnable packaging ledger (jumbo bags, pallets, cores) out on deliveries and back on receipts, balance per party, with an optional deposit; keep the sales and purchasing hooks to signals or small calls the other builders' files do not need (if a hook into sales or purchasing files is unavoidable, list it in your report instead of editing those files). ABC classification by consumption value and XYZ by variability, feeding the cycle count's frequency.` ] },
  { key: 'hr', name: 'w1-hr', owner: 'HR builder', parts: [
    `Part 1 of 2. Fix O719: leave policies and entitlements made and edited on screens (and the admin), with a year-end carry-forward and lapse step and its reverse; the docstring made true. Leave kinds widened (maternity, ESI, half-pay, unpaid). Fix O720: a back-dated pay revision is entered as a new rate from its date; the difference against posted payslips is paid as an arrears line on the next run, kept as a fact per month, with income-tax relief data for section 89; reversing the revision before the next run withdraws the arrears. L33: every payslip and every contract worker's daily wage checked against the minimum wage for state, zone and skill on its date, refused at post with the shortfall named.`,
    `Part 2 of 2, same worktree. L34 full-and-final settlement: a document on the leaving date with leave encashment, notice pay either way, gratuity, advances and loans recovered, bonus due, the last salary, TDS on the whole, due within two working days, posted and voidable. L35: muster roll, wages register and overtime register under the Code on Wages and OSH rules; overtime limits (daily, weekly, quarterly) checked; sandwich leave rule per policy; comp-off earned from overtime or a holiday worked and spent as leave. Fix O734 (half-pair punches followed up in the morning checks; appraisal reopen; hire reversed for a no-show, reopening the vacancy). Employee documents with expiry (ID, medical fitness), training records, and the Factories Act accident register (Form 18 report and register), each with screens in frontend/src/modules/payroll.` ] },
]

const BUILD_SCHEMA = { type: 'object', properties: {
  commits: { type: 'array', items: { type: 'string' } },
  done: { type: 'array', items: { type: 'string' } },
  left: { type: 'array', items: { type: 'string' } },
  report: { type: 'string' } }, required: ['commits', 'done', 'left', 'report'] }

const REVIEW_SCHEMA = { type: 'object', properties: {
  findings: { type: 'array', items: { type: 'object', properties: {
    file: { type: 'string' }, line: { type: 'number' }, summary: { type: 'string' },
    scenario: { type: 'string' }, severity: { type: 'string' } },
    required: ['file', 'summary', 'scenario', 'severity'] } } }, required: ['findings'] }

const results = await pipeline(AREAS,
  async (a) => {
    const runs = []
    for (let i = 0; i < a.parts.length; i++) {
      const r = await agent(`${COMMON}\n\nYou are the ${a.owner}. Your worktree: /home/user/work/${a.name}. Your calc folder: /home/user/work/calc_${a.name}. Your report: /home/user/work/reports/${a.name}-part${i + 1}.md (append what you built, tests that failed without each fix, what you drove through the API, what is left).\n\nYour task:\n${a.parts[i]}\n\n${i > 0 ? 'A predecessor started this part and was stopped by a usage limit; the machine has since restarted (PostgreSQL restarted, no test runs alive). Its uncommitted edits, if any, are in your worktree: read git status and git diff HEAD first, and /home/user/work/reports/' + a.name + '-part1.md. Keep what is right, finish it, never discard it blindly. ' : ''}Work through the items in order; commit each when green. If you run short of room, commit what is done and list the rest in 'left'.`,
        { label: `build:${a.key}:${i + 1}`, phase: 'Build', schema: BUILD_SCHEMA })
      runs.push(r)
    }
    return runs
  },
  async (runs, a) => {
    const review = await agent(`You are an independent reviewer of one builder's commits on a Django ERP for an Indian sack plant. Read /home/user/hello-world/CLAUDE.md (the 11 mistakes and the pre-flight checklist) first. Worktree: /home/user/work/${a.name}. Review every commit in ${BASE}..HEAD there (git log, git show). Read-only: no edits, no commits; you may run that app's tests with PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings --exclude-tag migration --parallel 1, and small python probes in /home/user/work/calc_review_${a.key}/.\n\nTry to break it. Look for: a reverse path missing or skipping the forward path's check; posted records editable; a figure recomputed later instead of kept; per-unit rates rounded then multiplied; a check made before the lock or no @serialised on a read-then-change method; Decimal places beyond the column; validation in clean() that the code path never reaches; a permission missing on a new endpoint or tested only as superuser; a screen not in registry.ts; statutory rules stated wrongly (quote the section). Verify each finding by reading the code it cites; drop any you cannot back with a concrete scenario and numbers. Severity: important (books, statutory, security, crash) or nit.`,
      { label: `review:${a.key}`, phase: 'Review', schema: REVIEW_SCHEMA })
    return { runs, review }
  },
  async (prev, a) => {
    const important = (prev.review?.findings || []).filter(f => f.severity !== 'nit')
    if (!important.length) return { ...prev, fix: null }
    const fix = await agent(`${COMMON}\n\nYou are the ${a.owner}, correcting your own area after review. Worktree: /home/user/work/${a.name}. Report: /home/user/work/reports/${a.name}-fix.md. For each finding below, first confirm it by reading the code and reproducing it in a test; if it is wrong, say why in the report and change nothing. If it is right, fix it with a test that fails without the fix, and commit (subject starts with "review:" or names the O id or L row the code belongs to).\n\nFindings:\n${JSON.stringify(important, null, 1)}`,
      { label: `fix:${a.key}`, phase: 'Correct', schema: BUILD_SCHEMA })
    return { ...prev, fix }
  })

return results.map((r, i) => r && ({ area: AREAS[i].key,
  done: r.runs.flatMap(x => x ? x.done : []), left: r.runs.flatMap(x => x ? x.left : []),
  commits: r.runs.flatMap(x => x ? x.commits : []).length + (r.fix ? r.fix.commits.length : 0),
  findings: (r.review?.findings || []).length, fixLeft: r.fix ? r.fix.left : [] }))