# w3-trade, part 1: L20 export papers, and O853

Worktree /home/user/work/w3-trade, made at ce0df551. Calc folder /home/user/work/calc_w3-trade. Scenario table:
calc_w3-trade/l20_scenarios.py, parts A (the claim at posting), C (the refund claim), P (the packing list), B (the
browser export in EUR), FEMA dates and the 6A row. Every expected number in the tests below is read from its printout.

## Built

### The shipping bill on an export invoice, and GSTR-1 table 6A

- `apps/sales/exports.py` `ShippingBill` (one per invoice; one bill may cover several invoices at the same date):
  number of 3 to 7 digits, date, six-character port code, stored upper-case.
  - Refused: on a draft, a credit note, an invoice that is not an export of goods, a date before the invoice's, a
    date that has not come, a malformed number or port, the same number at the same port at another date.
  - Edit and delete path: typed again freely until something reads it. Once a GSTR-1 is recorded filed for the
    invoice's month it is refused ("amended in table 9A of a later GSTR-1"), and while a refund claim that is not
    void stands on it. Deleting goes through the same check.
- `apps/gst/returns.py`, table 6A lines only:
  - each `exp` entry carries its shipping bill;
  - an export of goods with none recorded gets a warning;
  - the GSTN JSON gives `sbpcode`, `sbnum` and `sbdt` once a bill is recorded, and leaves them out until then.

### IGST on an export made on payment of it

The IGST is taken off the buyer and claimed back.

- **At posting.** `ExportIgst` with `claim_as_it_posts`, asked by `Invoice.post()`.
  - With the sales settings' new `export_igst_refund_account` named, the invoice's IGST moves off the buyer the
    day it posts: Dr IGST refund receivable / Cr receivable, at the base the invoice booked.
  - The buyer then owes the price alone, in its currency. `amount_due`, `still_owed` and the customer statement
    read it through `_off_the_buyer()`.
- **Posted before the account was named.** `claim_back()` moves the IGST later; it is offered on the screen as
  "Claim IGST back".
  - Refused when the buyer has already paid the IGST.
  - Correction date: `correction_date()`.
- **Reverse path.** A credit note gives its share back first (`give_back_on_the_note`, a `takes_back`): Dr
  receivable / Cr IGST refund receivable, capped at what still stands claimed. So a note never refunds the buyer
  IGST they never paid.

### Export proceeds to realisation

- **eBRC.** `ExportRealisation`: the bank's eBRC number and date, kept on the `InvoicePayment` allocation that
  applied the money. That allocation's own path books the exchange difference: it is the existing settlement path,
  so nothing new posts FX.
- **Realising.** `realise()` applies a receipt and records the eBRC in one step. An eBRC can also be recorded
  against money applied earlier.
  - Withdrawn: the allocation it made goes with it, and its difference is reversed by that path. An allocation it
    was recorded against stays.
  - Refused: a returned receipt, an eBRC dated before the money was applied, an eBRC number used twice (checked
    upper-cased).
- **FEMA period.** `RealisationPeriod`, dated data:
  - nine months from the date of export;
  - FEMA 23(R)/2015-RB regulation 9(1), in force from 12 January 2016;
  - loaded by data migration 0112;
  - marked unconfirmed until the accountant confirms it.
  - The period runs from the shipping bill's date, else the invoice's. A month without the day gives that month's
    last day: 31 May runs to 28 February.
- **Overdue list.** `proceeds()` and `GET /api/sales/export-proceeds/?as_of=&show=overdue|open&customer=`.
  - Overdue from the day after the period ends.
  - Scoped to the customers a rep carries.

### The IGST refund claim

- `IgstRefundClaim`: draft, then lodged, then void.
- `IgstRefundClaimLine`: one per shipping bill. It holds the IGST its invoice still has claimed back, net of credit
  notes.
  - Refused: an LUT export (no IGST), IGST still on the buyer's account, a bill already on another claim that is
    not void, any change once lodged.
- **Lodge.** Takes a number from `DocumentSequence`. An empty claim is refused.
- **Void.** Needs a reason, is refused while refunds booked against it stand, and is dated by `correction_date()`.
- **Refund received.** `receive()`: Dr bank / Cr IGST refund receivable, against a line.
  - Refused: more than is left on the line, an account that holds no money, a claim not lodged.
- **Reverse path.** `IgstRefundReceipt.reverse()` posts a reversing entry; a receipt is never edited.
- Each state change is `@serialised`, and lines and receipts take `lock_rows` on what they read.

### Packing list and certificate of origin

`apps/sales/exports_pdf.py`, both on the letterhead:

- Read from the deliveries the invoice's goods travelled under: `Delivery.invoice`, tied as the order drafts its
  invoice.
- A bale is a package, with its bags, nominal net kg and floor-scale gross kg. What was loaded loose is a package
  per delivery line.
- Truck weighings are printed where recorded.
- An invoice no posted delivery travelled under is refused in words.
- `GET /api/sales/export-invoices/{id}/packing_list/` and `/certificate_of_origin/`.

### API, roles, screens

- **Routes.** export-invoices (read-only list and detail with the figures), export-proceeds, export-igst (list,
  `claim`), shipping-bills, export-realisations (CRUD, `realise`), realisation-periods, igst-refund-claims (`lodge`,
  `void`), igst-refund-claim-lines, igst-refund-receipts (`receive`, `reverse`).
- **Roles** (setup_roles block at the end, my lines only):

  | Role | Can do |
  |---|---|
  | AR Manager | Records shipping bills and realisations, moves IGST, books and reverses refunds |
  | GST Officer | Makes, lodges and voids claims; reads the rest |
  | Controller | Reads all of it, books refunds, keeps the periods |
  | Sales Manager | Reads |

  A Sales Rep gets nothing new.
- **Screens** (frontend/src/modules/sales): Exports, ExportForm, IgstRefundClaims, IgstRefundClaimForm,
  ExportProceeds, RealisationPeriods, RealisationPeriodForm.
  - The refund account was added to SalesSettingsForm.
  - Registry entries are in the Invoicing, Reporting and Configuration groups. No new group, so no Hindi line.
- **Demo.** apps/web/demo_w3trade.py, called from load_demo by one line:
  - the IGST refund account, named in the sales settings;
  - the FEMA period;
  - shipping bills 4471203 and 4519877 on the two C-GULF exports;
  - an eBRC on the first one's receipt.
  - The demo's exports go under the LUT, so its refund-claim screen starts empty.

### O853: one list of freight terms

- `FreightTerms` in apps/accounting/trade_terms.py has PAID.
- sales/freight.py's `SalesFreightTerms` copy is gone, and sales uses the one list.
- purchasing migration 0109 alters the choices on purchaseorder and vendorprofile. It is state only: no column
  changes.
- The buy side offers "paid" on screen (tradeTerms.ts).
- Purchasing never branches on the terms (checked), so a purchase on "paid" only prints.

## How to use it

1. **Settings.** Name the IGST refund receivable in Sales settings. Until then an export on payment of IGST posts
   with the IGST on the buyer, and Claim IGST back moves it later.
2. **Shipping bill** (AR Manager). Open the invoice under Invoicing > Export invoices, then Record the shipping bill
   once customs give it. Realise by follows the bill's date.
3. **Money from abroad** (AR Manager). On the export, click Realise and pick the receipt. Give the amount in the
   invoice's currency, the day applied, and the eBRC number and date. The exchange difference is booked as on any
   receipt. Withdraw it with the row's remove button.
4. **Overdue list.** Reporting > Export proceeds, Show: Past the FEMA period, as on any day.
5. **Refund claim** (GST Officer). Open Invoicing > IGST refund claims and click New. Add a shipping bill for each
   one claimed, then Lodge. The AR Manager books each refund under Refund received, and reverses one booked wrong.
   The officer voids a claim once no refund stands on it.
6. **Papers.** On the export, Packing list and Certificate of origin open the PDFs.

## Commits

Both are on a detached HEAD in /home/user/work/w3-trade, not pushed.

- `c969597e` w3: one list of freight terms, paid included, for both sides (O853). It also removes the O853 row from
  docs/RISKS.md.
- `593c4894` w3: export papers: shipping bill and GSTR-1 6A, packing list, certificate of origin, proceeds to
  realisation, IGST refund claim (L20). It also strikes L20 in docs/RISKS.md.
- `scripts/gate/registercheck.py ce0df551 HEAD`: 0 rows named fixed and still open.

## Tests

Every run was `PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1`.

- **apps/sales/tests_exports.py.** 36 tests (35 run; the migration test is tagged and was not run, as the brief
  allows). They fail without L20: the module and its routes did not exist. What they cover:
  - the claim at posting, and moving it later;
  - the statement footing to what the buyer owes;
  - credit notes giving the IGST back;
  - the shipping bill's refusals, edit and delete;
  - table 6A and its JSON;
  - realisation with gain, loss and withdrawal;
  - the FEMA dates and the overdue list;
  - the refund claim from lodging to receipt, reversal and void;
  - the API as the AR Manager, GST Officer and Sales Rep;
  - the packing list from a loose delivery and from a bale (the manufacturing bale fixture: 1,000 bags, 110.000 kg
    net, 111.400 kg gross).
- **O853: apps/purchasing/tests_vendor_profile.py `test_one_list_of_freight_terms_on_both_sides`.**
  - It fails without O853: 'paid' was not a valid choice on a vendor profile, so the API answered 400.
  - The O853 commit was proved alone in a scratch worktree at ce0df551 with only its change. The tree hash of what
    was committed matched what was tested. Results there:
    - tests_freight, tests_price_variation and tests_vendor_profile: 55 tests OK;
    - makemigrations --check clean, tsc clean, vitest 170 OK;
    - audit_invariants clean but for the 5 stale exemptions already on the base.
- **Whole touched apps.**
  - apps.sales: 1451 OK.
  - apps.gst, apps.core.tests_roles, apps.web.tests and apps.web.tests_load_demo: 624, all OK but one, which was
    fixed. `EveryCollectionIsKeptOnAScreenTests` read my `packing_list` route as a collection, because its name ended
    "-list". It is now named "packing"; the path is unchanged. The fix was re-run: OK.
- **Browser: apps/web/tests_browser_exports.py.** 3 tests, with the build first. Each is driven as the role that
  does the work, with the figures checked:
  - the AR Manager records the shipping bill, realises the EUR receipt (gain 68.50, still owed 0.00) and withdraws
    it (1,370.00 owed again); a rep sees neither adder nor panel;
  - the overdue list on 15 and 14 June 2027; a rep is not offered it;
  - the GST Officer claims 295.92 and lodges; the AR Manager is not offered Lodge, books the refund and reverses it;
    the officer voids; a rep is not offered the claims.

  All green, and green again at `GATE_BROWSER_SLOWDOWN=4`. The first slowed run failed: two report choices made
  before the first was drawn kept only the last (ReportView's `set` reads the last render's search params). The test
  now waits for what each choice draws.
- **Other browser tests touched by the registry and roles.** 35 of 36 pass:
  - the sales and accounts sweep (every role opens every screen it is offered, all roles);
  - `test_every_screen_of_a_module_is_reachable_from_its_bar`;
  - the accounts every-role test;
  - tests_browser_purchasing (14);
  - tests_browser_sales: 19 of 20.

  The one that fails is `test_a_shipment_the_shelf_cannot_cover_is_refused_in_words_and_stays_a_draft`, and it is
  speed-dependent on the base too. Under load it failed twice and passed once on this tree. At
  `GATE_BROWSER_SLOWDOWN=4` it failed 2 of 2 here, and 1 of 2 on ce0df551 in a scratch worktree with its own build.
  Its `take_order` fills "Item to add" straight after `wait_for_url` to the new order (see the defects below). It
  is not in my files.

  The planning and payroll sweeps were not finished. Under the shared machine's load the second sweep alone ran
  past 40 minutes. They walk the same screens for the same roles over other fixtures.
- **Other checks.**
  - frontend: `npm run build`, `npx tsc -b`, and `npx vitest run` (170 OK).
  - screenkeys: 0 refused, unread or stale.
  - makemigrations --check: no changes.
  - audit_invariants (sales, gst, purchasing): only the 5 pre-existing stale exemptions.

## What is left

### Statutory questions for the tax adviser

- **The FEMA period.** `RealisationPeriod` holds only the nine months of FEMA 23(R)/2015-RB regulation 9(1), loaded
  unconfirmed. Two questions:
  - Should the RBI's extended periods (such as the 15 months allowed for a past window) be loaded as rows?
  - Does "date of export" mean the shipping bill's date (taken here), the let-export order or the bill of lading?
- **A credit note after a claim is lodged.** It lowers what the invoice has claimed back. The lodged line shows
  that ("Claimed back now") beside the IGST it claimed, and keeps the claimed figure. Must the plant tell customs,
  or repay the refund?
- **A supplementary debit note to an export, on payment of IGST.** No shipping bill covers it. It is not claimed
  under rule 96 here. Is it refunded by RFD-01?
- **SEZ supplies with payment of IGST.** These are refunded by RFD-01, not by the shipping bill. They are not
  covered: the claim takes only shipping bills.

### Changes outside my files (for their owners)

- **core:** `apps/core/models.py` Company should gain
  `iec = models.CharField(max_length=10, blank=True, help_text="Importer-Exporter Code (DGFT).")`. The packing list
  and the certificate of origin would then print it; they print no IEC today.
- **w3-gst:** the e-invoice's `ExpDtls` should carry `ShipBNo`, `ShipBDt` and `Port` from `invoice.shipping_bill`
  (sales.exports.ShippingBill, OneToOne, related_name "shipping_bill") where it is recorded before the IRN.
- **gst screens:** GstReturns.tsx could show table 6A's shipping bill per export. The warning for one not recorded
  is already in the return's warnings.

### Defects seen, not fixed

- **minor | apps/sales/exports.py papers()** | Realised and still owed are as they stand now, because amount_due
  takes no day; only the days overdue are counted to `as_of`. An overdue list as on a past day shows today's money.
  The docstring now says so.
- **minor | apps/core/management/commands/audit_invariants.py** | Five stale exemptions in
  WRITES_AROUND_THE_MIXIN_ON_PURPOSE, present on ce0df551 with or without this work:
  - core.PartyViewSet.perform_create
  - core.UserViewSet.perform_destroy
  - manufacturing.BomChangeOrderViewSet.create
  - manufacturing.CostSheetViewSet.create
  - manufacturing.TestCertificateViewSet.create
- **minor | apps/core/management/commands/audit_invariants.py** | `--app web` crashes with KeyError 'web' in
  uncalled_helpers (`sources[label]`).
- **minor | frontend/src/views/ReportView.tsx** | `set()` reads the search params of the last render, so two choices
  made before a redraw keep only the last. No person is that quick, but a browser test must wait for each choice
  to be drawn.
- **minor | apps/web/tests_browser_sales.py take_order** | It fills "Item to add" straight after
  `wait_for_url(/sales/orders/\d+$)`, while the new-order screen may still be drawn. The option or the Add line
  button is then never found. At GATE_BROWSER_SLOWDOWN=4 it fails 1 of 2 on ce0df551 as well. The fix: wait for
  something only the saved order draws (its number in the heading) before filling.
- **minor | demo** | The demo's exports go under the LUT, so the IGST refund claim screen opens empty on the demo
  plant.
