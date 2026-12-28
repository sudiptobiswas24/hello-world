"""
L29: the BIS licence, its scheme of testing and the ISI marking register.

Figures from calc_w2-mfg/l29_bis.py. Licence CM/L-7600012345 (IS 14968) from 1 June 2026 covers BAG-CEM, a sack
stocked in nos. Its scheme: the bag's mass every lot and its breaking load every 50,000 bags, both before marking,
and UV resistance every 90 days, reported but not holding the mark. Six lots: L1 20,000 bags on 2 June (all three
passed), L2 20,000 on the 4th, L3 15,000 on the 6th, L4 10,000 on the 8th (mass failed), L5 5,000 on the 9th
(untested) and L6 1,000 on the 11th (mass passed).
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import Party, UnitOfMeasure, UnitOfMeasureCategory
from apps.inventory.models import Item, Lot, MovementType, StockMovement, TrackingMode, Warehouse

from .bis import LOT_OUTPUT, BisLicence, BisTest, Frequency, IsiMarking, due, made, records, register_lot_output
from .models import Characteristic, CharacteristicKind, Inspection, InspectionPlan, PlanLine, Reading

D = datetime.date


class BisTestCase(TestCase):
    def setUp(self):
        self.nos = UnitOfMeasure.objects.create(code="nos", name="Numbers", category=UnitOfMeasureCategory.COUNT)
        self.kg = UnitOfMeasure.objects.create(code="kg", name="Kilogram", category=UnitOfMeasureCategory.WEIGHT)
        self.g = UnitOfMeasure.objects.create(code="g", name="Gramme", category=UnitOfMeasureCategory.WEIGHT)
        self.n = UnitOfMeasure.objects.create(code="N", name="Newton", category=UnitOfMeasureCategory.OTHER)
        self.sack = Item.objects.create(sku="BAG-CEM", name="Cement sack 50 kg", uom=self.nos,
                                        tracking=TrackingMode.LOT)
        self.store = Warehouse.objects.create(code="FG", name="Finished goods")
        self.mass = Characteristic.objects.create(code="MASS", name="Mass of the bag", uom=self.g)
        self.load = Characteristic.objects.create(code="BL", name="Breaking load", uom=self.n)
        self.uv = Characteristic.objects.create(code="UV", name="UV resistance", kind=CharacteristicKind.ATTRIBUTE)
        self.plan = InspectionPlan.objects.create(item=self.sack)
        self.lines = {
            "MASS": PlanLine.objects.create(plan=self.plan, characteristic=self.mass, lower_limit=Decimal("76"),
                                            upper_limit=Decimal("84"), line_number=1),
            "BL": PlanLine.objects.create(plan=self.plan, characteristic=self.load, lower_limit=Decimal("650"),
                                          line_number=2, every_inspection=False),
            "UV": PlanLine.objects.create(plan=self.plan, characteristic=self.uv, line_number=3,
                                          every_inspection=False),
        }
        self.inspector = Party.objects.create(code="QC1", name="Meera")
        # A verdict over a rejected lot is the Quality Manager's to post.
        self.qm = User.objects.create_user("qm-bis")
        self.qm.user_permissions.add(Permission.objects.get(codename="decide_inspection"))
        self.licence = BisLicence.objects.create(number="CM/L-7600012345", standard="IS 14968:2015",
                                                 valid_from=D(2026, 6, 1), valid_to=D(2027, 5, 31))
        self.licence.set_items([self.sack])
        self.tests = {
            "MASS": BisTest.objects.create(licence=self.licence, characteristic=self.mass, clause="6.2"),
            "BL": BisTest.objects.create(licence=self.licence, characteristic=self.load, clause="9.2",
                                         frequency=Frequency.BAGS, every=50000),
            "UV": BisTest.objects.create(licence=self.licence, characteristic=self.uv, clause="9.4",
                                         frequency=Frequency.DAYS, every=90, before_marking=False),
        }
        self.lots = {}
        # What production made into each lot. Manufacturing registers its entries (orders.output_into, tested on the
        # real path in manufacturing/tests_isi_register.py); here a stand-in says the same of each fixture lot.
        self.output = {}
        provider = lambda lot: self.output.get(lot.pk, [])  # noqa: E731
        register_lot_output(provider)
        self.addCleanup(LOT_OUTPUT.remove, provider)

    def lot(self, code, day, bags, item=None):
        item = item or self.sack
        lot = Lot.objects.create(item=item, code=code)
        StockMovement.objects.create(
            item=item, lot=lot, warehouse=self.store, movement_type=MovementType.RECEIPT, uom=item.uom,
            quantity=Decimal(bags), unit_cost=Decimal("9"), value=Decimal(bags) * 9, booked_on=day,
            occurred_at=timezone.make_aware(datetime.datetime.combine(day, datetime.time(14))))
        self.output[lot.pk] = [(day, Decimal(bags))]
        self.lots[code] = lot
        return lot

    def inspect(self, lot, day, **found):
        """found: MASS=grammes, BL=newtons, UV=True/False; only what was measured."""
        inspection = Inspection.objects.create(lot=lot, plan=self.plan, inspected_on=day,
                                               inspected_by=self.inspector)
        for code, value in found.items():
            if code == "UV":
                Reading.objects.create(inspection=inspection, plan_line=self.lines[code], present=value)
            else:
                Reading.objects.create(inspection=inspection, plan_line=self.lines[code], value=Decimal(value))
        inspection.post(by=User.objects.get(pk=self.qm.pk))
        return inspection

    def make_six(self):
        self.lot("L1", D(2026, 6, 2), 20000)
        self.inspect(self.lots["L1"], D(2026, 6, 2), MASS="80", BL="700", UV=True)
        self.lot("L2", D(2026, 6, 4), 20000)
        self.inspect(self.lots["L2"], D(2026, 6, 4), MASS="79")
        self.lot("L3", D(2026, 6, 6), 15000)
        self.inspect(self.lots["L3"], D(2026, 6, 6), MASS="81")
        self.lot("L4", D(2026, 6, 8), 10000)
        self.inspect(self.lots["L4"], D(2026, 6, 8), MASS="74")
        self.lot("L5", D(2026, 6, 9), 5000)

    def mark(self, code, bags, day=D(2026, 6, 10)):
        return IsiMarking.objects.create(licence=self.licence, lot=self.lots[code], marked_on=day, bags=bags)


class AMarkingIsRefusedTests(BisTestCase):
    """Refusals first: each with what a reader needs to put it right."""

    def setUp(self):
        super().setUp()
        self.make_six()

    def test_more_bags_than_the_lot_has(self):
        self.mark("L1", 20000)
        with self.assertRaisesMessage(ValidationError, "Lot L1 has 20,000 bags and 20,000 are marked already; "
                                                       "1 more is 1 too many."):
            self.mark("L1", 1)

    def test_bags_a_customer_sent_back_are_not_made_a_second_time(self):
        # Review of L29 (probe calc_review_w2-mfg/probe_bis.py): L1's 20,000 marked and shipped, 2,000 come back on a
        # customer return, which sales writes as a receipt on the lot they left from. Counted off the receipts, L1
        # had made 22,000 and those 2,000 could be marked a second time in the register a BIS inspection reads.
        self.mark("L1", 20000)
        for kind, bags, day in ((MovementType.ISSUE, "-20000", D(2026, 6, 4)), (MovementType.RECEIPT, "2000",
                                                                              D(2026, 6, 8))):
            StockMovement.objects.create(
                item=self.sack, lot=self.lots["L1"], warehouse=self.store, movement_type=kind, uom=self.sack.uom,
                quantity=Decimal(bags), unit_cost=Decimal("9"), value=Decimal(bags) * 9, booked_on=day,
                occurred_at=timezone.make_aware(datetime.datetime.combine(day, datetime.time(10))))
        self.assertEqual(made(self.lots["L1"]), Decimal("20000"))
        with self.assertRaisesMessage(ValidationError, "Lot L1 has 20,000 bags and 20,000 are marked already; "
                                                       "2,000 more is 2,000 too many."):
            self.mark("L1", 2000, day=D(2026, 6, 10))

    def test_a_lot_whose_mass_failed(self):
        with self.assertRaisesMessage(ValidationError, "MASS failed on lot L4"):
            self.mark("L4", 10000)

    def test_a_lot_never_weighed(self):
        with self.assertRaisesMessage(ValidationError, "MASS has not been tested on lot L5."):
            self.mark("L5", 5000)
        self.assertFalse(IsiMarking.objects.exists())

    def test_a_lot_past_the_breaking_load_allowance(self):
        self.lot("L6", D(2026, 6, 11), 1000)
        self.inspect(self.lots["L6"], D(2026, 6, 11), MASS="80")
        with self.assertRaisesMessage(ValidationError, "BL is tested every 50,000 bags; 51,000 have been made since "
                                                       "lot L1 passed"):
            self.mark("L6", 1000, day=D(2026, 6, 12))

    def test_a_day_outside_the_licence_a_day_to_come_and_before_the_lot_was_made(self):
        with self.assertRaisesMessage(ValidationError, "valid from 01 Jun 2026 to 31 May 2027, not on 31 May 2026"):
            self.mark("L1", 100, day=D(2026, 5, 31))
        with self.assertRaisesMessage(ValidationError, "Lot L1 was made on 02 Jun 2026, after 01 Jun 2026."):
            self.mark("L1", 100, day=D(2026, 6, 1))
        with self.assertRaisesMessage(ValidationError, "a day that has come"):
            self.mark("L1", 100, day=timezone.localdate() + datetime.timedelta(days=1))

    def test_a_product_the_licence_does_not_cover(self):
        other = Item.objects.create(sku="BAG-FERT", name="Fertiliser sack", uom=self.nos,
                                    tracking=TrackingMode.LOT)
        self.lot("F1", D(2026, 6, 2), 500, item=other)
        with self.assertRaisesMessage(ValidationError, "BAG-FERT is not a product of CM/L-7600012345."):
            self.mark("F1", 500)

    def test_a_product_stocked_in_kilogrammes_is_not_licensed(self):
        fabric = Item.objects.create(sku="FAB", name="Fabric", uom=self.kg)
        with self.assertRaisesMessage(ValidationError, "FAB is stocked in kg. The ISI mark goes on bags"):
            self.licence.set_items([self.sack, fabric])

    def test_a_scheme_row_needs_its_count_and_a_lot_row_takes_none(self):
        with self.assertRaisesMessage(ValidationError, "Say how many bags one test answers for."):
            BisTest.objects.create(licence=self.licence, characteristic=self.uv, frequency=Frequency.BAGS)
        with self.assertRaisesMessage(ValidationError, "A test of every lot takes no count"):
            BisTest.objects.create(licence=self.licence, characteristic=self.uv, every=5)
        with self.assertRaisesMessage(ValidationError, "already tests MASS for every product"):
            BisTest.objects.create(licence=self.licence, characteristic=self.mass)


class AMarkingIsMadeTests(BisTestCase):
    def setUp(self):
        super().setUp()
        self.make_six()

    def test_three_lots_marked_and_what_each_rests_on(self):
        for code, bags in (("L1", 20000), ("L2", 20000), ("L3", 15000)):
            self.mark(code, bags)
        self.assertEqual(sum(IsiMarking.objects.values_list("bags", flat=True)), 55000)
        third = IsiMarking.objects.get(lot__code="L3")
        checks = {row["characteristic"]: row for row in third.checks}
        self.assertEqual((checks["MASS"]["state"], checks["MASS"]["lot"]), ("passed", "L3"))
        self.assertEqual((checks["BL"]["state"], checks["BL"]["lot"], checks["BL"]["since"]),
                         ("passed", "L1", "35000"))
        # UV does not hold the mark, and is kept as what it was.
        self.assertEqual((checks["UV"]["state"], checks["UV"]["before_marking"]), ("passed", False))
        self.assertEqual(sorted(i.lot.code for i in third.inspections.all()), ["L1", "L3"])

    def test_exactly_at_the_allowance_is_allowed(self):
        self.inspect(self.lots["L5"], D(2026, 6, 9), MASS="80")
        marking = self.mark("L5", 5000)
        self.assertEqual({row["characteristic"]: row.get("since") for row in marking.checks}["BL"], "50000")

    def test_a_lot_that_failed_and_passed_again_is_marked(self):
        self.inspect(self.lots["L4"], D(2026, 6, 9), MASS="80")
        self.assertEqual(self.mark("L4", 10000).bags, 10000)

    def test_a_failed_breaking_load_holds_every_lot_until_it_passes(self):
        self.inspect(self.lots["L3"], D(2026, 6, 7), MASS="81", BL="600")
        with self.assertRaisesMessage(ValidationError, "BL failed on lot L3"):
            self.mark("L2", 100)
        self.inspect(self.lots["L3"], D(2026, 6, 8), MASS="81", BL="660")
        self.assertEqual(self.mark("L2", 100, day=D(2026, 6, 10)).bags, 100)


class AMarkingIsVoidedTests(BisTestCase):
    def setUp(self):
        super().setUp()
        self.make_six()
        for code, bags in (("L1", 20000), ("L2", 20000), ("L3", 15000)):
            self.mark(code, bags)

    def test_void_frees_its_bags_and_needs_a_reason(self):
        marking = IsiMarking.objects.get(lot__code="L3")
        with self.assertRaisesMessage(ValidationError, "Say why"):
            marking.void("")
        marking.void("Bags were stencilled with the wrong licence number")
        self.assertEqual(sum(IsiMarking.objects.filter(voided_at__isnull=True).values_list("bags", flat=True)),
                         40000)
        with self.assertRaisesMessage(ValidationError, "already voided"):
            marking.void("again")
        self.assertEqual(self.mark("L3", 15000).bags, 15000)

    def test_never_edited_never_deleted(self):
        marking = IsiMarking.objects.get(lot__code="L3")
        marking.bags = 14000
        with self.assertRaisesMessage(ValidationError, "A marking is not edited"):
            marking.save()
        with self.assertRaisesMessage(ValidationError, "A marking is not deleted"):
            marking.delete()

    def test_an_inspection_it_rests_on_is_not_voided_until_the_marking_is(self):
        tested = self.lots["L3"].inspections.get()
        with self.assertRaisesMessage(ValidationError, "rests on"):
            tested.void("Wrong balance used")
        IsiMarking.objects.get(lot__code="L3").void("Marked before the balance was checked")
        tested.refresh_from_db()
        tested.void("Wrong balance used")
        self.assertIsNotNone(tested.voided_at)

    def test_the_licence_window_and_products_keep_their_markings(self):
        self.licence.valid_to = D(2026, 6, 9)
        with self.assertRaisesMessage(ValidationError, "on 10 Jun 2026, outside 01 Jun 2026 to 09 Jun 2026"):
            self.licence.save()
        self.licence.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "BAG-CEM has lots marked under this licence"):
            self.licence.set_items([])
        # A renewal moves the last day on.
        self.licence.valid_to = D(2028, 5, 31)
        self.licence.save()


class WhatIsDueTests(BisTestCase):
    def setUp(self):
        super().setUp()
        self.make_six()

    def rows(self, day):
        return {row["characteristic"]: row for row in due(day)}

    def test_breaking_load_due_at_its_allowance_and_overdue_past_it(self):
        self.assertEqual((self.rows(D(2026, 6, 10))["BL"]["state"], self.rows(D(2026, 6, 10))["BL"]["left"]),
                         ("due", "0"))
        self.lot("L6", D(2026, 6, 11), 1000)
        row = self.rows(D(2026, 6, 15))["BL"]
        self.assertEqual((row["state"], row["since"], row["left"], row["last_lot"]),
                         ("overdue", "51000", "-1000", "L1"))

    def test_uv_due_in_the_last_tenth_and_overdue_after_its_day(self):
        for day, state in ((D(2026, 6, 15), "ok"), (D(2026, 8, 21), "ok"), (D(2026, 8, 22), "due"),
                           (D(2026, 8, 31), "due"), (D(2026, 9, 1), "overdue")):
            row = self.rows(day)["UV"]
            self.assertEqual((row["state"], row["due_on"]), (state, "2026-08-31"), day)

    def test_lots_waiting_for_their_mass(self):
        row = self.rows(D(2026, 6, 15))["MASS"]
        self.assertEqual(([lot["code"] for lot in row["lots"]], row["state"]), (["L4", "L5"], "failed"))
        self.inspect(self.lots["L4"], D(2026, 6, 15), MASS="80")
        row = self.rows(D(2026, 6, 15))["MASS"]
        self.assertEqual(([lot["code"] for lot in row["lots"]], row["state"]), (["L5"], "due"))


class TheRecordsABisInspectionReadsTests(BisTestCase):
    def test_the_register_its_tests_and_the_bags_a_month(self):
        self.make_six()
        for code, bags in (("L1", 20000), ("L2", 20000), ("L3", 15000)):
            self.mark(code, bags)
        IsiMarking.objects.get(lot__code="L3").void("Wrong licence number stencilled")
        report = records(self.licence, D(2026, 6, 1), D(2026, 6, 30))
        self.assertEqual(report["bags_marked"], 40000)
        self.assertEqual(report["months"], [{"month": "2026-06", "bags": 40000}])
        self.assertEqual([(row["lot"], row["voided"]) for row in report["markings"]],
                         [("L1", False), ("L2", False), ("L3", True)])
        self.assertEqual([(row["lot"], row["characteristic"], row["passed"]) for row in report["tests"]],
                         [("L1", "BL", True), ("L1", "MASS", True), ("L1", "UV", True), ("L2", "MASS", True),
                          ("L3", "MASS", True), ("L4", "MASS", False)])
        with self.assertRaisesMessage(ValidationError, "ends before it starts"):
            records(self.licence, D(2026, 6, 30), D(2026, 6, 1))


class OverTheApiTests(BisTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.make_six()

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_inspector_marks_the_manager_voids_the_supervisor_reads(self):
        inspector, manager, supervisor = (self.as_(role) for role in
                                          ("Quality Inspector", "Quality Manager", "Production Supervisor"))
        body = {"licence": self.licence.pk, "lot": self.lots["L1"].pk, "marked_on": "2026-06-10", "bags": 20000}
        self.assertEqual(supervisor.post("/api/quality/isi-markings/", body, format="json").status_code, 403)
        made = inspector.post("/api/quality/isi-markings/", body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["sku"], "BAG-CEM")
        refused = inspector.post("/api/quality/isi-markings/", {**body, "lot": self.lots["L5"].pk, "bags": 10},
                                 format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("MASS has not been tested on lot L5.", str(refused.json()))
        mark = made.json()["id"]
        self.assertEqual(inspector.post(f"/api/quality/isi-markings/{mark}/void/", {"reason": "x"},
                                        format="json").status_code, 403)
        self.assertEqual(manager.patch(f"/api/quality/isi-markings/{mark}/", {"bags": 1},
                                         format="json").status_code, 405)
        voided = manager.post(f"/api/quality/isi-markings/{mark}/void/", {"reason": "Wrong lot"}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual(voided.json()["voided_reason"], "Wrong lot")
        self.assertEqual(supervisor.get("/api/quality/isi-markings/").status_code, 200)
        due_rows = supervisor.get("/api/quality/bis-licences/due/?on=2026-06-15").json()
        self.assertEqual({row["characteristic"]: row["state"] for row in due_rows},
                         {"MASS": "failed", "BL": "due", "UV": "ok"})

    def test_the_manager_keeps_the_licence_and_scheme_and_downloads_the_register(self):
        manager, inspector = self.as_("Quality Manager"), self.as_("Quality Inspector")
        made = manager.post("/api/quality/bis-licences/", {
            "number": "CM/L-7600099999", "standard": "IS 16187:2014", "valid_from": "2026-06-01",
            "valid_to": "2027-05-31", "items": [self.sack.pk]}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["item_skus"], "BAG-CEM")
        self.assertEqual(inspector.post("/api/quality/bis-tests/", {
            "licence": made.json()["id"], "characteristic": self.mass.pk}, format="json").status_code, 403)
        row = manager.post("/api/quality/bis-tests/", {"licence": made.json()["id"], "characteristic": self.load.pk,
                                                       "frequency": "bags"}, format="json")
        self.assertEqual(row.status_code, 400)
        self.assertIn("Say how many bags", str(row.json()))
        kg_item = Item.objects.create(sku="FAB", name="Fabric", uom=self.kg)
        refused = manager.patch(f"/api/quality/bis-licences/{made.json()['id']}/", {"items": [kg_item.pk]},
                                format="json")
        self.assertEqual(refused.status_code, 400)
        IsiMarking.objects.create(licence=self.licence, lot=self.lots["L1"], marked_on=D(2026, 6, 10), bags=500)
        sheet = inspector.get(f"/api/quality/bis-licences/{self.licence.pk}/records/?start=2026-06-01"
                              "&end=2026-06-30&download=xlsx")
        self.assertEqual(sheet.status_code, 200)
        self.assertIn("isi-register-CM-L-7600012345-2026-06-01-2026-06-30.xlsx", sheet["Content-Disposition"])
        report = inspector.get(f"/api/quality/bis-licences/{self.licence.pk}/records/?start=2026-06-01"
                               "&end=2026-06-30").json()
        self.assertEqual(report["bags_marked"], 500)
