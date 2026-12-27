"""
Transport on the dispatch, and the freight bill matched to it: the lorry
receipt and vehicle recorded after the truck left, carried onto the
e-way bill, and a delivery charged for once.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.sales.tests_base import SalesTestCase

from .freight import carry, unbilled_freight
from .models import Bill, BillLine


class FreightCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.carrier = Party.objects.create(code="T-1", name="Deccan Roadways")
        PartyRoleAssignment.objects.create(party=self.carrier, role=PartyRole.VENDOR)
        order = self.make_order("10", "100")
        self.delivery = self.ship(order, "10")
        self.delivery.record_transport(self.carrier, "LR-5521", datetime.date(2026, 3, 2), "mh 12 ab 1234")

    def freight_bill(self, vendor=None):
        bill = Bill.objects.create(vendor=vendor or self.carrier, bill_date=datetime.date(2026, 3, 31),
                                   payable_account=self.ar)
        BillLine.objects.create(bill=bill, description="Freight, March", quantity=Decimal("1"),
                                unit_price=Decimal("4500"), expense_account=self.cogs)
        return bill


class FreightTests(FreightCase):
    def test_recorded_after_shipping_and_listed_until_billed(self):
        self.delivery.refresh_from_db()
        self.assertEqual((self.delivery.posted, self.delivery.lr_number, self.delivery.vehicle_number),
                         (True, "LR-5521", "MH12AB1234"))
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)], [self.delivery.number])
        carry(self.freight_bill(), self.delivery)
        self.assertEqual(unbilled_freight(self.carrier), [])

    def test_charged_for_once_and_only_by_its_carrier(self):
        carry(self.freight_bill(), self.delivery)
        with self.assertRaisesMessage(ValidationError, "charged for on"):
            carry(self.freight_bill(), self.delivery)
        other = Party.objects.create(code="T-2", name="Other Lines")
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.VENDOR)
        with self.assertRaisesMessage(ValidationError, "went with T-1 - Deccan Roadways"):
            carry(self.freight_bill(vendor=other), self.delivery)

    def test_over_the_api_as_dispatch_and_accounts(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)

        def as_(role):
            user = User.objects.create_user("api-" + role.replace(" ", "-").lower())
            user.groups.add(Group.objects.get(name=role))
            client = APIClient()
            client.force_authenticate(user)
            return client

        dispatch = as_("Warehouse Staff")
        recorded = dispatch.post(f"/api/sales/deliveries/{self.delivery.pk}/transport/", {
            "transporter": self.carrier.pk, "lr_number": "LR-9", "lr_date": "2026-03-03", "vehicle_number": "MH12CD5678"},
            format="json")
        self.assertEqual(recorded.status_code, 200, recorded.content)
        self.assertEqual((recorded.json()["lr_number"], recorded.json()["transporter_name"]), ("LR-9", "Deccan Roadways"))
        accounts = as_("AP Manager")
        [row] = accounts.get("/api/purchasing/purchasing-reports/unbilled-freight/").json()
        self.assertEqual(row["lr_number"], "LR-9")
        bill = self.freight_bill()
        carried = accounts.post(f"/api/purchasing/bills/{bill.pk}/carried/", {"delivery": self.delivery.pk}, format="json")
        self.assertEqual(carried.status_code, 200, carried.content)
        self.assertEqual([row["number"] for row in carried.json()["carried"]], [self.delivery.number])
        self.assertEqual(accounts.get("/api/purchasing/purchasing-reports/unbilled-freight/").json(), [])
        off = accounts.delete(f"/api/purchasing/bills/{bill.pk}/carried/?delivery={self.delivery.pk}")
        self.assertEqual(off.json()["carried"], [])

    def test_signed_for_after_it_arrived_and_listed_until_then(self):
        with self.assertRaisesMessage(ValidationError, "arrived after it left"):
            self.delivery.record_receipt(datetime.date(2026, 2, 1), "Stores, Acme")
        self.assertEqual(self.delivery.sales_order.deliveries.filter(received_on__isnull=True).count(), 1)
        self.delivery.record_receipt(datetime.date(2026, 3, 4), "Stores, Acme", "GRN-881")
        self.delivery.refresh_from_db()
        self.assertEqual((self.delivery.received_on, self.delivery.receipt_reference),
                         (datetime.date(2026, 3, 4), "GRN-881"))


class FreightTheCustomerPaysTests(FreightCase):
    """
    O832: goods sent ex works or to pay, where the customer pays the transporter, are not the plant's to pay for. The
    delivery is not offered in the freight bill's picker and is refused if carried; one sent on paid or FOR terms
    (or none named) is the plant's as before.
    """

    def sent_on(self, terms, number):
        from apps.accounting.trade_terms import FreightTerms

        order = self.make_order("1", "100")
        order.freight_terms = getattr(FreightTerms, terms)
        order.save()
        delivery = self.ship(order, "1")
        delivery.record_transport(self.carrier, f"LR-{number}", datetime.date(2026, 3, 2), "mh 12 ab 1234")
        return delivery

    def test_ex_works_and_to_pay_are_neither_listed_nor_carried(self):
        to_pay, ex_works, paid = self.sent_on("TO_PAY", 1), self.sent_on("EX_WORKS", 2), self.sent_on("PAID", 3)
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)],
                         [self.delivery.number, paid.number])
        bill = self.freight_bill()
        for delivery, words in ((to_pay, "to pay terms: the customer pays the transporter"),
                                (ex_works, "ex works terms: the customer pays the transporter")):
            with self.assertRaisesMessage(ValidationError, words):
                carry(bill, delivery)
        carry(bill, paid)
        self.assertEqual(list(bill.carried.values_list("delivery", flat=True)), [paid.pk])

    def test_over_the_api_as_accounts(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap")
        user.groups.add(Group.objects.get(name="AP Manager"))
        accounts = APIClient()
        accounts.force_authenticate(user)
        to_pay = self.sent_on("TO_PAY", 1)
        listed = accounts.get("/api/purchasing/purchasing-reports/unbilled-freight/").json()
        self.assertEqual([row["number"] for row in listed], [self.delivery.number])
        refused = accounts.post(f"/api/purchasing/bills/{self.freight_bill().pk}/carried/", {"delivery": to_pay.pk},
                                format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("the customer pays the transporter", str(refused.json()))


class PostedFreightBillStandsTests(FreightCase):
    """O723: what a posted freight bill charges for is part of it; neither direction changes it."""

    def posted_bill_carrying(self):
        bill = self.freight_bill()
        carry(bill, self.delivery)
        bill.post()
        bill.refresh_from_db()
        return bill

    def test_a_delivery_is_not_added_to_a_posted_bill(self):
        bill = self.freight_bill()
        bill.post()
        with self.assertRaisesMessage(ValidationError, "is posted: what it charges for stands, so no delivery is "
                                                       "added to it"):
            carry(bill, self.delivery)
        self.assertEqual(bill.carried.count(), 0)
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)], [self.delivery.number])

    def test_a_delivery_is_not_taken_off_a_posted_bill(self):
        from .freight import uncarry

        bill = self.posted_bill_carrying()
        with self.assertRaisesMessage(ValidationError, "so no delivery is taken off it. For a charge made in error, "
                                                       "raise a debit note on it naming the delivery"):
            uncarry(bill, self.delivery)
        self.assertEqual([row.delivery_id for row in bill.carried.all()], [self.delivery.pk])
        self.assertEqual(unbilled_freight(self.carrier), [])

    def test_a_draft_still_takes_and_gives_back(self):
        from .freight import uncarry

        bill = self.freight_bill()
        carry(bill, self.delivery)
        uncarry(bill, self.delivery)
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)], [self.delivery.number])
        carry(bill, self.delivery)
        bill.delete()
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)], [self.delivery.number])

    def test_over_the_api_as_accounts_both_ways_refused_once_posted(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap-freight")
        user.groups.add(Group.objects.get(name="AP Manager"))
        accounts = APIClient()
        accounts.force_authenticate(user)
        bill = self.posted_bill_carrying()
        off = accounts.delete(f"/api/purchasing/bills/{bill.pk}/carried/?delivery={self.delivery.pk}")
        self.assertEqual(off.status_code, 400, off.content)
        self.assertIn("taken off it", str(off.json()))
        other = self.freight_bill()
        other.post()
        on = accounts.post(f"/api/purchasing/bills/{other.pk}/carried/", {"delivery": self.delivery.pk},
                           format="json")
        self.assertEqual(on.status_code, 400, on.content)
        self.assertIn("added to it", str(on.json()))
        self.assertEqual([row.delivery_id for row in bill.carried.all()], [self.delivery.pk])


class FreightTakenBackTests(FreightCase):
    """
    Review of w2-pur, finding 7 (calc_w2-pur/review_scenarios.py, F7). Delivery D carried on Deccan's March bill
    (4,500.00), posted. It was carried in error: a debit note on the March bill naming D takes the charge back; once
    the note posts (March left 4,500.00 - 4,500.00 = 0.00), D reads unbilled and may be carried on the bill that owes
    it. Refusals first.
    """

    def setUp(self):
        super().setUp()
        self.march = self.freight_bill()
        carry(self.march, self.delivery)
        self.march.post()
        self.march.refresh_from_db()

    def note(self):
        return self.march.create_debit_note(memo="carried in error", post=False)

    def april(self):
        bill = self.freight_bill()
        bill.bill_date = datetime.date(2026, 4, 30)
        bill.save()
        return bill

    def test_refused_on_anything_but_a_draft_note_of_the_bill_that_charged_it(self):
        from .freight import release

        with self.assertRaisesMessage(ValidationError, "A charge is taken back on a debit note of the freight bill"):
            release(self.april(), self.delivery)
        other = self.freight_bill()
        other.post()
        other.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, f"{self.delivery.number} is not charged for on {other.number}"):
            release(other.create_debit_note(post=False), self.delivery)
        note = self.note()
        release(note, self.delivery)
        second = Bill.objects.create(vendor=self.carrier, bill_date=datetime.date(2026, 3, 31),
                                     payable_account=self.ar, debits=self.march)
        with self.assertRaisesMessage(ValidationError, "is taken back on"):
            release(second, self.delivery)
        second.delete()
        note.post()
        with self.assertRaisesMessage(ValidationError, "is posted: what it charges for stands"):
            release(note, self.delivery)

    def test_while_the_note_is_a_draft_the_charge_stands(self):
        from .freight import release, unrelease

        note = self.note()
        release(note, self.delivery)
        self.assertEqual(unbilled_freight(self.carrier), [])
        with self.assertRaisesMessage(ValidationError, f"is charged for on {self.march.number} already, until"):
            carry(self.april(), self.delivery)
        unrelease(note, self.delivery)  # the reverse: off the draft, the charge stands as it did
        self.assertEqual(note.released.count(), 0)
        release(note, self.delivery)
        note.delete()  # the delete path: the draft note goes, and what it named with it
        from .freight import FreightRelease

        self.assertEqual(FreightRelease.objects.count(), 0)
        self.assertEqual(unbilled_freight(self.carrier), [])

    def test_a_posted_note_stands_and_its_bill_must_be_the_one_charged(self):
        from .freight import release, unrelease

        other = self.freight_bill()
        other.post()
        note = self.note()
        release(note, self.delivery)
        # The draft's bill changed after it named D (in code: the API keeps `debits` as the note was raised).
        Bill.objects.filter(pk=note.pk).update(debits=other)
        with self.assertRaisesMessage(ValidationError, "not on the bill it corrects: take it off the note first"):
            Bill.objects.get(pk=note.pk).post()
        Bill.objects.filter(pk=note.pk).update(debits=self.march)
        note = Bill.objects.get(pk=note.pk)
        note.post()
        with self.assertRaisesMessage(ValidationError, "is posted: what it charges for stands, so no delivery is "
                                                       "taken off it"):
            unrelease(note, self.delivery)

    def test_taken_back_it_is_unbilled_and_carried_on_the_bill_that_owes_it(self):
        from .freight import release

        note = self.note()
        release(note, self.delivery)
        note.post()
        march = Bill.objects.get(pk=self.march.pk)
        self.assertEqual((note.total(), march.total() - march.amount_debited()), (Decimal("4500.00"), Decimal("0.00")))
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)], [self.delivery.number])
        april = self.april()
        carry(april, self.delivery)
        self.assertEqual(unbilled_freight(self.carrier), [])
        with self.assertRaisesMessage(ValidationError, f"is charged for on {april.number or 'another bill'} already."):
            carry(self.freight_bill(), self.delivery)
        # March still says what it charged for, and that it was taken back.
        self.assertEqual([row.delivery_id for row in march.carried.all()], [self.delivery.pk])

    def test_over_the_api_as_accounts(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap-freight-back")
        user.groups.add(Group.objects.get(name="AP Manager"))
        accounts = APIClient()
        accounts.force_authenticate(user)
        note = self.note()
        read = accounts.get(f"/api/purchasing/bills/{note.pk}/").json()
        self.assertEqual(read["releasable"], [{"delivery": self.delivery.pk, "number": self.delivery.number,
                                                "lr_number": "LR-5521"}])
        named = accounts.post(f"/api/purchasing/bills/{note.pk}/released/", {"delivery": self.delivery.pk},
                              format="json")
        self.assertEqual(named.status_code, 200, named.content)
        self.assertEqual(([row["number"] for row in named.json()["released"]], named.json()["releasable"]),
                         ([self.delivery.number], []))
        off = accounts.delete(f"/api/purchasing/bills/{note.pk}/released/?delivery={self.delivery.pk}")
        self.assertEqual((off.status_code, off.json()["released"]), (200, []))
        accounts.post(f"/api/purchasing/bills/{note.pk}/released/", {"delivery": self.delivery.pk}, format="json")
        posted = accounts.post(f"/api/purchasing/bills/{note.pk}/post_bill/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        march = accounts.get(f"/api/purchasing/bills/{self.march.pk}/").json()
        self.assertEqual([(row["number"], row["taken_back_on"]) for row in march["carried"]],
                         [(self.delivery.number, Bill.objects.get(pk=note.pk).number)])
        found = accounts.get("/api/purchasing/purchasing-reports/unbilled-freight/",
                             {"transporter": self.carrier.pk, "search": "LR-55"}).json()
        self.assertEqual([(row["id"], row["number"]) for row in found], [(self.delivery.pk, self.delivery.number)])
        self.assertEqual(accounts.get("/api/purchasing/purchasing-reports/unbilled-freight/",
                                      {"search": "nothing-like-it"}).json(), [])
        april = self.april()
        on = accounts.post(f"/api/purchasing/bills/{april.pk}/carried/", {"delivery": self.delivery.pk}, format="json")
        self.assertEqual(on.status_code, 200, on.content)
        store = User.objects.create_user("store-freight")
        store.groups.add(Group.objects.get(name="Warehouse Staff"))
        stores = APIClient()
        stores.force_authenticate(store)
        self.assertEqual(stores.delete(f"/api/purchasing/bills/{april.pk}/carried/?delivery={self.delivery.pk}")
                         .status_code, 403)

    def test_the_whole_bill_debited_on_the_screen_takes_its_deliveries_back(self):
        """The Debit note button's call: {"take_back": [...]}, named before the note posts, in one step."""
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap-freight-note")
        user.groups.add(Group.objects.get(name="AP Manager"))
        accounts = APIClient()
        accounts.force_authenticate(user)
        stray = self.ship(self.make_order("5", "100"), "5")  # charged on no freight bill
        refused = accounts.post(f"/api/purchasing/bills/{self.march.pk}/debit_note/",
                                {"take_back": [self.delivery.pk, stray.pk]}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn(f"{stray.number} is not charged for on {self.march.number}", str(refused.content))
        self.assertEqual(Bill.objects.filter(debits=self.march).count(), 0)  # nothing of it stays
        note = accounts.post(f"/api/purchasing/bills/{self.march.pk}/debit_note/",
                             {"take_back": [self.delivery.pk]}, format="json")
        self.assertEqual(note.status_code, 200, note.content)
        self.assertEqual((note.json()["posted"], note.json()["total"], [row["number"] for row in note.json()["released"]]),
                         (True, "4500.00", [self.delivery.number]))
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)], [self.delivery.number])


class FreightBillDebitedWholeTests(FreightCase):
    """
    The probe's case (review of w2-pur, finding 7): a debit note that leaves the March bill at nothing takes back
    every delivery it charges, named or not; a note that leaves something takes back only what it names. Worked in
    calc_w2-pur/review_scenarios.py F7b: whole 4,500.00 leaves 0.00; half 2,250.00 leaves 2,250.00; the last 2,250.00
    leaves 0.00.
    """

    def setUp(self):
        super().setUp()
        self.second = self.ship(self.make_order("4", "100"), "4")
        self.second.record_transport(self.carrier, "LR-5522", datetime.date(2026, 3, 3), "mh 12 ab 1234")
        self.march = self.freight_bill()
        carry(self.march, self.delivery)
        carry(self.march, self.second)
        self.march.post()
        self.march.refresh_from_db()

    def unbilled(self):
        return [row["number"] for row in unbilled_freight(self.carrier)]

    def test_the_whole_bill_debited_takes_back_every_delivery_it_charges(self):
        note = self.march.create_debit_note(memo="carried in error")
        self.assertEqual((note.posted, note.total(), self.march.total() - self.march.amount_debited()),
                         (True, Decimal("4500.00"), Decimal("0.00")))
        self.assertEqual(sorted(self.unbilled()), sorted([self.delivery.number, self.second.number]))
        self.assertEqual(sorted(note.released.values_list("charge__delivery__number", flat=True)),
                         sorted([self.delivery.number, self.second.number]))
        april = self.freight_bill()
        april.bill_date = datetime.date(2026, 4, 30)
        april.save()
        carry(april, self.delivery)
        self.assertEqual(self.unbilled(), [self.second.number])

    def test_part_of_it_takes_back_nothing_unnamed_and_its_last_note_the_rest(self):
        line = self.march.lines.get()
        half = self.march.create_debit_note(memo="rate too high", quantities={line: Decimal("0.5")})
        self.assertEqual((half.total(), self.march.total() - self.march.amount_debited()),
                         (Decimal("2250.00"), Decimal("2250.00")))
        self.assertEqual(self.unbilled(), [])
        self.assertEqual(half.released.count(), 0)
        last = self.march.create_debit_note(memo="carried in error after all")
        self.assertEqual((last.total(), self.march.total() - self.march.amount_debited()),
                         (Decimal("2250.00"), Decimal("0.00")))
        self.assertEqual(sorted(self.unbilled()), sorted([self.delivery.number, self.second.number]))
        self.assertEqual(last.released.count(), 2)

    def test_a_charge_a_draft_named_moves_to_the_note_that_debits_the_rest(self):
        from .freight import release

        # A draft gives back nothing yet (drafts count against what is left), so only one that gives back nothing
        # can wait while another note debits the whole bill.
        draft = Bill.objects.create(vendor=self.carrier, bill_date=datetime.date(2026, 3, 31),
                                    payable_account=self.ar, debits=self.march)
        release(draft, self.delivery)
        typed = self.march.create_debit_note(memo="carried in error")
        self.assertEqual(typed.total(), Decimal("4500.00"))
        self.assertEqual(sorted(typed.released.values_list("charge__delivery__number", flat=True)),
                         sorted([self.delivery.number, self.second.number]))
        self.assertEqual(draft.released.count(), 0)
        self.assertEqual(sorted(self.unbilled()), sorted([self.delivery.number, self.second.number]))
