"""
Wave 2, sales, in the browser, as the people who do it (w2-sal).

O722: a rep cancels an order the customer called off; the screen says the quotation and the opportunity it
closed are open again, and the opportunity reads quoted. A lost opportunity is opened again saying why; a
director, who reads everything and changes nothing, is offered no Reopen.
"""

import datetime
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from django.utils import timezone

from apps.core.scoping import party_of
from apps.sales.crm import Opportunity
from apps.sales.models import OrderStatus, Quotation, QuotationLine, QuotationStatus

from .tests_browser import BrowserTestCase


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
