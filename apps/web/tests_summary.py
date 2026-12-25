"""
Any list, grouped: the list's own permission, scoping, narrowing and
figures, added up by group.
"""

from decimal import Decimal

from django.utils import timezone

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.sales.tests_screens_api import ScreensTestCase

SUMMARY = "/api/web/summary/"


class GroupedListTests(ScreensTestCase):
    def invoice(self, order_quantity="10", post=True):
        order = self.make_order(quantity=order_quantity)
        invoice = order.create_invoice(self.ar)
        if post:
            invoice.post()
        return invoice

    def test_invoices_by_customer_count_and_add_up_as_the_list_shows_them(self):
        self.invoice("10")
        self.invoice("3")
        manager = self.as_("AR Manager")
        shape = manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/"}).json()
        self.assertIn({"key": "customer", "label": "Customer"}, shape["by"])
        self.assertIn({"key": "invoice_date:month", "label": "Invoice date, by month"}, shape["by"])
        grouped = manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "customer", "posted": "true"}).json()
        [row] = grouped["rows"]
        self.assertEqual((row["label"], row["count"], row["sums"]["total"], row["sums"]["amount_due"]),
                         ("Acme", 2, "1300.00", "1300.00"))
        self.assertIn({"key": "total", "label": "Total", "kind": "money"}, grouped["sums"])
        self.assertNotIn("id", row["sums"])

    def test_the_lists_narrowing_and_the_month_apply(self):
        self.invoice("10")
        self.invoice("1", post=False)
        manager = self.as_("AR Manager")
        drafts = manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "posted"}).json()["rows"]
        self.assertEqual([(row["label"], row["count"]) for row in drafts], [("No", 1), ("Yes", 1)])
        only_posted = manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "posted", "posted": "true"}).json()["rows"]
        self.assertEqual([(row["label"], row["count"]) for row in only_posted], [("Yes", 1)])
        months = manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "invoice_date:month"}).json()["rows"]
        self.assertEqual(len(months), 1)
        self.assertEqual(months[0]["label"], timezone.localdate().strftime("%Y-%m"))

    def test_a_rep_adds_up_only_the_customers_they_carry(self):
        self.invoice("10")
        rep = self.as_("Sales Rep")  # carries every customer there is now
        other = Party.objects.create(code="C-2", name="Other Mills", default_currency=self.usd,
                                     payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)
        self.customer = other
        self.invoice("5")
        self.assertEqual(len(self.as_("AR Manager").get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "customer"}).json()["rows"]), 2)
        [mine] = rep.get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "customer"}).json()["rows"]
        self.assertEqual((mine["label"], mine["sums"]["total"]), ("Acme", "1000.00"))

    def test_refusals(self):
        self.invoice("10")
        manager = self.as_("AR Manager")
        self.assertEqual(manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "number"}).status_code, 400)
        self.assertEqual(manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "customer", "meter": "1"}).status_code, 400)
        self.assertEqual(manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/1/", "by": "customer"}).status_code, 400)
        self.assertEqual(manager.get(SUMMARY, {"endpoint": "/app/sales/invoices/", "by": "customer"}).status_code, 400)
        self.assertEqual(manager.get(SUMMARY, {"endpoint": "/api/sales/nowhere/", "by": "customer"}).status_code, 400)
        self.assertEqual(self.as_("Payroll Officer").get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "customer"}).status_code, 403)
        self.assertEqual(self.as_("Payroll Officer").get(SUMMARY, {"endpoint": "/api/sales/invoices/"}).status_code, 403)
        self.assertIsInstance(Decimal("1"), Decimal)


class PivotTests(ScreensTestCase):
    """
    Grouped by two: a pivot's rows, columns, cells and totals, and each group's share of the largest for a chart.
    The numbers are worked in /home/user/work/calc_w2-plat/pivot_scenarios.py.
    """

    def setUp(self):
        super().setUp()
        import datetime

        from apps.sales.models import Invoice, InvoiceLine

        self.other = Party.objects.create(code="C-2", name="Other Mills", default_currency=self.usd,
                                          payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=self.other, role=PartyRole.CUSTOMER)
        for customer, day, price in ((self.customer, datetime.date(2026, 3, 10), "1000.00"),
                                     (self.customer, datetime.date(2026, 4, 10), "300.00"),
                                     (self.other, datetime.date(2026, 3, 20), "500.00")):
            invoice = Invoice.objects.create(customer=customer, invoice_date=day, receivable_account=self.ar,
                                             currency=self.usd)
            InvoiceLine.objects.create(invoice=invoice, item=self.item, quantity=Decimal("1"),
                                       unit_price=Decimal(price), revenue_account=self.revenue)
            invoice.post()
        self.manager = self.as_("AR Manager")

    def ask(self, **params):
        return self.manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/", **params})

    # Refusals first.
    def test_refusals(self):
        self.assertEqual(self.ask(by="customer", then="number").status_code, 400)
        self.assertIn("then", self.ask(by="customer", then="number").json())
        self.assertIn("then", self.ask(by="customer", then="customer").json())
        self.assertIn("then", self.ask(then="customer").json())
        self.assertEqual(self.as_("Payroll Officer").get(SUMMARY, {"endpoint": "/api/sales/invoices/", "by": "customer",
                                                                   "then": "invoice_date:month"}).status_code, 403)
        from unittest.mock import patch

        with patch("apps.web.summary.MOST_COLUMNS", 1):
            wide = self.ask(by="customer", then="invoice_date:month")
        self.assertEqual(wide.status_code, 400)
        self.assertIn("2 columns", wide.json()["then"][0])

    def test_customers_crossed_with_months(self):
        answer = self.ask(by="customer", then="invoice_date:month")
        self.assertEqual(answer.status_code, 200, answer.content)
        data = answer.json()
        self.assertEqual([(column["label"], column["count"], column["sums"]["total"]) for column in data["columns"]],
                         [("2026-03", 2, "1500.00"), ("2026-04", 1, "300.00")])
        acme, other = data["rows"]
        self.assertEqual((acme["label"], acme["count"], acme["sums"]["total"]), ("Acme", 2, "1300.00"))
        self.assertEqual([(cell["label"], cell["sums"]["total"]) for cell in acme["cells"]],
                         [("2026-03", "1000.00"), ("2026-04", "300.00")])
        self.assertEqual([(cell["label"], cell["sums"]["total"]) for cell in other["cells"]], [("2026-03", "500.00")])
        self.assertEqual((data["total"]["count"], data["total"]["sums"]["total"]), (3, "1800.00"))
        self.assertEqual((acme["share"]["total"], other["share"]["total"]), ("100.00", "38.46"))
        self.assertEqual((acme["share"]["count"], other["share"]["count"]), ("100.00", "50.00"))

    def test_months_come_in_their_order_with_their_shares(self):
        rows = self.ask(by="invoice_date:month").json()["rows"]
        self.assertEqual([(row["label"], row["count"], row["sums"]["total"], row["share"]["total"]) for row in rows],
                         [("2026-03", 2, "1500.00", "100.00"), ("2026-04", 1, "300.00", "20.00")])

    def test_a_total_below_nothing_keeps_its_sign_in_its_share(self):
        from .summary import _shares

        groups = [{"count": 1, "sums": {"total": Decimal("300.00")}}, {"count": 1, "sums": {"total": Decimal("-400.00")}}]
        _shares(groups, ["total"])
        self.assertEqual([group["share"]["total"] for group in groups], ["75.00", "-100.00"])


class AmountsInTwoCurrenciesTests(ScreensTestCase):
    """
    Amounts in two currencies are never added: Acme's invoices in the base currency (US dollars in this fixture:
    1,000.00 in March, 300.00 in April), Other Mills' in euros (500.00 in March). Each customer's total stands; the whole's, and March's, are withheld
    (null) with their counts standing; no chart of the total is offered. Numbers worked in
    /home/user/work/calc_w2-plat/pivot_currencies.py.
    """

    def setUp(self):
        super().setUp()
        import datetime

        from apps.core.models import Currency, ExchangeRate
        from apps.sales.models import Invoice, InvoiceLine

        self.eur = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=self.eur, rate=Decimal("1.10"), valid_from=datetime.date(2026, 1, 1))
        self.other = Party.objects.create(code="C-2", name="Other Mills", default_currency=self.eur,
                                          payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=self.other, role=PartyRole.CUSTOMER)
        for customer, day, price, currency in ((self.customer, datetime.date(2026, 3, 10), "1000.00", self.usd),
                                               (self.customer, datetime.date(2026, 4, 10), "300.00", self.usd),
                                               (self.other, datetime.date(2026, 3, 20), "500.00", self.eur)):
            invoice = Invoice.objects.create(customer=customer, invoice_date=day, receivable_account=self.ar,
                                             currency=currency)
            InvoiceLine.objects.create(invoice=invoice, item=self.item, quantity=Decimal("1"),
                                       unit_price=Decimal(price), revenue_account=self.revenue)
            invoice.post()
        self.manager = self.as_("AR Manager")

    def ask(self, **params):
        answer = self.manager.get(SUMMARY, {"endpoint": "/api/sales/invoices/", **params})
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()

    def test_by_customer_each_stands_and_the_whole_is_withheld(self):
        data = self.ask(by="customer")
        self.assertEqual([(row["label"], row["count"], row["sums"]["total"]) for row in data["rows"]],
                         [("Acme", 2, "1300.00"), ("Other Mills", 1, "500.00")])
        self.assertEqual((data["total"]["count"], data["total"]["sums"]["total"]), (3, None))
        self.assertEqual(data["currencies"], ["EUR", "USD"])
        self.assertIn("These rows are in EUR and USD", data["note"])
        self.assertEqual([row["share"]["count"] for row in data["rows"]], ["100.00", "50.00"])
        self.assertTrue(all("total" not in row["share"] for row in data["rows"]), data["rows"])

    def test_crossed_with_months_march_is_withheld_and_each_cell_stands(self):
        data = self.ask(by="customer", then="invoice_date:month")
        self.assertEqual([(column["label"], column["count"], column["sums"]["total"]) for column in data["columns"]],
                         [("2026-03", 2, None), ("2026-04", 1, "300.00")])
        acme, other = data["rows"]
        self.assertEqual([cell["sums"]["total"] for cell in acme["cells"]], ["1000.00", "300.00"])
        self.assertEqual([cell["sums"]["total"] for cell in other["cells"]], ["500.00"])

    def test_each_group_column_and_cell_names_its_currency_where_the_list_has_two(self):
        """
        Found driving the demo: grouped by customer, Gulf Bulk Packaging's 18,240.00 (in dollars) stood among rupee
        totals with nothing on its row to say so. In a list in two currencies each group, column and cell whose rows
        share one is named with it; one in two (its money withheld) and the whole are named with none. W5 in
        /home/user/work/calc_w2-plat/pivot_currencies.py.
        """
        data = self.ask(by="customer", then="invoice_date:month")
        self.assertEqual([(row["label"], row["currency"]) for row in data["rows"]], [("Acme", "USD"), ("Other Mills", "EUR")])
        self.assertEqual([(column["label"], column["currency"]) for column in data["columns"]],
                         [("2026-03", ""), ("2026-04", "USD")])
        acme, other = data["rows"]
        self.assertEqual([cell["currency"] for cell in acme["cells"]], ["USD", "USD"])
        self.assertEqual([cell["currency"] for cell in other["cells"]], ["EUR"])
        self.assertEqual(data["total"]["currency"], "")
        # In one currency nothing is named row by row: the note names a currency that is not the base.
        one = self.ask(by="customer", currency=str(self.eur.pk))
        self.assertEqual([row["currency"] for row in one["rows"]], [""])

    def test_by_currency_each_is_totalled(self):
        data = self.ask(by="currency")
        self.assertEqual(sorted((row["count"], row["sums"]["total"]) for row in data["rows"]),
                         [(1, "500.00"), (2, "1300.00")])
        self.assertIsNone(data["total"]["sums"]["total"])

    def test_one_currency_is_totalled_and_named(self):
        data = self.ask(by="customer", currency=str(self.usd.pk))
        self.assertEqual((data["total"]["sums"]["total"], data["currencies"], data["note"]), ("1300.00", [], ""))
        data = self.ask(by="customer", currency=str(self.eur.pk))
        self.assertEqual((data["total"]["sums"]["total"], data["currencies"], data["note"]),
                         ("500.00", ["EUR"], "Amounts in EUR."))
        self.assertEqual(data["rows"][0]["share"]["total"], "100.00")
