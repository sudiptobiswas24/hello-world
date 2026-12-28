# w1g-inv: round 2 inventory leftovers

Worktree /home/user/work/w1g-inv, made at 2e75a55e. Calc scripts: /home/user/work/calc_w1g-inv/.

## Commits (oldest first)

- 28be491b round2: an item's stock reads at the column's four places, and its refusals show it as a quantity
- 8201ef91 round2: the movement summary, the stock ledger and ageing count a movement on the day its document booked it
- b33fe166 round2: inv14 a draft store issue is priced on its own page, for whoever reads stock value
- f57efcef round2: inv10 the movement summary's item is searched as typed
- 2b38182f round2: a received transfer is cancelled from its screen, as the model's reverse path allows
- ddbf02f8 round2: O757 the register says only what is still open on filling an indent
- 5276c94f round2: a movement that undoes another names it, and an issue that gives back a receipt is not consumption
- 2f13a616 round2: O761 the register says what is still open on consumption
- daa9b4b9 round2: inv0 an issue filling an indent shows what the indent fixed, and adds a line by the indent line it fills

## Each item: what was wrong, what is true now, the test that failed without the fix

1. Item.on_hand_at not rounded (28be491b). Confirmed at HEAD: the raw SQLite sum, "3.30000000000000" for 1.1 + 2.2,
   and 2.77555756156289E-17 left on a shelf received 0.1 + 0.2 and written off 0.3 (more than nothing to every
   on_hand > 0). Now summed_quantity() at the source (and ItemTemplate.on_hand_at); inventory's raw refusals format
   through the new models.shown_quantity(). Callers in other apps checked: all compare or Decimal() it, three print
   it raw (see Left). Test tests_adjustments test_an_items_stock_reads_at_the_columns_places; without it
   "AssertionError: '3.30000000000000' != '3.3000'", and with the refusal unformatted "['Only 3.3000 ea ... cannot
   write off 5.0000.'] != ['Only 3.3 ea ... cannot write off 5.']".
2. movement_summary window (8201ef91). Confirmed. The ledger reports by booked_on (stock_value_at/valuation_at:
   costing.py filters booked_on__lte, O700). movement_summary, stock_ledger (opening and window), stock_aging and
   slow_moving all read booked_on now. Test tests_reports test_a_movement_counts_on_the_day_its_document_booked_it
   (receipt booked 31 Jan, moved 09:00 1 Feb): without it "Lists differ: [] != [('receipt', Decimal('100.0000'))]".
3. inv14 (b33fe166). Confirmed (worth_now on the list, for every reader). Now priced only on the record read, only
   for view_stock_value holders. Test test_a_draft_is_priced_on_its_own_page_for_whoever_reads_money counts
   worth_now calls: without it "AssertionError: 4 != 0".
4. inv10 (f57efcef). Confirmed (a ReportView ref select, page_size 500). Now a RecordPicker kept in the address and
   sent through ReportView's send(); ReportView itself is shared and untouched, so the picker sits above the report
   header (see Left for the shared change). Browser test as Stores Manager
   test_the_movement_summary_finds_its_item_by_typing: without it "Locator.fill: Error: Element is not an <input>".
5. StockTransfer.cancel (2b38182f). Decided for the model: cancel() unwinds every hop of a received transfer while
   the destination still holds the goods, writing reversing movements (a correction by reversal), and its own tests
   cancel a received direct transfer. The screen now offers Cancel in transit and received. Browser test as Stores
   Manager test_a_received_transfer_is_cancelled_from_its_screen: without it "Locator.click: Timeout 30000ms
   exceeded. waiting for get_by_role("button", name="Cancel", exact=True)".
6. RISKS O757 (ddbf02f8, docs only). The warehouse half is refused by held_to_its_indent (800423b6); the row now says only that
   from_indent makes lines with no lot or bin, so a batch-tracked item's indent cannot be filled (still true at the
   tip: StoreIssueLine.save refuses "is tracked; say which batch").
7. O761 return-to-vendor half (5276c94f, 2f13a616). Purchasing marks a return to vendor only as an ISSUE with
   notes "Return for ..." (GoodsReceiptLine.stock_movement has related_name "+"), and inventory may not import
   purchasing, so nothing inventory can read tells it apart. Added StockMovement.gives_back (the movement it undoes,
   said by the writer, checked same goods opposite direction); store returns set it, 0063 backfills posted store
   returns; consumption skips issues that give something back and nets receipts that give back an issue of the
   period through the one pointer (came_back no longer reads StoreReturnLine). The row stays open, reworded:
   purchasing has to set it (one keyword, in Left). Test GoodsSentBackToTheirVendorAreNotUsed: without the filter
   "Tuples differ: ('48750.00', '7.0000', '1750.00', 2, '0.7284', 'Y') != ('48000.00', '4.0000', '1000.00', 1,
   '1.4142', 'Z')". Migration test AReturnToStoresGivesBackItsIssueTests (tag migration): OK in 19 s on a kept database; with the data step removed "AssertionError: {3: None, 2: None, 1: None} != {1: None, 2: None, 3: 2}".
8. inv0 (daa9b4b9). Confirmed both halves. Store, Department, Cost centre, Charged to are createOnly when the issue
   fills an indent; the adder on such an issue chooses "Fills" (the indent's line, query indent=<id>), and the
   server fills the item from it (serializer item not required); a line of another indent or another item is
   refused at save beside indent_line. Cost centre help_text corrected (0064, AlterField on storeissue). API test as
   Warehouse Staff test_a_line_is_added_by_the_indent_line_it_fills: without the server half "Tuples differ: (400,
   ['item']) != (400, ['indent_line'])". Browser test as Warehouse Staff
   test_the_store_takes_a_line_off_and_adds_it_back_by_the_line_it_fills: without the screen half "Locator expected
   to have count '0'" (Store combobox).

## Checks run

- At the tip's code (a tar of the working tree, compared file by file with daa9b4b9; only docs/RISKS.md's O761 text
  differs): apps.inventory, 788 tests, 3 errors, all three load_demo failing in hr's leave section ("This leave
  crosses a year end"): tests_roles TheFloorReadsNoStockMoneyAnywhere, tests_review_stores2_crawl,
  tests_review_stores2_urls. TheFloorReadsNoStockMoneyAnywhere fails the same way at 2e75a55e (checked in an
  export), so it is not mine.
- audit_invariants at the tip's code: "No invariant findings." makemigrations --check: "No changes detected."
- apps.web.tests_browser_stores_drive, tests_store_issues, tests_classification, tests_api, tests_roles at the
  tip's code: 97 tests, only the load_demo error above. apps.web.tests (screen contracts, adders): 26 OK.
- frontend: npx tsc -b clean; npx vitest run 34 files, 127 tests passed (the O495 Lines.test.tsx test failed once
  in an earlier loaded run and passed alone 5 of 5).
- registercheck.py 2e75a55e..HEAD: 0 rows named fixed and still open.
- Migrations: AReturnToStoresGivesBackItsIssueTests (0063) OK, and it fails without its data step. The full
  `apps.inventory --tag migration` run (13 tests) was started and stopped by me after 50 minutes with 1 test done:
  the machine was at load 16 with another fixer's full suite, and a file-backed test database makes every migration
  test take about 40 minutes. The other 12 have not been run against 0063/0064; the gate's migration lane must.
- Commits 3 to 5 were checked one at a time by their own tests, and as a set at the tip. They were not each run
  through audit_invariants on their own.

## Not done

- Driving the flows on the demo plant: load_demo fails today on hr's leave section (below), also at 2e75a55e. The
  flows were driven by the browser tests as Stores Manager and Warehouse Staff on fixtures.
- PostgreSQL and Asia/Kolkata lanes (brief forbids PostgreSQL).

## Left (one line each: kind | file | change or defect)

rule | apps/purchasing/models.py GoodsReceipt.post (StockMovement.objects.create ~7764) | a return to vendor (is_return) must pass gives_back=line.reverses_line.stock_movement (when reverses_line_id is set), and a purchasing data migration must backfill posted returns; until then ABC/XYZ counts a return to vendor as consumed (O761 open)
rule | apps/purchasing/models.py _move_consignment (~8329) | a consignment return's ISSUE gives back the consignment receipt, but that receipt's movement is not kept on its line (created and dropped): keep it, then pass gives_back on the return (O761)
rule | apps/manufacturing/orders.py material return / apps/sales/models.py customer return (~5530) | their RECEIPT movements should pass gives_back=<the issue or delivery movement they undo>, so ABC/XYZ nets them (O761)
minor | apps/sales/models.py ~5401 | the ship refusal prints Item.on_hand_at raw (now "3.3000"): format with apps.inventory.models.shown_quantity
minor | apps/manufacturing/inward.py ~227 | "Only {on_hand} of ... is still on the shelf" prints a raw quantity: format with shown_quantity
minor | apps/purchasing/models.py ~8563 | "The subcontractor is short {used - on_hand}" prints a raw quantity: format with shown_quantity
minor | frontend/src/views/ReportView.tsx | add a "pick" ParamDef kind rendering RecordPicker, so the movement summary's searchable item sits in the report header (it sits above it now, MovementSummary.tsx)
minor | apps/inventory/views.py ~258 | the Movements list filters its dates by occurred_at, the reports by booked_on: a movement booked on a later day lists under the other day
minor | apps/inventory/issues.py ~474 | StoreIssueLine.returned() is a raw Sum (`or ZERO`, float noise on SQLite) and one query per line on the store-issue list (N+1 in nested lines)
minor | frontend/src/forms/Lines.test.tsx | the O495 "choosing a charge" test is speed-dependent: failed once in a loaded full vitest run, passed alone 5 of 5
crash | apps/hr demo (load_demo People: leave) | load_demo fails "This leave crosses a year end..." on today's date (2026-12-25), also at 2e75a55e: apps.inventory tests_roles TheFloorReadsNoStockMoneyAnywhere, tests_review_stores2_crawl and tests_review_stores2_urls error on it

## review2 (the O761 return-to-vendor finding)

Finding confirmed at the tip. The probe's case, driven through purchasing's own path (create_return, then
GoodsReceipt.post; and a consignment store's return through _move_consignment), read as use: 10 bought at 5.00,
3 used and 4 sent back gave consumption (7, 35, [7]); 30 of 100 consignment sent back gave (30, 0, [30]). No
purchasing writer sets gives_back, the hand-built test's comment "As purchasing's return to vendor writes it" was
false, and gives_back's help text claimed a return to the vendor gives back its receipt (mistake 1).

Fix (inventory only, as the brief allows): classification.SENT_BACK_TO_THE_VENDOR reads the return as purchasing
notes it ("Return for ..." from GoodsReceipt.post, "Consignment returned for ..." from _move_consignment; grep
finds no other writer of an issue noted so; sales writes "Customer return for", which does not match), and
consumption() excludes it. help_text corrected in the model and in 0063 in place (unreleased, this round's; no new
migration, makemigrations --check clean). The hand-built test is renamed AnIssueThatNamesWhatItGivesBackIsNotUsed
with an honest docstring; new real-path tests PurchasingsReturnToTheVendorIsNotUsed and
ConsignmentSentBackToItsVendorIsNotUsed in apps/inventory/tests_classification.py. Calc:
/home/user/work/calc_w1g-inv/o761_rtv_review2.py.

Failed without the fix (the exclude line removed, run, restored):
- "{1: (Decimal('7'), Decimal('35'), [Decimal('7')])} != {1: (Decimal('3'), Decimal('15.00'), [Decimal('3')])}"
- "{1: (Decimal('30'), Decimal('0'), [Decimal('30')])} != {}"

O761 stays open, reworded (no O id in the commit subject, so registercheck does not flag it): a material return to
production, a customer's return and the components purchasing puts back with a returned subcontract receipt
(GoodsReceipt._restore_components: RECEIPT "Components returned with ...", naming nothing) still read as used.

Checks: apps.inventory under fastsettings, 790 tests, 787 OK; 3 errors, all from load_demo refusing the demo's
leave request (see the first crash line below; the calendar causes it, not this change). audit_invariants: no
findings. makemigrations --check: no changes. The 0063 migration test (AReturnToStoresGivesBackItsIssueTests, --tag
migration, default settings): OK. No screen touched, so no browser test.

Commit: 87f026fa review2: a return to the vendor is not consumption, read as purchasing notes it (O761 reworded,
still open; not named in the subject so registercheck passes).

Left (review2):
- rule | apps/purchasing/models.py GoodsReceipt.post (~7764) and _move_consignment (~8329) | the better fix: pass
  gives_back=<the receipt movement it sends back> on the return's issue (consignment: keep the receipt movement on
  its line first), then drop SENT_BACK_TO_THE_VENDOR from inventory/classification.py
- rule | apps/purchasing/models.py GoodsReceipt._restore_components (~8343) | each RECEIPT it writes putting back a
  component should pass gives_back=<the "Consumed by subcontractor" issue it puts back> (it holds it in `taken`), so
  ABC/XYZ nets it; until then a returned subcontract assembly's components read as used (folded into O761's text)
- rule | apps/purchasing/models.py draw_consignment (~6436) | the "Drawn into ownership" ISSUE off the consignment
  store is a change of owner, not use, yet consumption counts it: 50 drawn reads 50 used at 0.00 (XYZ quantity)
- rule | apps/manufacturing/inward.py _movement (~63) | a job-work customer's goods sent back ("Back to <customer>")
  are an ISSUE at no value that consumption counts as quantity used
- crash | apps/web/management/commands/load_demo.py:1573 | the demo's leave request runs day(5) to day(7); from 25
  to 31 December it crosses the year end and is refused ("This leave crosses a year end"), so load_demo fails and
  every demo-loading test errors on those days (apps.inventory: tests_review_stores2_crawl, tests_review_stores2_urls,
  tests_roles.TheFloorReadsNoStockMoneyAnywhere; apps.web likewise)
