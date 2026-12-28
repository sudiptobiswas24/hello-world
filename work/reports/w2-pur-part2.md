# w2-pur part 2: pending order lines, screens for every purchasing endpoint, the nightly reorder requisition

Worktree `/home/user/work/w2-pur`, part 1 ending at `1fe9a917`. Calc folder `/home/user/work/calc_w2-pur`:
`part2_scenarios.py` works every expected number apart from the code, with the refusals first.

## Commits

1. `abdf6de5` w2: pending and overdue purchase order lines, with each order's buyer, and the workbook
2. `e05e5cfb` w2: the night drafts a requisition for what has fallen to its reorder point, never twice for one need
3. `a4961e65` w2: a screen for every purchasing endpoint that had an API and none
4. `4c18f893` w2: the demo's raffia orders name their buyer, and its reorder rule who asks

None of them names an O or L id: no RISKS row or L item covers these three pieces, so RISKS.md is untouched.

Every commit was tested in the state it commits. The test lists and counts are in each commit message.

## What was built and how to use it

### 1. Pending and overdue purchase-order lines (commit `abdf6de5`)
- **Screen**: Purchasing > Reporting > Pending order lines (`/app/purchasing/pending-lines`), for anyone who may read
  orders (`purchasing.view_purchaseorder`).
  - It lists every line of a confirmed order that the vendor still owes. Each row shows the order, vendor, buyer,
    item, ordered, received (net of returns), billed (net of debit notes), open, due on and days late.
  - Rows run oldest due first.
  - A line is not listed when it is met within its receiving tolerance, closed short, or is a charge.
  - "Due on" is the line's expected date. Without one it is the order's date, marked "(ordered)".
  - Days late are counted to the day asked: today, unless "As of" says otherwise. They stay 0 until that day has
    passed.
- **Filters**: vendor, buyer, item, warehouse, overdue only, as of.
- **Excel**: Download gives the same rows and filters, through the shared writer.
- **API**: `GET /api/purchasing/pending-order-lines/?vendor=&buyer=&item=&warehouse=&late=true&as_of=YYYY-MM-DD`,
  with `&download=xlsx` for the workbook.
- **Buyer on the order**: `PurchaseOrder.buyer` (migration 0106) names who chases the order.
  - It must be an employee; anything else is refused in words.
  - A new order takes the employee whose login raised it.
  - It can be changed on a draft and on a confirmed order: who chases an order is not a term of it.

### 2. The nightly reorder requisition (commit `e05e5cfb`)
- **What it does**: `python manage.py reorder_nightly [--on YYYY-MM-DD]` drafts a purchase requisition for every
  item that has fallen to its reorder point.
  - The working is: projected = on hand + on order + already asked for (live requisition lines not yet on a
    confirmed order) − committed.
  - Below the minimum, it asks for enough to reach the target, rounded up to the rule's multiple.
  - It drafts one requisition per asker. Each line names the rule it came from and a note gives the working.
- **Never twice for one need (audit shape 5)**: what a draft or approved requisition asks for is counted as asked
  for, so a second run that night, or a hand raise after it, finds nothing.
  - A rejected or cancelled requisition gives the need back. So does a deleted draft, or a line cut down; the next
    night asks for the rest.
  - The run locks every active rule, in key order, before it reads. Two runs at once therefore take turns, and the
    second finds the first's requisition.
- **Who asks**: each rule names its asker, `ReorderRule.requested_by` (migration 0107).
  - A new rule takes the employee who made it.
  - A rule that is short and names nobody is not raised. The run drafts the rest and then fails, naming the item and
    what to do, so the schedule's health screen shows it.
- **Screen**: Purchasing > Reorder (`/app/purchasing/reorder`).
  - "Under its reorder point" shows on hand, on order, asked for, committed, projected, the minimum, what to order,
    the vendor and who asks.
  - "Raise a requisition" (`purchasing.add_purchaserequisition`) drafts it now, as the person's own employee, and
    opens it.
  - "Asked for by the rules" lists the rules' requisitions still waiting, with what each still asks.
  - The rule screen has an "Asked by" pick.
- **API**:
  - `GET /api/purchasing/purchasing-reports/reorder/`
  - `GET .../reorder-raised/`
  - `POST .../raise-reorder-requisition/`, which answers 201 `{id, requisition}`, or 400 in words when nothing is
    short or the login has no employee.

### 3. A screen for every purchasing endpoint that had an API and none (commit `a4961e65`)
Every action and route in `apps/purchasing` was checked against the office application. Twelve features had an
API and no screen; each now has one. Each is read with the permission the server checks, driven in a browser test
as the role whose work it is, and its reverse driven too. A role whose work it is not is not offered it.

| Where | What | Permission | Reverse |
|---|---|---|---|
| Purchasing > Bills > Payment run | what falls due to each vendor by a day, bill by bill, days late, total | `purchasing.view_bill` | (a report) |
| Purchasing > Reporting > Billed, not held | billed and sent back with no debit note, by order line, kg and value | `purchasing.view_bill` | the debit note clears it |
| Vendor page, "Balance" | "We owe them X" / "They owe us X" | `purchasing.view_bill` | (a figure) |
| Bill from an order, "Against the order" | ordered, received, billed, both prices, difference, billed not held, per line | `purchasing.view_bill` | (a report) |
| Draft bill, "Re-take taxes" | O446: the lines take their taxes again under the vendor's position now | `purchasing.change_bill` | re-take again |
| Posted receipt, "Object to the goods" | the written objection, its removal, its withdrawal | `purchasing.object_goodsreceipt` | "Withdraw the objection" |
| Requisition, "Who to buy from" | each line's agreed vendor, what is not on order, "Order from them" for one line | `purchasing.add_purchaseorder` | cancel the order |
| Subcontract order, "Send components" | what the job worker still needs, from a chosen warehouse | `inventory.add_stocktransfer` | a stock transfer back |
| Purchasing > Receiving > Draw consignment stock | the vendors' stock on our floor, drawn into ours, its bill posted | `purchasing.post_bill` | none: see "left" |
| Confirmed order, "Prepayment" | a draft prepayment bill by amount or per cent | `purchasing.add_bill` | delete the draft; a debit note once posted |
| Posted bill, "Make it a fixed asset" | a line capitalised, one asset a unit | `accounting.post_journalentry` | "Undo the capitalisation" on the asset |
| Debit note, "Supplier's credit note" | their note recorded; on a posted note corrected only with a reason | `purchasing.post_bill` | correct it, with a reason |

Server changes that came with the screens:
- The payment run, vendor balance and billed-not-held reports now need `purchasing.view_bill` as well. Before, the
  warehouse could read what every vendor was owed.
- The match report names each line.
- The suggested vendors give what is left of each line and whether it can be ordered now, as create_order would
  decide.
- Consignment rows carry the ids a draw names.
- The draw:
  - takes the company's payables account as every bill does;
  - refuses a missing or unreadable field beside that field;
  - answers 201 with the order and the bill.

### Demo (`apps/web/demo_pur.py`, one line in load_demo's reorder step)
- Ravi, the purchase officer, is the buyer of both raffia orders, so Pending order lines lists what Granule House
  still owes under him.
- He is also the asker of the UV masterbatch reorder rule, so the night's run drafts from him.
- `apps.web.tests_demo_pur` loads the demo and runs the night twice, the worst case: the UV-MB rule (150 to 400 kg at the plant) counts the demo's own requisition of 200 kg as
  asked for. Its projection is what is on hand plus 200, above the minimum, so both runs draft nothing and say so.
  Nothing on the demo plant is short of its rule today. The drafting itself is shown by the unit and browser tests..

## Tests

Every run used `PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1`.

**New tests**
- `apps.purchasing.tests_pending_lines` (10). The pending lines worked as of 20 March 2026:
  - what is not listed: a draft, cancelled, met within tolerance, closed short, or a charge;
  - received net of a return and billed net of a debit note;
  - due on, from the line or from the order;
  - days late, including 0 on the day;
  - the order of the rows and each filter;
  - the workbook's heading and columns;
  - a bad date or id refused in words;
  - a role without the orders' view refused;
  - the buyer defaulted from the creating login and refused when not an employee.
- `apps.purchasing.tests_reorder_nightly` (20). Each case of `part2_scenarios.py`:
  - nothing short;
  - an inactive rule;
  - a rule naming nobody: the night drafts the rest, then fails in words;
  - the same night twice;
  - a hand raise after the night's;
  - asked for on a draft order, then on a confirmed one, then received;
  - a hand requisition in tonnes against a rule in kilogrammes: 0.05 t covers it, 0.004 t leaves 81 to raise;
  - another warehouse, and a line naming no warehouse at the default one;
  - rejected or cancelled requisitions giving the need back;
  - the draft cancelled, deleted, cut to 4 (81 more raised), and its draft order cancelled;
  - two askers giving two requisitions;
  - the asker's role;
  - over the API: the hand raise as the login's employee, then refused; a login with no employee told so; the
    figures; what was asked; the clerk who reads it and cannot raise; a new rule asking as its maker.
- `apps.purchasing.tests_endpoint_screens` (6):
  - the warehouse is refused the payables and the clerk is not;
  - the match report names each line;
  - the suggested vendors name each item, what is left and whether it can be ordered: before approval, after it,
    and once ordered;
  - the consignment rows carry their ids;
  - a draw of 200 of 500 at 4 posts a bill of 800.00 on the company's payables account and leaves 300;
  - refusals appear beside the missing or unreadable field;
  - the clerk reads the consignment and cannot draw.
- Browser tests, as the role that does the work, with every figure on the screen checked against the database. Each
  also shows that a role that must not do it is not offered it.
  - `apps.web.tests_browser_pur2` (4): pending lines; reorder, where the rule is made, raised, cancelled and shows
    85 short again, and the night run twice drafts once.
  - `apps.web.tests_browser_pur3` (18): payables, objection, re-take taxes, who to buy from, send components,
    draw consignment, prepayment, capitalise and the supplier's credit note.
- `apps.web.tests_demo_pur` (2, one new).

**Runs on the final state**
- `apps.purchasing` + `apps.core.tests_roles` + `apps.core.tests_report_endpoints` + `apps.web.tests`: 1,813, OK.
  Commit 2's own run, with planning, sales and core neighbours, was 1,973, OK.
- `apps.web.tests_browser_pur3`, `tests_browser_pur2` and `apps.web.tests`: 48, OK. They also pass at four times
  slower (`GATE_BROWSER_SLOWDOWN=4`).
- `apps.web.tests_browser_sweep` (every role, every screen it is offered) and `tests_browser_tds`: 6, OK.
  - The first sweep run failed: the GST Officer reads bills but not orders, and was offered the payment run and the
    vendor's balance, which the server refuses.
  - The screens are now offered only with both permissions, and the sweep passes.
- Other browser tests that visit the changed screens: admin_only, cancel_offered, charges, gate, gst_drive, plat,
  purchasing, receiving and review_purch, OK.
- `apps.web.tests_load_demo`: 54, OK. `apps.web.tests_demo_pur`: 2, OK.
- `audit_invariants`: no findings. `makemigrations --check`: no changes. `tsc -b`: clean. `vitest`: 151 passed.
- Not run, as the brief says: PostgreSQL, the whole suite, and the migration-tagged tests. Migration 0107 has no data
  step, so it has no `MigrationExecutor` test.

## What is left

Changes needed outside my files:
- **Schedule the night's run.** In `apps/core/schedule.py` JOBS, after `plan_nightly`, add:
  `Job("reorder_nightly", datetime.time(1, 45), "drafts a purchase requisition for what has fallen to its reorder point, net of what is on order or asked for; never twice for one need"),`
  Until then the command runs only by hand or from cron.
- **Prove the two-runs-at-once guard on PostgreSQL.** Add a `race()` test to `apps/e2e/tests_races.py`: two
  `raise_nightly_reorder()` calls at once on one short rule leave exactly one requisition. The guard is lock_rows on
  the rules; SQLite cannot prove it.
- **Optional.** In `frontend/src/forms/WarehouseChoice.tsx`, close the choice after `go(chosen)`. Today a screen
  that stays put after the action must remount it; OrderForm's Send components does that with a key.

Defects seen and not fixed:
- rule | apps/purchasing/models.py draw_consignment | a draw made in error has no reverse. The only way back is a
  receipt return and a debit note, which sends the goods to the vendor rather than back onto consignment on our floor.
- race | apps/purchasing/models.py raise_nightly_reorder | two runs at once are serialised by locking the rules, but
  this is not proved on PostgreSQL (the race() test above).
- minor | frontend/src/forms/WarehouseChoice.tsx | after the confirm button calls go(), the choice stays open, so a
  second action from a screen that stays put needs a remount.
