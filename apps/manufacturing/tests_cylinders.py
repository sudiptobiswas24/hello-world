"""
The laminated sack printed 2 + 2 with Ultratech's artwork, D-ULT: four
cylinders. Two are at the press; two are on order, due on day 10 and day
14. The set is there on day 14, and a run of the sack cannot start
before it however free the machines are. Cancel the day-14 cylinder and
the set waits on engraving: 21 days from today. With no lead time known,
or the artwork not approved, nobody can say when it can be printed.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, tag
from django.utils import timezone

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.inventory.models import Item

from .tests_orders import TODAY
from .tests_station_coat import CoatingTestCase
from .tooling import PrintDesign, Tool, ToolKind, ToolStatus, tooling_ready
from .woven import BagSpecification


def day(n):
    return TODAY + datetime.timedelta(days=n)


def approved_artwork(customer, item, title, on=TODAY, by="R. Kulkarni"):
    """The customer's artwork for a bag in sales, v1 sent and approved: what lets a design of it be printed (O822)."""
    from apps.sales.artwork import Artwork, ArtworkVersion

    artwork = Artwork.objects.create(customer=customer, item=item, title=title)
    version = ArtworkVersion.objects.create(artwork=artwork, changes="As agreed")
    version.send(on_date=on)
    version.decide(True, by, on_date=on)
    return artwork, version


class CylinderTestCase(CoatingTestCase):
    def setUp(self):
        super().setUp()
        self.customer = Party.objects.create(code="ULT", name="Ultratech")
        PartyRoleAssignment.objects.create(party=self.customer, role=PartyRole.CUSTOMER)
        self.artwork, self.approved = approved_artwork(self.customer, self.lam_bag, "Ultratech 50 kg")
        self.design = PrintDesign.objects.create(
            code="D-ULT", name="Ultratech 50 kg", customer=self.customer, colours=4,
            artwork=self.artwork, engraving_lead_days=21)
        for n in (1, 2):
            Tool.objects.create(code=f"CYL-{n}", name="Cylinder", kind=ToolKind.CYLINDER,
                                design=self.design)
        self.third = Tool.objects.create(code="CYL-3", name="Cylinder", kind=ToolKind.CYLINDER,
                                         design=self.design, status=ToolStatus.ORDERED,
                                         expected_on=day(10))
        self.fourth = Tool.objects.create(code="CYL-4", name="Cylinder",
                                          kind=ToolKind.CYLINDER, design=self.design,
                                          status=ToolStatus.ORDERED, expected_on=day(14))
        # Printed 2 + 2 with the design, straight in: the ink and its
        # arithmetic are the specification's other tests' business.
        BagSpecification.objects.filter(pk=self.lam_spec.pk).update(
            print_colours=2, print_colours_back=2, print_design=self.design)


class WhenTheSetIsThereTests(CylinderTestCase):
    def test_the_last_cylinder_it_needs(self):
        self.assertEqual(self.design.readiness(TODAY),
                         (day(14), "D-ULT has 2 of 4 cylinders; the set is at the press on "
                                   f"{day(14)}"))
        self.assertEqual(tooling_ready(self.lam_spec.bom, TODAY)[0], day(14))

    def test_or_engraving_for_one_nobody_has_ordered(self):
        self.fourth.delete()
        self.assertEqual(self.design.readiness(TODAY)[0], day(21))
        PrintDesign.objects.filter(pk=self.design.pk).update(engraving_lead_days=None)
        self.design.refresh_from_db()
        ready, why = self.design.readiness(TODAY)
        self.assertIsNone(ready)
        self.assertIn("1 cylinder(s) short with none on order", why)

    def test_a_full_set_is_there_today(self):
        Tool.objects.filter(pk__in=[self.third.pk, self.fourth.pk]).update(
            status=ToolStatus.AVAILABLE)
        self.assertEqual(self.design.readiness(TODAY), (TODAY, ""))

    def test_the_orders_it_needs_not_every_order(self):
        # A fifth on order for day 30 changes nothing: two are short.
        Tool.objects.create(code="CYL-5", name="Spare", kind=ToolKind.CYLINDER,
                            design=self.design, status=ToolStatus.ORDERED,
                            expected_on=day(30))
        self.assertEqual(self.design.readiness(TODAY)[0], day(14))

    def test_an_overdue_cylinder_is_not_ready_in_the_past(self):
        Tool.objects.filter(pk=self.third.pk).update(expected_on=day(-5))
        Tool.objects.filter(pk=self.fourth.pk).update(expected_on=day(-3))
        self.assertEqual(self.design.readiness(TODAY)[0], TODAY)

    def test_artwork_nobody_approved(self):
        self.approved.withdraw_decision("Taken back by their marketing head")
        self.assertEqual(self.design.readiness(TODAY),
                         (None, "D-ULT's artwork is not approved"))

    def test_an_unprinted_sack_waits_for_nothing(self):
        self.assertEqual(tooling_ready(self.bag_spec.bom, TODAY), (TODAY, ""))

    def test_on_order_says_when(self):
        with self.assertRaisesMessage(IntegrityError, "tool_on_order_says_when"):
            Tool.objects.create(code="CYL-9", name="Cylinder", kind=ToolKind.CYLINDER,
                                design=self.design, status=ToolStatus.ORDERED)


class TheSackAndItsSetAgreeTests(CylinderTestCase):
    def test_one_cylinder_a_colour(self):
        ink = Item.objects.create(sku="INK", name="Ink", uom=self.kg)
        spec = BagSpecification.objects.get(pk=self.lam_spec.pk)
        spec.ink_item = ink
        spec.print_colours_back = 1
        with self.assertRaisesMessage(ValidationError, "printed in 3 colour(s) with D-ULT, "
                                                       "which is 4"):
            spec.save()
        spec.print_colours_back = 2
        spec.save()


class PlannedAfterTheSetTests(CylinderTestCase):
    def test_a_planned_run_cannot_start_before_its_cylinders(self):
        from apps.planning.models import PlanningSettings
        from apps.planning.mrp import plan
        from apps.sales.models import SalesOrder, SalesOrderLine

        PlanningSettings.objects.create(horizon_days=60, default_buy_lead_days=7,
                                        default_make_lead_days=2)
        self.lam_run.cancel()
        sale = SalesOrder.objects.create(customer=self.customer, order_date=TODAY,
                                         currency=self.usd, status="confirmed")
        SalesOrderLine.objects.create(order=sale, item=self.lam_bag, uom=self.pcs,
                                      quantity=Decimal("3000"), unit_price=Decimal("20"),
                                      delivery_date=day(10))
        run = plan(self.plant, planned_on=TODAY)
        order = run.orders.get(item=self.lam_bag)
        self.assertLess(order.release_on, day(14))
        self.assertEqual(order.can_start_on, day(14))
        self.assertIn("D-ULT has 2 of 4 cylinders", order.waits_for)
        # Ready on day 14, then the run's own days.
        self.assertEqual(order.expected_on, day(14) + datetime.timedelta(days=order.lead_days))
        self.assertIn("D-ULT has 2 of 4", order.why_late())

    def test_one_nobody_can_date_says_so(self):
        from apps.planning.models import PlanningSettings
        from apps.planning.mrp import plan
        from apps.sales.models import SalesOrder, SalesOrderLine

        PlanningSettings.objects.create(horizon_days=60, default_buy_lead_days=7,
                                        default_make_lead_days=2)
        self.approved.withdraw_decision("Taken back by their marketing head")
        self.lam_run.cancel()
        sale = SalesOrder.objects.create(customer=self.customer, order_date=TODAY,
                                         currency=self.usd, status="confirmed")
        SalesOrderLine.objects.create(order=sale, item=self.lam_bag, uom=self.pcs,
                                      quantity=Decimal("3000"), unit_price=Decimal("20"),
                                      delivery_date=day(10))
        order = plan(self.plant, planned_on=TODAY).orders.get(item=self.lam_bag)
        self.assertEqual(order.waits_for,
                         "D-ULT's artwork is not approved; it cannot be printed")


class OnTheBoardTests(CylinderTestCase):
    def at(self, date):
        return timezone.make_aware(datetime.datetime.combine(date, datetime.time(8)))

    def test_a_run_not_begun_starts_when_its_set_is_there(self):
        from .dispatch import build

        rows = [row for row in build(start_at=self.at(TODAY)) if row["order"] == self.lam_run]
        self.assertTrue(rows)
        self.assertEqual(timezone.localtime(rows[0]["start"]).date(), day(14))

    def test_one_that_cannot_be_printed_is_held(self):
        from .dispatch import build

        self.approved.withdraw_decision("Taken back by their marketing head")
        rows = [row for row in build(start_at=self.at(TODAY)) if row["order"] == self.lam_run]
        self.assertEqual({row["held"] for row in rows},
                         {"D-ULT's artwork is not approved; it cannot be printed."})

    def test_a_run_under_way_is_not_held_back(self):
        from .dispatch import build
        from .orders import TimeBooking

        step = self.lam_run.operations.order_by("sequence").first()
        TimeBooking.objects.create(work_order=self.lam_run, operation=step, booking_date=TODAY,
                                   minutes=Decimal("30"), machine=self.k1).post()
        rows = [row for row in build(start_at=self.at(TODAY)) if row["order"] == self.lam_run]
        self.assertEqual(timezone.localtime(rows[0]["start"]).date(), TODAY)


class TheApprovalIsTheArtworksInSalesTests(CylinderTestCase):
    """
    O822: a design's approval was kept on the design (approved_on, approved_by), which readiness and planning read,
    and on sales' artwork versions, which the release gate reads. Approved on the design while the customer's v2
    still waited in sales, it read as ready to print. Now the design names the artwork and reads its latest version
    sent: v1 approved on 1 June, v2 sent on 3 June, and the design is not ready until v2 is approved.
    """

    def test_v2_waiting_on_the_customer_is_not_ready_to_print(self):
        from apps.sales.artwork import ArtworkVersion

        second = ArtworkVersion.objects.create(artwork=self.artwork, changes="BIS licence number changed")
        second.send(on_date=day(2))
        self.assertEqual((self.design.is_approved(), self.design.readiness(TODAY)),
                         (False, (None, "D-ULT's artwork is not approved")))
        self.assertIsNone(tooling_ready(self.lam_spec.bom, TODAY)[0])
        # A draft v3 drawn after v2 was approved changes nothing: the customer has not been sent it.
        second.decide(True, "R. Kulkarni", on_date=day(3))
        ArtworkVersion.objects.create(artwork=self.artwork, changes="Batch box moved")
        self.assertEqual((self.design.approval(), self.design.readiness(TODAY)[0]), (second, day(14)))

    def test_retired_artwork_approves_nothing(self):
        self.artwork.is_active = False
        self.artwork.save()
        self.assertEqual(self.design.readiness(TODAY), (None, "D-ULT's artwork is not approved"))

    def test_a_design_that_names_no_artwork_says_so(self):
        PrintDesign.objects.filter(pk=self.design.pk).update(artwork=None)
        self.design.refresh_from_db()
        self.assertEqual(self.design.readiness(TODAY),
                         (None, "D-ULT names no artwork of the customer's in sales, so nothing says it is approved"))

    def test_another_customers_artwork_is_refused(self):
        other = Party.objects.create(code="ACC", name="ACC Cement")
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)
        theirs, _version = approved_artwork(other, self.lam_bag, "ACC 50 kg")
        self.design.artwork = theirs
        with self.assertRaisesMessage(ValidationError, "is ACC Cement's artwork, and this design is Ultratech's."):
            self.design.save()

    def test_the_engineer_links_it_and_reads_who_approved_it_through_the_api(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        engineer = User.objects.create_user("engineer", password="x")
        engineer.groups.add(Group.objects.get(name="Process Engineer"))
        client = APIClient()
        client.force_authenticate(engineer)
        url = "/api/manufacturing/print-designs/"
        made = client.post(url, {"code": "D-ULT2", "name": "Ultratech 50 kg, reprint", "customer": self.customer.pk,
                                 "colours": 4, "artwork": self.artwork.pk, "approved_on": "2026-01-01"},
                           format="json")
        self.assertEqual(made.status_code, 201, made.data)
        self.assertEqual((made.data["is_approved"], made.data["approved_version"], made.data["approved_on"],
                          made.data["approved_by"], made.data["artwork_title"]),
                         (True, 1, TODAY, "R. Kulkarni", "Ultratech 50 kg"))
        # What it read was the artwork's: the date typed beside it was not kept anywhere.
        self.assertEqual(self.client_reads_artwork(client), [self.artwork.pk])

    def client_reads_artwork(self, client):
        found = client.get("/api/sales/artworks/", {"customer": self.customer.pk})
        self.assertEqual(found.status_code, 200)
        rows = found.data["results"] if isinstance(found.data, dict) else found.data
        return [row["id"] for row in rows]


class ADesignIsApprovedByItsOwnBagsArtworkTests(CylinderTestCase):
    """
    Review of O822: a design was checked only for naming an artwork of its own customer's. D-ULT prints the laminated
    sack; Ultratech's 25 kg sack has its own artwork, v1 approved, while the laminated sack's v2 waits on them. Named
    on D-ULT, the 25 kg artwork read approved and the set ready on day 14, although the bag D-ULT prints was approved
    for nothing. Asked from both sides now: the design naming an artwork, and a specification naming the design.
    """

    def setUp(self):
        super().setUp()
        from apps.sales.artwork import ArtworkVersion

        self.small = Item.objects.create(sku="SACK-25", name="Ultratech 25 kg", uom=self.lam_bag.uom)
        self.small_art, _ = approved_artwork(self.customer, self.small, "Ultratech 25 kg")
        ArtworkVersion.objects.create(artwork=self.artwork, changes="BIS licence number changed").send(on_date=day(2))

    def test_a_design_cannot_name_the_artwork_of_a_bag_it_does_not_print(self):
        self.design.artwork = self.small_art
        with self.assertRaisesMessage(ValidationError, f"D-ULT names Ultratech 25 kg, the artwork of SACK-25, and "
                                                       f"{self.lam_spec.code} is {self.lam_bag.sku}: a design is "
                                                       "approved by the artwork of the bag it prints"):
            self.design.save()
        self.design.refresh_from_db()
        self.assertEqual((self.design.artwork, self.design.is_approved(), tooling_ready(self.lam_spec.bom, TODAY)),
                         (self.artwork, False, (None, "D-ULT's artwork is not approved")))

    def test_nor_a_specification_name_a_design_of_another_bags_artwork(self):
        # A design printing no bag yet may name any of its customer's artworks: which bag it prints is not known.
        small_design = PrintDesign.objects.create(code="D-ULT25", name="Ultratech 25 kg", customer=self.customer,
                                                  colours=4, artwork=self.small_art)
        spec = BagSpecification.objects.get(pk=self.lam_spec.pk)
        spec.ink_item = Item.objects.create(sku="INK", name="Ink", uom=self.kg)
        spec.print_design = small_design
        with self.assertRaisesMessage(ValidationError, f"D-ULT25 names Ultratech 25 kg, the artwork of SACK-25, and "
                                                       f"{spec.code} is {self.lam_bag.sku}"):
            spec.save()
        PrintDesign.objects.filter(pk=small_design.pk).update(artwork=None)
        spec.print_design.refresh_from_db()
        spec.save()
        self.assertEqual(spec.print_design.readiness(TODAY)[1],
                         "D-ULT25 names no artwork of the customer's in sales, so nothing says it is approved")
        # And back to the design of its own bag's artwork, which reads that artwork's v2 waiting.
        spec.print_design = self.design
        spec.save()

    def test_the_engineer_is_refused_beside_the_field(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        engineer = User.objects.create_user("engineer", password="x")
        engineer.groups.add(Group.objects.get(name="Process Engineer"))
        client = APIClient()
        client.force_authenticate(engineer)
        refused = client.patch(f"/api/manufacturing/print-designs/{self.design.pk}/", {"artwork": self.small_art.pk},
                               format="json")
        self.assertEqual(refused.status_code, 400, refused.data)
        self.assertIn("the artwork of SACK-25", " ".join(str(text) for text in refused.data["artwork"]))
        self.design.refresh_from_db()
        self.assertEqual(self.design.artwork, self.artwork)


@tag("migration")
class TheDesignsApprovalMovesToTheArtwork(TransactionTestCase):
    """
    O822's data step: Atta's design was approved on itself on 21 May 2026 by R. Kulkarni and prints one bag, with no
    artwork in sales: one is recorded for it, v1 approved that day by him. Cement's prints a bag whose artwork stands
    in sales with v2 waiting: it is linked to that artwork, which decides (not approved). A design printing no bag
    is left unlinked, and one never approved is untouched. Each approved one keeps what it said in its notes.
    """

    before = [("manufacturing", "0099_photo_checks"), ("sales", "0110_credit_note_names_its_return")]
    after = [("manufacturing", "0100_print_design_artwork")]

    def test_each_approval_is_kept_on_an_artwork_or_in_the_notes(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        unit = apps.get_model("core", "UnitOfMeasure").objects
        kg = unit.create(code="kg", name="kg", category="weight")
        pcs = unit.create(code="pcs", name="pcs", category="count")
        item = apps.get_model("inventory", "Item").objects
        party = apps.get_model("core", "Party").objects
        atta_co, cement_co = party.create(code="KAF", name="Konkan Atta"), party.create(code="DC", name="Deccan")
        kulkarni = party.create(code="RK", name="R. Kulkarni")
        tape = apps.get_model("manufacturing", "TapeSpecification").objects.create(
            code="T", tape_item=item.create(sku="T", name="T", uom=kg), denier=1000, tape_width_mm=2.5,
            virgin_granule=item.create(sku="PP", name="PP", uom=kg))
        fabric = apps.get_model("manufacturing", "FabricSpecification").objects.create(
            code="F", fabric_item=item.create(sku="F", name="F", uom=kg), warp_tape=tape, ends_per_inch=10,
            picks_per_inch=10, lay_flat_width_cm=60, target_gsm=87.5)
        design = apps.get_model("manufacturing", "PrintDesign").objects
        atta = design.create(code="D-ATTA", name="Atta 25 kg", customer=atta_co, colours=2,
                             artwork_reference="KAF/ART/7", approved_on=datetime.date(2026, 5, 21),
                             approved_by=kulkarni)
        cement = design.create(code="D-CEM", name="Cement 50 kg", customer=cement_co, colours=1,
                               approved_on=datetime.date(2026, 5, 2))
        loose = design.create(code="D-LOOSE", name="Not on a bag yet", customer=atta_co, colours=1,
                              approved_on=datetime.date(2026, 5, 3), notes="Kept for the rabi season")
        never = design.create(code="D-NEW", name="Never approved", customer=atta_co, colours=1)
        bag = apps.get_model("manufacturing", "BagSpecification").objects
        atta_bag = item.create(sku="ATTA25", name="Atta sack", uom=pcs)
        cement_bag = item.create(sku="CEM50", name="Cement sack", uom=pcs)
        bag.create(code="B-ATTA", fabric=fabric, bag_width_cm=50, bag_length_cm=80, bag_item=atta_bag,
                   print_design=atta)
        bag.create(code="B-CEM", fabric=fabric, bag_width_cm=60, bag_length_cm=100, bag_item=cement_bag,
                   print_design=cement)
        artwork = apps.get_model("sales", "Artwork").objects
        version = apps.get_model("sales", "ArtworkVersion").objects
        standing = artwork.create(customer=cement_co, item=cement_bag, title="Deccan 50 kg")
        version.create(artwork=standing, number=1, changes="First", status="approved",
                       sent_on=datetime.date(2026, 5, 1), decided_on=datetime.date(2026, 5, 2), decided_by="S. Rao")
        version.create(artwork=standing, number=2, changes="New grade", status="sent",
                       sent_on=datetime.date(2026, 5, 20))

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        apps = executor.loader.project_state(self.after).apps
        design = apps.get_model("manufacturing", "PrintDesign").objects
        atta, cement = design.get(code="D-ATTA"), design.get(code="D-CEM")
        loose, never = design.get(code="D-LOOSE"), design.get(code="D-NEW")
        made = atta.artwork
        self.assertEqual((made.customer_id, made.item_id, made.title), (atta_co.pk, atta_bag.pk, "Atta 25 kg"))
        self.assertEqual([(row.number, row.status, row.sent_on, row.decided_on, row.decided_by, row.file_reference)
                          for row in made.versions.all()],
                         [(1, "approved", datetime.date(2026, 5, 21), datetime.date(2026, 5, 21), "R. Kulkarni",
                           "KAF/ART/7")])
        self.assertEqual(atta.notes, "Approved on 21 May 2026 by R. Kulkarni, as the design recorded before its "
                                     "approval moved to the artwork in sales (O822).")
        self.assertEqual((cement.artwork_id, standing.versions.count()), (standing.pk, 2))
        self.assertEqual((loose.artwork_id, loose.notes),
                         (None, "Kept for the rabi season\nApproved on 03 May 2026, as the design recorded before "
                                "its approval moved to the artwork in sales (O822)."))
        self.assertEqual((never.artwork_id, never.notes), (None, ""))
        self.assertEqual(apps.get_model("sales", "Artwork").objects.count(), 2)
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
