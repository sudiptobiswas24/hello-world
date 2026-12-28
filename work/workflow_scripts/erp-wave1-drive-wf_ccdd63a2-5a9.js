export const meta = {
  name: 'erp-wave1-drive',
  description: 'Drive every wave-1 screen in a real browser on the demo plant as the people who use it, then verify each reported problem',
  phases: [
    { title: 'Drive', detail: 'one agent per area uses its new screens end to end' },
    { title: 'Verify', detail: 'an independent agent reproduces each reported problem' },
  ],
}

const COMMON = `A demo plant (a woven-sack company, Deccan Polysacks) runs at http://127.0.0.1:8123 (office app at /app/). It is a Django + React ERP for an Indian plant. Every login's password is DemoPlant-2026. Logins: admin (everything), rohit (Sales manager: AR Manager, Line Manager), imran (Sales Rep), ravi (Purchasing Clerk, AP Manager, Purchase Manager), sunita (Stores Manager, Warehouse Staff), suresh (Production Supervisor, Planner), meena (Quality), vikas (Maintenance), anita (Controller, Bookkeeper, GST Officer), kiran (HR Admin, Payroll Officer). The server's code is /home/user/work/w1-demo (read it freely; NEVER edit it or any file under /home/user/work/w1-*, never restart the server, never run manage.py against it). Other agents use the same server at the same time on other modules: if a request fails with "database is locked", retry it once and note it as environment, not a defect.

Use Python Playwright: /home/user/work/venv/bin/python, chromium at /opt/pw-browsers/chromium (chromium.launch(executable_path='/opt/pw-browsers/chromium')). Write your scripts and screenshots under /home/user/work/drive/AREA/ (create it). Sign in through the page at /app/ (the login form). Record, for each page: console errors, every network response with status >= 400 (URL and body), and what the screen shows.

Your job is "done means used": for each screen and flow listed, do what the person would do, through the screen only (the API only to read back figures), and check:
1. It renders for the role that does the work, with no console error and no 4xx/5xx.
2. The flow completes end to end: create, the forward action (post/approve/pay/file...), and its reverse (void/cancel/reopen/withdraw), with the screen showing the result.
3. The figures it shows are right: work each expected number by hand in a small Python script from the inputs you entered, and compare. Money is shown to the paisa.
4. A role that should not do it cannot (the button absent, or a refusal in words, never a crash).
5. A refusal reads as a sentence a clerk understands, shown beside its field or as a toast, never a raw error or a stack.
Note dead ends (a required field the role cannot fill, a button that does nothing, a form that cannot be saved), confusing wording, and anything that looks wrong even outside your list.

Return findings only for problems you saw yourself, each with: screen path, role, exact steps, expected, actual, severity (crash | books | rule | dead-end | wording), and evidence (screenshot path, response body). Also return the list of screens and flows you completed cleanly.`

const AREAS = [
  { key: 'gst', who: 'anita (GST Officer / Controller); ravi for bills', items: `GST screens added this round (find them under the Accounts or GST menu; registry paths: itc-ledger, credit-reversals, blocked-credits, gst-set-off-working, gst-set-offs, gst-ledger-accounts). Flows: read the input-credit ledger for the demo's months and check one bill's claim against its bill; GSTR-3B for the latest open month: table 4(A)(1), 4(A)(5), 4(B)(1), 4(D) and the held-credit list (itc_held) shown; flag a bill line as blocked under s.17(5) and see 4(B)(1); run the credit review (Rule 37 180-day) and book it; work out the monthly set-off for the latest month, make it with a bank and CPIN, check the cash by head and interest/fee by hand, then void it and make it again; post a bill late into a filed month (the bill screen's late post, if offered) and see it reported in the current month; download the GSTR-1 JSON and check amounts are plain numbers (no floats like 0.30000000000000004).` },
  { key: 'acct', who: 'anita (Controller, Bookkeeper)', items: `Accounts screens added this round (registry paths: schedule-iii-balance-sheet, schedule-iii-profit-and-loss, cash-flow, day-book, prepaids, cheques, bank-rules; and the Excel buttons on trial balance and ledger). Flows: Schedule III balance sheet and P&L with the previous-year column: check they balance and tie to the trial balance totals; cash flow: opening + net change = closing cash and bank, and check the demo's opening-balance line (a large "increase in reserves" financing inflow is a known open defect O747, just confirm); day book paging; download each Excel file and open it with openpyxl to check amounts are numbers matching the screen; a prepaid schedule (an insurance premium of 1,20,000 over 12 months): create, release a month, void; a post-dated cheque received: record, see it in the cheques register, deposit, bounce with bank charges, check the customer's balance is restored; a bank rule (narration contains "CHGS" to bank charges) and its proposal on a statement line, accept it; dispose of a fixed asset for cash into the bank and reinstate it (assets screens).` },
  { key: 'inv', who: 'sunita (Stores Manager / Warehouse Staff); vikas or suresh to raise an indent; rohit (Line Manager) to approve', items: `Stores screens added this round (registry paths: indents, issues, issue-returns, ageing, movement-summary, batches-expiring, consignment, packaging-types, packaging-movements, packaging-balances, classification, cycle-count-due; plus the count screen's whole-warehouse sheet and freeze, the gate pass's out-for-repair, and a transfer's close-short). Flows: raise an indent for spares (as Maintenance), approve it (as a different person), fill it from stock as a store issue to a cost centre, post, then return part of it: check the cost booked and returned by hand against the item's average cost; the shortfall passed to a purchase requisition; a whole-warehouse count with the uncounted list, freeze, post as nil for the rest; a returnable gate pass (guard writes, names the shelf; Stores Manager approves; out; back part good, part damaged to quarantine; close the rest as lost) and check stock in each warehouse; a transfer received short and closed short; jumbo bags or pallets out to a customer and back, the balance per party; run ABC/XYZ classification and read the cycle-count due list; the four report screens render with figures.` },
  { key: 'hr', who: 'kiran (HR Admin, Payroll Officer); anita for posting', items: `People/Payroll screens added this round (registry paths: leave-entitlements, leave-year-closes, pay-revisions, final-settlements, settlement-worksheet, comp-offs, labour-registers, half-punches, employee-documents, papers-due, training, accidents, accident-register; and the leave policy form). Flows: create a leave policy and an entitlement on screen; close a leave year with carry-forward and reopen it; enter a back-dated pay revision and see the arrears on the next pay run's slip, check the arrears by hand (months x difference); withdraw a revision before the run; a payslip under the minimum wage is refused at post with the shortfall named; a leaver's full-and-final settlement: worksheet figures (leave encashment, notice pay, gratuity, recoveries, TDS) checked by hand, post, pay, void; comp-off earned for a holiday worked and taken; the muster roll, wages and overtime registers for a month render and their totals match the pay run; a half punch followed up; an employee document with an expiry appears in papers due; an accident recorded appears in the Form 18 register.` },
]

const FIND = { type: 'object', properties: {
  clean: { type: 'array', items: { type: 'string' } },
  findings: { type: 'array', items: { type: 'object', properties: {
    screen: { type: 'string' }, role: { type: 'string' }, steps: { type: 'string' }, expected: { type: 'string' },
    actual: { type: 'string' }, severity: { type: 'string' }, evidence: { type: 'string' } },
    required: ['screen', 'role', 'steps', 'expected', 'actual', 'severity'] } } },
  required: ['clean', 'findings'] }

const VERDICTS = { type: 'object', properties: { verdicts: { type: 'array', items: { type: 'object', properties: {
  index: { type: 'number' }, real: { type: 'boolean' }, cause: { type: 'string' }, file: { type: 'string' },
  severity: { type: 'string' }, note: { type: 'string' } }, required: ['index', 'real', 'cause'] } } }, required: ['verdicts'] }

const results = await pipeline(AREAS,
  a => agent(COMMON.replaceAll('AREA', a.key) + `\n\nYour area: ${a.key}. People: ${a.who}.\n${a.items}`,
    { label: `drive:${a.key}`, phase: 'Drive', schema: FIND }),
  (found, a) => {
    if (!found || !found.findings.length) return { found, verdicts: [] }
    return agent(`${COMMON.replaceAll('AREA', a.key + '-verify')}\n\nYou are verifying another agent's browser findings for the ${a.key} area. For each finding below (by index), reproduce it yourself on the same server (a fresh record where the first one was used up) and read the code in /home/user/work/w1-demo that causes it. Decide: real (a defect in the application, with the file and function at fault) or not (the driver's own mistake, the demo data, the environment, or expected behaviour - say which and why). Default to not real when you cannot reproduce it. For real ones give severity (crash | books | rule | dead-end | wording).\n\nFindings:\n${JSON.stringify(found.findings, null, 1)}`,
      { label: `verify:${a.key}`, phase: 'Verify', schema: VERDICTS }).then(v => ({ found, verdicts: v ? v.verdicts : null }))
  })
return results.map((r, i) => ({ area: AREAS[i].key, clean: r?.found?.clean, findings: r?.found?.findings, verdicts: r?.verdicts }))