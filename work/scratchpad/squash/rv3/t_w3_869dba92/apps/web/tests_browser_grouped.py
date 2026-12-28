"""The AR manager in the browser groups the invoice list by customer and reads the count and the total."""

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from .tests_browser import BrowserTestCase


class GroupedListInTheBrowserTests(BrowserTestCase):
    def test_invoices_grouped_by_customer(self):
        for quantity in ("10", "3"):
            self.make_order(quantity=quantity).create_invoice(self.ar).post()
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices")
        page.get_by_role("button", name="Group", exact=True).click()
        page.get_by_label("Group by").select_option(label="Customer")
        grouped = page.get_by_role("region", name="Invoices, grouped")
        expect(grouped.locator("tbody")).to_contain_text("Acme")
        expect(grouped.locator("tbody")).to_contain_text("2")
        expect(grouped.locator("tbody")).to_contain_text("1,300.00")
        self.assertEqual(self.problems, [])


class PivotInTheBrowserTests(BrowserTestCase):
    """
    The AR manager crosses the invoices by customer with their month, reads the totals of each, charts them, opens
    one cell's invoices and downloads the table. Numbers from /home/user/work/calc_w2-plat/pivot_scenarios.py.
    """

    def test_invoices_by_customer_and_month(self):
        import datetime
        import re
        from decimal import Decimal

        from apps.core.models import Party, PartyRole, PartyRoleAssignment

        from .tests_browser_excel import downloaded

        other = Party.objects.create(code="C-2", name="Other Mills", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)
        self.invoice(self.customer, datetime.date(2026, 3, 10), "1000")
        self.invoice(self.customer, datetime.date(2026, 4, 10), "300")
        self.invoice(other, datetime.date(2026, 3, 20), "500")
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices")
        page.get_by_role("button", name="Group", exact=True).click()
        page.get_by_label("Group by").select_option(label="Customer")
        grouped = page.get_by_role("region", name="Invoices, grouped")
        expect(grouped.locator("tfoot")).to_contain_text("1,800.00")
        page.get_by_label("Then by").select_option(label="Invoice date, by month")
        table = grouped.get_by_role("table", name="Total by Customer and Invoice date, by month")
        expect(table.locator("thead")).to_contain_text("2026-03")
        acme = table.locator("tbody tr", has_text="Acme")
        expect(acme.locator("td")).to_have_text(["1,000.00", "300.00", "1,300.00"])
        expect(table.locator("tbody tr", has_text="Other Mills").locator("td")).to_have_text(["500.00", "", "500.00"])
        expect(table.locator("tfoot td")).to_have_text(["1,500.00", "300.00", "1,800.00"])

        page.get_by_label("Chart").select_option(label="Bars")
        chart = grouped.get_by_role("figure", name="Total by Customer, charted")
        expect(chart.locator("rect.bar")).to_have_count(2)
        self.assertEqual([chart.locator("rect.bar").nth(i).get_attribute("height") for i in range(2)], ["100.00", "38.46"])
        page.get_by_label("Showing").select_option(label="Count")
        counted = grouped.get_by_role("table", name="Count by Customer and Invoice date, by month")
        expect(counted.locator("tfoot td")).to_have_text(["2", "1", "3"])
        bars = grouped.get_by_role("figure", name="Count by Customer, charted").locator("rect.bar")
        expect(bars.nth(1)).to_have_attribute("height", "50.00")
        self.assertEqual(bars.nth(0).get_attribute("height"), "100.00")
        page.get_by_label("Showing").select_option(label="Total")
        expect(table.locator("tfoot td")).to_have_text(["1,500.00", "300.00", "1,800.00"])

        name, book = downloaded(self, page, within=grouped)
        self.assertEqual(name, "invoices-by-customer-and-invoice-date-by-month.xlsx")
        header, first, second, foot = book["Invoices by Customer and Invoic"]
        self.assertEqual([value for value, _ in header], ["Customer", "2026-03", "2026-04", "Total"])
        self.assertEqual(first, [("Acme", "text"), (Decimal("1000.00"), "#,##0.00"), (Decimal("300.00"), "#,##0.00"),
                                 (Decimal("1300.00"), "#,##0.00")])
        self.assertEqual(second[0], ("Other Mills", "text"))
        self.assertEqual([value for value, _ in foot], ["Total", Decimal("1500.00"), Decimal("300.00"), Decimal("1800.00")])

        # One cell opens its own invoices: Acme's in March.
        acme.get_by_role("button", name="1,000.00").click()
        expect(page.locator(".pager .count")).to_have_text("1–1 of 1")
        self.assertTrue(re.search(r"from=2026-03-01", page.url) and re.search(r"to=2026-03-31", page.url), page.url)
        self.assertEqual(self.problems, [])

    def test_amounts_in_two_currencies_are_counted_not_added(self):
        """
        Acme's 1,000.00 in the base currency and Other Mills' 500.00 in euros: each customer's total shows, the
        whole's is a dash with the reason said, and the total is not charted while the count is.
        Numbers from /home/user/work/calc_w2-plat/pivot_currencies.py.
        """
        import datetime
        from decimal import Decimal

        from apps.core.models import Currency, ExchangeRate, Party, PartyRole, PartyRoleAssignment
        from apps.sales.models import Invoice, InvoiceLine

        eur = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=eur, rate=Decimal("1.10"), valid_from=datetime.date(2026, 1, 1))
        other = Party.objects.create(code="C-2", name="Other Mills", default_currency=eur)
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)
        self.invoice(self.customer, datetime.date(2026, 3, 10), "1000")
        abroad = Invoice.objects.create(customer=other, invoice_date=datetime.date(2026, 3, 20), receivable_account=self.ar,
                                        currency=eur)
        InvoiceLine.objects.create(invoice=abroad, item=self.item, quantity=Decimal("1"), unit_price=Decimal("500"),
                                   revenue_account=self.revenue)
        abroad.post()
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices?group=customer")
        grouped = page.get_by_role("region", name="Invoices, grouped")
        expect(grouped).to_contain_text("These rows are in EUR and USD")
        # Each customer's amount names its currency, as the list is in two (W5).
        expect(grouped.locator("tbody tr", has_text="Acme")).to_contain_text("1,000.00 USD")
        expect(grouped.locator("tbody tr", has_text="Other Mills")).to_contain_text("500.00 EUR")
        total = grouped.locator("tfoot tr").first
        expect(total).to_contain_text("—")
        expect(total).not_to_contain_text("1,500.00")
        # The workbook: each amount a number at two places, its currency in a column of its own, the whole withheld.
        from .tests_browser_excel import downloaded

        _, book = downloaded(self, page, within=grouped)
        header, *lines, foot = book["Invoices by Customer"]
        labels = [label for label, _ in header]
        at, currency = labels.index("Total"), labels.index("Currency")
        self.assertEqual([(line[0][0], line[at], line[currency][0]) for line in lines],
                         [("Acme", (Decimal("1000.00"), "#,##0.00"), "USD"),
                          ("Other Mills", (Decimal("500.00"), "#,##0.00"), "EUR")])
        self.assertEqual((foot[0][0], foot[at][0]), ("Total", None))
        page.get_by_label("Chart").select_option(label="Bars")
        expect(grouped).to_contain_text("Not charted: the total of these rows is in more than one currency")
        page.get_by_label("Showing").select_option(label="Count")
        expect(grouped.get_by_role("figure", name="Count by Customer, charted").locator("rect.bar")).to_have_count(2)
        self.assertEqual(self.problems, [])
