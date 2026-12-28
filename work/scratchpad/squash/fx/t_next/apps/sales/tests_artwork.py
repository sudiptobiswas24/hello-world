"""
Artwork approval (artwork.py; calc_w2-sal/part2_scenarios.py, SAMPLES AND ARTWORK): the gate before a printed
bag's production order is released, refusals first, then each step and its way back.
"""

import datetime

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .artwork import Artwork, ArtworkVersion, VersionStatus, refuse_unapproved_artwork
from .tests_base import SalesTestCase, carries_every_customer
from .tests_tenders import person

SENT = datetime.date(2026, 5, 4)
ANSWERED = datetime.date(2026, 5, 6)


class ArtworkTestCase(SalesTestCase):
    def artwork(self, customer=None):
        return Artwork.objects.create(customer=customer or self.customer, item=self.item, title="Acme 50 kg print")

    def version(self, artwork, changes="First drawing: brand, grade, BIS mark"):
        return ArtworkVersion.objects.create(artwork=artwork, changes=changes, file_reference="acme-50.pdf")

    def approved(self, artwork):
        version = self.version(artwork)
        version.send(SENT)
        version.decide(True, "Mr Rao", on_date=ANSWERED)
        return version


class ArtworkRefusalTests(ArtworkTestCase):
    def test_a_bag_with_artwork_and_nothing_approved_is_not_released(self):
        artwork = self.artwork()
        with self.assertRaisesMessage(ValidationError, "has no version sent"):
            refuse_unapproved_artwork(self.item, self.customer)
        version = self.version(artwork)
        with self.assertRaisesMessage(ValidationError, "has no version sent"):
            refuse_unapproved_artwork(self.item, self.customer)
        version.send(SENT)
        with self.assertRaisesMessage(ValidationError, "v1 is sent to the customer, not approved by the customer"):
            refuse_unapproved_artwork(self.item, self.customer)
        version.decide(False, "Mr Rao", "The grade is to be printed in red", on_date=ANSWERED)
        with self.assertRaisesMessage(ValidationError, "v1 is rejected by the customer"):
            refuse_unapproved_artwork(self.item)

    def test_an_answer_says_who_gave_it_and_a_rejection_says_why(self):
        version = self.version(self.artwork())
        with self.assertRaisesMessage(ValidationError, "only a version sent to the customer"):
            version.decide(True, "Mr Rao", on_date=ANSWERED)
        version.send(SENT)
        with self.assertRaisesMessage(ValidationError, "Who at the customer gave the answer"):
            version.decide(True, "  ", on_date=ANSWERED)
        with self.assertRaisesMessage(ValidationError, "Say what the customer asked to change"):
            version.decide(False, "Mr Rao", on_date=ANSWERED)
        with self.assertRaisesMessage(ValidationError, "was sent on 04 May 2026"):
            version.decide(True, "Mr Rao", on_date=datetime.date(2026, 5, 3))

    def test_what_went_to_the_customer_stays_as_it_went(self):
        artwork = self.artwork()
        version = self.version(artwork)
        version.send(SENT)
        version.changes = "Something else"
        with self.assertRaisesMessage(ValidationError, "has gone to the customer as it is: draw a new version"):
            version.save()
        with self.assertRaisesMessage(ValidationError, "it stays, as the record of what they saw"):
            ArtworkVersion.objects.get(pk=version.pk).delete()
        with self.assertRaisesMessage(ValidationError, "v1 is still sent to the customer"):
            self.version(artwork, "A second drawing")

    def test_only_the_latest_version_is_answered_or_withdrawn(self):
        artwork = self.artwork()
        first = self.version(artwork)
        first.send(SENT)
        first.decide(False, "Mr Rao", "Grade in red", on_date=ANSWERED)
        second = self.version(artwork, "Grade in red")
        second.send(ANSWERED)
        first.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "followed by a later version"):
            first.withdraw_decision("Asked by mistake")

    def test_the_bag_and_customer_of_an_artwork_with_versions_stand(self):
        artwork = self.artwork()
        self.version(artwork)
        other = Party.objects.create(code="C-2", name="Bharat Cement")
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)
        artwork.customer = other
        with self.assertRaisesMessage(ValidationError, "make a new artwork for another"):
            artwork.save()

    def test_one_active_artwork_a_customer_bag(self):
        self.artwork()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.artwork()


class ArtworkGateTests(ArtworkTestCase):
    def test_approved_releases_and_each_way_back_closes_the_gate_again(self):
        artwork = self.artwork()
        version = self.approved(artwork)
        refuse_unapproved_artwork(self.item, self.customer)
        self.assertEqual((version.decided_by, version.decided_on), ("Mr Rao", ANSWERED))

        # The customer takes their word back: it waits on them again.
        with self.assertRaisesMessage(ValidationError, "Say why the answer is withdrawn"):
            version.withdraw_decision("")
        version.withdraw_decision("Their new brand manager wants to see it")
        with self.assertRaisesMessage(ValidationError, "v1 is sent to the customer"):
            refuse_unapproved_artwork(self.item, self.customer)
        version.decide(True, "Ms Iyer", on_date=ANSWERED)
        refuse_unapproved_artwork(self.item, self.customer)

        # A new drawing in the plant's hands changes nothing until it is sent; sent, printing waits on its answer.
        drawn = self.version(artwork, "New BIS licence number")
        refuse_unapproved_artwork(self.item, self.customer)
        drawn.send(ANSWERED)
        with self.assertRaisesMessage(ValidationError, "v2 is sent to the customer"):
            refuse_unapproved_artwork(self.item, self.customer)
        drawn.unsend()
        refuse_unapproved_artwork(self.item, self.customer)
        drawn.delete()
        self.assertEqual(artwork.latest(), version)

    def test_a_bag_with_no_artwork_on_record_passes_and_a_retired_one_closes_the_gate(self):
        # Review of w2-sal: an inactive artwork passed, so a rep (who holds change_artwork) switching off an
        # artwork whose v2 waited on the customer opened the gate. Retired, the customer's bag waits for the
        # artwork it prints now, recorded and approved (calc_w2-sal/review_fix.py, W).
        refuse_unapproved_artwork(self.item, self.customer)
        artwork = self.artwork()
        self.approved(artwork)
        self.version(artwork, "New BIS licence number").send(ANSWERED)
        artwork.is_active = False
        artwork.save()
        with self.assertRaisesMessage(ValidationError, "Acme 50 kg print (WDG-1 - Widget) was retired"):
            refuse_unapproved_artwork(self.item, self.customer)
        refuse_unapproved_artwork(self.item)  # a stock run names no customer whose print it carries
        self.approved(Artwork.objects.create(customer=self.customer, item=self.item, title="Acme 50 kg, 2027"))
        refuse_unapproved_artwork(self.item, self.customer)

    def test_a_stock_order_asks_every_customer_who_has_the_bag_printed(self):
        self.approved(self.artwork())
        other = Party.objects.create(code="C-2", name="Bharat Cement")
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)
        self.version(self.artwork(other)).send(SENT)
        refuse_unapproved_artwork(self.item, self.customer)
        with self.assertRaisesMessage(ValidationError, "v1 is sent to the customer"):
            refuse_unapproved_artwork(self.item)


class ArtworkOverTheApiTests(ArtworkTestCase):
    def test_a_rep_draws_sends_and_records_the_answer_and_a_planner_reads_the_gate(self):
        call_command("setup_roles", verbosity=0)
        rita = person("Sales Rep", "rita")
        carries_every_customer(rita)
        rep = APIClient()
        rep.force_authenticate(rita)
        made = rep.post("/api/sales/artworks/", {"customer": self.customer.pk, "item": self.item.pk,
                                                 "title": "Acme 50 kg print"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        drawn = rep.post("/api/sales/artwork-versions/", {"artwork": made.json()["id"], "changes": "First drawing"},
                         format="json")
        self.assertEqual(drawn.status_code, 201, drawn.content)
        version = drawn.json()["id"]
        self.assertEqual(rep.post(f"/api/sales/artwork-versions/{version}/send/", {"on_date": "2026-05-04"},
                                  format="json").status_code, 200)
        planner = APIClient()
        planner.force_authenticate(person("Production Planner", "pat"))
        gate = planner.get(f"/api/sales/artworks/release_check/?item={self.item.pk}&customer={self.customer.pk}")
        self.assertEqual(gate.status_code, 200, gate.content)
        self.assertFalse(gate.json()["clear"])
        self.assertEqual(planner.post(f"/api/sales/artwork-versions/{version}/decide/",
                                      {"approved": True, "by": "Mr Rao"}, format="json").status_code, 403)
        answered = rep.post(f"/api/sales/artwork-versions/{version}/decide/",
                            {"approved": "true", "by": "Mr Rao", "on_date": "2026-05-06"}, format="json")
        self.assertEqual(answered.status_code, 200, answered.content)
        self.assertEqual(answered.json()["status"], VersionStatus.APPROVED)
        self.assertTrue(planner.get(f"/api/sales/artworks/release_check/?item={self.item.pk}"
                                    f"&customer={self.customer.pk}").json()["clear"])
