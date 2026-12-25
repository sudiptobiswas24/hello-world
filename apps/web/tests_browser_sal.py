"""
Wave 2, sales, in the browser, as the people who do it (w2-sal).

O722: a rep cancels an order the customer called off; the screen says the quotation and the opportunity it
closed are open again, and the opportunity reads quoted. A lost opportunity is opened again saying why; a
director, who reads everything and changes nothing, is offered no Reopen.

L22: the sales manager says a printed job ships complete; the rep's order line reads Complete; the stores' Ship
of 4 of 10 is refused in words, and 10 ships. The manager takes the terms off again and the line keeps what it
was written with. A rep reads the terms and is offered no New.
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
from apps.sales.crm import Opportunity
from apps.sales.models import (
    Delivery, DeliveryLine, ItemSalesTerms, OrderStatus, Quotation, QuotationLine, QuotationStatus, SalesOrder,
    SalesOrderLine,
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
