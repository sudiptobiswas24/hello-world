"""
Pending and overdue purchase order lines (apps/purchasing/pending_lines.py), and the order's buyer they are listed
under. Every figure is worked in calc_w2-pur/part2_scenarios.py (P1 to P4, N1 to N8), as of 20 March 2026.
"""

import datetime
import io
import zipfile
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.models import ChargeType
from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .models import GoodsReceipt, GoodsReceiptLine, OrderStatus, PurchaseOrder, PurchaseOrderLine
from .pending_lines import pending_order_lines
from .tests_three_way_match import MatchTestCase

AS_OF = datetime.date(2026, 3, 20)
URL = "/api/purchasing/pending-order-lines/"


def on_the(day):
    """The clock at ten in the morning of `day`, for what dates itself now (closing a line short)."""
    from django.utils import timezone

    moment = timezone.make_aware(datetime.datetime.combine(day, datetime.time(10)))
    return mock.patch("django.utils.timezone.now", return_value=moment)


class PendingLinesTestCase(MatchTestCase):
    def setUp(self):
        super().setUp()
        self.dana = self.employee("E-DANA", "Dana")
        self.mohan = self.employee("E-MOHAN", "Mohan")
        self.other_vendor = Party.objects.create(code="V-2", name="Bag House", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.other_vendor, role=PartyRole.VENDOR)

    def employee(self, code, name):
        party = Party.objects.create(code=code, name=name)
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.EMPLOYEE)
        return party

    def order(self, *lines, vendor=None, buyer=None, day=datetime.date(2026, 3, 5), confirm=True):
        """`lines`: (quantity, expected date or None), each of the fixture's item at 5."""
        order = PurchaseOrder.objects.create(vendor=vendor or self.vendor, order_date=day, buyer=buyer)
        for quantity, expected in lines:
            PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                             unit_price=Decimal("5"), expected_date=expected)
        if confirm:
            order.confirm()
        return order

    def take_in(self, line, quantity, day=datetime.date(2026, 3, 12)):
        receipt = GoodsReceipt.objects.create(purchase_order=line.order, receipt_date=day)
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.warehouse,
                                        quantity_received=Decimal(quantity))
        receipt.post()
        return receipt

    def bill(self, line, quantity):
        from .models import Bill, BillLine

        bill = Bill.objects.create(vendor=line.order.vendor, bill_date=datetime.date(2026, 3, 14),
                                   purchase_order=line.order, payable_account=self.payable, currency=self.usd)
        BillLine.objects.create(bill=bill, order_line=line, item=self.item, quantity=Decimal(quantity),
                                unit_price=Decimal("5"), expense_account=self.expense)
        bill.post()
        return bill

    def figures(self, rows):
        return [(row["order_number"], row["ordered"], row["received"], row["billed"], row["open"], row["due_on"],
                 row["days_late"]) for row in rows]


class WhatIsNotListedTests(PendingLinesTestCase):
    """N1 to N6: a line owed nothing, or an order not placed or called off, is not pending."""

    def test_a_draft_is_not_placed_and_a_cancelled_order_owes_nothing(self):
        self.order(("500", None), confirm=False)
        cancelled = self.order(("500", None))
        cancelled.cancel()
        self.assertEqual(PurchaseOrder.objects.get(pk=cancelled.pk).status, OrderStatus.CANCELLED)
        self.assertEqual(pending_order_lines(as_of=AS_OF), [])

    def test_received_in_full_within_its_tolerance_or_closed_short(self):
        full = self.order(("1000", datetime.date(2026, 3, 10))).lines.get()
        self.take_in(full, "1000")
        within = self.order(("10000", datetime.date(2026, 3, 10))).lines.get()
        within.receiving_tolerance_percent = Decimal("0.5")
        within.save()
        self.take_in(within, "9960")  # least accepted 9950
        closed = self.order(("1000", datetime.date(2026, 3, 10))).lines.get()
        self.take_in(closed, "300")
        with on_the(datetime.date(2026, 3, 13)):
            closed.close_short("The mill stopped the grade.")
        self.assertEqual(pending_order_lines(as_of=AS_OF), [])
        self.assertEqual(pending_order_lines(), [])  # today, as it stands

    def test_a_charge_is_not_received(self):
        freight = ChargeType.objects.create(code="FRT", name="Freight", expense_account=self.expense)
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 3, 5))
        PurchaseOrderLine.objects.create(order=order, charge=freight, quantity=Decimal("1"), unit_price=Decimal("900"))
        order.confirm()
        self.assertEqual(pending_order_lines(as_of=AS_OF), [])


class ListedCase(PendingLinesTestCase):
    def setUp(self):
        super().setUp()
        self.a = self.order(("1000", datetime.date(2026, 3, 10)), ("200", datetime.date(2026, 3, 25)),
                            ("80", AS_OF), buyer=self.dana)
        self.p1, self.p2, self.p4 = self.a.lines.order_by("id")
        receipt = self.take_in(self.p1, "500")
        receipt.create_return(quantities={receipt.lines.get(): Decimal("100")}, debit_bills=False,
                              on_date=datetime.date(2026, 3, 13))
        self.bill(self.p1, "300")
        self.b = self.order(("50", None), vendor=self.other_vendor, buyer=self.mohan)
        self.p3 = self.b.lines.get()


class WhatIsListedTests(ListedCase):
    def test_each_open_line_with_what_came_what_was_billed_and_how_late(self):
        """P1 to P4, oldest due first: P3 (5 Mar, its order's date), P1 (10 Mar), P4 (today), P2 (25 Mar)."""
        rows = pending_order_lines(as_of=AS_OF)
        self.assertEqual(self.figures(rows), [
            (self.b.number, Decimal("50"), Decimal("0"), Decimal("0"), Decimal("50"), datetime.date(2026, 3, 5), 15),
            (self.a.number, Decimal("1000"), Decimal("400"), Decimal("300"), Decimal("600"),
             datetime.date(2026, 3, 10), 10),
            (self.a.number, Decimal("80"), Decimal("0"), Decimal("0"), Decimal("80"), AS_OF, 0),
            (self.a.number, Decimal("200"), Decimal("0"), Decimal("0"), Decimal("200"), datetime.date(2026, 3, 25), 0),
        ])
        self.assertEqual([(row["vendor_name"], row["buyer_name"], row["dated"]) for row in rows[:2]],
                         [("Bag House", "Mohan", False), ("Supplier", "Dana", True)])

    def test_filters(self):
        def orders(**asked):
            return [row["id"] for row in pending_order_lines(as_of=AS_OF, **asked)]

        self.assertEqual(orders(vendor=self.vendor.pk), [self.p1.pk, self.p4.pk, self.p2.pk])
        self.assertEqual(orders(buyer=self.mohan.pk), [self.p3.pk])
        self.assertEqual(orders(late_only=True), [self.p3.pk, self.p1.pk])
        self.assertEqual(orders(item=self.item.pk, buyer=self.dana.pk, late_only=True), [self.p1.pk])

    def test_over_the_api_as_a_purchasing_clerk_and_its_workbook(self):
        call_command("setup_roles", verbosity=0)
        clerk = get_user_model().objects.create_user("clerk")
        clerk.groups.add(Group.objects.get(name="Purchasing Clerk"))
        client = APIClient()
        client.force_authenticate(clerk)
        answer = client.get(URL, {"as_of": "2026-03-20", "late": "true"})
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual([(row["order_number"], row["open"], row["days_late"]) for row in answer.json()],
                         [(self.b.number, "50.0000", 15), (self.a.number, "600.0000", 10)])

        book = client.get(URL, {"as_of": "2026-03-20", "buyer": self.dana.pk, "download": "xlsx"})
        self.assertEqual(book.status_code, 200)
        self.assertIn("pending-order-lines-20260320.xlsx", book["Content-Disposition"])
        sheet = zipfile.ZipFile(io.BytesIO(book.content)).read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("Pending order lines as of 20-03-2026", sheet)
        # Through the shared writer (O839): each quantity at its own places, not the money style's 600.00, and the
        # day a date (Excel's day 46091 is 10 March 2026), not text.
        self.assertIn("<v>600</v>", sheet)  # open on P1
        self.assertIn("<v>400</v>", sheet)  # received, net of the 100 sent back
        self.assertIn("<v>300</v>", sheet)  # billed
        self.assertNotIn("600.00", sheet)
        self.assertIn("<v>46091</v>", sheet)
        self.assertNotIn("Bag House", sheet)  # Mohan's order, filtered out

    def test_refusals_over_the_api(self):
        """N7 and N8."""
        call_command("setup_roles", verbosity=0)
        payroll = get_user_model().objects.create_user("payroll")
        payroll.groups.add(Group.objects.get(name="Payroll Officer"))
        client = APIClient()
        client.force_authenticate(payroll)
        self.assertEqual(client.get(URL).status_code, 403)

        clerk = get_user_model().objects.create_user("clerk")
        clerk.groups.add(Group.objects.get(name="Purchasing Clerk"))
        client.force_authenticate(clerk)
        answer = client.get(URL, {"as_of": "20-03-2026"})
        self.assertEqual((answer.status_code, answer.json()), (400, {"as_of": ["Give a date as YYYY-MM-DD."]}))
        answer = client.get(URL, {"vendor": "Supplier"})
        self.assertEqual((answer.status_code, answer.json()), (400, {"vendor": ["Give its number."]}))
        answer = client.get(URL, {"late": "maybe"})
        self.assertEqual(answer.status_code, 400)


class AsOfADayTests(ListedCase):
    """
    O838: as of a past day the report is that day's. As of 11 March, before P1's receipt (12 Mar), its return
    (13 Mar) and its bill (14 Mar): P1 has received and billed nothing and owes all 1,000. As of 12 March: 500
    received, 500 open. An order placed on 21 March is not listed as of the 20th. A line closed short on 13 March
    after 300 came is listed as of the 12th (300 received, 700 open) and not as of the 20th.
    """

    def first_line(self, as_of):
        return [(row["received"], row["billed"], row["open"]) for row in pending_order_lines(as_of=as_of)
                if row["id"] == self.p1.pk]

    def test_what_came_and_was_billed_by_that_day(self):
        self.assertEqual(self.first_line(datetime.date(2026, 3, 11)), [(Decimal("0"), Decimal("0"), Decimal("1000"))])
        self.assertEqual(self.first_line(datetime.date(2026, 3, 12)), [(Decimal("500"), Decimal("0"), Decimal("500"))])
        self.assertEqual(self.first_line(datetime.date(2026, 3, 14)), [(Decimal("400"), Decimal("300"), Decimal("600"))])

    def test_an_order_placed_after_the_day_is_not_listed(self):
        later = self.order(("70", None), day=datetime.date(2026, 3, 21)).lines.get()
        self.assertNotIn(later.pk, [row["id"] for row in pending_order_lines(as_of=AS_OF)])
        self.assertIn(later.pk, [row["id"] for row in pending_order_lines()])

    def test_a_line_closed_short_after_the_day_was_open_on_it(self):
        closed = self.order(("1000", datetime.date(2026, 3, 10))).lines.get()
        self.take_in(closed, "300")
        with on_the(datetime.date(2026, 3, 13)):
            closed.close_short("The mill stopped the grade.")
        on_the_12th = {row["id"]: row for row in pending_order_lines(as_of=datetime.date(2026, 3, 12))}
        self.assertEqual((on_the_12th[closed.pk]["received"], on_the_12th[closed.pk]["open"]),
                         (Decimal("300"), Decimal("700")))
        self.assertNotIn(closed.pk, [row["id"] for row in pending_order_lines(as_of=AS_OF)])


class TheDefaultWarehouseTests(PendingLinesTestCase):
    """
    O829: a line naming no warehouse is received at the default receiving warehouse and belongs to its list, as
    every other reader counts it (Warehouse.named_or_defaulted). Another warehouse's list leaves it out.
    """

    def test_a_line_naming_none_is_listed_under_the_default(self):
        from apps.inventory.models import Warehouse

        self.warehouse.receives_by_default = True
        self.warehouse.save()
        other = Warehouse.objects.create(code="FG", name="Finished goods")
        unnamed = self.order(("100", None)).lines.get()
        self.assertIsNone(unnamed.warehouse_id)
        named = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 3, 5))
        there = PurchaseOrderLine.objects.create(order=named, item=self.item, uom=self.uom, quantity=Decimal("40"),
                                                 unit_price=Decimal("5"), warehouse=other)
        named.confirm()

        def listed(warehouse):
            return [row["id"] for row in pending_order_lines(as_of=AS_OF, warehouse=warehouse.pk)]

        self.assertEqual(listed(self.warehouse), [unnamed.pk])
        self.assertEqual(listed(other), [there.pk])
        self.assertEqual(pending_order_lines(as_of=AS_OF, warehouse=999999), [])


class BuyerTests(PendingLinesTestCase):
    def test_the_buyer_is_an_employee(self):
        with self.assertRaisesMessage(ValidationError, "does not have the Employee role"):
            self.order(("10", None), buyer=self.other_vendor)

    def test_a_new_order_takes_the_employee_whose_login_raises_it_and_is_reassigned_once_confirmed(self):
        from apps.hr.models import Employee

        call_command("setup_roles", verbosity=0)
        clerk = get_user_model().objects.create_user("dana")
        clerk.groups.add(Group.objects.get(name="Purchasing Clerk"))
        Employee.objects.create(party=self.dana, employee_number="E-DANA", hire_date=datetime.date(2020, 1, 1),
                                user=clerk)
        client = APIClient()
        client.force_authenticate(clerk)
        made = client.post("/api/purchasing/purchase-orders/", {
            "vendor": self.vendor.pk, "order_date": "2026-03-05",
            "new_lines": [{"item": self.item.pk, "uom": self.uom.pk, "quantity": "10", "unit_price": "5"}],
        }, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["buyer"], made.json()["buyer_name"]), (self.dana.pk, "Dana"))

        order = PurchaseOrder.objects.get(pk=made.json()["id"])
        order.confirm()
        moved = client.patch(f"/api/purchasing/purchase-orders/{order.pk}/", {"buyer": self.mohan.pk}, format="json")
        self.assertEqual(moved.status_code, 200, moved.content)
        self.assertEqual(PurchaseOrder.objects.get(pk=order.pk).buyer, self.mohan)

    def test_a_login_with_no_employee_leaves_it_blank(self):
        call_command("setup_roles", verbosity=0)
        clerk = get_user_model().objects.create_user("temp")
        clerk.groups.add(Group.objects.get(name="Purchasing Clerk"))
        client = APIClient()
        client.force_authenticate(clerk)
        made = client.post("/api/purchasing/purchase-orders/", {
            "vendor": self.vendor.pk, "order_date": "2026-03-05", "new_lines": [],
        }, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertIsNone(made.json()["buyer"])
