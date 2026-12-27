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
        # The scheme's rate, read: a rep picks the manager's scheme and types no rate of their own.
        expect(rep.get_by_label("Commission rate")).to_have_text("2")
        expect(rep.get_by_role("textbox", name="Commission rate")).to_have_count(0)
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


class TendersInTheBrowserTests(BrowserTestCase):
    """
    A tender (calc_w2-sal/part2_scenarios.py, TENDER): a rep prepares it with an EMD of 50,000.00 and a bid of
    20,000 sacks at 9.85, 197,000.00; accounts pay the deposit from the bank; the rep submits, enters Rival A at L2
    and us at L1, records it won and makes the order at 9.85; then takes the order back and undoes the result,
    and accounts undo the deposit. A rep is offered no Pay EMD.
    """

    def setUp(self):
        super().setUp()
        settings = SalesSettings.get()
        settings.emd_deposit_account = Account.objects.create(code="1450", name="EMD deposits",
                                                              account_type=AccountType.ASSET)
        settings.emd_forfeit_account = Account.objects.create(code="5650", name="EMD forfeited",
                                                              account_type=AccountType.EXPENSE)
        settings.save()

    def test_prepared_paid_ranked_won_ordered_and_each_taken_back(self):
        from apps.sales.models import Tender

        rep = self.sign_in(self.person("Sales Rep"), "/app/sales/tenders/new")
        rep.get_by_role("combobox", name="Customer").fill("Acme")
        rep.get_by_role("option", name=re.compile("Acme")).click()
        rep.get_by_label("Their tender").fill("BSNL/2026/114")
        rep.get_by_label("For", exact=True).fill("HDPE sacks, 50 kg")
        rep.get_by_label("Bids due").fill((timezone.localdate() + datetime.timedelta(days=1)).isoformat())
        rep.get_by_label("EMD asked").fill("50000")
        rep.get_by_role("button", name="Create", exact=True).click()
        rep.wait_for_url(re.compile(r"/sales/tenders/\d+$"))
        tender = Tender.objects.get(reference="BSNL/2026/114")
        rep.get_by_role("button", name="Add a line").click()
        form = rep.get_by_role("form", name="Add a line")
        form.get_by_role("combobox", name="Item").fill(self.item.sku)
        rep.get_by_role("option", name=re.compile(self.item.sku)).click()
        form.get_by_label("Quantity").fill("20000")
        form.get_by_label("Rate").fill("9.85")
        form.get_by_role("button", name="Add a line").click()
        expect(rep.get_by_label("Our bid", exact=True)).to_have_text("1,97,000.00")
        expect(rep.get_by_role("button", name="Submit", exact=True)).to_be_visible()
        expect(rep.get_by_role("button", name="Pay EMD")).to_have_count(0)

        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/tenders/{tender.pk}", page=self.new_page())
        accounts.get_by_role("button", name="Pay EMD", exact=True).click()
        form = accounts.get_by_role("form", name="Pay EMD")
        form.get_by_label("Paid from").select_option(label="1010 · Bank")
        form.get_by_role("button", name="Pay EMD", exact=True).click()
        self.toast(accounts, "EMD paid")
        expect(accounts.get_by_label("EMD", exact=True)).to_have_text("Paid, with the customer")
        self.assertEqual(self.balance(self.bank), Decimal("-50000.00"))

        rep.reload()
        rep.get_by_role("button", name="Submit", exact=True).click()
        rep.get_by_role("form", name="Submit").get_by_role("button", name="Submit", exact=True).click()
        self.toast(rep, f"{tender.number} submitted")
        rep.get_by_role("button", name="Enter a bid").click()
        form = rep.get_by_role("form", name="Enter a bid")
        form.get_by_label("Bidder").fill("Rival A")
        form.get_by_label("Amount").fill("199400")
        form.get_by_label("Rank").fill("2")
        form.get_by_role("button", name="Enter a bid").click()
        expect(rep.locator("tbody", has_text="Rival A").first).to_contain_text("1,99,400.00")
        rep.get_by_label("Our rank").fill("1")
        rep.get_by_role("button", name="Save", exact=True).click()
        self.toast(rep, "Saved")
        rep.get_by_role("button", name="Won", exact=True).click()
        rep.get_by_role("form", name="Won").get_by_role("button", name="Won", exact=True).click()
        self.toast(rep, f"{tender.number} won")
        rep.get_by_role("button", name="Make order", exact=True).click()
        rep.wait_for_url(re.compile(r"/sales/orders/\d+$"))
        tender.refresh_from_db()
        line = tender.sales_order.lines.get()
        self.assertEqual((line.quantity, line.unit_price), (Decimal("20000.0000"), Decimal("9.85")))
        expect(rep.locator(".lines tbody tr").first).to_contain_text("1,97,000.00")

        # Each step back: the draft order taken back, the result undone, the deposit undone.
        rep.goto(f"{self.live_server_url}/app/sales/tenders/{tender.pk}")
        rep.get_by_role("button", name="Take back the order", exact=True).click()
        self.toast(rep, "what it made is taken back")
        # A rate contract the sales manager makes from it is theirs to take back: taking back deletes it, and the
        # rep may only read price lists, so is offered no Take back for it (the server refuses it too).
        manager = self.sign_in(self.person("Sales Manager"), f"/app/sales/tenders/{tender.pk}", page=self.new_page())
        manager.get_by_role("button", name="Make rate contract", exact=True).click()
        form = manager.get_by_role("form", name="Make rate contract")
        form.get_by_label("Code").fill("RC-BSNL")
        form.get_by_label("From", exact=True).fill(timezone.localdate().isoformat())
        form.get_by_label("To", exact=True).fill((timezone.localdate() + datetime.timedelta(days=30)).isoformat())
        form.get_by_role("button", name="Make rate contract", exact=True).click()
        self.toast(manager, "RC-BSNL made")
        rep.reload()
        expect(rep.get_by_label("Rate contract made")).to_have_text("RC-BSNL")
        expect(rep.get_by_role("button", name="Take back the rate contract")).to_have_count(0)
        manager.get_by_role("button", name="Take back the rate contract", exact=True).click()
        self.toast(manager, "what it made is taken back")
        rep.reload()
        expect(rep.get_by_label("Rate contract made")).to_have_text("—")
        rep.get_by_role("button", name="Undo result", exact=True).click()
        self.toast(rep, "back to submitted")
        tender.refresh_from_db()
        self.assertEqual((tender.status, tender.sales_order), ("submitted", None))
        accounts.reload()
        accounts.get_by_role("button", name="Undo EMD", exact=True).click()
        form = accounts.get_by_role("form", name="Undo EMD")
        form.get_by_label("Why").fill("Paid against the wrong tender")
        form.get_by_role("button", name="Undo EMD", exact=True).click()
        self.toast(accounts, "EMD movement undone")
        self.assertEqual(self.balance(self.bank), Decimal("0.00"))
        self.assertEqual(self.problems, [])


class ATendersConfirmedOrderInTheBrowserTests(TendersInTheBrowserTests):
    """
    O850: a won tender's order, once confirmed, is not taken back from the tender (the server takes back only a
    draft; a confirmed order is cancelled on its own), so the rep is offered no Take back the order for it.
    """

    def test_prepared_paid_ranked_won_ordered_and_each_taken_back(self):
        pass  # the parent's walk is not run twice

    def test_a_confirmed_order_is_offered_no_take_back(self):
        from apps.sales.models import Tender, TenderLine

        tender = Tender.objects.create(customer=self.customer, reference="BSNL/2026/115", title="HDPE sacks",
                                       due_on=timezone.localdate() + datetime.timedelta(days=1))
        TenderLine.objects.create(tender=tender, item=self.item, quantity=Decimal("1000"), rate=Decimal("9.85"))
        tender.submit()
        tender = Tender.objects.get(pk=tender.pk)
        tender.record_result(True, reason="Matched at L1")
        order = tender.make_order()
        order.confirm()
        rep = self.sign_in(self.person("Sales Rep"), f"/app/sales/tenders/{tender.pk}")
        expect(rep.get_by_label("Order made")).to_have_text(order.number)
        expect(rep.get_by_role("button", name="Take back the order")).to_have_count(0)
        self.assertEqual(Tender.objects.get(pk=tender.pk).sales_order.status, "confirmed")


class SamplesInTheBrowserTests(BrowserTestCase):
    """
    A rep makes a free sample order and takes the choice back and forth while it is a draft. Once it ships, its
    cost is in samples (200.00: 50 at 4.00) and accounts are offered no invoice for it.
    """

    def test_a_free_sample_is_ordered_ships_to_samples_and_is_offered_no_invoice(self):
        samples = Account.objects.create(code="5700", name="Samples", account_type=AccountType.EXPENSE)
        settings = SalesSettings.get()
        settings.samples_account = samples
        settings.save()
        rep = self.sign_in(self.person("Sales Rep"), "/app/sales/orders/new")
        rep.get_by_role("combobox", name="Customer").fill("Acm")
        rep.get_by_role("option", name=re.compile("Acme")).click()
        rep.get_by_label("Sample", exact=True).select_option(label="A free sample: never invoiced")
        rep.get_by_role("button", name="Create", exact=True).click()
        rep.wait_for_url(re.compile(r"/sales/orders/\d+$"))
        order = SalesOrder.objects.get()
        self.assertEqual(order.sample, "free")
        # A draft is its rep's to change: back to an ordinary order, and free again.
        expect(rep.get_by_label("Sample", exact=True)).to_have_value("free")
        rep.get_by_label("Sample", exact=True).select_option(label="No: an ordinary order")
        rep.get_by_role("button", name="Save", exact=True).click()
        # Saved, the form is clean again and offers no Save: a toast from the first save could still be showing.
        expect(rep.get_by_role("button", name="Save", exact=True)).to_have_count(0)
        order.refresh_from_db()
        self.assertEqual(order.sample, "")
        rep.get_by_label("Sample", exact=True).select_option(label="A free sample: never invoiced")
        rep.get_by_role("button", name="Save", exact=True).click()
        # Saved, the form is clean again and offers no Save: a toast from the first save could still be showing.
        expect(rep.get_by_role("button", name="Save", exact=True)).to_have_count(0)
        order.refresh_from_db()
        self.assertEqual(order.sample, "free")

        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("50"),
                                      unit_price=Decimal("0"), revenue_account=self.revenue)
        order.confirm()
        delivery = Delivery.objects.create(sales_order=order, delivery_date=timezone.localdate())
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal("50"))
        delivery.post()
        self.assertEqual(self.balance(samples), Decimal("200.00"))
        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/orders/{order.pk}", page=self.new_page())
        expect(accounts.get_by_label("Sample", exact=True)).to_have_text("A free sample: never invoiced")
        expect(accounts.get_by_role("link", name="Proforma PDF")).to_be_visible()
        expect(accounts.get_by_role("button", name="Create invoice")).to_have_count(0)
        self.assertEqual(self.problems, [])


class ArtworkInTheBrowserTests(BrowserTestCase):
    """
    A rep records a printed bag's artwork, draws a version, sends it and records the customer's approval, then
    withdraws the answer when the customer takes it back. A planner reads it and is offered none of it.
    """

    def test_drawn_sent_approved_and_the_answer_withdrawn_and_a_planner_only_reads(self):
        from apps.sales.artwork import Artwork, refuse_unapproved_artwork

        rep = self.sign_in(self.person("Sales Rep"), "/app/sales/artworks/new")
        rep.get_by_role("combobox", name="Customer").fill("Acme")
        rep.get_by_role("option", name=re.compile("Acme")).click()
        rep.get_by_role("combobox", name="Printed bag").fill(self.item.sku)
        rep.get_by_role("option", name=re.compile(self.item.sku)).click()
        rep.get_by_label("Title").fill("Acme 50 kg print")
        rep.get_by_role("button", name="Create", exact=True).click()
        rep.wait_for_url(re.compile(r"/sales/artworks/\d+$"))
        artwork = Artwork.objects.get()
        rep.get_by_role("button", name="Draw a version").click()
        form = rep.get_by_role("form", name="Draw a version")
        form.get_by_label("What it changes").fill("First drawing: brand, grade, BIS mark")
        form.get_by_label("Drawing").fill("acme-50.pdf")
        form.get_by_role("button", name="Draw a version").click()
        rep.get_by_role("link", name="v1").click()
        rep.wait_for_url(re.compile(r"/sales/artwork-versions/\d+$"))
        rep.get_by_role("button", name="Send", exact=True).click()
        rep.get_by_role("form", name="Send").get_by_role("button", name="Send", exact=True).click()
        self.toast(rep, "v1 sent")
        with self.assertRaisesMessage(Exception, "v1 is sent to the customer"):
            refuse_unapproved_artwork(self.item, self.customer)
        rep.get_by_role("button", name="Approved", exact=True).click()
        form = rep.get_by_role("form", name="Approved")
        form.get_by_label("Approved by").fill("Mr Rao")
        form.get_by_role("button", name="Approved", exact=True).click()
        self.toast(rep, "v1 approved")
        expect(rep.get_by_label("Answered by")).to_have_text("Mr Rao")
        refuse_unapproved_artwork(self.item, self.customer)

        rep.get_by_role("button", name="Withdraw the answer").click()
        form = rep.get_by_role("form", name="Withdraw the answer")
        form.get_by_label("Why").fill("Their new brand manager wants to see it")
        form.get_by_role("button", name="Withdraw the answer").click()
        self.toast(rep, "v1 waits on the customer again")
        with self.assertRaisesMessage(Exception, "v1 is sent to the customer"):
            refuse_unapproved_artwork(self.item, self.customer)

        planner = self.sign_in(self.person("Production Planner"), f"/app/sales/artworks/{artwork.pk}",
                               page=self.new_page())
        expect(planner.get_by_role("link", name="v1")).to_be_visible()
        expect(planner.get_by_role("button", name="Draw a version")).to_have_count(0)
        planner.get_by_role("link", name="v1").click()
        planner.wait_for_url(re.compile(r"/sales/artwork-versions/\d+$"))
        expect(planner.get_by_label("What it changes")).to_contain_text("First drawing")
        expect(planner.get_by_role("button", name="Approved", exact=True)).to_have_count(0)
        expect(planner.get_by_role("button", name="Take back")).to_have_count(0)
        self.assertEqual(self.problems, [])


class CrmBasicsInTheBrowserTests(BrowserTestCase):
    """
    L13: the sales manager keeps a quotation template and an activity plan; a rep applies the template to a draft
    quotation (1,94,000.00 untaxed: 20,000 at 9.70), adds a note and removes one, plans calls and visits on a lead
    and withdraws them, and merges a lead entered twice and undoes it. A rep keeps no templates.
    """

    def test_templates_and_plans_kept_by_the_manager_and_used_by_a_rep(self):
        from apps.core.scoping import party_of
        from apps.sales.crm import Activity, Lead, LeadStatus
        from apps.sales.models import Quotation
        from apps.sales.quotation_templates import QuotationTemplate

        manager = self.sign_in(self.person("Sales Manager"), "/app/sales/quotation-templates/new")
        manager.get_by_label("Name").fill("Cement sacks, 50 kg")
        manager.get_by_role("button", name="Create", exact=True).click()
        manager.wait_for_url(re.compile(r"/sales/quotation-templates/\d+$"))
        for place, kind, text in ((1, "Section heading", "HDPE woven sacks"), (3, "Note", "Rates ex-works")):
            manager.get_by_role("button", name="Add a row").click()
            form = manager.get_by_role("form", name="Add a row")
            form.get_by_label("Place").fill(str(place))
            form.get_by_label("Kind").select_option(label=kind)
            form.get_by_label("Reads").fill(text)
            form.get_by_role("button", name="Add a row").click()
            expect(manager.locator("tbody", has_text=text).first).to_be_visible()
        manager.get_by_role("button", name="Add a row").click()
        form = manager.get_by_role("form", name="Add a row")
        form.get_by_label("Place").fill("2")
        form.get_by_role("combobox", name="Item").fill(self.item.sku)
        manager.get_by_role("option", name=re.compile(self.item.sku)).click()
        form.get_by_label("Quantity").fill("20000")
        form.get_by_label("Price").fill("9.70")
        form.get_by_role("button", name="Add a row").click()
        expect(manager.locator("tbody", has_text=self.item.sku).first).to_contain_text("9.70")
        template = QuotationTemplate.objects.get()
        self.assertEqual(template.lines.count(), 3)

        manager.goto(f"{self.live_server_url}/app/sales/activity-plans/new")
        manager.get_by_label("Name").fill("New lead")
        manager.get_by_role("button", name="Create", exact=True).click()
        manager.wait_for_url(re.compile(r"/sales/activity-plans/\d+$"))
        for kind, summary, days in (("Call", "Introductory call", "1"), ("Visit", "Visit with samples", "7")):
            manager.get_by_role("button", name="Add a step").click()
            form = manager.get_by_role("form", name="Add a step")
            form.get_by_label("Kind").select_option(label=kind)
            form.get_by_label("What").fill(summary)
            form.get_by_label("Days after").fill(days)
            form.get_by_role("button", name="Add a step").click()
            expect(manager.locator("tbody", has_text=summary).first).to_be_visible()

        rep_user = self.person("Sales Rep")
        rep_party = party_of(rep_user)
        quotation = Quotation.objects.create(customer=self.customer, quotation_date=timezone.localdate(),
                                             currency=self.usd)
        rep = self.sign_in(rep_user, f"/app/sales/quotations/{quotation.pk}", page=self.new_page())
        wording = rep.get_by_role("region", name="Sections and notes")
        wording.get_by_label("Template", exact=True).select_option(label="Cement sacks, 50 kg")
        wording.get_by_role("button", name="Apply template").click()
        self.toast(rep, "Template applied")
        expect(wording.locator("tbody tr")).to_have_count(2)
        expect(rep.locator("main")).to_contain_text("1,94,000.00")
        self.assertEqual(quotation.subtotal(), Decimal("194000.00"))
        form = wording.get_by_role("form", name="Add a heading or a note")
        form.get_by_label("Kind", exact=True).select_option(label="Note")
        form.get_by_label("Reads", exact=True).fill("Delivery in two lots")
        form.get_by_label("Before line", exact=True).fill("2")
        form.get_by_role("button", name="Add", exact=True).click()
        self.toast(rep, "Note added")
        expect(wording.locator("tbody tr")).to_have_count(3)
        wording.locator("tbody tr", has_text="Rates ex-works").get_by_role("button", name="Remove").click()
        expect(wording.locator("tbody tr")).to_have_count(2)
        self.assertEqual(list(quotation.texts.values_list("text", flat=True)),
                         ["HDPE woven sacks", "Delivery in two lots"])

        lead = Lead.objects.create(company_name="Shree Cement", owner=rep_party)
        twice = Lead.objects.create(company_name="Shree Cements Ltd", phone="98450 12345", owner=rep_party)
        rep.goto(f"{self.live_server_url}/app/sales/leads/{lead.pk}")
        rep.get_by_role("button", name="Plan calls and visits").click()
        form = rep.get_by_role("form", name="Plan calls and visits")
        form.get_by_label("Plan").select_option(label="New lead")
        form.get_by_role("button", name="Plan calls and visits").click()
        self.toast(rep, "Planned: 2")
        today = timezone.localdate()
        self.assertEqual(sorted(Activity.objects.filter(lead=lead).values_list("due_on", flat=True)),
                         [today + datetime.timedelta(days=1), today + datetime.timedelta(days=7)])
        rep.get_by_role("button", name="Withdraw a plan").click()
        form = rep.get_by_role("form", name="Withdraw a plan")
        form.get_by_label("Plan").select_option(label="New lead")
        form.get_by_role("button", name="Withdraw a plan").click()
        self.toast(rep, "Withdrawn: 2 not yet done")
        self.assertFalse(Activity.objects.filter(lead=lead).exists())

        rep.get_by_role("button", name="Merge in a duplicate").click()
        form = rep.get_by_role("form", name="Merge in a duplicate")
        form.get_by_role("combobox", name="The duplicate").fill("Ltd")
        rep.get_by_role("option", name=re.compile("Shree Cements Ltd")).click()
        form.get_by_role("button", name="Merge in a duplicate").click()
        self.toast(rep, "Merged")
        lead.refresh_from_db()
        twice.refresh_from_db()
        self.assertEqual((lead.phone, twice.status), ("98450 12345", LeadStatus.MERGED))
        rep.goto(f"{self.live_server_url}/app/sales/leads/{twice.pk}")
        expect(rep.get_by_label("Merged into")).to_contain_text("Shree Cement")
        rep.get_by_role("button", name="Undo the merge").click()
        form = rep.get_by_role("form", name="Undo the merge")
        form.get_by_label("Why they are not one lead").fill("Two plants, bought separately")
        form.get_by_role("button", name="Undo the merge").click()
        self.toast(rep, "Merge undone")
        lead.refresh_from_db()
        twice.refresh_from_db()
        self.assertEqual((lead.phone, twice.status), ("", LeadStatus.NEW))

        rep.goto(f"{self.live_server_url}/app/sales/quotation-templates")
        expect(rep.get_by_role("link", name=re.compile("Cement sacks"))).to_be_visible()
        expect(self.links(rep, "New")).to_have_count(0)
        self.assertEqual(self.problems, [])
