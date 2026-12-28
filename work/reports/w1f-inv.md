# w1f-inv: the stores findings of the 24 December drive

Worktree /home/user/work/w1f-inv, from 42e00fe8. Calc folder /home/user/work/calc_w1f-inv.

## Commits (subject: ids)

Tip cfb82798, 11 commits on 42e00fe8 (not pushed).

| Commit | Closes |
|---|---|
| 510209a7 drive: inv0 an issue filling an indent is held to what the indent approved | inv0 |
| d45bc278 drive: inv1 O754 nobody approves their own indent | inv1, O754 (row deleted) |
| c7986c23 drive: inv8 an over-return of a store issue is refused in plain words | inv8 |
| 2825911e drive: inv14 a draft store issue reads what posting it would take | inv14 |
| 4e9bca12 drive: inv3 a returnable gate pass's challan carries what the stock left at | inv3 |
| d859d2cb drive: inv2 inv16 inv7 the stores screens offer only what can succeed | inv2, inv16, inv7 |
| 12c6f456 drive: inv9 O758 a batch's stock reads at four places, an empty shelf a Decimal | inv9, O758 (row deleted) |
| 70bdad8f drive: inv4 ABC/XYZ consumption is net of what came back to stores | inv4 (O761 half: row kept, see below) |
| cedb7e80 drive: inv10 the movement summary adds no kilogrammes to nos | inv10 |
| cf7e15a1 drive: inv11 a posted count does not read "Frozen since" | inv11 |
| cfb82798 drive: inv15 a return to stores leads back to the returns | inv15 |

## Each fix and the test that failed without it

- inv0 (apps/inventory/issues.py: StoreIssue.held_to_its_indent, StoreIssueLine.answers_to_the_indent). Asked at
  save (beside the field) and again at post against the indent as it then stands. Tests
  tests_store_issues.AnIssueFillingAnIndentIsHeldToWhatItApproved, as Warehouse Staff via the API. Without:
  `AssertionError: 200 != 400` (PATCH expense_account), `201 != 400` (THREAD-PE line), `ValidationError not raised`
  (indent withdrawn, recharged, approved again; old draft posted).
- inv0 also: an issue filling an indent takes the indent's cost centre, blank included, not the department's
  (else a department given a centre since the approval refuses its own fill). Test
  test_an_indent_with_no_centre_is_filled_with_none; without: `ValidationError: {'cost_centre': ['IND-2026-00002
  approved none as its cost centre; ...']}`.
- inv1/O754 (Indent.raised_by + check_not_raised_by in approve). Tests NobodyApprovesTheirOwnIndent, as Line
  Managers. Without: `AssertionError: 200 != 400` for the raiser and for the person it asks for.
- inv8: refusal reworded; test_refusals and test_returns_one_at_a_time_foot_to_the_issue pin both sentences.
- inv14: StoreIssueSerializer.get_total_value gives worth_now() on a draft; the screen says "... if posted now".
  Without: `AssertionError: '0.00' != '1000.00'`.
- inv3: value_for_the_challan reads away_movement too. Test test_the_challan_carries_what_the_goods_left_at
  (601.20 on the line and in the PDF text). Without: `AssertionError: None != Decimal('601.20')`.
- inv2/inv16/inv7: WarehouseForm "Out for repair" box; GatePassForm "Leaves from" asks ?shelves=true
  (Warehouse.shelves(), the set receiving_to_stock() already named; WarehouseViewSet.extra_params); TransferForm
  Cancel only in transit. Browser test apps/web/tests_browser_stores_drive.py (Security Guard, Stores Manager).
  Without the screen fixes: `waiting for get_by_label("Out for repair")`, `Locator expected to have count '0'`
  (Cancel on a draft; the quarantine option in Leaves from).
- inv9/O758: summed_quantity() (apps/inventory/models.py) quantizes Lot.on_hand_at and the lot list's page sum;
  Item.on_hand_at answers Decimal("0"), not int 0; availability.py and the batch-movement refusal format the
  quantity they print; LotForm shows On hand as a quantity. Test test_a_batchs_stock_reads_at_the_columns_places.
  Without: `'30.7281000000000' != '30.7281'`; `0 is not an instance of <class 'decimal.Decimal'>`.
- inv4: classification.consumption() nets came_back(), the receipts posted returns to stores wrote. Test
  ConsumptionIsNetOfWhatCameBackToStores (calc inv4.py: 6 / 1,500.00, total 48,500.00). Without:
  `'48750.00' != '48500.00'`.
- inv10: movement_summary rows by kind and stocking unit; the view passes warehouse and item; the screen offers
  both. Test test_kilogrammes_are_not_added_to_nos. Without: `KeyError: 'unit'`.
- inv11: countFreeze.ts; vitest countFreeze.test.ts. With the old words: `Expected: "Since 24 Dec 2026, 16:59"
  Received: "24 Dec 2026, 16:59"`.
- inv15: StoreReturnForm back/backLabel; vitest StoreReturnForm.test.tsx. Without: `Unable to find role="link" and
  name /Returns to stores/`.

## Not done

- O761, the return-to-vendor half (row kept open). Read what purchasing writes: a return to vendor is a
  GoodsReceipt with is_return whose posting books MovementType.ISSUE (apps/purchasing/models.py, the posting loop
  at ~7675 `movement_type = MovementType.ISSUE if is_return else ...` and the create at ~7764, notes "Return for
  <PO> (<GRN>)"; consignment returns at ~8331), pointed at by GoodsReceiptLine.stock_movement. Inventory may not
  read purchasing, and the ledger row carries nothing that says it reverses a receipt, so ABC still counts goods
  sent back to a vendor as consumed. Likewise a material return to production (manufacturing) and a customer's
  return (sales/models.py ~5462) are RECEIPTs that should net consumption and cannot be seen. Change needed: a
  pointer on StockMovement written by the reversing document (e.g. `gives_back = FK(self)`: the movement it
  reverses), set by purchasing's return to vendor, manufacturing's material return and sales' customer return;
  consumption() then excludes issues that give back a receipt and nets receipts that give back an issue, and
  came_back() becomes that query. That spans purchasing, manufacturing and sales, which I do not own.
- inv2's toast names the field "Repair warehouse" (frontend/src/api/client.ts labelFor turns the key into words)
  while the screen says "Out for repair at". client.ts is not mine; a label map from the screen's own fields would
  fix every such toast.
- No audit_invariants check was added for the approve-then-change shape (inv0): it is a reverse/edit-path rule that
  no mechanical check sees; the fix holds both save and post to one method.

## Seen and not fixed

- frontend/src/forms/Lines.test.tsx, "the add row choosing a charge (O495)": both tests failed in a full
  `npx vitest run` while three Django runs loaded the machine, and pass alone (5/5). A test the machine's speed
  decides (timing), kind: flaky test. Not mine (src/forms).
- Item.on_hand_at is still unquantized (only the int 0 is fixed): on SQLite it can carry float noise as the lot did.
  Quantizing it changes the raw text of every refusal that prints it unformatted (adjustments.py:963,
  transfers.py:702 `Only {on_hand} ...`, and callers in other apps); those should format first. Kind: wording.
- apps/inventory/reports.py movement_summary windows by `occurred_at__date`, not booked_on: a movement booked on a
  day other than the one it was written (a late-posted receipt) lands in the wrong window. Kind: rule.
- StockTransfer.cancel accepts a received transfer, but the screen offers Cancel only in transit; whether a
  received transfer should be cancellable from the screen is undecided. Kind: question.

## Driven and generated

- Driven in the browser by the tests: the gate pass (guard writes, Stores Manager approves after opening an
  out-for-repair warehouse from the screen), a draft transfer as the Stores Manager.
- Generated: the returnable gate pass PDF in test (value 601.20 present). Not driven on the demo plant: the
  demo plant was not loaded in this worktree within the budget.

## Checks before committing

- `manage.py test apps.inventory apps.purchasing` (fastsettings, --exclude-tag migration, --parallel 1): Ran 2444,
  OK (4409 s). Run before the blank-centre line; tests_store_issues re-run after it: 17 OK, and at commit A's
  state: 14 OK.
- apps.quality, apps.planning, apps.manufacturing.tests_process_rolls/_rebatch/_recall_runs/_review_stores_probes,
  apps.sales.tests_proof_of_delivery, apps.web.tests, apps.web.tests_browser_stores, _gate, _stores_drive (built
  frontend, chromium): Ran 673, OK.
- audit_invariants: "No invariant findings." makemigrations --check: "No changes detected".
- frontend: `npx tsc -b` clean; `npx vitest run` 96 passed, 2 failed in src/forms/Lines.test.tsx under load (pass
  alone 5/5; not mine, see above). scripts/gate/registercheck.py 42e00fe8 HEAD: 0 rows named fixed and still open.
- Not run: the whole suite, PostgreSQL, Asia/Kolkata (the brief forbids the first two).

## Review round

### inv4 review (apps/inventory/classification.py): confirmed, fixed in 4e2f114b
- Confirmed with the reviewer's own scenario as a test. 10 BEARING went out on 20 Aug, before the Sep-Nov period, and all 10 came back on 5 Sep. The run read total 47,000.00 instead of 48,000.00, and BEARING -6 used, value held at 0.00, no variation.
- I found a second problem of the same kind and fixed it in the same commit. A return booked in a later month than its issue was counted in the month it came back, so that month could show a negative quantity. Example: 3 out in Sep and 1 back in Oct gave Sep 3 and Oct -1, a variation of 1.0801 (Z) where it should be 0.8165 (Y).
- Fix: came_back() now finds each return through its issue line's movement. It counts a return only when the issue it gives back was also booked in the period, and puts it in that issue's month. I chose this over the reviewer's other option, clamping the figure at zero: clamping would only hide the wrong netting. The return must still be booked inside the period itself, as before.
- Tests (ConsumptionIsNetOfWhatCameBackToStores):
  - test_a_return_of_an_issue_before_the_period_takes_nothing_off_it. Without the fix: "AssertionError: '47000.00' != '48000.00'".
  - test_a_return_nets_in_its_issues_month. Without the fix: "('6.0000', '1500.00', 2, '1.0801', 'Z') != ('6.0000', '1500.00', 2, '0.8165', 'Y')".
  - The original inv4 test still passes after its setup was moved into helpers.
- Numbers worked in /home/user/work/calc_w1f-inv/inv4_review.py.
- Checks: apps.inventory 782 tests OK (fastsettings, parallel 1), audit_invariants no findings, makemigrations --check no changes.
- Not driven in the browser, because the change is server-side only and the demo plant has no store returns or classification runs. A run over a period with such a return has not been seen on a screen.
- Not touched: the other half of O761 is still open as stated in 70bdad8f. Returns to vendor, material returns to production and customer returns are written by other modules.
