# w2-plat: corrections after review (report)

Worktree /home/user/work/w2-plat, from eeecd716. Five commits, tip ae865f4a. No push.
Calc folder: /home/user/work/calc_w2-plat/review/ (scenarios.py, the patches, the logs named below).

| Commit | Finding | Subject |
|---|---|---|
| e74a96a5 | F1 | a stock adjustment's approval stage weighs what it moves, and asks nothing of a count, a standard's change or a posted adjustment |
| 859dae35 | F3 (core half) | an approval stage with no amount is asked only of a document that needs approval, as its help text says |
| 8948e791 | F2 | a confirmed order changed into a stage it was not approved under is refused, as a change past its policy is |
| fe894c61 | F4 | a rule does what whoever sets it up may, tells only a role that reads what it is about, and its runs show their reader only what they may read |
| ae865f4a | F5 | a rule's notification or follow-up opens the record's own screen, found by its kind in the registry |
| none | F6 | confirmed; the fix is in apps/sales/documents.py, sales' file: exact change below, tried and reverted |
| none | F3 (sales half) | confirmed; the fix is in apps/sales/models.py, sales' file: exact change below, tried and reverted |

All six findings were right. None was wrong.

## The numbers (calc_w2-plat/review/scenarios.py)

- Stock: 100 W at 5.00, company limit 200.00. Write-off 40 = 200.00 (at the limit, alone); 50 = 250.00 (the
  limit's); 80 = 400.00 (limit and a stage from 300.00). Count 100 -> 70 = 150.00. Standard 5 -> 9 on 100 = 400.00.
- Orders: A 25,000 x 12.00 = 3,00,000.00; B 50,000 x 12.00 = 6,00,000.00; A at 20% off = 2,40,000.00; A raised to
  50,000 = 6,00,000.00; A cut to 20,000 = 2,40,000.00; B cut to 45,000 = 5,40,000.00.
- Purchase order 4,000 x 1 = 4,000.00 raised to 6,000.00 against a stage from 5,000.00.

## F1: stages on stock adjustments

Confirmed by the probe (P2, P3, P7 all FAIL before) and by the new tests.

Root cause, two parts: `ApprovableMixin.approval_amount()` looked only for `total_in_base`, which a stock
adjustment lacks, so every stage was asked whatever its amount; and the stage lines were added after
`ApprovedAboveALimit.approval_reasons()` had already returned nothing for a posted adjustment or one that
`follows_its_source()`.

Fix (apps/core/approvals.py, approval_stages.py; inventory untouched): `approval_amount()` weighs
`total_in_base()` or else `worth_now()` (what posting would book at cost, the figure the company limit weighs);
new hooks `follows_its_source()` (default False; the inventory documents already override it) and
`asks_its_stages()` (not posted, not following its source), which `stages_for()` asks first.

Tests: apps.core.tests_approval_stages.StagesOnStockAdjustments, six. Without the fix five fail:
`AssertionError: Lists differ: ['Stage 1, Big write-offs (Stage approvers[39 chars]al.'] != []` (P2),
`AssertionError: 2 != 1` (250.00 is the limit's alone), PolicyRefusal raised in count.post() (P3) and in
set_standard_cost (P7), and the posted adjustment's reasons.

## F3: quotation acceptance and the stage with no amount

Confirmed (probe P9 FAIL: no order made by either path).

Two defects:
1. A stage with no from_amount was asked of every document, against its help text ("Empty: of every one that
   needs approval"). I made the code follow the help text, not the other way round: a stage from an amount brings
   a document of that much into approval; a stage with no amount is asked of a document that needs approval
   anyway (its own policy, or a stage from an amount), where its conditions hold. "Every document" can still be
   set up, as a stage from 0.00, so both meanings can be expressed. Under the old reading the narrower one
   could not be. `ApprovableMixin.own_approval_reasons()` is the policy alone; the wrapper passes it to the
   stages so it is worked out once. The Approval stages screen's help says so (registry.ts).
   Tests: S7 rewritten as four (A breaching nothing needs no approval; A at 20% off awaits stage 1; a stage from
   0.00 is asked of A; a Sales Rep's acceptance of a 3,00,000.00 quotation is confirmed). Without the fix:
   `AssertionError: Lists differ: ['Stage 1, Sales head (Sales Manager): awaits approval.'] != []` and PolicyRefusal
   on accept. S3 and the withdrawal test used "every order" without saying so; they now set stage 1 from 0.00.
   The browser test's reverse (stage 2 switched off) now confirms a new 6,00,000.00 order from its screen with no
   approval (`approved_at` None), where it used to read stage 1 as awaiting.
2. An order needing two stages can never come from a quotation: `Quotation._convert_to_order` approves as one
   person and confirms in the same step, and the refusal rolls the acceptance back. That is apps/sales/models.py,
   not this area's file. Exact change (in 'left'): tried in this worktree, probe P9 then PASS ("order 1
   status=draft" after a Sales Manager's acceptance), and apps.sales approval, lifecycle and documents tests
   (330) green with it. Then reverted:

```diff
--- a/apps/sales/models.py  (Quotation._convert_to_order)
         if approve_as is not None and order.requires_approval():
             order.approve(by=approve_as, note="Approved on quotation acceptance")
-        order.confirm()
+        # Approved in stages (apps/core/approval_stages.py), one acceptance gives at most one stage: an order still
+        # awaiting one is left a draft beside the accepted quotation, for the next stage's role to approve and then
+        # confirm. Confirming it here refused, and took the acceptance with it.
+        from apps.core.approval_stages import awaiting
+
+        if not awaiting(order):
+            order.confirm()
```
   With it sales should add a test: stages 1 (Sales Manager) and 2 (AR Manager from 5,00,000.00), a quotation of
   50,000 x 12.00 = 6,00,000.00 accepted with approve_as=Sales Manager gives a draft order with stage 1 approved,
   the quotation accepted; the AR Manager approves stage 2 and the order then confirms. The quotation screen
   should say the order awaits approval rather than that it is confirmed.

## F2: a confirmed order growing past a stage

Confirmed (probe P1d FAIL: 6,00,000.00 accepted, approval kept, no stage-2 approval). Also P1c: a confirmed,
approved order read "Stage 1 ... awaits approval", because confirming changes the number and status, which
the stage approval's fingerprint covers.

Fix (apps/core/approvals.py, approval_stages.py), one shared path for sales and purchase orders:
`ChangesWithinItsApproval.__init_subclass__` wraps each document's `policy_figures()` to add, under "stages",
the stages applying as it stands. It does this only where some stage applies, so figures of kinds with no stage,
and figures already kept, are unchanged. `refuse_going_past_the_policy()` now adds
`stages_come_under(before)`: it refuses a stage that applies after the change but applied to neither the document
before it nor any approval of it still standing (`given_stages`). A cut stands, and so does an order confirmed
before the stage existed. `standing()` counts every stage approval not withdrawn once the document is approved,
because withdrawing the approval withdraws them.

Tests: AConfirmedOrderChangedTests (P1c; P1d raised to 6,00,000.00 refused with "Stage 2, Credit (AR Manager)
(from 5,00,000.00 USD) is asked of it now, and has not approved it."; a 30,000 line added refused; a cut to
2,40,000.00 stands; B confirmed before stage 2 cut to 5,40,000.00 stands) and APurchaseOrderChangedTests (4,000.00
raised to 6,000.00, refused). Without the fix four fail: `AssertionError: PolicyRefusal not raised` (three) and
`['Stage 1, Sales head (Sales Manager) (from 0.00 USD): awaits approval.'] != [... approved by sm.']`.

## F4: who may set up a rule

Confirmed (probe P5 FAIL: 201; the lead got Imran as owner; the rule runs named the lead while
/api/sales/leads/ answered 403).

Fix: `rules.refused_for_its_people()` runs on every save from `check()`. It refuses each of these beside its
box: a maker (the login saving the rule) who may not read the kind; a set-a-field rule whose maker may not
change the kind; a notify rule whose role may not read the kind. A rule saved with nobody named, by a command,
counts as a superuser's. RuleRunViewSet lists only runs on kinds the reader may read. The demo's exhibition-lead
rule is now made by the administrator, because Anita (Controller) reads no leads and the old setup would now be
refused.

Tests: WhoMaySetUpARuleTests (four). Without the fix: `AssertionError: 201 != 400` for the three setups, and
`[{'id': 1, 'rule': 1, 'rule_name': 'Exhibi...}] != []` for the runs. The existing rule tests had every rule set
up by a Controller who could not read or change what it watched. They encoded the defect, and now use a login
holding Controller, Sales Manager and AR Manager. The rules browser test (Controller, invoices, AR Manager) passes
unchanged.

## F5: the record link

Confirmed (probe P4 FAIL: '/sales/sales-orders/1').

Fix: the server links a record by its kind, `/open/<app.model>/<id>` (rules._record_link). The application's new
route `open/:model/:id` (frontend/src/app/App.tsx) redirects to `recordUrl()` (registry.ts): the page of the first
screen whose permission is `<app>.view_<model>` and that has a detail page, offered before hidden; otherwise not
found. The registry is still the only list of screens, and no table is copied to the server. The reviewer's probe
P4 still compares the stored link with '/sales/orders/1' and will read FAIL. The stored link is now
'/open/sales.salesorder/1', which the application opens at /sales/orders/1 (registry.test.ts).

Tests: WhereARuleLinksTests (an order's notification, a lead's follow-up). Without the fix:
`'/sales/sales-orders/1' != '/open/sales.salesorder/1'`. src/app/registry.test.ts covers orders, purchase orders,
adjustments, invoices and leads, plus no page and a bad id. RulesInTheBrowserTests now has the AR Manager click
the notification in the bell; it lands on /app/sales/invoices/<id> with the invoice number in the heading.

## F6: the logo on a reprinted tax invoice

Confirmed (probe P6b FAIL: drew logo 2 on a reprint of an invoice issued under logo 1). The fix is all in
apps/sales/documents.py, which is sales' file. I tried it here: probe P6a and P6b PASS, and 330 sales and logo
tests stayed green. Then I reverted it. Exact change (in 'left'):

```diff
--- a/apps/sales/documents.py
 from apps.core.documents import (
-    bold, contacts, counted, lines, money, printed_footer, registered_gstin, render_document, rupees_in_words,
+    CURRENT, bold, contacts, counted, lines, money, printed_footer, registered_gstin, render_document, rupees_in_words,
 )
@@ issued_particulars(), the "supplier" dict
             "contacts": contacts(company),
+            # And the head's logo (None: issued without one), so a reprint draws the one it was issued with.
+            "logo": company.logo_id,
         },
@@ render_invoice_pdf()
         letterhead_text=_letterhead_text(printed["supplier"]),
+        # Kept before the logo was kept: the logo as it stands, as such an invoice always printed.
+        logo=printed["supplier"]["logo"] if "logo" in printed["supplier"] else CURRENT,
         party_text=_party_text(printed["recipient"]),
```
The regression test to add with it is the probe's P6. Upload logo A, post an invoice and render it (draws A).
Upload logo B and render the same posted invoice again: it must draw A. Invoices posted before the change have no
"logo" key and keep printing the current logo, as they always did.

## What was run (each commit)

- F1: apps.core + apps.inventory in full, 1693 tests OK (24m55s); audit_invariants clean; makemigrations --check clean.
- F3: apps.core.tests_approval_stages, apps.core.tests_rules, apps.sales.tests_approvals,
  apps.inventory.tests_adjustment_approval (112 OK); ApprovalStagesInTheBrowserTests and apps.web.tests_load_demo
  (58 OK, browser tests ran, none skipped); tsc and vitest (40 files, 165 tests) on the committed frontend; audit
  and makemigrations clean.
- F2: stages, sales approvals and clause approvals, purchasing tiers, budgets and lifecycle, the stages browser test
  (170 OK); audit and makemigrations clean.
- F4: apps.core.tests_rules, RulesInTheBrowserTests, apps.web.tests_load_demo (73 OK); audit and makemigrations clean.
- F5: apps.core.tests_rules and RulesInTheBrowserTests (19 OK) after a fresh build; tsc, vitest (41 files, 167
  tests); audit and makemigrations clean.
- Tip: apps.core in full plus the approval modules of inventory, sales and purchasing: see the end of this report.
- Not run: the whole of apps.web (its browser suite is long; only the two touched browser classes and the demo
  tests ran), PostgreSQL, the migration-tagged tests (no migration was added).

## Defects seen and not fixed

- rule | apps/web/checks.py (tell) | the reviewer's probe P8, not in my findings: the same morning's checks run twice
  (a retry, or by hand) send "Invoices overdue: 4" again after the first was read: 2 notifications under
  check:overdue for one morning.
- rule | apps/core/rules.py | a rule keeps acting after its maker loses the rights it was checked against at setup
  (a Sales Manager made into a Clerk): the rights are asked when the rule is saved, not when it runs.
- minor | apps/core/rules_api.py RuleViewSet | the rule list shows every rule, including the condition values
  of rules on kinds the reader cannot read (for example "customer is 12").
- rule | apps/core/approvals.py ChangesWithinItsApproval | only changes that reach refuse_going_past_the_policy (line
  edits, adds, deletes, taxes) are asked the stages. A confirmed order's header change that moves its base-currency
  total (its date, so its rate) is not asked here, as it is not asked the policy either. Not checked further.
- minor | apps/sales/models.py Quotation._convert_to_order | until the F3 sales change lands, an order needing two
  stages cannot come from a quotation by any path.

## The tip, and the reviewer's probe on it

- Tip ae865f4a: apps.core in full with apps.inventory.tests_adjustment_approval, apps.sales.tests_approvals and
  apps.purchasing.tests_approval_tiers: 1011 tests OK (16 skipped), 17m24s.
- probe_w2plat on the tip: P2a/b/c, P3, P3b, P5 and P7 PASS. Still FAIL:
  - P6b and P9: their fixes are in sales' files (the changes above).
  - P4: by design. The stored link is now /open/sales.salesorder/1, which the application opens at
    /sales/orders/1.
  - P8: not one of my findings.
  - P1 now errors at `order.approve()` with "breaches no policy". This is the F3 change: its stage 1 has no amount,
    so it is not asked of a 3,00,000.00 order that breaches nothing. The same scenario with stage 1 from 0.00 is in
    AConfirmedOrderChangedTests and passes.
