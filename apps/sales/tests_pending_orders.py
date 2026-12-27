"""
Pending orders as of 20 Mar 2026 (calc_w2-sal/pending_orders.py).

SO-1 Acme, rep Dana: 1,000 ordered, billed on delivery, 400 delivered and invoiced, due 10 Mar: 600 due, 10
days late.
SO-2 Acme, rep Dana (Acme's rep, taken by the order): 200 ordered, due 25 Mar: 200 due, not late.
SO-3 Bharat, no rep: 50 ordered, due on its order's day, 20 Mar: 50 due, not late (today is not late).

Not listed: a draft, a cancelled order, a line met in full, one closed short, one met within its tolerance (49 of
50 at 2% under), a charge. A rep sees only their own customers' lines; a role that reads no orders reads none.
"""

import datetime
from decimal import Decimal
from io import BytesIO
from unittest import mock
from zipfile import ZipFile

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.models import ChargeType
from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .models import CustomerProfile, Delivery, DeliveryLine, InvoicePolicy, SalesOrder, SalesOrderLine
from .tests_base import SalesTestCase, carries_every_customer

AS_OF = "2026-03-20"


def on_the(day):
    """The clock at ten in the morning of `day`, for what dates itself now (closing a line short)."""
    from django.utils import timezone

    moment = timezone.make_aware(datetime.datetime.combine(day, datetime.time(10)))
    return mock.patch("django.utils.timezone.now", return_value=moment)


class PendingOrdersTests(SalesTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.manager = self.login("Sales Manager", "mira")
        self.dana = self.login("Sales Rep", "dana")
        carries_every_customer(self.dana.user)  # Acme only: Bharat comes after
        self.dana_party = CustomerProfile.objects.get(party=self.customer).sales_rep
        self.bharat = Party.objects.create(code="C-2", name="Bharat")
        PartyRoleAssignment.objects.create(party=self.bharat, role=PartyRole.CUSTOMER)

        self.so1 = self.order(self.customer, datetime.date(2026, 3, 1), "1000", due=datetime.date(2026, 3, 10),
                              policy=InvoicePolicy.DELIVERED)
        self.deliver(self.so1, "400")
        self.so1.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 3)).post()
        self.so2 = self.order(self.customer, datetime.date(2026, 3, 2), "200", due=datetime.date(2026, 3, 25),
                              confirm=False)
        freight = ChargeType.objects.create(code="FRT", name="Freight", revenue_account=self.revenue)
        SalesOrderLine.objects.create(order=self.so2, charge=freight, description="Freight", quantity=1,
                                      unit_price=Decimal("50"))
        self.so2.confirm()
        self.so3 = self.order(self.bharat, datetime.date(2026, 3, 20), "50")

        self.order(self.customer, datetime.date(2026, 3, 1), "70", confirm=False)  # a draft
        self.order(self.customer, datetime.date(2026, 3, 1), "80").cancel()
        self.deliver(self.order(self.customer, datetime.date(2026, 3, 1), "20"), "20")  # met in full
        self.closed = self.order(self.customer, datetime.date(2026, 3, 1), "90").lines.get()
        with on_the(datetime.date(2026, 3, 4)):
            self.closed.close_short("Customer took no more")
        tolerant = self.order(self.customer, datetime.date(2026, 3, 1), "50")
        SalesOrderLine.objects.filter(order=tolerant).update(under_delivery_percent=Decimal("2"))
        self.deliver(tolerant, "49")

    def login(self, role, name):
        user = User.objects.create_user(name)
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        client.user = user
        return client

    def order(self, customer, day, quantity, due=None, confirm=True, policy=""):
        order = SalesOrder.objects.create(customer=customer, order_date=day, currency=self.usd, invoice_policy=policy)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                      unit_price=Decimal("10"), revenue_account=self.revenue, delivery_date=due)
        if confirm:
            order.confirm()
        return order

    def deliver(self, order, quantity):
        delivery = Delivery.objects.create(sales_order=order, delivery_date=datetime.date(2026, 3, 3))
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(item__isnull=False),
                                    warehouse=self.warehouse, quantity_shipped=Decimal(quantity))
        delivery.post()

    def read(self, client, **params):
        reply = client.get("/api/sales/pending-orders/", {"as_of": AS_OF, **params})
        self.assertEqual(reply.status_code, 200, reply.content)
        return [(row["order_number"], row["customer_name"], row["rep_name"], row["ordered"], row["delivered"],
                 row["invoiced"], row["due"], row["due_on"], row["days_late"]) for row in reply.json()]

    def test_every_open_line_with_what_is_due_and_how_late(self):
        rep = self.dana_party.name
        self.assertEqual(self.read(self.manager), [
            (self.so1.number, "Acme", rep, "1000.0000", "400.0000", "400.0000", "600.0000", "2026-03-10", 10),
            (self.so3.number, "Bharat", "", "50.0000", "0.0000", "0.0000", "50.0000", "2026-03-20", 0),
            (self.so2.number, "Acme", rep, "200.0000", "0.0000", "0.0000", "200.0000", "2026-03-25", 0),
        ])

    def test_filters(self):
        self.assertEqual([row[0] for row in self.read(self.manager, late="true")], [self.so1.number])
        self.assertEqual([row[0] for row in self.read(self.manager, customer=self.bharat.pk)], [self.so3.number])
        self.assertEqual([row[0] for row in self.read(self.manager, rep=self.dana_party.pk)],
                         [self.so1.number, self.so2.number])
        self.assertEqual(len(self.read(self.manager, item=self.item.pk)), 3)
        self.assertEqual(self.manager.get("/api/sales/pending-orders/", {"late": "maybe"}).status_code, 400)
        self.assertEqual(self.manager.get("/api/sales/pending-orders/", {"as_of": "20/03/2026"}).status_code, 400)

    def test_a_rep_reads_their_own_customers_and_payroll_none(self):
        self.assertEqual([row[0] for row in self.read(self.dana)], [self.so1.number, self.so2.number])
        accounts = self.login("Payroll Officer", "anil")
        self.assertEqual(accounts.get("/api/sales/pending-orders/").status_code, 403)

    def test_the_workbook_carries_the_same_figures(self):
        reply = self.manager.get("/api/sales/pending-orders/", {"as_of": AS_OF, "download": "xlsx", "late": "true"})
        self.assertEqual(reply.status_code, 200)
        self.assertIn("pending-orders-20260320.xlsx", reply["Content-Disposition"])
        sheet = ZipFile(BytesIO(reply.content)).read("xl/worksheets/sheet1.xml").decode()
        # Through the shared writer (O839): each quantity at its own places, not the money style's 1000.00, and the
        # due day a date (Excel's day 46091 is 10 March 2026), not text.
        for text in ("Pending orders as of 20-03-2026", self.so1.number, "Acme", "<v>1000</v>", "<v>400</v>",
                     "<v>600</v>", "<v>46091</v>", "<v>10</v>"):
            self.assertIn(text, sheet)
        self.assertNotIn("1000.00", sheet)
        self.assertNotIn(self.so2.number, sheet)

    def test_as_of_a_past_day_the_report_is_that_days(self):
        """
        O838: as of 2 March, before SO-1's delivery and invoice (3 Mar), SO-1 had delivered and invoiced nothing and
        owed all 1,000; SO-3 (placed 20 Mar) was not yet placed; the line closed short on 4 March was still owed its
        90. As of 20 March, the figures above.
        """
        reply = self.manager.get("/api/sales/pending-orders/", {"as_of": "2026-03-02"})
        rows = {row["id"]: row for row in reply.json()}
        so1 = self.so1.lines.get()
        self.assertEqual((rows[so1.pk]["delivered"], rows[so1.pk]["invoiced"], rows[so1.pk]["due"]),
                         ("0.0000", "0.0000", "1000.0000"))
        self.assertNotIn(self.so3.lines.get().pk, rows)
        self.assertEqual(rows[self.closed.pk]["due"], "90.0000")
        self.assertNotIn(self.closed.pk, [row["id"] for row in self.manager.get(
            "/api/sales/pending-orders/", {"as_of": AS_OF}).json()])

    def test_the_figures_are_read_once_not_three_queries_a_line(self):
        """O837: ten more open lines cost no more queries than none."""
        def queries():
            from django.db import connection
            from django.test.utils import CaptureQueriesContext

            with CaptureQueriesContext(connection) as asked:
                self.read(self.manager)
            return len(asked)

        from django.utils import timezone

        from apps.inventory.models import MovementType, StockMovement

        queries()  # the first read fills the permission and content-type caches
        before = queries()
        StockMovement.objects.create(item=self.item, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=self.item.uom, quantity=Decimal("100"), unit_cost=Decimal("4"),
                                     occurred_at=timezone.now())
        for n in range(10):
            order = self.order(self.customer, datetime.date(2026, 3, 5), "100")
            self.deliver(order, "10")
        self.assertEqual(len(self.read(self.manager)), 13)
        self.assertEqual(queries(), before)
