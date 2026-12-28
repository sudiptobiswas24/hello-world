# w3-trade, part 2: L37 export incentives and duty-free imports

Worktree /home/user/work/w3-trade, made at ce0df551; part 1 (L20, O853) is the two commits before this one. Calc
folder /home/user/work/calc_w3-trade. The scenario table is calc_w3-trade/l37_scenarios.py:

- refusals R1 to R12 (the incentive), S1 to S5 (the scrip) and L1 to L9 (the licence), listed before any happy path;
- sections A (booked on the shipping bill), B (the scrip), C (drawback received), D (a bill of entry under a
  licence), E (an Advance Authorisation), F (an EPCG licence), G (the demo plant) and H (a scrip paying a bill of
  entry's basic duty, the browser case).

Every expected number in the tests below is read from its printout.

Commit: d002130c "w3: export incentives and duty-free imports: RoDTEP and drawback on the shipping bill, scrips, Advance Authorisation and EPCG licences (L37)". It strikes L37 in docs/RISKS.md (registercheck: 0 rows named fixed and still open). Not pushed.

The builder before me was stopped by a usage limit part way through. I finished their uncommitted work rather than
starting again. What I changed or added is marked "(this session)".

## Built

### The rate, as dated data

- `apps/sales/incentives.py` `IncentiveRate`: scheme (RoDTEP or duty drawback), the tariff line (its eight ITC-HS
  digits), the day it is in force from, the rate in per cent of FOB, and optionally a cap of so many rupees a unit
  (the unit named, as the schedule names it). It also takes the source (`citation`, required) and whether the
  accountant confirmed it.
  - A change of rate is a new row from a new day.
  - A row an incentive has read is refused edit and delete, with words naming the incentive.
- Screen: Sales > Configuration > Incentive rates, kept by the Controller and read by the others.

### Booked on each shipping bill

- **The shipping bill** (`apps/sales/exports.py`) gains three fields:
  - `fob`: the FOB in the invoice's currency, as customs assessed it;
  - `customs_rate`: customs' exchange rate, not the rate the invoice booked;
  - `filed_under`: free shipping bill, drawback, RoDTEP, Advance Authorisation or EPCG.

  `fob_inr()` is the FOB times the customs rate, to the paisa. The three fields are refused a change while an
  incentive or a licence export stands on the bill (`refuse_once_read` asks every related model through
  `stands_on_the_shipping_bill`, so sales never imports purchasing).
- **`ExportIncentive`.** Booked for a scheme and tariff line at the rate in force on the shipping bill's date:
  FOB in rupees × rate, or quantity × cap where that is less, rounded to the rupee (Customs Act s.154A).
  - It posts Dr the scheme's receivable / Cr export incentive income.
  - It keeps the rate row, the rate, the cap, both accounts and the figure (mistake 4).
  - Refusals R1 to R12. Among them: drawback on a bill filed under an Advance Authorisation; the same scheme and
    line twice; FOB across a scheme's lines beyond the bill's; a capped rate with no quantity; a day before the
    bill or one that has not come; accounts not named.
  - **Reverse path:** `void(reason, on_date)`, refused while a scrip line or a receipt stands. Its entry is
    reversed on a `correction_date()` day, and a new incentive may then be booked. A booked row cannot be edited
    or deleted.
- **Sales settings, five accounts:** RoDTEP receivable, drawback receivable, export incentive income, RoDTEP
  scrips and loss on scrips. They are on the Sales settings screen.

### Cleared when credited

- **Drawback into the bank.** `receive_drawback()` creates an `IncentiveClearing` of kind received: Dr bank /
  Cr drawback receivable, no more than is outstanding.
- **Written off.** `write_off()` clears what customs never pays: Dr income / Cr receivable.
- **Reverse path.** Each clearing is reversed, never edited (`IncentiveClearing.reverse`, dated by
  `correction_date()`).
- **RoDTEP scrip.** `IncentiveScrip` is the duty credit e-scrip: number, date, expiry. Its `ScripLine`s name the
  RoDTEP incentives it credits, each for what customs credited or, left blank, everything outstanding.
  - `credit()` posts Dr RoDTEP scrips / Cr RoDTEP receivable.
  - `void()` is allowed while nothing has sold or used it.
  - A drawback incentive cannot go on a scrip.
- **(this session) Bank statements.** Drawback received, a scrip sold, an IGST refund received (part 1's
  `IgstRefundReceipt`), and the reversal of each, are registered as money moved through the bank
  (`register_bank_movements`, in `sales/apps.py`).
  - A bank statement line is now matched to them. Before, the match was refused ("is not money moved through
    1010 ... by hand or by a challan or a claim"), and the demo plant's bank statements failed on the drawback
    received.
  - Tests: `DrawbackReceivedTests.test_what_came_into_the_bank_is_matched_to_a_statement_line`, plus an assertion
    in `RefundClaimTests.test_a_receipt_booked_wrong_is_reversed_and_the_claim_then_voided`. Both fail with the
    registrations taken out.

### The scrip's sale or use

- **`sell()`**: Dr bank at the price, with the difference from face Dr or Cr loss on scrips, against Cr RoDTEP
  scrips at face. Refused past the balance or after expiry.
- **`lapse()`**: the balance to loss on scrips, from the day after expiry and only then.
- **Paying duty.** `spend_on_duty()` is asked by purchasing to pay a bill of entry's basic customs duty (below).
- **Reverse path.** Each `ScripUse` is reversed, never edited. The sales side refuses to reverse a duty use:
  purchasing reverses it through the bill.

### Advance Authorisation and EPCG licences

- **`apps/purchasing/licences.py` `ObligationRule`.** The period in months, and for EPCG the multiple, the first
  block in months and its share. These are dated data with their source. The two rules are loaded by data
  migration 0111 from a frozen copy, marked unconfirmed:
  - Advance Authorisation: 18 months;
  - EPCG: 6 times the duty saved in 72 months, 50% in the first 48.

  A rule a licence has read is refused edit and delete.
- **`Licence`.** Its number (10 digits), kind, date of issue and port, and whether IGST is exempt.
  - For an Advance Authorisation: the export product, the obligation's FOB value and quantity, and the inputs'
    CIF and quantity caps.
  - For EPCG: the duty it authorised.
  - Its rule is read on the day of issue and kept on the licence. An end date typed from the authorisation or an
    extension wins over the rule.
  - `position()` gives what is imported, discharged and left, by value and quantity, and EPCG's first block.
  - Refusals L1 to L9: a malformed number, an AA with no product or obligation, no rule in force, and others.
- **Imports under it (L21's bill of entry).** `BillOfEntry.licence`.
  - Under a licence, basic duty and SWS are nil. IGST is nil where the licence exempts it, or else on the value
    alone. What was foregone is kept per line (`bcd_foregone`, `sws_foregone`, `igst_foregone`).
  - A bill of entry that owes nothing posts with no duty bill. Its void handles that case.
  - An Advance Authorisation's inputs are held within its CIF and quantity caps as the bill of entry posts
    (`_within_the_licence`).
  - EPCG's obligation is the multiple × the duty its bills of entry saved, or before any posts, × what it
    authorised.
- **Exports that discharge it.** `LicenceExport` puts a shipping bill filed under the licence's scheme against it,
  with the FOB in rupees and, for an AA, the quantity it counts.
  - A shipping bill's FOB is never counted twice across licences.
  - It is refused on a redeemed licence, after the licence's end, or on a bill filed under another scheme.
  - Delete is the reverse path, refused once the licence is redeemed.
- **Redeemed.** `redeem(eodc_number, date)` records the EODC once the obligation is met (refused while short).
  `reopen(reason)` withdraws it. A redeemed licence takes no import or export.
- **Near its end.** `obligations(as_of, within_days=90)` lists every open licence still short whose obligation, or
  EPCG first block, ends within the days asked or has ended, nearest first, with what is left. Served at
  `GET /api/purchasing/export-obligations/` with the view-licence permission, on the screen Purchasing > Reporting >
  Export obligations near their end.

### A scrip pays a bill of entry's basic duty

- **`pay_duty_with_scrip(bill, scrip, amount)`.**
  - Locks the duty bill.
  - Refuses more than the bill owes, or more than its basic customs duty less scrip already on it (a scrip pays no
    IGST and no SWS).
  - Books the scrip's use: Dr duty payable / Cr RoDTEP scrips.
  - Keeps which bill it paid in `BillScripPayment`.
- **The bill counts it as settled.** `Bill.amount_paid_by_scrip()` feeds the settled amount, the settlement status,
  the history, the MSME check and the drawdowns.
- **Reverse path.** `BillScripPayment.reverse()` locks the bill and reverses the use. The bill owes it again and
  the scrip holds it again.
- Both are on the bill of entry screen: "Pay duty with scrip", and the "Duty paid by scrip" panel with Reverse
  (browser test this session, below).

### Roles (`setup_roles.py`, L37 block)

| Role | What it may do here |
|---|---|
| AR Manager | Books, voids and clears incentives; credits, voids, sells and lapses scrips. Reads the rates. |
| AP Manager | Keeps licences and their exports; redeems and reopens; pays duty from a scrip and reverses it. Reads rules, shipping bills and scrips. |
| Controller | Keeps the incentive rates and the obligation rules; reads the rest. |
| GST Officer, Purchase Manager, Sales Manager | Read only what their work needs. |

### Screens

- **Sales**
  - Export incentives (Invoicing), with its form: void, receive drawback, write off.
  - RoDTEP scrips (Invoicing), with lines, credit, void, sell, lapse, and reverse a use.
  - Incentive rates (Configuration).
  - On the export (`ExportForm`): FOB, customs rate and filed-under on the shipping bill, and an "Export
    incentives" panel with "Book an incentive".
- **Purchasing**
  - Licences (Bills), with exports, redeem and reopen.
  - Export obligations near their end (Reporting).
  - Obligation rules (Configuration).
  - On the bill of entry: "Under licence", "Duty foregone", "Pay duty with scrip", and the "Duty paid by scrip"
    panel.
- (this session) In the scrip picker on the bill of entry, the balance and expiry are shown through
  `lib/format` ("RD2026000123 · 1,590.00 left · expires 19 Sep 2027"). The quantity left on the obligations
  report is formatted the same way.

### Demo (`apps/web/demo_w3trade.py`, `load_incentives`)

- The five accounts, and dated RoDTEP 1.40% and drawback 1.20% rates on 63053300, marked "Demo figure ... to be
  confirmed".
- On the first shipping bill: drawback, received 21 days on; RoDTEP, credited on a scrip at +30 days, half of it
  sold at 98% at +40 days. RoDTEP on the later bills.
- The obligation rules, and Advance Authorisation 0310987654 issued 16 months ago, discharged by the bills filed
  under it. So it is listed as near its end.
- `tests_load_demo` checks each of those figures: drawback 17,124.00 received, RoDTEP 19,978.00 credited, the
  scrip's balance 9,989.00, the licence's value left 14,04,103.20 and quantity 94,000, and the obligations list.

## How to use it

1. **Controller.** Enter each rate from the notification: Sales > Configuration > Incentive rates, with its source.
   Confirm the two obligation rules under Purchasing > Configuration > Obligation rules.
2. **Accountant.** Name the five accounts on the Sales settings.
3. **Accounts receivable, per export.**
   - On the export's page, type the FOB, the customs rate and what the shipping bill is filed under.
   - In "Export incentives", book RoDTEP and/or drawback, with the quantity where the rate is capped.
   - When the drawback scroll is paid, open the incentive and use "Receive drawback". Write off what is short.
   - When the e-scrip is issued, open RoDTEP scrips > New, add a line per shipping bill, then Credit.
   - Sell or lapse a scrip from its page. A mistake is reversed from the row.
4. **Accounts payable, per licence.**
   - Create the licence (Purchasing > Licences).
   - Name it on each bill of entry made under it ("Under licence"). The duty foregone shows on the bill of entry.
   - Add each shipping bill that discharges it on the licence's page.
   - Redeem it with the EODC when it is met.
   - Pay a duty bill's basic duty from a scrip with "Pay duty with scrip" on the bill of entry.
   - Read "Export obligations near their end" for what must still be exported.

## Tests

All run this session, each result read here (outputs in the calc folder, `p2_*.txt`):

| What | Result |
|---|---|
| `apps.sales.tests_incentives` (15) and `apps.purchasing.tests_licences` (16, migration test excluded) | 30 OK (and the new bank-movement test, with the refund-claim tests: 7 OK) |
| `apps.purchasing` | 1,778 OK. That run started before the bank-movement registration, so the purchasing and accounting files touching bank statements (`purchasing.tests_tds`, `tests_licences`, `accounting.tests_bank_import`, `tests_bank_rules`, `tests_banking_api`, `tests_cheques`, `tests_closing`, `tests_cut_off`, `tests_money_accounts`, `tests_reconciliation`, `tests_settlement_and_reconciliation_facts`) were run again on the final code: 295 OK |
| `apps.core.tests_roles` | OK (run with the first third of apps.sales: 620 OK) |
| `apps.sales` | OK in three parts: 620 (with roles), 514 and 366 |
| `apps.web.tests` | 26 OK |
| `apps.web.tests_load_demo` | 56 OK. Before the bank-movement fix the whole plant failed: the bank statements refused to match the drawback received |
| `apps.web.tests_browser_incentives` (5) | OK, after one fix: the scrip field in "Pay duty with scrip" is a select, not a picker |
| `tests_browser_sweep.SalesBuyingAndBooksSweepTests`, `OfficeApplicationTests.test_every_screen_of_a_module_is_reachable_from_its_bar`, `tests_browser_exports` | the sweep 1 OK (every role, every screen it is offered: 3,256 s under the machine's load; a first attempt run with the other two behind it reached its one-hour job limit before printing, and was run again alone); the bar-reach test and the 3 export tests 4 OK |
| `audit_invariants` | No invariant findings |
| `makemigrations --check` | No changes detected |
| `screenkeys.py` | 869 writes checked, 0 refused |
| `npx tsc -b` | clean |
| `npx vitest run` | 42 files, 170 tests passed. An earlier run beside two test lanes timed out in `shell/commands.test.ts` (see Left) |

**The browser tests (`apps/web/tests_browser_incentives.py`)** drive each screen as the role that does the work.

- **Accounts receivable** book RoDTEP and drawback on a shipping bill, receive the drawback and reverse the receipt.
  - (this session) The GST Officer sees the incentive with no Void. Accounts receivable void the RoDTEP
    incentive: the ledger goes to 0.00 receivable and 1,350.00 income. They book it again: 1,590.00 and 2,940.00
    (scenario H3).
  - They credit a scrip, sell part of it and reverse the sale.
- **The Controller** keeps a rate and a rule.
- **Accounts payable** keep a licence, discharge it, redeem it and reopen it.
- **(this session) Accounts payable** pay a bill of entry's basic duty from the scrip (scenario H):
  - 414.00 is refused ("413.00 of it not yet paid by scrip");
  - 413.00 leaves the bill owing 1,115.00 and the scrip 1,177.00;
  - the GST Officer has no button;
  - Reverse brings the bill back to owing 1,528.00 and the scrip to 1,590.00.

`ObligationRulesLoadedMigrationTests` (MigrationExecutor, TransactionTestCase, tagged migration) is written and was
not run, as the brief allows.

## Left

### Statutory questions for the tax adviser

- statutory | apps/sales/incentives.py IncentiveRate | the RoDTEP rate (Appendix 4R) and the All Industry Rate of
  drawback for woven polypropylene sacks (63053300 / 6305 33), with their per-kg caps, are entered by the
  accountant; the demo's 1.40% and 1.20% are placeholders | question for the tax adviser
- statutory | apps/purchasing/licences.py RULES | the Advance Authorisation's 18 months and EPCG's six times in six
  years with half in the first four are loaded unconfirmed, the paragraphs of FTP 2023 and the Handbook to be
  named | question for the tax adviser
- statutory | apps/sales/incentives.py | drawback is refused on a shipping bill filed under an Advance Authorisation
  (the AIR schedule's general notes), and RoDTEP is allowed on one; whether RoDTEP on AA exports still applies, and
  from and to which dates | question for the tax adviser
- statutory | apps/sales/incentives.py | RoDTEP is rounded to the rupee as drawback is (Customs Act s.154A) |
  question for the tax adviser
- statutory | apps/purchasing/licences.py | EPCG's "duties, taxes and cess saved" counts the IGST foregone as well as
  basic duty and SWS | question for the tax adviser

### Defects seen and not fixed

- minor | frontend/src/shell/commands.test.ts | "comes first for 'new' and the name of every list a record is made
  on" ranks every palette command once per screen: 2.1 s alone, and over vitest's 5 s timeout when a test lane
  runs beside it (it failed so here). The machine's speed decides it, and each new screen slows it. Exact change:
  pass `30000` as the third argument of that `it(...)`, or work out `first(typed)` once per screen into a map
  before filtering.

### Not built

- No nightly notice for an obligation near its end. It is listed on the report screen. A `notify()` from the
  nightly schedule to the AP Manager would be the next step.
