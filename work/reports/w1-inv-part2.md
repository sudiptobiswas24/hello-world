# Stores builder, part 2 (worktree /home/user/work/w1-inv)

Resumed after the restart from the predecessor's uncommitted O730 work (gate.py, gate_api.py, models, migration
0056, tests, GatePassForm) and its O731 draft kept in calc_w1-inv/transfers_o731.py. Both read through and kept;
what was added to each is said below.

## O730: returnable gate pass out for repair

Commit d16e1553 (O730; row deleted, L18 note updated). Migration inventory 0056.

Kept from the predecessor: Warehouse.is_out_for_repair (in nobody_picks_from, refused by plan_issue and by
transfers, fixed once stock has moved through it); GatePass.from_warehouse / repair_warehouse, line lot/bin,
checked at approval; the move to the out-for-repair warehouse as the pass goes out (move_stock, cost_of_removing);
record_return good -> a shelf, damaged -> quarantine or written off under a reason (StockAdjustment raised_by
"gate pass"); close_lost / reopen with GatePassLoss; cancel_return moving goods back out or voiding the write-off.
Added this session: reopen refused once an asset on the lost pass has been disposed of (the reverse skipping
its forward path's state), with a test; batch and shelf on the screen's line adder.

Numbers: calc_w1-inv/o730_gate.py (avg 100.20; 6 out 601.20; 2 good back 200.40; 1 to QC 100.20; 1 written off
100.20; good return cancelled 200.40; 4 closed lost 400.80; reopened, scrap back to 100.20).

Failed without the fix: the move as it goes out replaced by a no-op ->
test_out_back_lost_and_found_each_with_its_reverse "Tuples differ: (Decimal('20.0000'), Decimal('2004.00')) !=
(Decimal('14'), Decimal('1402.80'))"; test_the_out_for_repair_shelf_is_moved_only_by_its_passes "ValidationError
not raised".

Driven through the API (tests_gate_out_for_repair): Stores Manager approves, Security Guard lets it leave, guard
records good back and damaged to quarantine, guard refused a write-off ("somebody who may write stock off"),
Stores Manager writes one off; guard cancels a return; guard refused close-lost (403); Stores Manager closes lost,
reopens, guard records the rest back. Asset pass: closed lost, asset disposed, reopen refused 400.

Gates: apps.inventory apps.web apps.assets apps.core 2,174 tests OK (fastsettings, --parallel 1);
audit_invariants no findings; makemigrations --check clean; tsc, vitest 96 green.

## O731: transfer received short, closed short

Commit c66377aa (O731; row deleted). Migration inventory 0057 (StockTransfer.status choices, StockTransferShortClose).

Taken from the predecessor's draft: close_short (writes what is still in transit off the transit warehouse in a
StockAdjustment raised_by "stock transfer", at cost_of_removing, kept as StockTransferShortClose), reopen_short
(voids it through the transfer), cancel refused while closed short. Added this session: the model's export and
migration, serializer (short_closes; a closed-short line reads nothing still to arrive), API close-short /
reopen-short (inventory.add_stockadjustment), the screen's Receive part (a box per line still to arrive), Close
short, Reopen, and the Closed short panel; tests.

Numbers: calc_w1-inv/o731_short.py (12 despatched 1,202.40; 9 received 901.80; 3 written off 300.60; company
stock 1,703.40; reopened and received, 2,004.00).

Failed without the fix: the write-off's post() removed -> test_short_closed_with_the_loss_posted_and_reopened
"Decimal('0.00') != Decimal('-300.60')".

Driven through the API (tests_transfer_closed_short): Warehouse Staff despatches and receives 9 of 12; is refused
close-short (403) and reopen (403); Stores Manager is refused without a note, closes short; receive refused once
closed; cancel refused ("reopen it before cancelling"); void of the write-off outside the transfer refused;
reopened, staff receives the rest. A reason that only writes on is refused.

Gates: apps.inventory apps.web apps.planning 1,556 tests OK; audit no findings; makemigrations --check clean;
tsc, vitest 96 green.

## Returnable packaging ledger (depth:)

Commit 7b26d12f. Migration inventory 0058 (PackagingType, PackagingMovement). apps/inventory/packaging.py,
packaging_api.py; screens PackagingTypes/Form, PackagingMovements/Form, PackagingBalances.

Built: packaging types with an optional deposit a unit; movements in four ways (ours sent, ours back, theirs
received, theirs sent back), numbered PKG-, never edited or deleted; each increase keeps its deposit rate, each
decrease refunds the earliest standing units' deposits first (replayed) and keeps what it refunded; balance per
party and packaging replayed from the standing movements (API packaging-movements/balances, screen "Packaging
with parties"). Refusals: more back than held (either side), a day to come, a day before the side's last
movement (so the replay order is the order things happened), a rate on a decrease, an inactive packaging, a
type deleted once used.

Reverse: cancel with a reason (inventory.change_packagingmovement, Stores Manager only); an increase is refused
while a later decrease on its side stands, or where it would leave less than nothing; a decrease cancelled
puts back what it took and its refund. cancel_for_document() is the reverse hook of record_for_document().

Numbers: calc_w1-inv/packaging.py (40 at 250 = 10,000; 10 at 300 = 3,000; 45 back refund 11,500; 5 held, 1,500
standing; return cancelled: 50, 13,000; supplier's 100 bags in, 60 back, 40 held).

Failed without the check: over-return refusal removed -> "201 != 400" (pallets), "ValidationError not raised"
(jumbo bags), and the refusal subtest "201 != 400".

Driven through the API (tests_packaging): Warehouse Staff refused creating a type (403); Stores Manager creates
it at 250, staff sends 40 and 10 (after the rate went to 300), staff's 51 back refused, 45 back accepted with a
refund of -11,500.00; a back-dated return refused; PATCH 405 and DELETE refused; staff refused cancel (403);
Stores Manager refused cancelling the first send while the return stands, cancels the return, then the send.
Sales Rep refused the balances (403); staff reads them (200).

Hooks NOT made (files not this builder's; inventory may not import sales or purchasing). For the owners of:
- apps/sales Delivery.post (and its reversal/return): after the stock moves, inside the same transaction,
  `record_for_document(delivery.customer_party, delivery.number, [(packaging, qty), ...], "sent")`; a customer
  return `"back"`; on voiding the delivery `cancel_for_document(delivery.number, reason)`. A delivery line or
  header needs somewhere to say which packaging went with it (e.g. a DeliveryPackaging line model in sales,
  pointing at inventory.PackagingType: the dependent side holds the pointer).
- apps/purchasing GoodsReceipt.post: `record_for_document(vendor_party, receipt.number, rows, "received")`; a
  return to vendor `"returned"`; receipt reversal `cancel_for_document(receipt.number, reason)`.
- Billing the deposit: no money is posted by the ledger. A deposit charged on the invoice (sales) or paid on a
  bill (purchasing) to a deposit liability/asset account, refunded on a credit/debit note, is the trading
  modules' and the accounts builder's. deposit_amount on each movement is the figure to bill.

Gates: apps.inventory apps.web apps.core 1,997 tests OK; audit no findings (after taking out a cancelled_by user
link: who cancelled is the edit log's, as in adjustments); makemigrations --check clean; tsc, vitest 96 green.

## ABC/XYZ classification feeding the cycle count (depth:)

Commit c86a3095. Migration inventory 0059 (ClassificationRun, ItemClassification, StockCount.cycle_items).
apps/inventory/classification.py, classification_api.py; screens Classifications, ClassificationForm (with
Start a cycle count), CycleCountDue; CountForm says when a sheet is a cycle count and offers "not counted = nil".

Built: a run over a period, worked out as made and kept with its inputs (shares 80/95, limits 0.5/1.0, intervals
30/90/180 days, Z halved); consumption = net issue movements booked in the period at cost (transfers and
adjustments excluded); ABC by the running share before each item; XYZ by population sd / mean of monthly
quantities; apply() puts it in force, withdraw() is its reverse (the earlier applied run is in force again);
never edited or deleted. due_for_count() per warehouse (never counted, or last posted count older than the
interval); start_cycle_count() raises a draft StockCount with cycle_items, which posts only once each is counted
(the O732 rule, shared through StockCount.must_count_all(), not copied). Reverse of a raised count: delete the
draft; due is worked out, so the items are due again.

Numbers: calc_w1-inv/abc_xyz.py (raffia 30,000 A X cv 0; master batch 15,000 A Y 0.8165; thread 2,000 B Y 0.7071;
bearings 1,000 C Z 1.4142; oil none C Z; total 48,000; running 62.5, 93.75, 97.9167, 100; intervals 30, 30, 90,
90, 90). An oil write-off in the period is not consumption (oil stays 0).

Failed without the rule: a cycle count posting like any partial sheet ->
test_the_cycle_count_counts_what_its_class_says_is_due "200 != 400".

Driven through the API (tests_classification): Warehouse Staff refused a run (403) and apply (403); Stores
Manager runs, reads the money; staff reads the run without consumption_value/share/total_value; PATCH 405, DELETE
refused; three bad periods/shares refused in words; due refused with no run in force; staff reads due (all five,
intervals as above), starts an A cycle count (2 items), reads the sheet's uncounted list, adds raffia; Stores
Manager refused post ("not on this sheet"), staff adds master batch, Stores Manager posts; due drops the two;
30 days on raffia is due again; a B count raised and deleted, thread is due again; a second run applied, its
withdrawal refused without a reason, withdrawn, the first in force again; re-applying a withdrawn run refused.

Gates: apps.inventory apps.web apps.core 1,999 tests OK; audit no findings; makemigrations --check clean; tsc,
vitest 96 green.

## O730 follow-up: clearing damaged goods out of quarantine; a 500 on an emptied shelf

Commit f45c9275 (O730, the row already deleted in d16e1553). Migration inventory 0060 (GatePassReturn.cleared_to,
cleared_movement).

Found while finishing O730: damaged goods sent back to a quarantine bay had no exit but a write-off (a transfer
refuses quarantine as a source; acceptance belongs to goods receipts). Built clear_from_quarantine (store's head,
once, to a shelf, default the one they left) with API gate-passes/{id}/clear/ and a "Came back" panel with Clear
to its shelf; cancel_return now takes goods from where they are (the shelf they were cleared to included).
Also found: every "only N at ..." refusal on the pass formatted Item.on_hand_at with normalize(), and on_hand_at
answers a bare int 0 for an empty shelf, so the refusal was a 500. Fixed in gate.py with _shown().

Failed without: cancel_return reading from the bay -> "500 != 200"; old formatting -> "500 != 400"
(test_a_return_whose_goods_were_used_since_is_refused_in_words).

Gates: apps.inventory apps.web apps.assets 1,356 tests OK; audit no findings; makemigrations --check clean; tsc,
vitest 96 green.

## Commits (tip f45c9275, on d5f9b1e4 + part 1)

- d16e1553 O730 (row deleted)
- c66377aa O731 (row deleted)
- 7b26d12f depth: returnable packaging ledger
- c86a3095 depth: ABC/XYZ classification and cycle counts
- f45c9275 O730 follow-up: clearing out of quarantine; the emptied-shelf 500

## Not done / left

- Sales and purchasing hooks for packaging (listed above under "Hooks NOT made"): nothing records packaging
  from a delivery or a receipt automatically yet; movements are recorded on the Packaging movements screen, naming
  the document. A delivery/receipt line saying which packaging went with it belongs in sales/purchasing.
- Packaging deposit money: not posted to the books (see above).
- Browser: none of the new screens was driven in a browser on the demo plant (no npm run build + Playwright on
  this shared machine), and load_demo has no out-for-repair warehouse, packaging or classification run, so the
  demo plant shows none of them. No PDF: the gate pass paper was not regenerated to show the shelf it left.
- The cancel of a gate-pass return is not offered on the screen (it needs a reason; row actions take no input);
  API only, as before.
- --tag migration: see the end of this file for its result.
- No race() test on PostgreSQL (forbidden this round) for close_short, packaging movements (locked on the
  packaging type row) or clear_from_quarantine.

## Defects seen and not fixed

1. inventory/gate.py GatePass._write_off and transfers.py close_short (kind: rule). A write-off raised by a pass
   or a transfer is raised_by, so StockAdjustment.follows_its_source() exempts it from the company's approval
   limit (stock_adjustment_approval_above). Scenario: limit 50,000; a pass of 4 motors worth 3,20,000 closed as
   lost by anybody holding approve_gatepass posts 3,20,000 to shrinkage with no over-limit approval; a transfer
   closed short likewise by anybody with add_stockadjustment.
2. inventory/models.py:581 Item.on_hand_at (kind: rule). `total or 0` answers an int 0 when the shelf is empty
   (Decimal 0 is falsy), so any caller that formats it (normalize()) fails with a 500; gate.py is fixed locally,
   other callers not audited. Lot.on_hand_at (tracking.py:88) answers Decimal("0") correctly.
3. inventory/transfers.py StockTransfer.receive (kind: rule; mistake 1). Its docstring says `quantities` is "in
   the line's unit", but the figure goes to move() and is compared with quantity_outstanding() in stocking units.
   A line of 2 cases of 12 receiving "1" receives 1 each, not 1 case.
4. inventory/gate_api.py gate pass lines (kind: rule). The Security Guard, who writes passes, holds neither
   view_lot nor view_storagebin, so on the screen cannot name the batch or shelf a returnable pass's stock comes
   off; approval refuses it, and the Stores Manager has to add those lines.
5. inventory/classification.py consumption (kind: rule). Consumption is every ISSUE movement, which includes a
   return to a vendor if purchasing writes it as an issue: a rejected lot of 5,00,000 sent back would make its
   item A. Telling a return to vendor from use needs a mark on the movement that purchasing would write.
6. inventory/packaging.py (kind: race). Movements are serialised on the packaging type's row: two clerks
   recording pallets for different customers at once wait for each other; correct, but plant-wide for one type.

## --tag migration lane (inventory, default settings, --parallel 1)

Run once after the last migration (0056 to 0060 all present): `manage.py test apps.inventory --tag migration
--parallel 1`, 12 tests, cut by its own 7,000 s timeout (exit=124, the time limit, not a result) after 4 passed
and none failed. Each test migrates the whole schema back and forth and took 15 to 30 minutes on this shared
machine. The remaining 8 must run in the gate's mig lane. The new migrations are AddField (nullable or with a
default that keeps what existing rows mean: is_out_for_repair False, status choices widened), CreateModel and a
new M2M table; none copies or rewrites data. Output: /home/user/work/calc_w1-inv/mig_lane.out.
