"""
Wave 2, sales, part 2, in the browser, as the people who do it (w2-sal; calc_w2-sal/part2_scenarios.py).

Freight: the controller names the freight charge in the sales settings; a rep's freight line on a FOR destination
order is refused in words; on 'paid' terms the rep's freight line takes the goods' 5%, not the transporter's 18%,
and the order reads 11,760.00; accounts post its invoice at 11,760.00. The stores read who bears a to-pay load's
freight on the delivery. A rep is offered no sales settings; the sales manager reads them and changes nothing.
"""

import datetime
import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from django.utils import timezone

from apps.accounting.models import Account, AccountType, ChargeType, Tax
from apps.sales.models import Delivery, DeliveryLine, SalesOrder, SalesOrderLine, SalesSettings

from .tests_browser import BrowserTestCase

# The one refusal a test asks for, as the browser logs it.
REFUSED = "Failed to load resource: the server responded with a status of 400 (Bad Request)"


class FreightInTheBrowserTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        output = Account.objects.create(code="2300", name="Output tax", account_type=AccountType.LIABILITY)
        self.gst5 = Tax.objects.create(code="GST5", name="GST 5%", rate=Decimal("5"), collected_account=output,
                                       paid_account=output)
        gst18 = Tax.objects.create(code="GST18", name="GST 18%", rate=Decimal("18"), collected_account=output,
                                   paid_account=output)
        self.item.sales_taxes.set([self.gst5])
        self.freight = ChargeType.objects.create(
            code="FRT", name="Freight",
            revenue_account=Account.objects.create(code="4100", name="Freight recovered", account_type=AccountType.INCOME))
        self.freight.taxes.set([gst18])

    def order(self, terms, quantity="1000"):
        order = SalesOrder.objects.create(customer=self.customer, order_date=timezone.localdate(), currency=self.usd,
                                          freight_terms=terms)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                      unit_price=Decimal("10"), revenue_account=self.revenue)
        return order

    def add_freight(self, page):
        page.get_by_role("button", name="Charge", exact=True).click()
        page.get_by_role("combobox", name="Charge to add").fill("Fre")
        page.get_by_role("option", name=re.compile("FRT · Freight")).click()
        expect(page.get_by_label("Description to add")).to_have_value("Freight")
        page.get_by_label("Unit price to add").fill("1200.00")
        page.get_by_role("button", name="Add line").click()

    def test_the_controller_names_freight_and_a_paid_order_bills_it_at_the_goods_tax(self):
        settings = SalesSettings.get()
        controller = self.sign_in(self.person("Controller"), f"/app/sales/sales-settings/{settings.pk}")
        controller.get_by_label("Freight charge").select_option(label="FRT · Freight")
        controller.get_by_role("button", name="Save", exact=True).click()
        self.toast(controller, "Saved")
        self.assertEqual(SalesSettings.get().freight_charge, self.freight)

        rep = self.person("Sales Rep")
        agreed_for = self.order("for_destination")
        page = self.sign_in(rep, f"/app/sales/orders/{agreed_for.pk}", page=self.new_page())
        self.add_freight(page)
        self.toast(page, "FOR destination: the freight is in the price")
        self.assertFalse(agreed_for.lines.filter(charge=self.freight).exists())

        paid = self.order("paid")
        page.goto(f"{self.live_server_url}/app/sales/orders/{paid.pk}")
        self.add_freight(page)
        freight_row = page.locator(".lines tbody tr", has_text="Freight")
        expect(freight_row).to_contain_text("GST5")
        expect(page.locator("main")).to_contain_text("11,760.00")
        line = paid.lines.get(charge=self.freight)
        self.assertEqual([tax.code for tax in line.taxes.all()], ["GST5"])

        paid.confirm()
        invoice = paid.create_invoice(self.ar, invoice_date=timezone.localdate())
        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/invoices/{invoice.pk}", page=self.new_page())
        expect(accounts.get_by_label("Freight", exact=True)).to_have_text("Paid: we pay the transporter and bill the freight")
        accounts.get_by_role("button", name="Post", exact=True).click()
        self.toast(accounts, "posted")
        invoice.refresh_from_db()
        self.assertEqual((invoice.posted, invoice.total()), (True, Decimal("11760.00")))
        expect(accounts.locator("main")).to_contain_text("11,760.00")
        self.assertEqual(self.problems, [REFUSED])

    def test_the_stores_read_who_pays_the_transporter_and_a_rep_is_offered_no_settings(self):
        order = self.order("to_pay", quantity="10")
        order.confirm()
        delivery = Delivery.objects.create(sales_order=order, delivery_date=timezone.localdate())
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal("10"))
        stores = self.sign_in(self.person("Warehouse Staff"), f"/app/sales/deliveries/{delivery.pk}")
        expect(stores.get_by_label("Freight borne by")).to_have_text("The customer: they pay the transporter")

        rep = self.sign_in(self.person("Sales Rep"), "/app/", page=self.new_page())
        expect(self.links(rep, "Sales settings")).to_have_count(0)
        manager = self.sign_in(self.person("Sales Manager"), f"/app/sales/sales-settings/{SalesSettings.get().pk}",
                               page=self.new_page())
        expect(manager.get_by_label("Freight charge")).to_be_visible()
        expect(manager.get_by_role("button", name="Save", exact=True)).to_have_count(0)
        self.assertEqual(self.problems, [])
