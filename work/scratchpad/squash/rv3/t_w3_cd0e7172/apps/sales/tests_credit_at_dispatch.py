"""
Credit is asked at the gate (the review panel's sales seat, g100). Confirmation counts every confirmed order still to
bill, so a season order took the whole limit on its first day; a load leaving is refused when it would put the
customer over their limit, or while an invoice of theirs is overdue by more than the days they are allowed. Accounts
(the AR Manager) let such a load go beforehand, saying why, and the stores ship it (the owner's decision of 15
December, g115): the release is for the load with the account at what it would then owe, and no more.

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

    # -- the release: refusals first -------------------------------------------------------------------

    def people(self):
        call_command("setup_roles", verbosity=0)

        def login(name, *roles):
            user = User.objects.create_user(name)
            for role in roles:
                user.groups.add(Group.objects.get(name=role))
            client = APIClient()
            client.force_authenticate(user)
            return user, client

        return login

    def test_the_stores_cannot_let_a_load_go_and_accounts_cannot_ship_it(self):
        login = self.people()
        stores_user, stores = login("stores", "Warehouse Staff")
        manager, accounts = login("accounts", "AR Manager")
        self.credit(limit="500")
        held = self.load("10")
        base = f"/api/sales/deliveries/{held.pk}/"
        self.assertEqual(stores.post(base + "release_credit/", {"reason": "Trusted buyer"}, format="json").status_code,
                         403)
        self.assertEqual(accounts.post(base + "post_delivery/", {}, format="json").status_code, 403)
        # Posting takes no reason any more: one sent is refused beside its name, not dropped.
        sent = stores.post(base + "post_delivery/", {"credit_release_reason": "Trusted buyer"}, format="json")
        self.assertEqual(sent.status_code, 400)
        self.assertIn("credit_release_reason", str(sent.data))
        unreleased = stores.post(base + "post_delivery/", {}, format="json")
        self.assertEqual(unreleased.status_code, 400)
        self.assertIn("over their limit of 500.00", str(unreleased.data))
        self.assertIn("Accounts let it past their credit first", str(unreleased.data))
        self.assertFalse(stores_user.has_perm("sales.release_credit"))
        self.assertFalse(manager.has_perm("sales.post_delivery"))
        self.assertTrue(manager.has_perm("sales.view_delivery"))

    def test_a_release_says_why_and_is_given_only_where_the_credit_holds_the_load(self):
        login = self.people()
        manager, _ = login("accounts", "AR Manager")
        self.credit(limit="500")
        held = self.load("10")
        with self.assertRaisesMessage(ValidationError, "Say why"):
            held.release_credit(manager, "   ")
        with self.assertRaisesMessage(ValidationError, "for someone who may"):
            held.release_credit(User.objects.create_user("nobody"), "Cheque in hand")
        light = self.load("2")  # 200 against a limit of 500
        with self.assertRaisesMessage(ValidationError, "may go as it is"):
            light.release_credit(manager, "Cheque in hand")
        self.assertIsNone(Delivery.objects.get(pk=light.pk).credit_released_at)
        empty = Delivery.objects.create(sales_order=self.order, delivery_date=datetime.date(2026, 3, 3))
        with self.assertRaisesMessage(ValidationError, "has no lines"):
            empty.release_credit(manager, "Cheque in hand")

    def test_a_customer_on_hold_is_released_by_lifting_the_hold_not_a_load(self):
        login = self.people()
        manager, _ = login("accounts", "AR Manager")
        self.credit(limit="500")
        CustomerProfile.objects.filter(party=self.customer).update(credit_hold=True,
                                                                   credit_hold_reason="Cheque bounced")
        with self.assertRaisesMessage(ValidationError, "on credit hold (Cheque bounced)"):
            self.load("10").release_credit(manager, "Cheque in hand")

    def test_nothing_gone_or_coming_back_is_released_and_a_release_is_not_given_twice(self):
        login = self.people()
        manager, _ = login("accounts", "AR Manager")
        gone = self.load("3")
        gone.post()
        # A return drafted by hand: goods coming back are taken whatever the credit.
        coming_back = Delivery.objects.create(sales_order=self.order, delivery_date=datetime.date(2026, 3, 4),
                                              reverses=gone)
        self.credit(limit="500")
        with self.assertRaisesMessage(ValidationError, "has gone already"):
            Delivery.objects.get(pk=gone.pk).release_credit(manager, "Cheque in hand")
        with self.assertRaisesMessage(ValidationError, "Goods coming back"):
            coming_back.release_credit(manager, "Cheque in hand")
        held = self.load("10")
        held.release_credit(manager, "Cheque in hand")
        with self.assertRaisesMessage(ValidationError, "is let go already, by accounts"):
            Delivery.objects.get(pk=held.pk).release_credit(manager, "Again")

    def test_a_load_grown_since_its_release_or_an_account_grown_by_another_load_waits_again(self):
        login = self.people()
        manager, _ = login("accounts", "AR Manager")
        clerk, _ = login("stores", "Warehouse Staff")
        self.credit(limit="500")
        grown = self.load("10")
        grown.release_credit(manager, "Cheque for 1,000 in hand")
        line = grown.lines.get()
        line.quantity_shipped = Decimal("15")
        line.save()
        with self.assertRaisesMessage(ValidationError, "while they would owe 1,000.00, and with it they would owe "
                                                       "1,500.00 now"):
            Delivery.objects.get(pk=grown.pk).post(by=clerk)
        # Let go again for what it is now, it goes.
        Delivery.objects.get(pk=grown.pk).release_credit(manager, "Cheque for 1,500 in hand")
        Delivery.objects.get(pk=grown.pk).post(by=clerk)
        self.assertTrue(Delivery.objects.get(pk=grown.pk).posted)

    def test_another_load_shipped_first_takes_the_release_past_what_it_covered(self):
        login = self.people()
        manager, _ = login("accounts", "AR Manager")
        clerk, _ = login("stores", "Warehouse Staff")
        self.credit(limit="500")
        released = self.load("10")
        released.release_credit(manager, "Cheque for 1,000 in hand")
        self.load("3").post(by=clerk)  # 300 alone: within the limit
        with self.assertRaisesMessage(ValidationError, "with it they would owe 1,300.00 now"):
            Delivery.objects.get(pk=released.pk).post(by=clerk)

    def test_whoever_let_it_go_does_not_ship_it(self):
        login = self.people()
        both, _ = login("both", "AR Manager", "Warehouse Staff")
        clerk, _ = login("stores", "Warehouse Staff")
        self.credit(limit="500")
        held = self.load("10")
        held.release_credit(both, "Cheque in hand")
        with self.assertRaisesMessage(ValidationError, "both let"):
            Delivery.objects.get(pk=held.pk).post(by=both)
        Delivery.objects.get(pk=held.pk).post(by=clerk)
        # A superuser holds every right and the admin besides: a rule that cannot bind them does not pretend to.
        boss = User.objects.create_superuser("boss", "", "x")
        second = self.load("10")
        second.release_credit(boss, "Owner's call")
        Delivery.objects.get(pk=second.pk).post(by=boss)

    def test_a_withdrawn_release_holds_the_load_again(self):
        login = self.people()
        manager, _ = login("accounts", "AR Manager")
        clerk, _ = login("stores", "Warehouse Staff")
        self.credit(limit="500")
        held = self.load("10")
        with self.assertRaisesMessage(ValidationError, "nothing to withdraw"):
            held.withdraw_credit_release(manager)
        held.release_credit(manager, "Cheque in hand")
        with self.assertRaisesMessage(ValidationError, "for someone who may"):
            Delivery.objects.get(pk=held.pk).withdraw_credit_release(clerk)
        Delivery.objects.get(pk=held.pk).withdraw_credit_release(manager)
        held = Delivery.objects.get(pk=held.pk)
        self.assertEqual((held.credit_released_by_id, held.credit_released_at, held.credit_released_for,
                          held.credit_release_reason), (None, None, None, ""))
        with self.assertRaisesMessage(ValidationError, "Accounts let it past their credit first"):
            held.post(by=clerk)
        held.release_credit(manager, "Cheque cleared")
        Delivery.objects.get(pk=held.pk).post(by=clerk)
        with self.assertRaisesMessage(ValidationError, "has gone: what let it go stands with it"):
            Delivery.objects.get(pk=held.pk).withdraw_credit_release(manager)

    def test_a_release_is_whole_or_not_there(self):
        from django.db import IntegrityError, transaction
        from django.utils import timezone

        held = self.load("10")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Delivery.objects.filter(pk=held.pk).update(credit_released_at=timezone.now())

    # -- the release: what goes -------------------------------------------------------------------------

    def test_accounts_let_it_go_saying_why_and_the_stores_ship_it(self):
        login = self.people()
        manager, accounts = login("accounts", "AR Manager")
        _, stores = login("stores", "Warehouse Staff")
        self.credit(limit="500")
        held = self.load("10")
        base = f"/api/sales/deliveries/{held.pk}/"
        released = accounts.post(base + "release_credit/", {"reason": "Cheque  for 5,000 in hand"}, format="json")
        self.assertEqual(released.status_code, 200, released.content)
        self.assertEqual((released.data["credit_released_by_name"], released.data["credit_released_for"],
                          released.data["credit_release_reason"]), ("accounts", "1000.00", "Cheque for 5,000 in hand"))
        # Cut down on the lorry, it owes less than it was let go for, and goes.
        line = held.lines.get()
        line.quantity_shipped = Decimal("8")
        line.save()
        went = stores.post(base + "post_delivery/", {}, format="json")
        self.assertEqual(went.status_code, 200, went.content)
        held.refresh_from_db()
        self.assertEqual((held.posted, held.credit_released_by_id, held.credit_released_for,
                          held.credit_release_reason),
                         (True, manager.pk, Decimal("1000.00"), "Cheque for 5,000 in hand"))
        # A load the credit does not refuse goes without anyone's word.
        self.credit()
        free = self.load("5")
        self.assertEqual(stores.post(f"/api/sales/deliveries/{free.pk}/post_delivery/", {}, format="json").status_code,
                         200)
        free.refresh_from_db()
        self.assertEqual((free.credit_released_by_id, free.credit_release_reason), (None, ""))
