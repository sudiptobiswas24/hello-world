"""
Returnable packaging (depth): pallets out on deliveries and back, a supplier's jumbo bags in on receipts and back,
the balance per party and the deposit, each movement's reverse. Driven through the API as the Stores Manager and
Warehouse Staff. Numbers worked in /home/user/work/calc_w1-inv/packaging.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import Party

from .packaging import PackagingMovement, PackagingType, cancel_for_document, record_for_document

D = Decimal


class ReturnablePackagingTests(TestCase):
    def setUp(self):
        call_command("setup_roles", verbosity=0)
        self.customer = Party.objects.create(code="C-ANNAPURNA", name="Annapurna Cements")
        self.vendor = Party.objects.create(code="V-RELPOLY", name="Reliance Polymers")
        self.stores = self.client_as("Stores Manager")
        self.staff = self.client_as("Warehouse Staff")
        self.today = timezone.localdate()

    def client_as(self, role):
        user = User.objects.create_user("api_" + role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        client.user = user
        return client

    def ok(self, response, status=200):
        self.assertEqual(response.status_code, status, getattr(response, "data", response))
        return response.data

    def move(self, client, packaging, party, direction, quantity, days_ago=0, **more):
        return client.post("/api/inventory/packaging-movements/", {
            "packaging": packaging, "party": party.pk, "direction": direction, "quantity": quantity,
            "moved_on": str(self.today - datetime.timedelta(days=days_ago)), **more}, format="json")

    def balance(self, client, party):
        rows = self.ok(client.get("/api/inventory/packaging-movements/balances/", {"party": party.pk}))
        return {row["packaging_code"]: row for row in rows}

    def test_pallets_out_and_back_with_their_deposit_and_each_reverse(self):
        refused = self.staff.post("/api/inventory/packaging-types/", {"code": "PAL", "name": "Pallet"}, format="json")
        self.assertEqual(refused.status_code, 403, "the store's head sets packaging and its deposit")
        pallet = self.ok(self.stores.post("/api/inventory/packaging-types/", {
            "code": "PAL", "name": "Wooden pallet 1200x1000", "deposit_per_unit": "250.00"}, format="json"), 201)["id"]
        first = self.ok(self.move(self.staff, pallet, self.customer, "sent", 40, days_ago=3, document="DL-2026-00041"),
                        201)
        self.assertEqual(first["deposit_amount"], "10000.00")
        self.ok(self.stores.patch(f"/api/inventory/packaging-types/{pallet}/", {"deposit_per_unit": "300.00"},
                                  format="json"))
        self.ok(self.move(self.staff, pallet, self.customer, "sent", 10, days_ago=2, document="DL-2026-00042"), 201)
        row = self.balance(self.staff, self.customer)["PAL"]
        self.assertEqual((row["ours_with_them"], row["deposit_ours"]), (50, D("13000.00")),
                         "each movement kept the rate it was made at")

        too_many = self.move(self.staff, pallet, self.customer, "back", 51)
        self.assertEqual(too_many.status_code, 400)
        self.assertIn("holds 50 of our PAL", str(too_many.data))
        back = self.ok(self.move(self.staff, pallet, self.customer, "back", 45, days_ago=1), 201)
        self.assertEqual(back["deposit_amount"], "-11500.00", "the earliest units' deposits are refunded first")
        row = self.balance(self.staff, self.customer)["PAL"]
        self.assertEqual((row["ours_with_them"], row["deposit_ours"]), (5, D("1500.00")))

        # Dated before what it follows: refused, so the replay reads them in the order they happened.
        early = self.move(self.staff, pallet, self.customer, "back", 1, days_ago=5)
        self.assertEqual(early.status_code, 400)
        self.assertIn("not dated before it", str(early.data))

        # The reverse: no edit, no delete; cancelled, in the order the forward ran.
        url = f"/api/inventory/packaging-movements/{first['id']}/"
        self.assertEqual(self.stores.patch(url, {"quantity": 30}, format="json").status_code, 405)
        self.assertIn(self.stores.delete(url).status_code, (403, 405))
        self.assertTrue(PackagingMovement.objects.filter(pk=first["id"]).exists())
        self.assertEqual(self.staff.post(url + "cancel/", {"reason": "wrong customer"}, format="json").status_code,
                         403, "cancelling is the store's head's")
        refused = self.stores.post(url + "cancel/", {"reason": "wrong customer"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("cancel it first", str(refused.data))
        self.ok(self.stores.post(f"/api/inventory/packaging-movements/{back['id']}/cancel/",
                                 {"reason": "counted twice"}, format="json"))
        row = self.balance(self.stores, self.customer)["PAL"]
        self.assertEqual((row["ours_with_them"], row["deposit_ours"]), (50, D("13000.00")))
        self.ok(self.stores.post(url + "cancel/", {"reason": "wrong customer"}, format="json"))
        row = self.balance(self.stores, self.customer)["PAL"]
        self.assertEqual((row["ours_with_them"], row["deposit_ours"]), (10, D("3000.00")))
        again = self.stores.post(url + "cancel/", {"reason": "again"}, format="json")
        self.assertEqual(again.status_code, 400)

    def test_a_suppliers_jumbo_bags_in_on_a_receipt_and_back_through_the_hooks(self):
        bags = PackagingType.objects.create(code="JB", name="Jumbo bag 1 t")
        made = record_for_document(self.vendor, "GRN-2026-00007", [(bags, 100)], "received")
        self.assertEqual([m.direction for m in made], ["received"])
        record_for_document(self.vendor, "RTV-2026-00002", [(bags, 60)], "returned")
        row = self.balance(self.stores, self.vendor)["JB"]
        self.assertEqual((row["theirs_with_us"], row["ours_with_them"], row["deposit_theirs"]), (40, 0, D("0.00")))
        with self.assertRaisesMessage(ValidationError, "We hold 40 of Reliance Polymers's JB"):
            record_for_document(self.vendor, "RTV-2026-00003", [(bags, 41)], "returned")
        # The receipt reversed: what came in with it cannot be cancelled while the bags sent back against it stand.
        with self.assertRaisesMessage(ValidationError, "cancel it first"):
            cancel_for_document("GRN-2026-00007", "receipt reversed")
        cancel_for_document("RTV-2026-00002", "return reversed")
        cancel_for_document("GRN-2026-00007", "receipt reversed")
        self.assertEqual(self.balance(self.stores, self.vendor), {})
        self.assertFalse(PackagingMovement.objects.filter(cancelled_at__isnull=True).exists())

    def test_what_a_movement_refuses(self):
        pallet = PackagingType.objects.create(code="PAL", name="Pallet", deposit_per_unit=D("250"))
        cases = [
            ({"direction": "sent", "quantity": 0}, "quantity"),
            ({"direction": "back", "quantity": 1}, "holds 0 of our PAL"),
            ({"direction": "sent", "quantity": 1, "moved_on": str(self.today + datetime.timedelta(days=1))},
             "not dated"),
            ({"direction": "back", "quantity": 1, "deposit_rate": "10.00"}, "takes no rate of its own"),
        ]
        for body, words in cases:
            with self.subTest(words):
                response = self.staff.post("/api/inventory/packaging-movements/", {
                    "packaging": pallet.pk, "party": self.customer.pk, **body}, format="json")
                self.assertEqual(response.status_code, 400)
                self.assertIn(words, str(response.data))
        pallet.is_active = False
        pallet.save()
        response = self.move(self.staff, pallet.pk, self.customer, "sent", 1)
        self.assertIn("no longer in use", str(response.data))
        PackagingMovement.objects.create(packaging=PackagingType.objects.create(code="CORE", name="Paper core"),
                                         party=self.customer, direction="sent", quantity=3, moved_on=self.today)
        with self.assertRaisesMessage(ValidationError, "mark it inactive instead"):
            PackagingType.objects.get(code="CORE").delete()

    def test_who_may_read_and_move(self):
        rep = self.client_as("Sales Rep")
        self.assertEqual(rep.get("/api/inventory/packaging-movements/balances/").status_code, 403)
        self.assertEqual(self.staff.get("/api/inventory/packaging-movements/balances/").status_code, 200)
        self.assertEqual(self.staff.get("/api/inventory/packaging-types/").status_code, 200)


class ADecreaseIsNotCancelledUnderALaterOne(ReturnablePackagingTests):
    """
    The review of the packaging ledger: a decrease could be cancelled while a later decrease stood, whose refund had
    been replayed with the cancelled one taking the cheap units first; the deposit register then refunded more than
    was charged. Numbers in /home/user/work/calc_w1-inv-fix/review_findings.py.
    """

    test_pallets_out_and_back_with_their_deposit_and_each_reverse = None
    test_a_suppliers_jumbo_bags_in_on_a_receipt_and_back_through_the_hooks = None
    test_what_a_movement_refuses = None
    test_who_may_read_and_move = None

    def test_the_later_decrease_is_cancelled_first(self):
        crate = PackagingType.objects.create(code="CRT", name="Crate", deposit_per_unit=D("5"))
        self.ok(self.move(self.staff, crate.pk, self.customer, "sent", 10, days_ago=4), 201)
        self.ok(self.move(self.staff, crate.pk, self.customer, "sent", 10, days_ago=3, deposit_rate="8"), 201)
        first = self.ok(self.move(self.staff, crate.pk, self.customer, "back", 10, days_ago=2), 201)
        second = self.ok(self.move(self.staff, crate.pk, self.customer, "back", 5, days_ago=1), 201)
        self.assertEqual((first["deposit_amount"], second["deposit_amount"]), ("-50.00", "-40.00"))

        refused = self.stores.post(f"/api/inventory/packaging-movements/{first['id']}/cancel/",
                                   {"reason": "booked twice"}, format="json")
        self.assertEqual(refused.status_code, 400, refused.data)
        self.assertIn("cancel it first", str(refused.data))
        row = self.balance(self.staff, self.customer)["CRT"]
        self.assertEqual((row["ours_with_them"], row["deposit_ours"]), (5, D("40.00")))

        # In the order the forward ran, each reverse stands and the deposit is what was charged less refunded.
        self.ok(self.stores.post(f"/api/inventory/packaging-movements/{second['id']}/cancel/",
                                 {"reason": "booked twice"}, format="json"))
        self.ok(self.stores.post(f"/api/inventory/packaging-movements/{first['id']}/cancel/",
                                 {"reason": "booked twice"}, format="json"))
        row = self.balance(self.staff, self.customer)["CRT"]
        self.assertEqual((row["ours_with_them"], row["deposit_ours"]), (20, D("130.00")))
        whole = self.ok(self.move(self.staff, crate.pk, self.customer, "back", 20), 201)
        self.assertEqual(whole["deposit_amount"], "-130.00")
        self.assertNotIn("CRT", self.balance(self.staff, self.customer), "nothing held, no deposit left either way")
