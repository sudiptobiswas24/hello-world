"""
Wave 2, sales, in the browser, as the people who do it (w2-sal).

O722: a rep cancels an order the customer called off; the screen says the quotation and the opportunity it
closed are open again, and the opportunity reads quoted. A lost opportunity is opened again saying why; a
director, who reads everything and changes nothing, is offered no Reopen.

L22: the sales manager says a printed job ships complete; the rep's order line reads Complete; the stores' Ship
of 4 of 10 is refused in words, and 10 ships. The manager takes the terms off again and the line keeps what it
was written with. A rep reads the terms and is offered no New.

Rate contracts: the sales manager agrees Acme's month at 9.50 on the price list screen; the rep's order reads
9.50 agreed beside its price; once ordered on, the manager cannot take the price off, and a rep is offered no
New price list.

O721: the stores take 20 torn sacks back without a credit, saying why, and draft their replacement; the return
reads waiting for inspection in the bay, and the storeman is offered no Inspect. The stores manager finds 15 fit
(back to WH1) and 5 not, then undoes it saying why: the 20 wait in the bay again.

Pending orders: the rep reads their late line, 600 of 1,000 due and 10 days late, narrows it to late lines and
downloads the same as a workbook; payroll is offered no such screen.
"""

import datetime
import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from django.utils import timezone

from apps.core.scoping import party_of
from apps.inventory.models import Warehouse
from apps.sales.crm import Opportunity
from apps.sales.models import (
    Delivery, DeliveryLine, ItemSalesTerms, OrderStatus, PriceList, Quotation, QuotationLine, QuotationStatus,
    SalesOrder, SalesOrderLine,
)

from .tests_browser import BrowserTestCase

# The one refusal a test asks for, as the browser logs it.
REFUSED = "Failed to load resource: the server responded with a status of 400 (Bad Request)"


class CancellingAnOrderInTheBrowserTests(BrowserTestCase):
    def test_the_rep_cancels_and_the_quotation_and_opportunity_open_again(self):
        rep = self.person("Sales Rep")
        dana = party_of(rep)
        today = timezone.localdate()
        quotation = Quotation.objects.create(customer=self.customer, quotation_date=today, currency=self.usd,
                                             valid_until=today + datetime.timedelta(days=30), sales_rep=dana)
        QuotationLine.objects.create(quotation=quotation, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                     unit_price=Decimal("100"), revenue_account=self.revenue)
        quotation.mark_sent()
        opportunity = Opportunity.objects.create(customer=self.customer, title="Cement sacks", owner=dana,
                                                 value=Decimal("250000"))
        Opportunity.objects.filter(pk=opportunity.pk).update(quotation=quotation, stage="quoted")
        order = quotation.accept(order_date=today)
        opportunity.refresh_from_db()
        opportunity.win(order)

        page = self.sign_in(rep, f"/app/sales/orders/{order.pk}")
        with self.answering(page, ""):
            page.get_by_role("button", name="Cancel order").click()
            self.toast(page, f"{quotation.number} is open again, sent.")
        self.toast(page, f"{opportunity.number} is open again, quoted.")
        order.refresh_from_db()
        quotation.refresh_from_db()
        opportunity.refresh_from_db()
        self.assertEqual((order.status, quotation.status, quotation.sales_order, opportunity.stage,
                          opportunity.sales_order), (OrderStatus.CANCELLED, QuotationStatus.SENT, None, "quoted", None))

        page.goto(f"{self.live_server_url}/app/sales/opportunities/{opportunity.pk}")
        expect(page.get_by_label("Opened again because")).to_have_text(f"{order.number} cancelled")
        expect(page.locator(".pill", has_text="quoted")).to_be_visible()
        self.assertEqual(self.problems, [])

    def test_a_lost_opportunity_opens_again_saying_why_and_a_director_is_offered_none(self):
        rep = self.person("Sales Rep")
        opportunity = Opportunity.objects.create(customer=self.customer, title="Liners", owner=party_of(rep),
                                                 value=Decimal("80000"))
        opportunity.lose("Price")
        page = self.sign_in(rep, f"/app/sales/opportunities/{opportunity.pk}")
        page.get_by_role("button", name="Reopen").click()
        form = page.get_by_role("form", name="Reopen")
        form.get_by_label("Why it is open again").fill("They came back after the tender")
        form.get_by_role("button", name="Reopen").click()
        self.toast(page, "Open again")
        expect(page.locator(".pill", has_text="qualified")).to_be_visible()
        opportunity.refresh_from_db()
        self.assertEqual((opportunity.stage, opportunity.lost_reason, opportunity.reopened_reason),
                         ("qualified", "", "They came back after the tender"))

        opportunity.lose("Price again")
        director = self.person("Director")
        other = self.sign_in(director, f"/app/sales/opportunities/{opportunity.pk}", page=self.new_page())
        expect(other.get_by_label("Lost because")).to_have_text("Price again")
        expect(other.get_by_role("button", name="Reopen")).to_have_count(0)
        self.assertEqual(self.problems, [])


class ALinesTermsChosenOnTheOrderInTheBrowserTests(BrowserTestCase):
    """
    O840: the rep chooses per line, on a draft order, how it bills and ships: one line of 10 at 100.00 made to bill
    as delivered and ship complete. Confirmed, the line reads its terms and offers no choice; a warehouse reader
    of the draft reads them too, with nothing to choose.
    """

    def test_the_rep_chooses_how_a_line_bills_and_ships(self):
        order = SalesOrder.objects.create(customer=self.customer, order_date=timezone.localdate(), currency=self.usd)
        line = SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                             unit_price=Decimal("100"), revenue_account=self.revenue)
        rep = self.sign_in(self.person("Sales Rep"), f"/app/sales/orders/{order.pk}")
        bills = rep.get_by_label(re.compile("^Bills "))
        expect(bills).to_have_value("")
        bills.select_option(label="As delivered")
        self.toast(rep, "Billing changed")
        rep.get_by_label(re.compile("^Ships ")).select_option(label="Complete")
        self.toast(rep, "Shipping changed")
        line.refresh_from_db()
        self.assertEqual((line.invoice_policy, line.shipping_policy), ("delivered", "complete"))
        expect(rep.get_by_label(re.compile("^Bills "))).to_have_value("delivered")

        stores = self.sign_in(self.person("Warehouse Staff"), f"/app/sales/orders/{order.pk}", page=self.new_page())
        row = stores.locator(".lines tbody tr").first
        expect(row).to_contain_text("As delivered")
        expect(row).to_contain_text("Complete")
        expect(stores.get_by_label(re.compile("^Bills "))).to_have_count(0)

        order.confirm()
        rep.reload()
        row = rep.locator(".lines tbody tr").first
        expect(row).to_contain_text("As delivered")
        expect(rep.get_by_label(re.compile("^Ships "))).to_have_count(0)
        self.assertEqual(self.problems, [])


class ItemTermsInTheBrowserTests(BrowserTestCase):
    def test_a_printed_job_ships_complete_and_the_stores_cannot_ship_part(self):
        manager = self.person("Sales Manager")
        page = self.sign_in(manager, "/app/sales/item-terms/new")
        page.get_by_role("combobox", name="Item").fill(self.item.sku)
        page.get_by_role("option", name=re.compile(self.item.sku)).click()
        page.get_by_label("Ships").select_option(label="Ship complete, in one delivery")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/sales/item-terms/\d+$"))
        terms = ItemSalesTerms.objects.get()
        self.assertEqual((terms.item, terms.invoice_policy, terms.shipping_policy), (self.item, "", "complete"))

        order = SalesOrder.objects.create(customer=self.customer, order_date=timezone.localdate(), currency=self.usd)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                      unit_price=Decimal("100"), revenue_account=self.revenue)
        order.confirm()
        rep = self.person("Sales Rep")
        seen = self.sign_in(rep, f"/app/sales/orders/{order.pk}", page=self.new_page())
        line = seen.locator(".lines tbody tr").first
        expect(line).to_contain_text("Complete")
        expect(line).to_contain_text("As ordered")
        seen.goto(f"{self.live_server_url}/app/sales/item-terms")
        expect(seen.get_by_role("link", name=re.compile(self.item.sku))).to_be_visible()
        expect(self.links(seen, "New")).to_have_count(0)

        delivery = Delivery.objects.create(sales_order=order, delivery_date=timezone.localdate())
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal("4"))
        stores = self.person("Warehouse Staff")
        floor = self.sign_in(stores, f"/app/sales/deliveries/{delivery.pk}", page=self.new_page())
        floor.get_by_role("button", name="Ship", exact=True).click()
        self.toast(floor, "ships complete: 10 is owed and this delivery ships 4")
        delivery.refresh_from_db()
        self.assertFalse(delivery.posted)
        quantity = floor.get_by_label(re.compile("^Quantity of"))
        quantity.fill("10")
        # Saved as it is left: waited for by its answer, not by a time.
        with floor.expect_response(lambda reply: "/api/sales/delivery-lines/" in reply.url
                                   and reply.request.method == "PATCH" and reply.ok):
            quantity.press("Enter")
        floor.get_by_role("button", name="Ship", exact=True).click()
        self.toast(floor, "shipped")
        delivery.refresh_from_db()
        self.assertEqual((delivery.posted, order.lines.get().quantity_shipped()), (True, Decimal("10")))

        # The terms taken off: the line keeps what it was written with.
        with self.answering(page, ""):
            page.get_by_role("button", name="Delete").click()
            page.wait_for_url(re.compile(r"/sales/item-terms$"))
        self.assertFalse(ItemSalesTerms.objects.exists())
        self.assertEqual(order.lines.get().shipping_policy, "complete")
        # The one refusal asked for: the Ship of 4.
        self.assertEqual(self.problems, [REFUSED])


class RateContractInTheBrowserTests(BrowserTestCase):
    def test_the_manager_agrees_a_month_and_the_reps_order_shows_it(self):
        today = timezone.localdate()
        first = today.replace(day=1)
        last = (first + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        manager = self.person("Sales Manager")
        page = self.sign_in(manager, "/app/sales/price-lists/new")
        page.get_by_label("Code").fill("RC-ACME")
        page.get_by_label("Name").fill("Acme, this month")
        page.get_by_role("combobox", name="Agreed with").fill("Acme")
        page.get_by_role("option", name=re.compile("Acme")).click()
        page.get_by_label("From", exact=True).fill(first.isoformat())
        page.get_by_label("To", exact=True).fill(last.isoformat())
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/sales/price-lists/\d+$"))
        page.get_by_role("button", name="Add a price").click()
        form = page.get_by_role("form", name="Add a price")
        form.get_by_role("combobox", name="Item").fill(self.item.sku)
        page.get_by_role("option", name=re.compile(self.item.sku)).click()
        form.get_by_label("Unit price").fill("9.50")
        form.get_by_role("button", name="Add a price").click()
        expect(page.locator("tbody", has_text=self.item.sku)).to_contain_text("9.50")
        contract = PriceList.objects.get(code="RC-ACME")
        self.assertEqual((contract.customer, contract.valid_from, contract.valid_to,
                          contract.entries.get().unit_price), (self.customer, first, last, Decimal("9.50")))

        order = SalesOrder.objects.create(customer=self.customer, order_date=today, currency=self.usd)
        line = SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("100"),
                                             revenue_account=self.revenue, unit_price=Decimal("9.00"))
        self.assertEqual((line.contract_price, line.rate_contract), (Decimal("9.50"), contract))
        rep = self.person("Sales Rep")
        seen = self.sign_in(rep, f"/app/sales/orders/{order.pk}", page=self.new_page())
        row = seen.locator(".lines tbody tr").first
        expect(row).to_contain_text("9.50 on RC-ACME")
        expect(row.get_by_role("textbox", name="Unit price")).to_have_value("9")
        expect(row).to_contain_text("900.00")
        seen.goto(f"{self.live_server_url}/app/sales/price-lists")
        expect(seen.get_by_role("link", name=re.compile("RC-ACME"))).to_be_visible()
        expect(self.links(seen, "New")).to_have_count(0)

        # Ordered on: the agreed price is not taken off.
        page.reload()
        page.locator("tbody tr", has_text=self.item.sku).get_by_role("button", name="Remove the line").click()
        self.toast(page, "the agreed price stays")
        self.assertTrue(contract.entries.exists())
        self.assertEqual(self.problems, [REFUSED])


class ReturnInspectionInTheBrowserTests(BrowserTestCase):
    def test_taken_back_into_the_bay_replaced_inspected_and_undone(self):
        today = timezone.localdate()
        bay = Warehouse.objects.create(code="QC", name="Returns bay", is_quarantine=True)
        self.warehouse.quality_warehouse = bay
        self.warehouse.save()
        order = SalesOrder.objects.create(customer=self.customer, order_date=today, currency=self.usd)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("100"),
                                      unit_price=Decimal("10"), revenue_account=self.revenue)
        order.confirm()
        delivery = Delivery.objects.create(sales_order=order, delivery_date=today)
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal("100"))
        delivery.post()

        floor = self.sign_in(self.person("Warehouse Staff"), f"/app/sales/deliveries/{delivery.pk}")
        floor.get_by_role("button", name="Take goods back").click()
        floor.get_by_label(re.compile("coming back$")).fill("20")
        floor.get_by_label("Why it came back").select_option(label="Damaged in transit")
        floor.get_by_label("What the customer said").fill("Torn in the lorry")
        floor.get_by_label("Credit the customer for what comes back (clear this for a replacement)").uncheck()
        floor.get_by_label("Send the same again: draft its replacement").check()
        floor.get_by_role("button", name="Post the return").click()
        self.toast(floor, "Return posted and its replacement drafted")
        expect(floor.get_by_label("Why it came back")).to_have_text("Damaged in transit: Torn in the lorry")
        expect(floor.get_by_text("Waiting for inspection")).to_be_visible()
        expect(floor.get_by_role("link", name=re.compile("to ship"))).to_be_visible()
        expect(floor.get_by_role("button", name="Inspect")).to_have_count(0)
        returned = Delivery.objects.get(reverses=delivery)
        self.assertEqual((returned.return_reason, returned.lines.get().warehouse, self.item.on_hand_at(bay),
                          returned.replacements.get().lines.get().quantity_shipped),
                         ("damaged", bay, Decimal("20"), Decimal("20.0000")))

        stores = self.sign_in(self.person("Stores Manager"), f"/app/sales/deliveries/{returned.pk}",
                              page=self.new_page())
        stores.get_by_role("button", name="Inspect").click()
        form = stores.get_by_role("form", name=re.compile("^Inspect"))
        form.get_by_label("Fit", exact=True).fill("15")
        form.get_by_label("Not fit").fill("5")
        form.get_by_label("What was found").fill("Five torn through")
        form.get_by_role("button", name="Record the inspection").click()
        self.toast(stores, "Inspected")
        expect(stores.locator(".lines tbody tr").first).to_contain_text("15 fit to WH1, 5 not fit: Five torn through")
        self.assertEqual((self.item.on_hand_at(self.warehouse), self.item.on_hand_at(bay)),
                         (Decimal("415"), Decimal("5")))

        stores.get_by_role("button", name="Undo").click()
        stores.get_by_label("Why is the inspection undone?").fill("Counted wrong")
        stores.get_by_role("button", name="Undo it").click()
        self.toast(stores, "Inspection undone")
        expect(stores.get_by_text("Waiting for inspection")).to_be_visible()
        self.assertEqual((self.item.on_hand_at(self.warehouse), self.item.on_hand_at(bay)),
                         (Decimal("400"), Decimal("20")))
        self.assertEqual(self.problems, [])


class PendingOrdersInTheBrowserTests(BrowserTestCase):
    def test_the_rep_reads_what_is_late_and_takes_it_away_as_a_workbook(self):
        today = timezone.localdate()
        rep = self.person("Sales Rep")
        late = SalesOrder.objects.create(customer=self.customer, order_date=today - datetime.timedelta(days=12),
                                         currency=self.usd, invoice_policy="delivered")
        SalesOrderLine.objects.create(order=late, item=self.item, uom=self.uom, quantity=Decimal("1000"),
                                      unit_price=Decimal("10"), revenue_account=self.revenue,
                                      delivery_date=today - datetime.timedelta(days=10))
        late.confirm()
        delivery = Delivery.objects.create(sales_order=late, delivery_date=today - datetime.timedelta(days=11))
        DeliveryLine.objects.create(delivery=delivery, order_line=late.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal("400"))
        delivery.post()
        coming = SalesOrder.objects.create(customer=self.customer, order_date=today, currency=self.usd)
        SalesOrderLine.objects.create(order=coming, item=self.item, uom=self.uom, quantity=Decimal("200"),
                                      unit_price=Decimal("10"), revenue_account=self.revenue,
                                      delivery_date=today + datetime.timedelta(days=5))
        coming.confirm()

        page = self.sign_in(rep, "/app/sales/pending-orders")
        row = page.locator("tbody tr", has_text=late.number)
        cells = row.locator("td")
        expect(cells.nth(4)).to_have_text("1,000")
        expect(cells.nth(5)).to_have_text("400")
        expect(cells.nth(7)).to_have_text("600")
        expect(cells.last).to_have_text("10")
        expect(page.locator("tbody tr", has_text=coming.number)).to_contain_text("200")
        page.get_by_label("Show").select_option(label="Late only")
        expect(page.locator("tbody tr", has_text=coming.number)).to_have_count(0)
        expect(page.locator("tbody tr", has_text=late.number)).to_have_count(1)
        excel = page.get_by_role("link", name="Excel")
        expect(excel).to_have_attribute("href", re.compile(r"late=true.*download=xlsx|download=xlsx.*late=true"))
        with page.expect_download() as taken:
            excel.click()
        self.assertTrue(taken.value.suggested_filename.startswith("pending-orders-"))

        payroll = self.sign_in(self.person("Payroll Officer"), "/app/", page=self.new_page())
        expect(self.links(payroll, "Pending orders")).to_have_count(0)
        self.assertEqual(self.problems, [])
