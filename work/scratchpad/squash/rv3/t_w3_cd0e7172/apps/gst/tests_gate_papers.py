"""
A truck out with a sale's goods leaves the gate only with its papers (the panel's gate-out rule, g97).

GateVisit.check_out asks the check gst registers (ewaybill.papers_missing_at_the_gate): every delivery the
truck's weighing names posted, the invoice it travels under posted, and above the limit an e-way bill generated
for this vehicle, standing and in date. Without them it goes only on the word and reason of someone who may let it,
kept on the visit and listed on the next morning's health check, as is a truck whose bill was cancelled after it left.
"""

import datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.inventory.gate import GateVisit, VisitStatus, left_without_papers
from apps.web.health import _left_without_papers

from .ewaybill import CancelReason, prepare as prepare_eway
from .tests_where_goods_went import TheTrucksTestCase

VEHICLE = "KA 25 AB 1234"


class TheGateAsksForThePapersTests(TheTrucksTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        users = get_user_model()
        self.guard_user = users.objects.create_user("guard")
        self.guard_user.groups.add(Group.objects.get(name="Security Guard"))
        self.manager_user = users.objects.create_user("stores_head")
        self.manager_user.groups.add(Group.objects.get(name="Stores Manager"))
        self.guard, self.manager = APIClient(), APIClient()
        self.guard.force_authenticate(self.guard_user)
        self.manager.force_authenticate(self.manager_user)

    def visit(self, vehicle=VEHICLE, weigh=True):
        visit = GateVisit.objects.create(vehicle_number=vehicle, driver_name="Ramesh", purpose="outward_delivery")
        if weigh:
            weighing = visit.start_weighing("WB-1")
            weighing.record("tare", "typed", "9000", reason="power", by=self.manager_user)
            weighing.record("gross", "typed", "10100", reason="power", by=self.manager_user)
        return visit

    def loaded(self, visit, quantity="1000", vehicle="KA25AB1234"):
        delivery = self.truck(quantity, vehicle=vehicle)
        delivery.record_weighing(visit.current_weighing())
        return delivery

    def generated(self, invoice, vehicle=None):
        bill = prepare_eway(invoice, distance_km=560, **({"vehicle_number": vehicle} if vehicle else {}))
        bill.record("331000000001", timezone.now())
        return bill

    def refused(self, visit, words):
        with self.assertRaisesMessage(ValidationError, words):
            GateVisit.objects.get(pk=visit.pk).check_out(by=self.guard_user)
        visit.refresh_from_db()
        self.assertEqual(visit.status, VisitStatus.IN)

    # -- refusals first -------------------------------------------------------------------------------

    def test_a_truck_not_weighed_or_named_by_no_delivery_does_not_leave(self):
        self.refused(self.visit(weigh=False), "it was not weighed out")
        visit = self.visit()
        self.refused(visit, f"no delivery names {visit.current_weighing().number}")

    def test_a_delivery_that_has_not_shipped_or_travels_on_no_invoice_does_not_leave(self):
        from apps.sales.models import Delivery

        self.ordered()
        visit = self.visit()
        delivery = self.loaded(visit)
        Delivery.objects.filter(pk=delivery.pk).update(posted=False)
        self.refused(visit, f"{delivery.number} has not shipped")
        Delivery.objects.filter(pk=delivery.pk).update(posted=True)
        self.refused(visit, f"{delivery.number} travels on no posted invoice")
        self.invoiced(post=False)
        self.refused(visit, f"{delivery.number} travels on no posted invoice")

    def test_above_the_limit_the_bill_must_be_generated_for_this_vehicle_and_in_date(self):
        self.ordered()
        visit = self.visit()
        delivery = self.loaded(visit)
        invoice = self.invoiced()
        self.refused(visit, f"{delivery.number} on {invoice.number} has no e-way bill generated")
        self.refused(visit, "above the limit of")
        bill = prepare_eway(invoice, distance_km=560)
        self.refused(visit, "prepared and not generated")
        bill.record("331000000001", timezone.now(), timezone.now() + datetime.timedelta(minutes=1))
        type(bill).objects.filter(pk=bill.pk).update(valid_until=timezone.now() - datetime.timedelta(minutes=1))
        self.refused(visit, "expired at")

    def test_a_bill_for_another_vehicle_does_not_take_this_one_out(self):
        self.ordered()
        visit = self.visit()
        self.loaded(visit)
        self.generated(self.invoiced(), vehicle="KA01XY9999")
        self.refused(visit, "names vehicle KA01XY9999, not KA25AB1234")

    def test_a_customers_goods_going_back_worked_need_their_own_bill_prepared_and_above_the_limit_generated(self):
        from apps.core.models import Address, AddressType
        from apps.sales.models import SalesOrder, SalesOrderLine

        from .tests import D, DAY

        site = Address.objects.create(party=self.ka, address_type=AddressType.SHIPPING, line1="Gat 12, Shiroli MIDC",
                                      city="Kolhapur", state="Maharashtra", postal_code="416001")
        self.sale = SalesOrder.objects.create(customer=self.ka, order_date=DAY, currency=self.inr, is_job_work=True,
                                              shipping_address=site)
        self.line = SalesOrderLine.objects.create(order=self.sale, item=self.sack, quantity=D("50"), unit_price=D("20"),
                                                  revenue_account=self.revenue, warehouse=self.wh)
        for declared, words in (("4750", None), ("60000", "prepared and not generated")):
            with self.subTest(declared=declared):
                visit = self.visit()
                delivery = self.loaded(visit, quantity="50")
                self.refused(visit, f"{delivery.number} takes a customer's goods back worked")
                prepare_eway(delivery, distance_km=60, declared_value=D(declared))
                if words:
                    self.refused(visit, words)
                else:
                    GateVisit.objects.get(pk=visit.pk).check_out(by=self.guard_user)
                    visit.refresh_from_db()
                    self.assertEqual(visit.status, VisitStatus.OUT)

    # -- with its papers ------------------------------------------------------------------------------

    def test_with_its_delivery_invoice_and_bill_it_leaves_and_nothing_is_listed(self):
        self.ordered()
        visit = self.visit()
        self.loaded(visit)
        self.generated(self.invoiced())
        left = self.guard.post(f"/api/inventory/gate-visits/{visit.pk}/leave/")
        self.assertEqual(left.status_code, 200, left.content)
        self.assertEqual((left.data["status"], left.data["release_reason"], left.data["released_by"]), ("out", "", None))
        self.assertEqual(_left_without_papers(timezone.localdate())["ok"], True)

    def test_under_the_limit_an_invoice_is_enough(self):
        # 10 bags at 125.37 less 2%, no freight: 1,228.63 and its tax, far under the limit of 50,000.
        self.ordered(quantity="10", freight="")
        visit = self.visit()
        self.loaded(visit, quantity="10")
        self.invoiced()
        GateVisit.objects.get(pk=visit.pk).check_out(by=self.guard_user)
        visit.refresh_from_db()
        self.assertEqual((visit.status, visit.release_reason), (VisitStatus.OUT, ""))

    # -- the release, its edit path and the reverse path ---------------------------------------------

    def test_without_its_papers_it_goes_only_on_the_word_of_someone_who_may_and_is_listed(self):
        self.ordered()
        visit = self.visit()
        delivery = self.loaded(visit)
        # The screen is told what it lacks, and the guard is refused the release whatever the reason.
        shown = self.guard.get(f"/api/inventory/gate-visits/{visit.pk}/")
        self.assertEqual(shown.data["papers_missing"], [f"{delivery.number} travels on no posted invoice: the invoice "
                                                        "goes before the goods"])
        by_guard = self.guard.post(f"/api/inventory/gate-visits/{visit.pk}/leave/", {"release_reason": "urgent"},
                                   format="json")
        self.assertEqual(by_guard.status_code, 400)
        self.assertIn("for someone who may", str(by_guard.data))
        no_reason = self.manager.post(f"/api/inventory/gate-visits/{visit.pk}/leave/", {"release_reason": "  "},
                                      format="json")
        self.assertEqual(no_reason.status_code, 400)
        self.assertIn("cannot leave without its papers", str(no_reason.data))
        left = self.manager.post(f"/api/inventory/gate-visits/{visit.pk}/leave/",
                                 {"release_reason": "Customer's plant  stopped; invoice follows by noon"}, format="json")
        self.assertEqual(left.status_code, 200, left.content)
        self.assertEqual((left.data["status"], left.data["release_reason"], left.data["released_by_name"]),
                         ("out", "Customer's plant stopped; invoice follows by noon", "stores_head"))
        # The invoice and its bill follow by noon: it still went without them, and the morning list says so.
        self.generated(self.invoiced())
        self.assertEqual(GateVisit.objects.get(pk=visit.pk).papers_missing(), [])
        finding = _left_without_papers(timezone.localdate())
        self.assertEqual((finding["ok"], finding["count"]), (False, 1))
        self.assertIn("let out by stores_head: Customer's plant stopped", finding["rows"][0]["label"])
        # What it recorded stands: neither the API nor a save changes the release once it has left.
        self.manager.patch(f"/api/inventory/gate-visits/{visit.pk}/", {"release_reason": "nothing"}, format="json")
        visit.refresh_from_db()
        self.assertEqual(visit.release_reason, "Customer's plant stopped; invoice follows by noon")
        visit.release_reason = "nothing"
        with self.assertRaisesMessage(ValidationError, "what it recorded stands"):
            visit.save()

    def test_a_bill_cancelled_after_the_truck_left_lists_it_next_morning(self):
        self.ordered()
        visit = self.visit()
        self.loaded(visit)
        bill = self.generated(self.invoiced())
        GateVisit.objects.get(pk=visit.pk).check_out(by=self.guard_user)
        self.assertEqual(left_without_papers(timezone.now() - datetime.timedelta(hours=1)), [])
        bill.cancel(CancelReason.DATA_ENTRY)
        listed = left_without_papers(timezone.now() - datetime.timedelta(hours=1))
        self.assertEqual([each.pk for each in listed], [visit.pk])
        self.assertIn("has no e-way bill generated", _left_without_papers(timezone.localdate())["rows"][0]["label"])

    def test_a_reason_given_where_nothing_is_missing_is_not_kept(self):
        self.ordered()
        visit = self.visit()
        self.loaded(visit)
        self.generated(self.invoiced())
        GateVisit.objects.get(pk=visit.pk).check_out(by=self.manager_user, release_reason="just in case")
        visit.refresh_from_db()
        self.assertEqual((visit.status, visit.release_reason, visit.released_by_id), (VisitStatus.OUT, "", None))
