# w1-inv-fix: Stores builder, corrections after review

Worktree /home/user/work/w1-inv, from f45c9275. Calc: /home/user/work/calc_w1-inv-fix/review_findings.py.

## Finding 1 (transfers.py:364, gate.py:746): raised write-offs skipped the approval limit — CONFIRMED, fixed

Confirmed by reading: `StockAdjustment.follows_its_source()` returned True for any `raised_by`, so
`approval_reasons()` was [] for the transfer's short close, the pass's loss and the damaged-return write-off.
Reproduced: with the limit at 100, close-short of 3 at 100.20 (300.60) posted at once (test below got 200, not 202).

What is true now:
- `losses_raised()` (adjustments.py) names the documents whose raised adjustment is a loss (stock transfer, gate
  pass); `follows_its_source()` no longer exempts them. Spare issue and bale packing (consumption) still follow
  their source.
- `raise_write_off()` (adjustments.py), shared by both modules: builds the write-off as a draft (created_by = who
  asked, so they cannot approve it); within the limit, posts it; above it, returns it unposted. The source keeps it
  in a new nullable `write_off_waiting` FK (StockTransfer, GatePass; migration 0061, SET_NULL). The Controller
  approves the draft through /stock-adjustments/{id}/approve/; closing again posts it. A draft no longer saying
  what is outstanding (warehouse, reason, item/lot/quantity) is deleted and a fresh one raised (needs approval again).
- Withdrawal (reverse of the request): deleting the draft; anything received on the transfer; anything returned on
  the pass or a return cancelled; cancelling the transfer. Each drops the waiting draft.
- `StockAdjustment.post(through=...)`: an adjustment a document raised posts only through it (as void already did);
  otherwise the approved draft could be posted on the adjustments screen while the transfer stayed in transit, and
  the close would write it off again. The two manufacturing raisers (maintenance.py:787, packing.py:91) now pass
  `through=`.
- Damaged goods written off as they come back: above the limit refused (PolicyRefusal) with "send it to a
  quarantine warehouse, and write it off there by a stock adjustment" — a return is recorded as the goods come in
  and does not wait; quarantine plus a plain adjustment already carries the approval.
- `close_lost` and `reopen` now need `add_stockadjustment` as well as `approve_gatepass`.
- API: close-short and close-lost answer 202 with `write_off_waiting` set when waiting; the transfer and gate pass
  screens say "Waiting: the write-off needs approval..." instead of "Closed".

Tests (fail without the fix, `follows_its_source` reverted):
- tests_transfer_closed_short.AShortCloseAboveTheLimitWaitsForApproval (3 tests): `AssertionError: 200 != 202`
- tests_gate_out_for_repair.AGatePassLossAboveTheLimitWaitsForApproval (3 tests): `AssertionError: 200 != 202`
  and, for the damaged return, `AssertionError: 200 != 400`.

## Finding 2 (packaging.py:233): a decrease cancelled under a later one — CONFIRMED, fixed

Reproduced as the reviewer worked it: sent 10@5, 10@8, back 10 (refund 50), back 5 (refund 40); the first back
could be cancelled while the second stood, whose refund was replayed with the first taking the cheap units.
Fix: no movement is cancelled while a later *decrease* on its side stands (for an increase as before; for a
decrease now too). Narrower than the reviewer's "any later movement": a later increase records no figure that
depends on an earlier movement, so it does not block. Test
tests_packaging.ADecreaseIsNotCancelledUnderALaterOne: without the fix `AssertionError: 200 != 400`; with it, the
reverses in order leave 20 held, deposit 130.00, and the 20 back refund 130.00 exactly.

## Finding 3 (issues.py:321): an issue with no indent was a write-off with no right and no approval — CONFIRMED, fixed

Reproduced: Warehouse Staff drafted an issue with no indent to 6200 Stock shrinkage and posted it (200).
What is true now:
- `StoreIssue.post(by)`: with no indent, posted only by somebody holding `inventory.add_stockadjustment`
  (Warehouse Staff fill approved indents; the Stores Manager may issue at the counter without one).
- StoreIssue is `ApprovedAboveALimit` (migration 0062: approved_by/at/note): with no indent, above
  `Company.stock_adjustment_approval_above`, refused until somebody with `approve_stockadjustment` who did not
  write it approves; an approved indent is its approval (`follows_its_source`). Worth is `StoreIssueLine.taking()`,
  the same costing post() books. A header change (warehouse, expense account, cost centre, indent) or a line added,
  changed or deleted withdraws the approval.
- API: /store-issues/{id}/approve/ (permission approve_stockadjustment), `approval` on the record; the issue screen
  shows the approval and offers Approve. setup_roles: Controller reads store issues and their lines (one line added).
- I did not refuse particular expense accounts (e.g. shrinkage): adjustment reasons are also used for consumption
  (the maintenance spares reason), so "an account a reason books to" would refuse real consumption. The right and
  the limit close the hole the finding describes.
Tests: tests_store_issues.AnIssueWithNoIndentIsHeldAsAWriteOffIs (3 tests, as Warehouse Staff, Stores Manager,
Controller through the API).

## Commits (on f45c9275, not pushed)
- 8d6953e4 review: O731/O730 a write-off a transfer or gate pass raises is held to the approval limit
- a406959b review: returnable packaging: no movement is cancelled while a later decrease on its side stands
- 15a2a664 review: O735 a store issue with no indent is held as a write-off is
No register row touched (O730/O731/O735 are not open rows; registercheck unaffected).

## Checks run before committing
- apps.inventory + apps.manufacturing (fastsettings, --parallel 1): 2821 tests, one error —
  tests_adjustment_approval.WhatFollowsItsSource posted a "spare issue" adjustment directly, which the new
  post(through=) rule refuses. The test encoded the old rule; changed to post through its raiser, and a test added
  that a loss raiser is asked the limit. That file rerun: OK.
- apps.core + apps.web: 1243 tests OK (211 skipped: browser tests, no fresh build / chromium in this run).
- audit_invariants: no findings (it caught a shelf read before its lock in raise_write_off and a removal costing
  outside post() in the issue's worth; both fixed before commit). makemigrations --check: no changes.
- frontend: tsc -b clean; vitest 96/96.
- Migrations 0061 (StockTransfer/GatePass.write_off_waiting) and 0062 (StoreIssue approved_by/at/note): read,
  every operation names the intended model. apps.inventory --tag migration (default settings, --parallel 1): stopped
  by the two-hour background limit after 7 of 12 tests, all passed, no failure printed; the remaining 5 not run.

## Not done / left
- The last 5 of apps.inventory's 12 migration-tagged tests (time limit; about 15 minutes each here).
- Browser drive on the demo plant (Done means used) not done: close short / close lost waiting for approval and the
  issue's Approve were driven through the API as Stores Manager, Warehouse Staff and Controller only.
- The waiting draft is visible on the adjustments list as an ordinary draft; nothing on the adjustment screen says
  which transfer or pass it belongs to beyond its memo ("Short on TRF-..." / "Lost on RGP-...").

## Defects seen, not fixed
- None new beyond the findings.
