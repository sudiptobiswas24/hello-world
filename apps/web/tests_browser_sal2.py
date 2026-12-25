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


class BrokersInTheBrowserTests(BrowserTestCase):
    """
    Broker commission (calc_w2-sal/part2_scenarios.py, BROKER COMMISSION and 194H): the sales manager keeps a 2%
    scheme, a rep puts the broker and the scheme on an order, accounts bill the broker. The year's first bill of
    12,000.00 deducted nothing; the second, 10,000.00, passes 20,000 and deducts 2% of 22,000: 440.00, owing
    9,560.00. Voided, its tax comes off and its accrual waits for the next bill. A rep is offered no broker bills.
    """

    def setUp(self):
        super().setUp()
        from apps.accounting.models import PartyTaxProfile, TdsRate, TdsSection
        from apps.core.models import Party, PartyRole, PartyRoleAssignment

        def account(code, name, kind):
            return Account.objects.create(code=code, name=name, account_type=kind)

        settings = SalesSettings.get()
        settings.brokerage_expense_account = account("5600", "Brokerage", AccountType.EXPENSE)
        settings.brokerage_accrued_account = account("2600", "Brokerage accrued", AccountType.LIABILITY)
        settings.broker_payable_account = account("2610", "Brokers payable", AccountType.LIABILITY)
        settings.save()
        self.tds = account("2620", "TDS payable", AccountType.LIABILITY)
        section = TdsSection.objects.create(code="194H", name="Commission or brokerage", mode="whole",
                                            annual_threshold=Decimal("20000"), payable_account=self.tds)
        start = datetime.date(2026, 4, 1)
        TdsRate.objects.create(section=section, applies_from=start, rate_percent=Decimal("2"),
                               no_pan_rate_percent=Decimal("20"), confirmed_on=start)
        self.broker = Party.objects.create(code="B-1", name="Shah Brokers", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.broker, role=PartyRole.VENDOR)
        PartyTaxProfile.objects.create(party=self.broker, pan="AAAPS1234K")

    def invoiced(self, order):
        order.confirm()
        order.create_invoice(self.ar, invoice_date=timezone.localdate()).post()

    def order(self, price, **broker):
        order = SalesOrder.objects.create(customer=self.customer, order_date=timezone.localdate(), currency=self.usd,
                                          **broker)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("1"),
                                      unit_price=Decimal(price), revenue_account=self.revenue)
        return order

    def test_a_rep_names_the_broker_and_accounts_bill_them_with_194h(self):
        from apps.sales.models import BrokerBill, BrokerScheme

        manager = self.sign_in(self.person("Sales Manager"), "/app/sales/broker-schemes/new")
        manager.get_by_label("Code").fill("P2")
        manager.get_by_label("Name").fill("Two percent")
        manager.get_by_label("Rate").fill("2")
        manager.get_by_role("button", name="Create", exact=True).click()
        manager.wait_for_url(re.compile(r"/sales/broker-schemes/\d+$"))
        scheme = BrokerScheme.objects.get(code="P2")
        self.assertEqual((scheme.basis, scheme.rate), ("percent", Decimal("2.0000")))

        # The year's first bill, 12,000.00 under the threshold, made before the screen is opened.
        self.invoiced(self.order("600000", broker=self.broker, broker_scheme=scheme))
        BrokerBill.bill(self.broker, timezone.localdate())

        order = self.order("500000")
        rep = self.sign_in(self.person("Sales Rep"), f"/app/sales/orders/{order.pk}", page=self.new_page())
        rep.get_by_role("combobox", name="Broker").fill("Shah")
        rep.get_by_role("option", name=re.compile("B-1 · Shah Brokers")).click()
        rep.get_by_label("Scheme").select_option(label="P2 · Two percent")
        rep.get_by_role("button", name="Save", exact=True).click()
        self.toast(rep, "Saved")
        expect(rep.get_by_label("Commission rate")).to_have_value("2.0000")
        order.refresh_from_db()
        self.assertEqual((order.broker, order.broker_basis, order.broker_rate),
                         (self.broker, "percent", Decimal("2.0000")))
        expect(self.links(rep, "Broker bills")).to_have_count(0)
        self.invoiced(order)

        accounts = self.sign_in(self.person("AP Manager"), "/app/sales/broker-bills/new", page=self.new_page())
        accounts.get_by_role("combobox", name="Broker").fill("Shah")
        accounts.get_by_role("option", name=re.compile("B-1 · Shah Brokers")).click()
        accounts.get_by_label("Their bill").fill("SB/2")
        accounts.get_by_role("button", name="Create", exact=True).click()
        accounts.wait_for_url(re.compile(r"/sales/broker-bills/\d+$"))
        bill = BrokerBill.objects.get(reference="SB/2")
        expect(accounts.get_by_role("heading", name=re.compile(bill.number))).to_be_visible()
        expect(accounts.get_by_label("Commission", exact=True)).to_have_text("10,000.00")
        expect(accounts.get_by_label("Tax worked on")).to_have_text("22,000.00")
        expect(accounts.get_by_label("TDS", exact=True)).to_have_text("440.00")
        expect(accounts.get_by_label("Owed to the broker")).to_have_text("9,560.00")
        self.assertEqual((bill.tds_base, bill.tds_amount, bill.net()),
                         (Decimal("22000.00"), Decimal("440.00"), Decimal("9560.00")))

        accounts.get_by_role("button", name="Void", exact=True).click()
        form = accounts.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("Their bill came twice")
        form.get_by_role("button", name="Void", exact=True).click()
        self.toast(accounts, f"{bill.number} voided")
        bill.refresh_from_db()
        self.assertEqual(bill.void_reason, "Their bill came twice")
        self.assertEqual(bill.commissions.count(), 0)
        expect(accounts.get_by_label("Voided because")).to_contain_text("Their bill came twice")
        self.assertEqual(self.problems, [])
