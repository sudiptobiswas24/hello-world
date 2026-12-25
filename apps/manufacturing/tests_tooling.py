"""
Cylinders, dies and the life left in them.

A cylinder is engraved for one customer's artwork, prints a finite
number of bags and then has to be re-chromed. A plant that loses track
finds out in the middle of a fifty-thousand-sack run.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.core.models import (
    Party,
    PartyRole,
    PartyRoleAssignment,
    UnitOfMeasure,
    UnitOfMeasureCategory,
)

from .tooling import (
    PrintDesign,
    Tool,
    ToolKind,
    ToolStatus,
    tools_for,
    wearing_out,
)
from .tests_orders import TODAY, RunTestCase


class ToolingTestCase(RunTestCase):
    def setUp(self):
        super().setUp()
        self.pcs = UnitOfMeasure.objects.create(
            code="pcs", name="Pieces", category=UnitOfMeasureCategory.COUNT
        )
        self.customer = Party.objects.create(code="C-UCL", name="Ultratech")
        PartyRoleAssignment.objects.create(
            party=self.customer, role=PartyRole.CUSTOMER
        )
        self.design = PrintDesign.objects.create(
            code="UCL-50", name="Ultratech 50 kg, 2 colour",
            customer=self.customer, colours=2, approved_on=TODAY,
        )

    def bag_order(self, quantity="1000"):
        """
        A sack run, counted in pieces — which is what a cylinder's
        life is counted in.
        """
        from .bom import BillOfMaterials, BomComponent
        from .orders import WorkOrder

        if not hasattr(self, "bag"):
            self.bag = self.tape.__class__.objects.create(
                sku="BAG-60X100", name="Woven sack", uom=self.pcs
            )
            self.bag_bom = BillOfMaterials.objects.create(
                item=self.bag, name="Sack", quantity_produced=Decimal("1000"),
                uom=self.pcs,
            )
            BomComponent.objects.create(
                bom=self.bag_bom, item=self.tape, quantity=Decimal("110"),
                uom=self.kg, line_number=1,
            )
            self.stock(self.tape, "50000", "120")
        return WorkOrder.objects.create(
            item=self.bag, bom=self.bag_bom, quantity_ordered=Decimal(quantity),
            uom=self.pcs, warehouse=self.plant,
        )

    def cylinder(self, code="CYL-1", limit="500000", status=ToolStatus.AVAILABLE,
                 design=None):
        return Tool.objects.create(
            code=code, name=f"Cylinder {code}", kind=ToolKind.CYLINDER,
            design=design if design is not None else self.design,
            life_limit=Decimal(limit) if limit else None,
            life_uom=self.pcs if limit else None, status=status,
        )


class WhatCarriesArtworkTests(ToolingTestCase):
    def test_a_cylinder_with_no_design_is_refused(self):
        """
        A cylinder nobody can match to a customer's artwork is a
        cylinder nobody finds when that customer orders.
        """
        with self.assertRaisesMessage(ValidationError, "carries no design"):
            Tool.objects.create(
                code="CYL-X", name="Orphan", kind=ToolKind.CYLINDER,
                life_limit=Decimal("500000"), life_uom=self.pcs,
            )

    def test_only_a_cylinder_carries_artwork(self):
        with self.assertRaisesMessage(ValidationError, "Only a cylinder"):
            Tool.objects.create(
                code="DIE-X", name="Die", kind=ToolKind.DIE,
                design=self.design,
            )

    def test_a_die_needs_no_design(self):
        die = Tool.objects.create(
            code="DIE-1", name="Bottom cut", kind=ToolKind.DIE,
            life_limit=Decimal("2000000"), life_uom=self.pcs,
        )
        self.assertTrue(die.is_usable())

    def test_a_full_set_is_one_cylinder_a_colour(self):
        """
        A four-colour design with three usable cylinders cannot be
        printed at all, and a plant that finds that out at the press
        has already changed over.
        """
        self.cylinder("CYL-1")
        report = self.design.cylinder_set()
        self.assertFalse(report["complete"])
        self.assertEqual(report["short_by"], 1)
        self.cylinder("CYL-2")
        self.assertTrue(self.design.cylinder_set()["complete"])

    def test_a_cylinder_away_for_service_is_not_part_of_the_set(self):
        self.cylinder("CYL-1")
        self.cylinder("CYL-2", status=ToolStatus.SERVICE)
        self.assertEqual(self.design.cylinder_set()["short_by"], 1)
        self.assertEqual(len(tools_for(self.design)), 1)


class LifeIsDerivedTests(ToolingTestCase):
    def wear(self, tool, quantity, scrapped="0"):
        """A sack booking that used the tool."""
        order = self.bag_order(quantity)
        order.tools.add(tool)
        order.release(TODAY)
        self.full_issue(order)
        entry = self.produce(order, quantity, scrapped=scrapped, uom=self.pcs)
        entry.post()
        return entry

    def test_a_fresh_cylinder_has_its_whole_life(self):
        tool = self.cylinder(limit="500000")
        self.assertEqual(tool.used(), Decimal("0"))
        self.assertEqual(tool.remaining(), Decimal("500000"))
        self.assertFalse(tool.is_worn())

    def test_output_wears_it(self):
        tool = self.cylinder(limit="500000")
        self.wear(tool, "1000")
        self.assertEqual(tool.used(), Decimal("1000"))
        self.assertEqual(tool.remaining(), Decimal("499000"))
        self.assertEqual(tool.used_percent(), Decimal("0.20"))

    def test_scrap_wore_it_too(self):
        """
        A cylinder printed the spoiled bags as well as the good ones.
        """
        tool = self.cylinder(limit="500000")
        order = self.bag_order("1000")
        order.tools.add(tool)
        order.release(TODAY)
        self.full_issue(order)
        self.produce(order, "900", scrapped="100", uom=self.pcs).post()
        self.assertEqual(tool.used(), Decimal("1000"))

    def test_voiding_the_booking_takes_the_wear_back(self):
        """
        Derived, not counted down. A stored remaining figure would be
        wrong the moment a run was voided and nothing would say so.
        """
        tool = self.cylinder(limit="500000")
        entry = self.wear(tool, "1000")
        entry.void(TODAY)
        self.assertEqual(tool.used(), Decimal("0"))
        self.assertEqual(tool.remaining(), Decimal("500000"))

    def test_a_cylinder_nobody_has_rated_is_not_unlimited(self):
        """
        An unknown life is not an unlimited one. Answering no would
        let an unrated cylinder run for ever.
        """
        tool = self.cylinder(limit=None)
        self.assertIsNone(tool.remaining())
        self.assertIsNone(tool.is_worn())
        self.assertIsNone(tool.used_percent())
        self.assertTrue(tool.is_usable())


class RefusingAWornToolTests(ToolingTestCase):
    def test_a_worn_cylinder_cannot_go_on_a_run(self):
        tool = self.cylinder(limit="800")
        order = self.bag_order("1000")
        order.tools.add(tool)
        order.release(TODAY)
        self.full_issue(order)
        self.produce(order, "1000", uom=self.pcs).post()
        self.assertTrue(tool.is_worn())

        next_order = self.bag_order("1000")
        next_order.tools.add(tool)
        with self.assertRaisesMessage(ValidationError, "worn out"):
            next_order.release(TODAY)

    def test_a_cylinder_away_for_service_cannot_go_on_a_run(self):
        tool = self.cylinder(status=ToolStatus.SERVICE)
        order = self.bag_order()
        order.tools.add(tool)
        with self.assertRaisesMessage(ValidationError, "away for service"):
            order.release(TODAY)

    def test_the_check_happens_where_a_swap_is_still_cheap(self):
        """
        At release, not at the first booking. By then the press is set
        up and the changeover costs a run.
        """
        tool = self.cylinder(status=ToolStatus.RETIRED)
        order = self.bag_order()
        order.tools.add(tool)
        with self.assertRaises(ValidationError):
            order.release(TODAY)
        order.refresh_from_db()
        self.assertEqual(order.status, "draft")


class UnitsTests(ToolingTestCase):
    def test_a_cylinder_rated_in_bags_refuses_a_run_counted_in_kilos(self):
        """
        Wear read against the wrong unit gives a tool that looks fresh
        and is finished.
        """
        tool = self.cylinder(limit="500000")
        order = self.order()          # counted in kilogrammes
        order.tools.add(tool)
        with self.assertRaisesMessage(ValidationError, "not the same kind of thing"):
            order.release(TODAY)

    def test_a_tool_rated_in_the_runs_own_unit_is_fine(self):
        tool = Tool.objects.create(
            code="SCR-1", name="Extruder screen", kind=ToolKind.SCREEN,
            life_limit=Decimal("50000"), life_uom=self.kg,
        )
        order = self.order()
        order.tools.add(tool)
        order.release(TODAY)
        self.full_issue(order)
        self.produce(order, "1000").post()
        self.assertEqual(tool.used(), Decimal("1000"))

    def test_a_convertible_unit_converts(self):
        tonne = UnitOfMeasure.objects.create(
            code="t", name="Tonne", category=UnitOfMeasureCategory.WEIGHT,
            base_unit=self.kg, conversion_factor=Decimal("1000"),
        )
        tool = Tool.objects.create(
            code="SCR-2", name="Screen", kind=ToolKind.SCREEN,
            life_limit=Decimal("50"), life_uom=tonne,
        )
        order = self.order()
        order.tools.add(tool)
        order.release(TODAY)
        self.full_issue(order)
        self.produce(order, "1000").post()
        self.assertEqual(tool.used(), Decimal("1.0000"))


class WhatIsAboutToWearOutTests(ToolingTestCase):
    def test_it_lists_the_worst_first(self):
        nearly = self.cylinder("CYL-1", limit="1000")
        fresh = self.cylinder("CYL-2", limit="500000")
        order = self.bag_order("950")
        order.tools.add(nearly, fresh)
        order.release(TODAY)
        self.full_issue(order)
        self.produce(order, "950", uom=self.pcs).post()
        rows = wearing_out(threshold=Decimal("90"))
        self.assertEqual([tool.code for tool, _share, _left in rows], ["CYL-1"])
        self.assertEqual(rows[0][1], Decimal("95.00"))
        self.assertEqual(rows[0][2], Decimal("50"))

    def test_a_retired_tool_is_not_a_worry(self):
        tool = self.cylinder("CYL-1", limit="1000")
        order = self.bag_order("950")
        order.tools.add(tool)
        order.release(TODAY)
        self.full_issue(order)
        self.produce(order, "950", uom=self.pcs).post()
        self.assertEqual(len(wearing_out()), 1)
        tool.status = ToolStatus.RETIRED
        tool.save()
        self.assertEqual(wearing_out(), [])

    def test_an_unrated_tool_cannot_be_nearly_worn(self):
        self.cylinder("CYL-1", limit=None)
        self.assertEqual(wearing_out(threshold=Decimal("0")), [])


class AReEngravingStartsItsLifeAgainTests(ToolingTestCase):
    """
    O724. A cylinder rated for 800 bags prints 1,000 on 1 June and is worn
    out. Back from the engraver on 2 June, its life counts from then: 300
    printed on 3 June leave 500 and 37.50% used, and a late booking of 200
    dated 1 June still belongs to the old engraving. Every use ever booked
    stays (1,500), and voiding the re-engraving counts them all again.
    Worked in /home/user/work/calc_w2-mfg/o724_reengrave.py.
    """

    def wear(self, tool, quantity, on=TODAY):
        from .orders import ProductionEntry

        order = self.bag_order(quantity)
        order.tools.add(tool)
        order.release(TODAY)
        self.full_issue(order)
        entry = self.produce(order, quantity, uom=self.pcs)
        ProductionEntry.objects.filter(pk=entry.pk).update(entry_date=on)
        entry.refresh_from_db()
        entry.post()
        return entry

    def renew(self, tool, on, **extra):
        from .tooling import ToolRenewal

        return ToolRenewal.objects.create(tool=tool, renewed_on=on, **extra)

    def worn_cylinder(self):
        tool = self.cylinder(limit="800")
        self.wear(tool, "1000")
        tool.status = ToolStatus.WORN
        tool.save()
        return tool

    # -- refused -----------------------------------------------------------

    def test_a_re_engraving_on_a_day_still_to_come_is_refused(self):
        import datetime

        from django.utils import timezone

        tool = self.worn_cylinder()
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaisesMessage(ValidationError, f"cannot be recorded re-engraved on {tomorrow}: "
                                                       "that day has not come"):
            self.renew(tool, tomorrow)

    def test_one_on_or_before_the_standing_one_is_refused(self):
        import datetime

        tool = self.worn_cylinder()
        self.renew(tool, TODAY + datetime.timedelta(days=1))
        for day in (TODAY + datetime.timedelta(days=1), TODAY):
            with self.assertRaisesMessage(ValidationError, "was last re-engraved on 2026-06-02"):
                self.renew(tool, day)

    def test_a_retired_tool_or_one_on_order_is_refused(self):
        import datetime

        retired = self.cylinder("CYL-R", limit="800", status=ToolStatus.RETIRED)
        with self.assertRaisesMessage(ValidationError, "is retired; only a tool in use is re-engraved"):
            self.renew(retired, TODAY)
        ordered = Tool.objects.create(code="CYL-O", name="On order", kind=ToolKind.CYLINDER,
                                      design=self.design, status=ToolStatus.ORDERED,
                                      expected_on=TODAY + datetime.timedelta(days=9))
        with self.assertRaisesMessage(ValidationError, "is on order; only a tool in use is re-engraved"):
            self.renew(ordered, TODAY)

    def test_one_before_the_tool_was_acquired_is_refused(self):
        import datetime

        tool = self.cylinder(limit="800")
        tool.acquired_on = TODAY
        tool.save()
        with self.assertRaisesMessage(ValidationError, "it was acquired on 2026-06-01"):
            self.renew(tool, TODAY - datetime.timedelta(days=1))

    def test_its_day_and_tool_are_not_edited_and_it_is_not_deleted(self):
        import datetime

        tool = self.worn_cylinder()
        renewal = self.renew(tool, TODAY + datetime.timedelta(days=1))
        renewal.renewed_on = TODAY + datetime.timedelta(days=2)
        with self.assertRaisesMessage(ValidationError, "void it and record the right one"):
            renewal.save()
        renewal.refresh_from_db()
        renewal.reference = "ENG-114"
        renewal.save()  # what the engraver called it is not the life
        with self.assertRaisesMessage(ValidationError, "void it instead"):
            renewal.delete()

    def test_a_void_says_why_and_happens_once_and_later_first(self):
        import datetime

        tool = self.worn_cylinder()
        first = self.renew(tool, TODAY + datetime.timedelta(days=1))
        second = self.renew(tool, TODAY + datetime.timedelta(days=4))
        with self.assertRaisesMessage(ValidationError, "Say why"):
            second.void("  ")
        with self.assertRaisesMessage(ValidationError, "came after it and counts from then; void that first"):
            first.void("entered twice")
        second.void("entered twice")
        with self.assertRaisesMessage(ValidationError, "already voided"):
            second.void("again")
        second.reference = "X"
        with self.assertRaisesMessage(ValidationError, "was voided; record the re-engraving again"):
            second.save()
        first.void("never went")

    # -- the life, forward and back ----------------------------------------

    def test_the_life_counts_from_the_re_engraving_and_back_when_it_is_voided(self):
        import datetime

        tool = self.worn_cylinder()
        self.assertTrue(tool.is_worn())
        renewal = self.renew(tool, TODAY + datetime.timedelta(days=1), reference="ENG-113")
        tool.refresh_from_db()
        self.assertEqual(renewal.status_before, ToolStatus.WORN)
        self.assertEqual(tool.status, ToolStatus.AVAILABLE)
        self.assertEqual((tool.used(), tool.remaining(), tool.used_ever()),
                         (Decimal("0"), Decimal("800"), Decimal("1000")))
        tool.check_usable()

        self.wear(tool, "300", on=TODAY + datetime.timedelta(days=2))
        self.assertEqual((tool.used(), tool.remaining(), tool.used_percent()),
                         (Decimal("300"), Decimal("500"), Decimal("37.50")))
        # Booked late, dated before it went for re-engraving: the old engraving's.
        self.wear(tool, "200", on=TODAY)
        self.assertEqual((tool.used(), tool.used_ever()), (Decimal("300"), Decimal("1500")))
        self.assertEqual([(row["from"], row["printed"]) for row in tool.engravings()],
                         [(None, Decimal("1200")), (TODAY + datetime.timedelta(days=1), Decimal("300"))])

        renewal.void("the cylinder never went to the engraver")
        tool.refresh_from_db()
        self.assertEqual(tool.status, ToolStatus.WORN)
        self.assertEqual((tool.used(), tool.remaining(), tool.used_percent()),
                         (Decimal("1500"), Decimal("-700"), Decimal("187.50")))
        self.assertTrue(tool.is_worn())
        with self.assertRaisesMessage(ValidationError, "is worn out and cannot go on a run"):
            tool.check_usable()

        self.renew(tool, TODAY + datetime.timedelta(days=4))
        tool.refresh_from_db()
        self.assertEqual((tool.used(), tool.used_ever(), tool.life_since()),
                         (Decimal("0"), Decimal("1500"), TODAY + datetime.timedelta(days=4)))

    def test_a_status_somebody_moved_on_is_left_alone_by_the_void(self):
        import datetime

        tool = self.worn_cylinder()
        renewal = self.renew(tool, TODAY + datetime.timedelta(days=1))
        tool.refresh_from_db()
        tool.status = ToolStatus.SERVICE
        tool.save()
        renewal.void("wrong cylinder")
        tool.refresh_from_db()
        self.assertEqual(tool.status, ToolStatus.SERVICE)

    def test_the_worn_out_refusal_names_the_re_engraving_it_counts_from(self):
        import datetime

        tool = self.cylinder(limit="800")
        self.renew(tool, TODAY)
        self.wear(tool, "900", on=TODAY + datetime.timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, "since it was re-engraved on 2026-06-01, so it is worn out"):
            tool.check_usable()

    def test_wearing_out_reads_the_present_engraving(self):
        import datetime

        tool = self.worn_cylinder()
        self.assertEqual([row[0].code for row in wearing_out()], ["CYL-1"])
        self.renew(tool, TODAY + datetime.timedelta(days=1))
        self.assertEqual(wearing_out(), [])


class AReEngravingOverTheApiTests(ToolingTestCase):
    """Recorded by whoever keeps the tools, voided with a reason; the floor reads it and does neither."""

    URL = "/api/manufacturing/tool-renewals/"

    def setUp(self):
        super().setUp()
        from django.core.management import call_command

        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        from django.contrib.auth.models import Group, User
        from rest_framework.test import APIClient

        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_recorded_and_voided_by_the_people_who_keep_the_tools(self):
        tool = self.cylinder(limit="800", status=ToolStatus.SERVICE)
        engineer, planner, floor = (self.as_(role) for role in
                                    ("Process Engineer", "Production Planner", "Production Supervisor"))
        body = {"tool": tool.pk, "renewed_on": "2026-06-02", "reference": "ENG-113"}
        self.assertEqual(floor.post(self.URL, body, format="json").status_code, 403)
        made = engineer.post(self.URL, body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.data["status_before"], made.data["tool_code"]), ("service", "CYL-1"))
        read = floor.get(f"/api/manufacturing/tools/{tool.pk}/").json()
        self.assertEqual((read["status"], read["life_since"], read["used"], read["used_ever"]),
                         ("available", "2026-06-02", "0", "0"))
        self.assertEqual([(row["from"], row["renewal"]) for row in read["engravings"]],
                         [(None, None), ("2026-06-02", made.data["id"])])

        again = engineer.post(self.URL, {**body, "renewed_on": "2026-06-01"}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertIn("was last re-engraved on 2026-06-02", str(again.data))
        url = f"{self.URL}{made.data['id']}/"
        self.assertEqual(engineer.patch(url, {"renewed_on": "2026-06-03"}, format="json").status_code, 405)
        self.assertIn(engineer.delete(url).status_code, (403, 405))  # nobody holds delete, and the route takes none
        self.assertEqual(floor.post(f"{url}void/", {"reason": "x"}, format="json").status_code, 403)
        self.assertEqual(planner.post(f"{url}void/", {}, format="json").status_code, 400)
        voided = planner.post(f"{url}void/", {"reason": "entered on the wrong cylinder"}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual(floor.get(f"/api/manufacturing/tools/{tool.pk}/").json()["status"], "service")

    def test_or_from_the_tool_itself(self):
        tool = self.cylinder(limit="800")
        url = f"/api/manufacturing/tools/{tool.pk}/renew/"
        floor, planner = self.as_("Production Supervisor"), self.as_("Production Planner")
        self.assertEqual(floor.post(url, {"renewed_on": "2026-06-02"}, format="json").status_code, 403)
        self.assertEqual(planner.post(url, {"renewed_on": "nonsense"}, format="json").status_code, 400)
        self.assertEqual(planner.post(url, {"renewed_on": "2026-06-02", "tool": 9}, format="json").status_code, 400)
        made = planner.post(url, {"renewed_on": "2026-06-02", "reference": "ENG-7"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["tool"], made.json()["reference"]), (tool.pk, "ENG-7"))
        later = planner.post(url, {"renewed_on": "2026-06-01"}, format="json")
        self.assertEqual(later.status_code, 400)
        self.assertIn("was last re-engraved on 2026-06-02", str(later.json()))
