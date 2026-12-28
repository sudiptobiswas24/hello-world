"""
O692: the revenue report summed a line's net in its invoice's currency, so a
dollar invoice of 1,000.00 at 83.25 read as 1,000 rupees under every grouping.

Each figure below is worked in calc_g110/scenarios.py: 10 at 100.00 dollars at
83.25 is 83,250.00; two lines of 10.01 dollars book 833.33 each, 1,666.66, where
the pair rounded once would be 1,666.67; four of ten credited back at the
invoice's own rate are 33,300.00.
"""

from decimal import Decimal as D

from django.db.models import Sum

from apps.accounting.models import JournalLine

from .models import Invoice, SalesOrder, SalesOrderLine, revenue_report
from .tests_balances_in_base import MAR, BalancesInBaseCase

GROUPS = ("customer", "item", "month", "rep", "industry")


class RevenueInBaseTests(BalancesInBaseCase):
    def net(self, group="customer"):
        rows = revenue_report(group_by=group)
        self.assertEqual(len(rows), 1, rows)
        return rows[0]["net"]

    def booked(self):
        """What the revenue account holds: credits less debits."""
        figures = JournalLine.objects.filter(account=self.revenue, entry__posted=True).aggregate(
            credit=Sum("credit"), debit=Sum("debit"))
        return (figures["credit"] or D("0")) - (figures["debit"] or D("0"))

    def test_a_dollar_invoice_counts_in_rupees_under_every_grouping(self):
        self.dollar_invoice("10")
        for group in GROUPS:
            self.assertEqual(self.net(group), D("83250.00"), group)
        self.assertEqual(self.booked(), D("83250.00"))

    def test_lines_are_rounded_one_by_one_as_the_entry_booked_them(self):
        order = SalesOrder.objects.create(customer=self.customer, order_date=MAR(1), currency=self.dollar)
        for _ in range(2):
            SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=D("1"),
                                          unit_price=D("10.01"), revenue_account=self.revenue)
        order.confirm()
        self.bill(order, on=MAR(1))
        self.assertEqual(self.net("item"), D("1666.66"))
        self.assertEqual(self.booked(), D("1666.66"))

    def test_a_credit_note_comes_off_at_the_invoices_rate(self):
        invoice = self.dollar_invoice("10")
        invoice.create_credit_note(quantities={invoice.lines.get(): D("4")}, on_date=MAR(20))
        self.assertEqual(self.net(), D("49950.00"))
        self.assertEqual(self.booked(), D("49950.00"))

    def test_rupees_and_dollars_together(self):
        self.bill(self.order_in(self.inr, "10"), on=MAR(1))
        invoice = self.dollar_invoice("10")
        invoice.create_credit_note(quantities={invoice.lines.get(): D("4")}, on_date=MAR(20))
        self.assertEqual(self.net(), D("50950.00"))
        self.assertEqual(self.booked(), D("50950.00"))

    def test_lines_posted_before_their_net_was_recorded_count_the_same(self):
        invoice = self.dollar_invoice("10")
        invoice.create_credit_note(quantities={invoice.lines.get(): D("4")}, on_date=MAR(20))
        Invoice.objects.update(taxes_recorded=False)
        for group in GROUPS:
            self.assertEqual(self.net(group), D("49950.00"), group)
