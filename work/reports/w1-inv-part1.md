# w1-inv part 1 (Stores builder): O735, O732, stores screens

Worktree /home/user/work/w1-inv, from d5f9b1e4. Calc: /home/user/work/calc_w1-inv.

## O735: store issue, internal indent, return

Commit ad2fc3d3 (O735, row deleted in it).

Built: apps/inventory/issues.py (Indent, IndentLine, StoreIssue, StoreIssueLine, StoreReturn, StoreReturnLine),
apps/inventory/issues_api.py, migration inventory 0054; purchasing: PurchaseRequisitionLine.indent_line
(migration purchasing 0103), passed_to_purchase(), requisition_from_indent(), POST
/api/purchasing/requisitions/from-indent/. Roles (setup_roles, own lines appended at the end): Production
Supervisor and Maintenance raise indents, Line Manager approves (inventory.approve_indent), Warehouse Staff and
Stores Manager issue and take back, Stores Manager passes the shortfall to a requisition (add_purchaserequisition).
Screens: stores/indents, stores/issues, stores/issue-returns (registry + groups "Operations").

Reverse paths built with it: approve <-> withdraw (only while nothing issued), close <-> reopen, cancel (only
while nothing issued); issue -> return (partial, never past issued less returned, at the issue's money);
requisition from indent -> the requisition's own cancel/reject frees the shortfall. A return made in error is
corrected by a fresh issue (no void of a return).

Numbers (calc_w1-inv/o735_issue.py): 10 L @101 + 20 L @102.50 = 30 L / 3,060.00; issue 7 L = 714.00 (Dr 6310 under
LOOM / Cr 1200); 10 L @150 in; return 3 L = 306.00 (today's average x3 would be 349.64); return last 4 L = 408.00;
shelf 40 L / 4,560.00, expense nil. Thirds: 10.00 issued, returned 3.33, 3.33, 3.34.

Failed without the fix: return priced at today's average instead of the issue's money ->
test_issue_and_returns_at_the_issues_cost: "(Decimal('36.0000'), Decimal('4195.64')) != (Decimal('36'),
Decimal('4152.00'))"; test_returns_one_at_a_time_foot_to_the_issue read [0.00, 0.00, 0.00].

Driven through the API (tests_store_issues.TheFlowThroughTheApiAsThePeopleWhoDoIt), as roles, not superuser:
Maintenance creates the indent (cost centre filled from the department) and a line; Maintenance and Warehouse Staff
refused approve (403); Line Manager approves; Warehouse Staff fills (draft issue of 7 of 10, the 7 on hand) and
posts; Warehouse Staff does not see posted_value (O331), Stores Manager reads 700.00; Warehouse Staff refused
from-indent (403), Stores Manager passes 3 to a requisition; Warehouse Staff returns 2: expense under LOOM 500.00;
the indent reads issued 5.0000, outstanding 5.0000; Maintenance refused posting an issue (403).

Gates for the commit: apps.inventory apps.purchasing apps.core apps.web (fastsettings, --parallel 1): 3,639 tests,
one failure (new screens in no navigation group) fixed in groups.ts and that test re-run green; audit_invariants
no findings (after listing StoreIssueLine.post / StoreReturnLine.post in SERIALISED_ELSEWHERE: each is called only
under its document's @serialised post); makemigrations --check clean; tsc -b and vitest (96) green.
Not done: the --tag migration lane. apps.inventory+apps.purchasing --tag migration (28 tests) ran over 20 minutes
on the shared machine without finishing one; a single test (CompanyWideSnapshotsDroppedTests) was cut by its
25-minute timeout. sqlmigrate of inventory 0054 and purchasing 0103 generates cleanly (CreateModel/AddField
nullable only). The gate's mig lane must run it.

## O732: whole-warehouse count sheet, uncounted list, freeze

Commit 38127b9d (O732, row deleted in it). Migration inventory 0055 (StockCount.whole_warehouse, frozen_at).

Built: stock_positions(), StockCount.sheet()/uncounted()/freeze()/release()/count_the_rest_as_nil(),
post(uncounted_as_nil=False); refuse_while_frozen() called from StockMovement.save for every new movement;
GET stock-counts/{id}/sheet/[?uncounted=true] (books' figure only to READS_THE_BOOKS, blind to counters),
POST freeze/ and release/ (inventory.change_stockcount), post takes uncounted_as_nil. CountForm: Whole warehouse
box, Frozen since, Freeze / Release, Not counted panel, the nil choice on Post.

Reverse / edit / delete paths: freeze <-> release; posting ends the hold; deleting the draft ends it; moving a
frozen count to another warehouse refused; a second freeze of the same warehouse refused.

Numbers (calc_w1-inv/o732_count.py): oil 30 @ avg 102 counted 28 -> 204.00; belts 4 @250 never counted, posted as
nil -> 1,000.00; shrinkage 1,204.00.

Failed without the fix: the uncounted refusal removed -> test_uncounted_refused_then_posted_as_found_nil:
"ValidationError not raised"; the freeze check removed -> test_freeze_post_and_release: "ValidationError not
raised"; the API test: "200 != 400".

Driven through the API (TheSheetThroughTheApi): Warehouse Staff creates a whole-warehouse count, is refused
freeze (403), reads the sheet blind (no quantity), adds oil 28; Stores Manager freezes, reads the uncounted list
(belt, thread) with the books' 4.0000, is refused post (400, "2 places ..."), posts with uncounted_as_nil: thread
0, oil 28 on hand.

Gates: apps.inventory apps.web 1,155 tests OK; audit_invariants no findings; makemigrations --check clean; tsc,
vitest green.

## Screens for the API-only reports

Commit 89bda13b (depth:). StockAgeing, MovementSummary, LotsExpiring, ConsignmentOnHand under Stores > Reporting,
registry permissions as the server checks. apps/inventory/tests_report_screens.py reads them as Stores Manager
(200 x4), Warehouse Staff (200, 403 movement summary, 200, 200), Sales Rep (403 on the ledger reports).
Gates: apps.web 414 OK, audit no findings, tsc, vitest 96 green.

## Not done / left

- Browser: not driven in a browser on the demo plant, and no browser test written for the new screens (no
  npm run build + Playwright run on this shared machine). Also no PDF/print of a count sheet or an issue slip:
  the sheet is an API list and a screen panel only.
- --tag migration lane not run to completion (see O735 above); 0055 is two AddFields with defaults that do not
  change existing rows' meaning (whole_warehouse False, frozen_at null).
- O732's StockMovement.save change reaches every app that moves stock; after it only apps.inventory and apps.web
  were run (the earlier O735 run covered purchasing and core before it). manufacturing, sales, purchasing should
  be run by the gate.
- No race() test on PostgreSQL (forbidden this round) for the freeze or for two issues against one indent.

## Defects seen and not fixed

1. inventory/issues.py Indent/StoreIssue `machine` (kind: rule). The machine is a free-text code: inventory may
   not depend on manufacturing (IMPORTS_FORBIDDEN), so it cannot point at manufacturing.Machine and nothing
   checks the code. Scenario: an issue for "LOOM-3" and another for "LOOM-03" are two machines to any reader.
   Fix shape: manufacturing registers a lookup with inventory (dependency inversion), or the link is held on the
   manufacturing side.
2. purchasing/models.py PurchaseRequisitionLine quantity (kind: rule). requisition_from_indent passes exactly the
   shortfall, but the draft's line can then be edited up: indent of 10, 7 issued, 3 passed, line edited to 30 ->
   passed_to_purchase reads 30 and 27 more than wanted is bought against the indent. Nothing caps a line with an
   indent_line at what was short.
3. inventory/issues.py Indent.approve (kind: rule). No segregation: a Line Manager who raised an indent may approve
   it (the Production Supervisor and Maintenance roles do not hold approve_indent, but a Line Manager holds both
   add and approve).
4. inventory/adjustments.py StockCount.freeze (kind: race). The freeze holds the positions of items that have
   moved in the warehouse; an item's first ever receipt there has no position to wait on and can land in the
   same instant as the freeze. Small window; the count's own stale check catches it only for items on the sheet.
5. inventory/views.py StockReportViewSet.action_permission_map "movements" (kind: rule, pre-existing). The movement
   summary carries quantities only, yet asks inventory.view_stock_value, so Warehouse Staff cannot read what moved
   in their own store.
6. inventory/issues.py StoreIssue.from_indent / post (kind: rule). An issue filling an indent may name a different
   warehouse from the indent's; it is not refused or said. Indent asks the general store, issue posted from the
   finished-goods store: the indent reads filled.
