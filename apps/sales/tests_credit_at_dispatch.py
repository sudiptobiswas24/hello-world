"""
Credit is asked at the gate (the review panel's sales seat, g100). Confirmation counts every confirmed order still to
bill, so a season order took the whole limit on its first day; a load leaving is refused when it would put the
customer over their limit, or while an invoice of theirs is overdue by more than the days they are allowed. Someone
who may (the AR Manager) lets a load go anyway, saying why, as it posts; the reason is kept on the delivery.

Base currency, no taxes: 100 a bag, so a bag line's value is its count times 100.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .models import CustomerProfile, Delivery, DeliveryLine, InvoicePolicy
from .tests_base import SalesTestCase


class CreditAtTheGateTests(SalesTestCase):
    def setUp(self):
        super().setUp()
        # Confirmed before any limit is set: confirmation's own check is not what is tested here.
        self.order = self.make_order(quantity="50", price="100", policy=InvoicePolicy.DELIVERED)

    def credit(self, limit=None, overdue_days=None):
        CustomerProfile.objects.update_or_create(party=self.customer, defaults={
            "credit_limit": None if limit is None else Decimal(limit), "overdue_days_allowed": overdue_days})

    def load(self, bags, on=datetime.date(2026, 3, 3), order=None):
        order = order or self.order
        delivery = Delivery.objects.create(sales_order=order, delivery_date=on)
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal(bags))
        return delivery

    # -- refusals first -------------------------------------------------------------------------------

    def test_a_load_that_would_take_them_over_their_limit_waits(self):
        self.credit(limit="2500")
        self.load("20").post()  # 2,000 shipped and not billed: within 2,500
        second = self.load("10")
        with self.assertRaisesMessage(ValidationError, "would owe 3,000.00, over their limit of 2,500.00"):
            second.post()
        # Billed, the 2,000 is owed instead of shipped: still 3,000 with the load.
        self.bill(self.order, on=datetime.date(2026, 3, 3))
        with self.assertRaisesMessage(ValidationError, "would owe 3,000.00"):
            Delivery.objects.get(pk=second.pk).post()

    def test_an_invoice_overdue_past_the_days_allowed_stops_the_next_load(self):
        self.credit(overdue_days=10)
        self.load("10").post()
        invoice = self.bill(self.order, on=datetime.date(2026, 3, 3))
        due = invoice.due_date  # as the customer's payment terms set it
        self.load("5", on=due + datetime.timedelta(days=10)).post()  # 10 days overdue: allowed
        late = self.load("5", on=due + datetime.timedelta(days=11))
        with self.assertRaisesMessage(ValidationError, f"was due on {due:%d %b %Y}, 11 days ago"):
            late.post()

    # -- what goes --------------------------------------------------------------------------------------

    def test_goods_billed_before_they_left_add_nothing_and_go(self):
        ordered = self.make_order(quantity="50", price="100", policy=InvoicePolicy.ORDERED)
        self.bill(ordered)  # 5,000 owed before a bag has left
        self.credit(limit="4000")
        self.load("30", order=ordered).post()
        self.assertTrue(Delivery.objects.filter(sales_order=ordered, posted=True).exists())

    def test_without_a_limit_or_days_nothing_is_asked(self):
        self.credit()
        self.load("50").post()

    # -- the release ----------------------------------------------------------------------------------

    def test_the_ar_manager_lets_it_go_saying_why_and_the_stores_cannot(self):
        call_command("setup_roles", verbosity=0)

        def login(name, role):
            user = User.objects.create_user(name)
            user.groups.add(Group.objects.get(name=role))
            client = APIClient()
            client.force_authenticate(user)
            return user, client

        _, stores = login("stores", "Warehouse Staff")
        manager, accounts = login("accounts", "AR Manager")
        self.credit(limit="500")
        held = self.load("10")
        url = f"/api/sales/deliveries/{held.pk}/post_delivery/"
        refused = stores.post(url, {"credit_release_reason": "Trusted buyer"}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("for someone who may", str(refused.data))
        unsaid = accounts.post(url, {}, format="json")
        self.assertEqual(unsaid.status_code, 400)
        self.assertIn("over their limit of 500.00", str(unsaid.data))
        went = accounts.post(url, {"credit_release_reason": "Cheque  for 5,000 in hand"}, format="json")
        self.assertEqual(went.status_code, 200, went.content)
        held.refresh_from_db()
        self.assertEqual((held.posted, held.credit_released_by_id, held.credit_release_reason),
                         (True, manager.pk, "Cheque for 5,000 in hand"))
        # A load the credit does not refuse keeps no reason, whoever gave one.
        self.credit()
        free = self.load("5")
        self.assertEqual(accounts.post(f"/api/sales/deliveries/{free.pk}/post_delivery/",
                                       {"credit_release_reason": "just in case"}, format="json").status_code, 200)
        free.refresh_from_db()
        self.assertEqual((free.credit_released_by_id, free.credit_release_reason), (None, ""))
