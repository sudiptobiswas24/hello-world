# w2-sal, part 2 of 2: what was built, how to use it, tests, what is left

Worktree /home/user/work/w2-sal (made at a75aeb40; part 1 is a75aeb40..802b42e3, its report
w2-sal-part1.md). Calculations: /home/user/work/calc_w2-sal/part2_scenarios.py (the scenario table, refusals
first, every figure below worked there by plain Python).

## Commits (802b42e3..HEAD)

| Commit | Subject |
|---|---|
| 07821a54 | w2: freight terms that change money: paid freight billed on the invoice at the goods' tax, FOR, ex-works and to-pay refused a freight line |
| a5e80ae4 | w2: broker commission: a broker on the order, accrued as each invoice posts, taken back by its credit notes, billed with TDS under 194H |
| 25196406 | w2: tender register: EMD paid as a deposit and refunded, forfeited or undone, bids ranked, won or lost, a win making its order or rate contract |
| 9b2be8b3 | w2: sample orders, free or billed, their cost booked to samples as they ship; artwork versions approved by the customer before a printed bag is released |
| 4fac7cf9 | w2: L13 CRM basics: quotation templates, section and note lines on a quotation, a lead merged and the merge undone, planned calls and visits |
| e36fa209 | w2: the demo shows part 2: a tender ranked L2, a broker's scheme, a free sample drafted, an approved artwork, a quotation template and a plan on a lead |

Every commit ends "Gate: {GATE}" for the integrator. Nothing pushed.

## What was built and how to use it

### Freight terms that change money (apps/sales/freight.py)
- Terms on the order and the invoice: ex works, FOR destination, to pay, and new **paid** (the plant pays the
  transporter and bills the freight on the invoice). An invoice keeps its order's terms, or the customer's.
- Only paid terms bill freight. A freight line on ex-works, FOR or to-pay is refused in words; a paid invoice of
  goods with no freight line is refused too.
- Freight billed on the invoice is part of the supply's value (section 15 of the CGST Act): its line takes the
  principal goods line's taxes, not the charge's own, and is refused at posting if it carries others. Worked:
  goods 10,000.00 and freight 1,200.00 at 5%: 500.00 + 60.00 tax, invoice 11,760.00.
- Sales > Configuration > Sales settings (one record, the controller's) names the charge freight bills under.
- A delivery says who bears the transporter's bill: the plant on FOR and paid, nobody on ex works, the customer
  on to pay (`borne_by_the_plant()`).
- Reverse: a credit note on the freight line gives back the freight and its tax. Edit: an order's terms cannot
  move to terms that bill no freight while it carries a freight line, nor after it has shipped. An invoice
  cannot differ from its order's terms.

### Broker commission with TDS under 194H (apps/sales/brokers.py)
- A broker (a party paid as a vendor) goes on the order (Order screen, Broker), at a percent of the goods' value
  or an amount a unit, typed or taken from a scheme (Sales > Brokers > Broker schemes).
  - The terms are kept on the order: a scheme changed later moves nothing already agreed.
  - The terms are fixed once the order has invoiced.
  - Freight and other charges earn no commission.
- Accrued as each invoice posts: Dr brokerage / Cr brokerage accrued, the broker named (Sales > Brokers > Broker
  commission).
  - A credit note takes back its share by value on the running total, so the parts add to the whole (16.67,
    16.66, 16.67 of 50.00).
  - A note after the broker has billed nets against their next bill.
- Broker bills (Sales > Brokers > Broker bills, accounts): a bill takes everything accrued and unbilled up to its
  day.
  - Tax is deducted under 194H at the dated, confirmed rate in statutory/tds_rates.csv. The 194H rows were already
  there: 2%, 20,000 a year, from 1 April 2025 and 1 April 2026, loaded by setup_statutory.
  - Worked figures: nothing is deducted until the year passes 20,000. Bills of 12,000 then 10,000 give 440.00 on
    22,000, so the second bill owes 9,560.00. Without a PAN the rate is 20%.
  - Posting: Dr accrued / Cr broker payable / Cr TDS payable.
- Voided, never edited: reversed on a day correction_date allows. Refused once paid, or while a later bill of the
  year counted it.

### Tender register (apps/sales/tenders.py; Sales > Orders > Tenders)
- A tender holds the customer, their reference, the day bids are due, the EMD asked, and our bid lines while it is
  prepared.
- Once submitted it holds the other bids as opened, with their L ranks, and then the result.
- Won needs us at L1, or a reason. Lost always needs a reason.
- A win makes a draft order at the bid rates, or a rate contract (a price list for the customer over the window
  agreed).
  - Take back deletes the draft order, or the contract while nothing has been ordered on it.
  - Undo result is refused while something the tender made still stands.
- EMD (accounts, `sales.move_emd`): paid from a bank (Dr EMD deposits / Cr bank), then refunded into one, or
  forfeited (Dr EMD forfeited / Cr EMD deposits).
  - Each move is undone by reversal, latest first, at a correction_date.
  - The deposit accounts are named in Sales settings.
- Lines and bids answer to the tender (shared rule B). CLOSED_STATES are won and lost. A rep reads and writes only
  the customers they carry.

### Sample orders and artwork approval (apps/sales/samples.py, apps/sales/artwork.py)
- Order screen, "Sample": none, free or billed.
  - A free sample is never invoiced: create_invoice and Invoice.post refuse it. Its lines read as fully invoiced,
    so it leaves the to-bill lists, and the screen offers no Create invoice.
  - A billed sample invoices as any order.
  - The kind is fixed once a delivery or an invoice of the order has posted.
- As a sample's delivery posts, its cost moves from what the delivery debited to the samples account in Sales
  settings, kept on the delivery as `samples_entry`. A return books the reverse.
  - Worked: 50 at 4.00 gives Samples 200.00; 10 back takes 40.00 off.
- Artwork (Sales > Orders > Artwork): one printed bag's design for a customer, in numbered versions.
  - Each version is drawn, sent, and then approved or rejected by the customer (who, when, a note).
  - Only the latest version is decided, and a decision is withdrawn saying why.
  - A draft can be deleted. A sent version is neither edited nor deleted.
  - A new version waits until the latest is decided.
- `refuse_unapproved_artwork(item, customer)` refuses a bag whose active artwork's latest shown version is not
  approved. A draft version changes nothing, and a bag with no artwork passes.
  - Not yet called by manufacturing's release: the one line is under Left.
- Roles: a rep draws and records the answer. Planners, supervisors and quality read only.

### L13 CRM basics (apps/sales/quotation_templates.py, apps/sales/crm.py)
- **Sections and notes on a quotation.** On a draft quotation the "Sections and notes" panel adds a heading or a
  note before the priced line in a given place, and removes one.
  - Totals, tax and orders read the priced lines alone.
  - A revision copies the wording.
  - The PDF prints the wording in place, with headings in bold.
- **Quotation templates** (Sales > Configuration > Quotation templates, kept by the sales manager): rows of
  headings, notes and items with a quantity and, where the template fixes one, a price.
  - "Apply template" on a draft adds the rows after what it holds (API `POST
    /api/sales/quotations/<id>/apply_template/ {template}`).
  - Reverse: remove the lines or notes while the quotation is a draft.
  - Worked: 20,000 at 9.70 is 1,94,000.00.
- **Lead merge** (Lead screen, "Merge in a duplicate"; API `/api/sales/lead-merges/`): the duplicate closes as
  "Merged into another". The lead on screen takes the duplicate's calls and visits, and each contact detail it
  had none for.
  - "Undo the merge" (on the merged lead) asks why. It opens the duplicate again as it stood, gives back its
    activities, and returns each detail taken where the survivor still reads it.
  - Refused into itself, for a closed lead, or once the survivor has closed.
- **Activity plans** (Sales > Customers > Activity plans, kept by the sales manager): steps of a call, a visit and
  so on, each so many days after the start.
  - Lead screen "Plan calls and visits" makes one activity per step, due on its day. The rep's follow-ups due
    (the inbox count) counts them as each day comes.
  - "Withdraw a plan" removes those not yet done.
  - The Activities list has a "Planned" facet.
  - Worked: started 10 December, the steps fall due 11, 17 and 24 December.
- Mail-to-lead: not built. No inbound-mail hook exists (apps/core/mail.py only sends), and inbound mail is L6.
  L13 is therefore not struck in RISKS.md.

### Demo (apps/web/demo_sal.py, `load_part2`, called from the existing load())
Nothing in it moves money or stock, so every figure the earlier steps set stands:
- Narmada's tender for 1,00,000 fertiliser sacks, submitted: we are L2 at 9,72,000.00 against Gujarat Polysacks'
  9,60,000.00. Its 20,000.00 EMD waits to be paid.
- A broker scheme of 1.5% of the goods.
- A free sample of 200 fertiliser sacks for Narmada, drafted.
- The fertiliser sack's artwork for Narmada: v1 approved by their purchase head, v2 a draft.
- A quotation template for 50 kg cement sacks.
- A "New lead" plan started on Satpura Pulses.

## Tests
All runs used `PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1`. "Touched" means apps.sales, apps.web.tests and apps.core.tests_roles
together. Browser tests used a fresh `npm run build` and PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium.

| Commit | New tests | Touched apps | audit / migrations | tsc, vitest | Browser (apps/web/tests_browser_sal2.py) |
|---|---|---|---|---|---|
| 07821a54 freight | tests_freight 15 | 1,430 run, 2 failed (see below); both fixed and rerun before the commit | clean / clean | clean, 148 | 2 |
| a5e80ae4 brokers | tests_brokers 17 | 1,405 OK | clean / clean | clean, 148 | 3 |
| 25196406 tenders | tests_tenders 16 | 1,421 OK | clean / clean | clean, 148 | 4 |
| 9b2be8b3 samples, artwork | tests_samples, tests_artwork 19 | 1,440 OK | clean / clean | clean, 148 | 6 OK, and again at GATE_BROWSER_SLOWDOWN=4 |
| 4fac7cf9 L13 | tests_crm_l13 14 | 1,453 run, 1 failed (see below); fixed, then the CRM tests, apps.web.tests and tests_roles: 98 OK | clean / clean | clean, 148 | 7 OK at GATE_BROWSER_SLOWDOWN=4 |
| e36fa209 demo | none | apps.web.tests_load_demo 54 OK (five kinds of day) | not run (demo module only) | untouched | none |

The two runs that failed:
- Freight's touched-apps run had two failures: EveryScreenIsInOneGroupTests (the settings screen was not yet
  in groups.ts) and a tests_tcs audit test. Both were fixed and those tests rerun before the commit. The full
  runs at the next three commits, which carry the freight code, were green.
- L13's run caught a query per lead: the lead list read each lead's standing merge separately, and
  tests_crm_board counts the page's queries. The merge is now an annotation in the list's one query.

What each browser test drives, as the role that does the work, with a role that must not:
- **Freight.** The controller names the freight charge. A rep is refused a freight line on FOR and bills
  11,760.00 on paid terms. Accounts post the invoice. The stores read who pays the transporter. A rep is
  offered no settings.
- **Brokers.** The sales manager keeps a 2% scheme and a rep puts the broker on an order. Accounts bill the
  broker: the first bill of 12,000.00 deducts nothing; the second, 10,000.00, passes 20,000 and deducts 440.00,
  owing 9,560.00. Voided, its tax comes off. A rep sees no broker bills.
- **Tenders.** A rep prepares a tender (bid 1,97,000.00), submits it, ranks the bids, records the win, makes
  the order, takes it back and undoes the result. The AR manager pays the 50,000.00 EMD and undoes the payment.
  A rep is not offered Pay EMD.
- **Samples.** A rep makes a free sample order and switches the kind back and forth. 50 ship at 4.00 and
  Samples reads 200.00. Accounts see "A free sample: never invoiced", the proforma link and no Create invoice.
- **Artwork.** A rep draws, sends, records approval by Mr Rao and withdraws it. A production planner reads the
  artwork and is offered no action.
- **L13.** The sales manager keeps a template and a plan through their screens. A rep then:
  - applies the template, and the quotation shows 1,94,000.00;
  - adds a note and removes another;
  - plans calls and visits (due today +1 and +7) and withdraws the plan (2 not yet done);
  - merges a lead entered twice (the survivor takes the phone) and undoes it (phone given back, the duplicate
    New again);
  - is offered no New on templates.

Not done:
- The migration-tagged tests: none was added. 0104 to 0108 are schema-only, with no data migration.
- PostgreSQL (the brief forbids it), so no `race()` test proves the new locks:
  - tender, EMD and broker bill: @serialised;
  - lead merge: both leads, in key order;
  - activity plan start and withdraw: the lead or opportunity.
- A run under DJANGO_TIME_ZONE=Asia/Kolkata.
- A hand drive on a loaded demo plant. The machine was carrying the release gate; the browser tests drive the
  same screens.

## Outside my files
- Nothing in accounting changed: the 194H rows were already in statutory/tds_rates.csv, and broker bills read them
  through accounting's existing TdsSection and TdsRate.
- Shared files, my lines only:
  - apps/core/management/commands/setup_roles.py: freight, broker, tender, artwork and L13 blocks, each a
    `for _role, _extra in (...)` of its own at the end of the role lists;
  - frontend/src/app/registry.ts: the sales entries under the "w2-sal, part 2" comment;
  - frontend/src/app/groups.ts: the sales groups only;
  - apps/web/demo_sal.py (mine) and apps/web/tests_browser_sal2.py (mine).
- load_demo.py is untouched in part 2: part 1's one line already calls demo_sal.load(), which now ends with
  load_part2().
- The tip is e36fa209, on the worktree's detached HEAD. Nothing is pushed, and the working tree is clean.

## Left (exact changes for other owners) and defects seen, not fixed
Left:

- left | apps/manufacturing/orders.py WorkOrder.release | a printed bag released before its artwork is approved: after the BOM checks in release() (around line 1090), add `from apps.sales.artwork import refuse_unapproved_artwork` and `refuse_unapproved_artwork(self.item, self.sales_order_line.order.customer if self.sales_order_line_id else None)`; it raises ValidationError in words ("<artwork> v2 is sent to the customer ..."), passes a bag with no artwork, and reads nothing it writes. Manufacturing has no release hook sales could register with.
- left | apps/purchasing/tds.py TdsChallan.pay, the 26Q return (tds_return) and tds_deposited | they read only purchasing's deductions; 194H deducted on broker bills is missed: add the rows of apps.sales.brokers.broker_tds_rows(start, end) (each a dict: bill, date, section, vendor, pan ("PANNOTAVBL" when none), base, rate_percent, amount) to the challan's open deductions, the quarter's 26Q deductee rows and the deposited total. purchasing may import sales (purchasing -> sales is allowed).
- left | apps/purchasing (freight bills) carry()/unbilled_freight | the transporter's bill for a sales delivery should be carried only where the plant bears it: call apps.sales.freight.borne_by_the_plant(delivery.sales_order.freight_terms) and refuse (or skip) a delivery on ex-works or to-pay terms.
- left | apps/accounting/trade_terms.py FreightTerms | add PAID = "paid" there so purchasing and sales share one list; sales keeps SalesFreightTerms with PAID until then (migration: none, choices only).
- left | apps/core/models.py PartyRole | a BROKER role: a broker is any party with the vendor role today (brokers.py checks vendor), so a broker list cannot be filtered apart from suppliers.
- left | apps/web/home (Home.tsx) | a panel of the rep's planned activities by due day on the home screen; the inbox's "Follow-ups due" already counts planned activities as they fall due, but nothing lists the coming week. Home is not sales-owned.
- left | L6 inbound mail | mail-to-lead (L13) needs an inbound-mail hook; apps/core/mail.py only sends. When L6 lands a receiver, a handler for the sales address can call Lead.objects.create(company_name=..., email=sender, source="web", interest=subject) and attach the mail; L13 stays open in RISKS.md for that one item.
- left | apps/manufacturing/complaints.py | (carried from part 1) O721's other half, a complaint settled by return and replacement: ComplaintReplacement and Complaint.settle_by_replacement exactly as in w2-sal-part1.md; then the O721 row comes off in that commit.
- left | docs/RISKS.md O721 | (carried from part 1) the row's first half is done by w2-sal (e8e79761); the integrator may shorten it to the complaint half.
- left | apps/core/management/commands/audit_invariants.py | (carried from part 1) keep the CORRECTION_LINKS line "sales.Delivery.replaces": "Delivery.post" in the merge (e8e79761).
- left | w2-plat | (carried from part 1) the pending-orders report writes its own workbook; PendingOrders.tsx can use the shared Excel export once merged.
- left | apps/web/tests_load_demo.py TheTradingListsShowTheDemoTests.test_the_dealers_list_is_kept_and_is_nobodys_default | (carried from part 1) change (dealers,) = self.read("/api/sales/price-lists/") to (dealers,) = [row for row in self.read("/api/sales/price-lists/") if not row["customer"]]; then demo_sal can show Sahyadri's rate contract RC-SAHY.

Defects seen and not fixed (kind | file | defect):

- statutory | apps/sales/freight.py | freight billed with goods at two GST rates takes the principal goods line's rate (the largest by value); where the goods are a mixed supply at different rates the adviser should confirm whether freight should be apportioned.
- statutory | apps/sales/samples.py | input tax on goods given away as free samples is blocked (CGST s.17(5)(h)); nothing reverses the ITC on a free sample's inputs. Needs the GST owner: an ITC reversal line in GSTR-3B 4B(1) for the cost moved to samples.
- statutory | apps/sales/samples.py | a free sample leaves on the delivery challan only; a challan for goods sent free (rule 55) should say so on its paper; the challan template is not sales' file.
- statutory | apps/sales/brokers.py | GST on brokerage from a registered broker (reverse charge does not apply; their invoice carries GST): the broker bill posts the commission without input tax; a registered broker's GST is not taken as ITC.
- books | apps/sales/brokers.py accrue | commission is accrued on invoices and taken back on credit notes, but a sales debit note (an upward revision of value) accrues none.
- books | apps/sales/samples.py book_to_samples | a drop-ship sample delivery books no cost move unless the delivery has its own journal entry (drop-ship cost goes through the vendor bill), so its cost stays in COGS.
- minor | apps/sales/tenders.py make_order | the order made from a won tender does not carry the tender's EMD or reference into the order (the tender keeps sales_order, so it can be traced one way only).
- minor | apps/sales/quotation_templates.py QuotationTemplate.apply | a template row priced empty takes the customer's price as each line is saved, at the quotation's day; a template applied, then the quotation's day changed, keeps the old day's price (as hand-added lines do).
- rule | apps/sales/models.py Delivery.draft_replacement | (carried from part 1) a return typed by hand, or taken back without credit and credited later from the invoice, reads not credited and can still be replaced; needs a credit note to name the return it settles.
- minor | apps/sales/pending_orders.py pending_order_lines | (carried from part 1) three queries per open line.
- minor | apps/sales/pending_orders.py PendingOrdersViewSet | (carried from part 1) ?as_of= moves only the lateness day.
- minor | apps/accounting/xlsx.py _cell | (carried from part 1) every Decimal written in the money style.
- minor | apps/sales/models.py SalesOrderLine | (carried from part 1) per-line invoice and shipping policy settable over the API, no screen.

RISKS.md: no row added; L13 not struck (mail-to-lead is left, above); no O row fixed in part 2.
