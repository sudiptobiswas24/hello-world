# w2-sal, part 1 of 2: what was built, how to use it, tests, what is left

Worktree /home/user/work/w2-sal (base a75aeb40, detached, nothing pushed). Calc folder
/home/user/work/calc_w2-sal: scenarios.py is the whole scenario table, refusals first; o722.py, l22.py,
rate_contracts.py, o721.py, pending_orders.py are the per-feature tables; fix_rc.py and fix_undo_bin.py
work the fixes made after the features were committed.

Two predecessors built this part and were stopped (a usage limit, then two machine restarts). The first
built every feature; the second checked it against the brief and CLAUDE.md, fixed what the audit and the
palette test found, split it into one commit per piece and proved each green in an export of its own
tree (`calc_w2-sal/t1..t8`). I committed the demo it had staged (its tree was proved in t8), then
audited the part's own code once more and fixed four defects in it, in three commits: a draft order's
lines kept a rate contract that no longer stood for it, price lists were written as nobody's customer,
an inspection's undo did not ask the bin, and returns already on the books would have read as not
credited and been open to replacement (the AddField default changed what existing rows meant).

## Commits (a75aeb40..HEAD)

| Commit | Subject (w2:) | Closes |
|---|---|---|
| 3021d40b | O722 cancelling an order opens its quotation and opportunity again; an opportunity can be reopened | O722 (row removed) |
| 066cb46d | L22 billing and shipping policy per item, kept on each order line and enforced at invoice and delivery | L22 (struck) |
| 25f84582 | rate contracts on the sales side: a customer's agreed price per item for a window, kept on the order line | - |
| e8e79761 | a customer return waits in a bay for inspection, saying why it came back, and can be replaced instead of credited | first half of O721 (row stays open: its complaint half is manufacturing's) |
| 08f020ac | pending orders: every open order line with what is ordered, delivered, invoiced, due and how late, and its workbook | - |
| a49cf578 | the demo plant shows an item policy, a return waiting for inspection with its replacement, and a reopened opportunity | - |
| b3fe5f75 | rate contracts: a draft given another day asks its lines' contract again, and a contract is written as its customer is | - |
| e3afac20 | undoing a return inspection asks the bin the goods found fit were put in, and says so | - |
| 802b42e3 | a customer return on the books before replacements existed counts as credited, and is not replaced | - |

Every commit ends "Gate: {GATE}" and the two attribution lines.

## What was built and how to use it

### O722: cancelling an order opens again what it closed; an opportunity can be reopened
- `SalesOrder.cancel()` ends with `reopen_what_it_closed()`: each quotation accepted into the order goes
  back to sent (draft if it was accepted without being sent), or to expired with "revise it to offer it
  again" where its valid-until has passed; each opportunity won into it goes back to quoted (qualified if
  it has no quotation), with `reopened_on` and `reopened_reason` "<order> cancelled". The cancel answer
  carries `reopened`, the lines in words; the order screen shows them in its toast.
- Won value: the campaign results and the pipeline leave out a win whose order is cancelled
  (`crm.WON_BUSINESS`), which also covers wins made before this rule; `win()` refuses a cancelled order.
- `Opportunity.reopen(reason)` (API `POST /api/sales/opportunities/<id>/reopen/ {reason}`, screen button
  Reopen, `sales.change_opportunity`): a lost opportunity, or a win whose order is cancelled. A win whose
  order stands is refused in words; an opportunity once reopened is not deleted.
- Locks: the quotations and opportunities are held FOR NO KEY UPDATE.

### L22: billing and shipping policy per item
- Sales > Pricing > Billing and shipping by item (`/api/sales/item-sales-terms/`): one item policy per
  item: Bills (as the order does / what was ordered / what was delivered), Ships (in parts / complete in
  one delivery). Kept by the Sales Manager; read by reps and stores.
- An order line takes the item's policy as it is written, where it names none (`invoice_policy`,
  `shipping_policy` on the line, settable over the API), and keeps it: a later change to the item reaches
  no line. The order lines show Bills and Ships.
- Enforced: invoicing a line that bills on delivery stops at what shipped, at create_invoice and again
  as the invoice posts (a typed quantity too), naming the lines that wait; posting a delivery that ships
  part of a ship-complete line is refused ("ships complete: 10 is owed and this delivery ships 4"); met
  within the under-delivery tolerance counts as complete; a drop-ship is not refused.
- Edit path: a line's billing basis is fixed once it has invoiced; it cannot be made to ship complete
  once part has shipped; going back to parts is always allowed. Delete path: deleting the item policy
  leaves the lines as written.

### Rate contracts (sales side)
- A price list agreed with one customer (field `PriceList.customer`, "Agreed with" on the price list
  screen) is their rate contract: from one day to another (both required), nobody's default, a customer
  party only. It prices their orders before their own list and the default (pricing.py step 0), latest
  agreed first; quantity breaks work as on any list. Extends PriceList (no second price table); the
  polymer price variation clause (O642) is untouched and varies dispatches whatever priced the line.
- An order line priced while its order is a draft keeps `rate_contract` and `contract_price` (set by the
  system): the line's price where none was typed, shown beside a typed price ("9.50 on RC-ACME" in the
  Agreed column).
- A draft given another day, customer or currency asks each line's contract again: a line priced on its
  contract follows the one standing now (100 on 1 March at 9.50, moved to April: 9.40 on RC-ACME-APR,
  940.00; to May: the list's 10.00, no contract, 1,000.00); a typed price stays, with what stands now
  agreed beside it; a line nothing else would price is refused in words and the order keeps its day.
- Confirmed, what each line was priced under stands, and the order's day is refused outside the window
  of a contract its lines were priced on.
- What it agreed stands once ordered on: its prices cannot be changed or removed, the contract cannot be
  deleted (make it inactive), its customer and currency cannot change, and its window cannot be drawn back
  past an order on it (extending it is allowed). One agreed price per item at a time: a second contract of
  the same customer and currency whose window overlaps may not carry the same item.
- Read and written as its customer is (`AgreedWithMixin` in apps/sales/views.py): a list agreed with
  nobody is in everybody's sight; a contract and every price on it only in sight of whoever may see its
  customer (both `/price-lists/` and `/price-list-items/`); made, changed, moved or deleted only by a
  login that may write the customer it names, before and after (`refuse_write`). The customer screen
  lists the customer's rate contracts.

### Customer returns wait for inspection; return and replacement (first half of O721)
- Take goods back on a delivery: say why (damaged, quality defect, wrong goods, more than ordered, another
  reason with a note), where they wait (a named quarantine warehouse, else the inspection area of the
  warehouse each line left), and, with the credit cleared, whether to send the same again.
- Goods in the bay are nobody's to pick (`nobody_picks_from()`); each return line reads "Waiting for
  inspection". The stores manager or a quality inspector inspects: fit + not fit = what came back; the
  fit part moves to the shelf (and bin) it left, or one chosen, and can be picked again; the rest stays
  in the bay for the stores to write off with a stock adjustment. Undo (stores manager, saying why) moves
  the fit goods back into the bay, refused in words if they have left that warehouse or bin since; an
  inspection is never edited or deleted. A warehouse with no inspection area and nothing named takes
  goods back onto its shelf as before.
- A typed return into a bay must say why too (asked as any return posts).
- Replacement: `POST /api/sales/deliveries/<id>/customer_return/ {..., credit_invoices: false, replace:
  true}` or `/replace/` on a posted return: a draft delivery of the same goods on the same order from the
  warehouses they first left; shipped as any delivery; never dated before the return came back; refused
  for a credited return or one already being replaced; a draft replacement deleted may be drafted again.
  Returns already on the books when migration 0103 runs count as credited (the old default) and are not
  replaced over this path.

### Pending orders
- Sales > Orders > Pending orders (`/api/sales/pending-orders/`, `sales.view_salesorder`): every open
  line of a confirmed order, oldest due first: order, customer, rep, item, ordered, delivered, invoiced,
  due, due on (the line's date, else the order's), days late. Filters: customer, rep, item, late only.
  `?as_of=` counts days late to that day (the tests fix the day with it); delivered, invoiced and due are
  as they stand now. Excel: the same rows through apps/accounting/xlsx.py, with the screen's filters. A
  rep reads their own customers' lines.

### Demo (apps/web/demo_sal.py, one line in load_demo after the sales step)
The fertiliser sack's item policy (bills as delivered, ships complete); 200 torn cement sacks taken back
from Narmada's latest cement shipment into the returns bay RET-BAY, without a credit, waiting for
inspection, with the replacement drafted (sign in as the stores manager and open the return from
Deliveries to inspect it); the Narmada jumbo-bag opportunity reopened, saying why. Pending orders reads
the open orders the earlier demo steps made. No rate contract is on the demo: the demo's own test reads
the price lists as the dealers' list alone; the one-line change that allows one is under Left.

## Tests

All with `PYTHONPATH=scripts/gate nice -n 19 ... --settings=fastsettings --exclude-tag migration
--parallel 1`. The first five commits were each proved in an export of their own tree by the
predecessor (calc_w2-sal/t1..t5_checks.out); the demo in t8; the rest by me in the worktree, as noted.

| Commit | Python tests (OK) | audit | vitest | browser |
|---|---|---|---|---|
| O722 | tests_reopen (11), tests_crm, tests_crm_board, tests_approvals, tests_guards, tests_reservations, tests_lifecycle: 233 | clean | 148 | 2 |
| L22 | tests_item_terms (9) and 13 more sales modules, apps.web.tests: 326 | clean | 148 | 3 |
| Rate contracts | tests_rate_contracts (11) and 10 more sales modules, apps.web.tests: 307 | clean | 148 | 4 |
| Returns | tests_return_inspection (11) and 9 more sales modules, apps.web.tests: 186 | clean | 148 | 5 |
| Pending orders | tests_pending_orders (4), apps.web.tests: 30 | clean | 148 | 6 |
| Demo | apps.web.tests_load_demo (54, five kinds of day), and 1,441 of the touched modules | clean | - | - |
| Rate contract fixes | tests_rate_contracts (21, 10 new); apps.sales, apps.web.tests, apps.core.tests_roles and tests_permissions together: 1,414 | clean | - | 6 (fresh build) |
| Undo by bin | tests_return_inspection (12, 1 new), tests_returns, tests_partial_returns, tests_return_typed_by_hand: 67 | clean | - | 6 |
| Returns before count as credited | ReturnsMadeBeforeReplacementsMigrate (MigrationExecutor, tagged migration) OK, run once with the full migrations (22 minutes on SQLite); the same four returns modules: 67 | clean | - | - |

At the tip (802b42e3), apps.web.tests_load_demo again: 54 OK. The frontend is untouched since 08f020ac (tsc and vitest were run on it there). Each new test of the rate
contract and bin commits was seen to fail with its fix taken out (the rate contract tests: 10 failures;
the bin test: the stock module's words instead of the return's), then pass. The 0103 migration test was
not run with its RunPython taken out (22 minutes a run): it reads credited on a posted return, which
nothing but 0103 sets in the historical state.

The browser tests (apps/web/tests_browser_sal.py, 6) drive each screen as the role that does the work
and check the figures it shows, with a role that must not do it: sales rep cancels and reopens, director
offered no Reopen; sales manager keeps the item policy, stores ship and are refused part of a
ship-complete line, rep offered no New; sales manager agrees a contract on screen, rep's order reads
"9.50 on RC-ACME" beside 9.00 and 900.00, the agreed price cannot be removed, rep offered no New; rep reads
pending orders 1,000 / 400 / 600 / 10 days late, filters to late only and downloads the workbook, payroll
offered no screen; warehouse staff take 20 back without credit with the replacement drafted and are
offered no Inspect, the stores manager inspects 15 fit and 5 not (WH1 415, bay 5) and undoes it (WH1 400,
bay 20). The pending-orders workbook is read back in tests_pending_orders.

Not done: a hand drive of these screens on a loaded demo plant (the machine was carrying the release
gate; the browser tests drive the same screens); the other `@tag("migration")` tests; PostgreSQL (the
brief forbids it), so none of the new locks has a `race()` test; a run under
`DJANGO_TIME_ZONE=Asia/Kolkata`.

## What I did not do, and why
- The complaint half of O721 (a complaint settled by return and replacement as well as by credit note)
  is in apps/manufacturing/complaints.py, not mine. The sales side it needs is built and tested
  (`create_return(credit_invoices=False, reason=..., note=...)`, `draft_replacement()`). The exact change
  is under Left. The O721 row stays open, and no commit subject names it (the register check would fail
  a subject naming an open row).
- 194H (TDS on commission) was not reached: it belongs to part 2's commission work.

## Outside my files
- apps/core/management/commands/audit_invariants.py: one line in CORRECTION_LINKS,
  `"sales.Delivery.replaces": "Delivery.post",` (commit e8e79761), naming the step that dates a
  replacement against its return (it asks correction_date()). Without it the audit reports the new link
  and the gate fails. No other line there changed.

## Left (exact changes for other owners) and defects seen, not fixed

Left:

- left | apps/manufacturing/complaints.py | O721's other half, a complaint settled by return and replacement: add `class ComplaintReplacement(AuditModel)` with `complaint = FK(Complaint, PROTECT, related_name="replacements")` and `customer_return = OneToOneField("sales.Delivery", PROTECT, related_name="complaint_replacement", editable=False)`; add `@serialised("status") def settle_by_replacement(self, delivery, quantities, note="")` that asks `self._check_not_paid_and_refused(self.status, settled=True)`, refuses a delivery not to the complaint's customer or carrying none of its batches, then in one transaction `returned = delivery.create_return(credit_invoices=False, quantities=quantities, reason="defective", note=note or f"Complaint {self.number}")`, `returned.draft_replacement()`, `ComplaintReplacement.objects.create(complaint=self, customer_return=returned)`; make `reject()` read `settled=self.settlements.exists() or self.replacements.exists()`; an API action `settle_by_replacement {delivery, quantities, note}` beside `settle`, and the complaint screen's "Settle by replacement". Then the O721 row comes off in that commit.
- left | docs/RISKS.md O721 | until the complaint half lands, the row's first half (return to quarantine with reason and inspection) is done by w2-sal (commit e8e79761); the integrator may shorten the row's text to the complaint half.
- left | apps/core/management/commands/audit_invariants.py | keep the one CORRECTION_LINKS line "sales.Delivery.replaces": "Delivery.post" in the merge (commit e8e79761).
- left | w2-plat | the pending-orders report writes its own workbook (?download=xlsx through apps/accounting/xlsx.py); if the shared Excel export path lands, PendingOrders.tsx can use it instead of its own link.
- left | apps/web/tests_load_demo.py TheTradingListsShowTheDemoTests.test_the_dealers_list_is_kept_and_is_nobodys_default | it unpacks every price list as one ((dealers,) = self.read("/api/sales/price-lists/")), so the demo cannot show a rate contract: change that line to (dealers,) = [row for row in self.read("/api/sales/price-lists/") if not row["customer"]]; then apps/web/demo_sal.py can add Sahyadri's rate contract (PriceList code RC-SAHY, customer C-SAHY, INR, from the first of this month to the end of the second month after, SACK-CEM50 at 9.70) and a draft order of 20,000 priced on it.

Defects seen and not fixed (kind | file | defect):

- rule | apps/sales/models.py Delivery.draft_replacement | "what is credited is not sent again" reads only `credited`, which create_return sets when it raises the notes itself; a return typed by hand, or one taken back without credit and then credited by the AR side from the invoice, reads not credited and can still be replaced, the customer keeping both. Closing it needs a credit note to name the return it settles (a field on Invoice), a design for part 2 or the integrator.
- minor | apps/sales/pending_orders.py pending_order_lines | three queries per open line (quantity_shipped, quantity_invoiced, quantity_open): fine at hundreds of lines, slow at a few thousand.
- minor | apps/sales/pending_orders.py PendingOrdersViewSet | ?as_of= moves only the day lateness is counted to; delivered, invoiced and due are as they stand now, so a past day does not show the book as it stood then.
- minor | apps/accounting/xlsx.py _cell | every Decimal is written in the money style, so the pending-orders workbook shows 1,000 kg as 1,000.00.
- minor | apps/sales/models.py SalesOrderLine | a line's invoice_policy and shipping_policy are settable over the API but no screen sets them per line; they come from the item policy only.
