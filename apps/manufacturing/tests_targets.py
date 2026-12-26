"""
O736: yesterday by machine and shift, against its target and the specification's stage norms.

Monday 1 June 2026, shifts D (08:00) and N (20:00). Tape line E-1 (section EXT, extrusion norm 3%) has a
section target of 120 kg a shift; loom L17 has its own 100 kg on the day shift, and every other weaving
slot WEAVE's 90 kg. On the day shift the operator doffs 56 kg twice and spoils 8 kg; at night a second
operator doffs 56 kg; the loom weighs one roll of 104.4 kg on the day shift. Worked in
/home/user/work/calc_w2-mfg/o736_daily.py:

    E-1 D   112 made, 8 spoiled: 6.67% against 3.00%, 3.67 over; 93.33% of 120
    E-1 N    56 made:             0.00% against 3.00%;            46.67% of 120
    L17 D   104.4 made:           0.00% against 2.00%;           104.40% of 100
    L17 N, L20 D, L20 N: nothing made, 0.00% of 90

and over the day, extrusion put 176 kg through and lost 8 (4.55%) where its norm allowed 5.280: 2.720 over.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from .orders import ProductionEntry, WorkCentre
from .scrap import ScrapReason
from .station_floor import book_scrap
from .station_tape import record_tape
from .targets import ProductionTarget, daily_against_target, stage_wastage
from .tests_orders import TODAY
from .tests_station import at
from .tests_station_tape import ON, TapeTestCase, build_tape_line

MAY = datetime.date(2026, 5, 1)


def on_the_day(day):
    """The plant's today is `day` (timezone.localdate), for what is entered on it."""
    from unittest import mock

    return mock.patch("django.utils.timezone.localdate", return_value=day)


class TargetTestCase(TapeTestCase):
    def setUp(self):
        super(TapeTestCase, self).setUp()
        build_tape_line(self, masterbatch_item=self.colour, masterbatch_percent=Decimal("2"),
                        regrind_item=self.regrind, regrind_percent=Decimal("10"))
        self.night_operator = self.employee("EMP-0200", "Night operator")
        ScrapReason.objects.create(code="BREAK", name="Tape breaks")
        # Entered on 1 May, the day they took effect: a target is never entered from a day gone by (O817).
        with on_the_day(MAY):
            self.ext_target = ProductionTarget.objects.create(
                work_centre=self.extruder, quantity=Decimal("120"), uom=self.kg, valid_from=MAY)
            ProductionTarget.objects.create(work_centre=self.centre, machine=self.l17, shift=self.day,
                                            quantity=Decimal("100"), uom=self.kg, valid_from=MAY)
            ProductionTarget.objects.create(work_centre=self.centre, quantity=Decimal("90"), uom=self.kg,
                                            valid_from=MAY)
            # Raised from the 2nd: not what the 1st is read against.
            ProductionTarget.objects.create(work_centre=self.extruder, quantity=Decimal("150"), uom=self.kg,
                                            valid_from=TODAY + datetime.timedelta(days=1))

    def the_day(self):
        record_tape(self.tx, self.operator, self.e1, "60.0", 8, self.bobbin, ON, at=at(TODAY, 10))
        record_tape(self.tx, self.operator, self.e1, "60.0", 8, self.bobbin, ON, at=at(TODAY, 12))
        book_scrap(self.tx, self.operator, self.e1, "BREAK", "8", at=at(TODAY, 13))
        record_tape(self.tx, self.night_operator, self.e1, "60.0", 8, self.bobbin, ON, at=at(TODAY, 22))
        self.weigh()  # 106.8 gross on a 2.4 kg core: 104.4 kg off L17 at 10:42

    def row(self, rows, machine, shift):
        return next(row for row in rows if row["machine"] == machine and row["shift"] == shift)


class ATargetIsDatedAndNeverRewrittenTests(TargetTestCase):
    def test_a_target_of_nothing_is_refused(self):
        from django.db import IntegrityError, transaction

        with transaction.atomic(), self.assertRaises(IntegrityError), on_the_day(MAY):
            ProductionTarget.objects.create(work_centre=self.extruder, quantity=Decimal("0"), uom=self.kg,
                                            valid_from=MAY + datetime.timedelta(days=3))

    def test_a_machine_of_another_section_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "belongs to WEAVE and this is against EXT"):
            ProductionTarget.objects.create(work_centre=self.extruder, machine=self.l17,
                                            quantity=Decimal("100"), uom=self.kg, valid_from=MAY)

    def test_a_second_for_the_same_slot_and_day_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "already stands"):
            ProductionTarget.objects.create(work_centre=self.extruder, quantity=Decimal("130"), uom=self.kg,
                                            valid_from=MAY)

    def test_one_in_force_is_neither_edited_nor_deleted(self):
        self.ext_target.quantity = Decimal("125")
        with self.assertRaisesMessage(ValidationError, "what each day's production was read against"):
            self.ext_target.save()
        with self.assertRaisesMessage(ValidationError, "Supersede it"):
            self.ext_target.delete()

    def test_one_from_a_day_gone_by_is_refused(self):
        # O817: entered on 1 June from 2 May, it would re-read 2 to 31 May against 130 where they were read against
        # 120. The edit is refused; so is the insert that would do what the edit did. From the 1st itself it stands.
        with on_the_day(TODAY):
            with self.assertRaisesMessage(ValidationError, "From 02 May 2026 it would re-read every day since "
                                                           "against itself"):
                ProductionTarget.objects.create(work_centre=self.extruder, quantity=Decimal("130"), uom=self.kg,
                                                valid_from=MAY + datetime.timedelta(days=1))
            today = ProductionTarget.objects.create(work_centre=self.extruder, machine=self.e1,
                                                    quantity=Decimal("130"), uom=self.kg, valid_from=TODAY)
        self.assertEqual(ProductionTarget.answering(self.e1, self.day, TODAY, list(ProductionTarget.objects.all())),
                         today)
        self.assertEqual(
            ProductionTarget.answering(self.e1, self.day, TODAY - datetime.timedelta(days=1),
                                       list(ProductionTarget.objects.all())).quantity, Decimal("120"))

    def test_one_not_yet_in_force_can_be_deleted(self):
        from django.utils import timezone

        later = ProductionTarget.objects.create(work_centre=self.extruder, quantity=Decimal("160"), uom=self.kg,
                                                valid_from=timezone.localdate() + datetime.timedelta(days=5))
        later.delete()
        self.assertFalse(ProductionTarget.objects.filter(pk=later.pk).exists())

    def test_the_most_particular_target_answers(self):
        targets = list(ProductionTarget.objects.all())
        self.assertEqual(ProductionTarget.answering(self.l17, self.day, TODAY, targets).quantity, Decimal("100"))
        self.assertEqual(ProductionTarget.answering(self.l17, self.night, TODAY, targets).quantity, Decimal("90"))
        self.assertEqual(ProductionTarget.answering(self.e1, self.day, TODAY, targets).quantity, Decimal("120"))
        self.assertEqual(ProductionTarget.answering(self.e1, self.day, TODAY + datetime.timedelta(days=1),
                                                    targets).quantity, Decimal("150"))


class YesterdayAgainstTargetAndNormTests(TargetTestCase):
    def test_a_good_shift_and_a_bad_one_read_differently(self):
        self.the_day()
        rows = daily_against_target(TODAY)
        self.assertEqual([(row["machine"], row["shift"]) for row in rows],
                         [("E-1", "D"), ("E-1", "N"), ("L-17", "D"), ("L-17", "N"), ("L-20", "D"), ("L-20", "N")])
        day = self.row(rows, "E-1", "D")
        self.assertEqual((day["made"], day["scrapped"], day["waste_percent"], day["norm_percent"],
                          day["over_norm"], day["target"], day["attainment_percent"], day["operators"]),
                         (Decimal("112.000"), Decimal("8"), Decimal("6.67"), Decimal("3.00"), Decimal("3.67"),
                          Decimal("120.000"), Decimal("93.33"), "Operator"))
        night = self.row(rows, "E-1", "N")
        self.assertEqual((night["made"], night["waste_percent"], night["over_norm"], night["attainment_percent"],
                          night["operators"]),
                         (Decimal("56.000"), Decimal("0.00"), Decimal("-3.00"), Decimal("46.67"), "Night operator"))
        loom = self.row(rows, "L-17", "D")
        self.assertEqual((loom["made"], loom["norm_percent"], loom["target"], loom["attainment_percent"],
                          loom["stage"]),
                         (Decimal("104.4000"), Decimal("2.00"), Decimal("100.000"), Decimal("104.40"), "Weaving"))
        for machine, shift in (("L-17", "N"), ("L-20", "D"), ("L-20", "N")):
            idle = self.row(rows, machine, shift)
            self.assertEqual((idle["made"], idle["target"], idle["attainment_percent"], idle["waste_percent"]),
                             (Decimal("0"), Decimal("90.000"), Decimal("0.00"), None))

    def test_what_a_section_booked_with_no_machine_is_its_own_row_and_not_left_out(self):
        # 5 kg spoiled on the tape line, entered by hand against the section with no machine and no shift: a row
        # of EXT's with no machine, 0 made and 5 spoiled (100.00%), and no target to read it against.
        entry = ProductionEntry.objects.create(
            work_order=self.tape_run, entry_date=TODAY, warehouse=self.plant, quantity_produced=Decimal("0"),
            quantity_scrapped=Decimal("5"), uom=self.kg, work_centre=self.extruder, memo="Purge, by hand")
        entry.post()
        (row,) = [row for row in daily_against_target(TODAY) if row["machine"] == ""]
        self.assertEqual((row["section"], row["shift"], row["made"], row["scrapped"], row["waste_percent"],
                          row["target"], row["attainment_percent"]),
                         ("EXT", "", Decimal("0"), Decimal("5"), Decimal("100.00"), None, None))

    def test_the_scrap_booked_at_the_station_says_its_shift_and_operator(self):
        self.the_day()
        scrap = ProductionEntry.objects.get(quantity_scrapped=Decimal("8"))
        self.assertEqual((scrap.shift, scrap.operator), (self.day, self.operator))

    def test_the_blend_as_issued_against_the_specification(self):
        for item in (self.virgin, self.filler, self.colour, self.regrind):
            self.stock(item, "500", "100")
        issue = self.issue(self.tape_run, [(self.virgin, "156"), (self.filler, "16"), (self.colour, "8"),
                                           (self.regrind, "20")])
        issue.post()
        self.the_day()
        day = self.row(daily_against_target(TODAY), "E-1", "D")
        # 8 of 200 kg is 4.00% against 2; 20 of 200, 10.00% against 10.
        self.assertEqual((day["masterbatch_percent"], day["masterbatch_norm"], day["regrind_percent"],
                          day["regrind_norm"]),
                         (Decimal("4.00"), Decimal("2.000"), Decimal("10.00"), Decimal("10.000")))

    def test_a_section_says_its_stage(self):
        WorkCentre.objects.filter(pk=self.centre.pk).update(stage="lamination")
        self.weigh()
        loom = self.row(daily_against_target(TODAY), "L-17", "D")
        # A fabric run states no lamination norm: none is read rather than the wrong one.
        self.assertEqual((loom["stage"], loom["norm_percent"]), ("Lamination", None))

    def test_an_operator_who_does_not_work_here_that_day_is_refused(self):
        gone = self.employee("EMP-0999", "Left in May", termination_date=datetime.date(2026, 5, 15),
                             employment_status="terminated")
        entry = ProductionEntry(work_order=self.tape_run, entry_date=TODAY, warehouse=self.plant,
                                quantity_produced=Decimal("10"), uom=self.kg, operator=gone)
        with self.assertRaisesMessage(ValidationError, "was not employed here on 2026-06-01"):
            entry.save()

    def test_one_who_left_after_the_day_still_ran_it_and_the_draft_stands(self):
        entry = ProductionEntry.objects.create(
            work_order=self.tape_run, entry_date=TODAY, warehouse=self.plant, quantity_produced=Decimal("10"),
            uom=self.kg, machine=self.e1, shift=self.day, operator=self.night_operator)
        # Left on the 10th: the 1st was still a day of theirs, and the draft is saved again.
        type(self.night_operator).objects.filter(pk=self.night_operator.pk).update(
            termination_date=datetime.date(2026, 6, 10), employment_status="terminated")
        entry.refresh_from_db()
        entry.memo = "Night doffs"
        entry.save()
        self.assertEqual(ProductionEntry.objects.get(pk=entry.pk).memo, "Night doffs")
        # Moved to a day after they left, it is asked again and refused.
        late = ProductionEntry.objects.create(
            work_order=self.tape_run, entry_date=TODAY, warehouse=self.plant, quantity_produced=Decimal("5"),
            uom=self.kg, operator=self.operator)
        late.operator = type(self.night_operator).objects.get(pk=self.night_operator.pk)
        late.entry_date = datetime.date(2026, 6, 11)
        with self.assertRaisesMessage(ValidationError, "was not employed here on 2026-06-11"):
            late.save()


class StageWastageTests(TargetTestCase):
    def test_what_each_stage_lost_against_its_norm(self):
        from apps.inventory.costing import to_paisa

        self.the_day()
        rows = {row["stage"]: row for row in stage_wastage(TODAY, TODAY)}
        tape = rows["tape"]
        self.assertEqual((tape["section"], tape["through_kg"], tape["lost_kg"], tape["lost_percent"],
                          tape["norm_percent"], tape["allowed_kg"], tape["over_kg"]),
                         ("EXT", Decimal("176.000"), Decimal("8.000"), Decimal("4.55"), Decimal("3.00"),
                          Decimal("5.280"), Decimal("2.720")))
        # Valued at what the entries froze: the scrap entry's unit cost times its 8 kg.
        entries = ProductionEntry.objects.filter(work_order=self.tape_run, posted=True)
        scrap = entries.get(quantity_scrapped=Decimal("8"))
        self.assertEqual(tape["lost_value"], to_paisa(scrap.unit_cost * Decimal("8")))
        # The rupees through the stage are what each entry booked: its output's stock value and its scrap.
        through_value = sum((to_paisa(e.unit_cost * e.quantity_scrapped)
                             + (e.stock_movement.value if e.stock_movement_id else Decimal("0")) for e in entries),
                            Decimal("0"))
        self.assertEqual(tape["over_value"], to_paisa(Decimal("2.72") * through_value / Decimal("176")))
        weaving = rows["weaving"]
        self.assertEqual((weaving["through_kg"], weaving["lost_kg"], weaving["allowed_kg"], weaving["over_kg"]),
                         (Decimal("104.400"), Decimal("0.000"), Decimal("2.088"), Decimal("-2.088")))

    def test_a_window_that_runs_backwards_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "runs backwards"):
            stage_wastage(TODAY, TODAY - datetime.timedelta(days=1))

    def test_a_voided_scrap_entry_is_lost_no_longer(self):
        self.the_day()
        scrap = ProductionEntry.objects.get(quantity_scrapped=Decimal("8"))
        scrap.void(TODAY)
        tape = next(row for row in stage_wastage(TODAY, TODAY) if row["stage"] == "tape")
        self.assertEqual((tape["through_kg"], tape["lost_kg"]), (Decimal("168.000"), Decimal("0.000")))


class ADayIsReadAgainstTheNormsItsRunWasReleasedToTests(TargetTestCase):
    """
    T-LINE's run was released at 3% extrusion waste, 2% masterbatch and 10% regrind; the specification is then
    edited in place to 2.5% and 2.5%, which rewrites its bill (calc_w2-mfg/o736_kept_norms.py).
    """

    def edit_the_specification(self):
        self.tape_spec.extrusion_waste_percent = Decimal("2.5")
        self.tape_spec.masterbatch_percent = Decimal("2.5")
        self.tape_spec.save()

    def test_an_edit_after_release_moves_no_past_day(self):
        self.the_day()
        self.edit_the_specification()
        day = self.row(daily_against_target(TODAY), "E-1", "D")
        self.assertEqual((day["waste_percent"], day["norm_percent"], day["over_norm"], day["masterbatch_norm"],
                          day["regrind_norm"]),
                         (Decimal("6.67"), Decimal("3.00"), Decimal("3.67"), Decimal("2"), Decimal("10")))
        tape = next(row for row in stage_wastage(TODAY, TODAY) if row["stage"] == "tape")
        self.assertEqual((tape["norm_percent"], tape["allowed_kg"], tape["over_kg"]),
                         (Decimal("3.00"), Decimal("5.280"), Decimal("2.720")))

    def test_a_run_released_after_the_edit_keeps_the_new_norms(self):
        from .orders import WorkOrder

        self.edit_the_specification()
        later = WorkOrder.objects.create(item=self.tape_item, bom=self.tape_spec.bom, quantity_ordered=Decimal("500"),
                                         uom=self.kg, warehouse=self.plant)
        self.assertIsNone(later.norms)  # a draft keeps none
        later.release(TODAY)
        later.refresh_from_db()
        # At the column's three places, as the specification keeps them.
        self.assertEqual(later.norms["waste"], {"tape": "2.500"})
        self.assertEqual(later.norms["blend"]["masterbatch"], {"item": self.colour.pk, "percent": "2.500"})
        self.tape_run.refresh_from_db()
        self.assertEqual(self.tape_run.norms["waste"], {"tape": "3.000"})

    def test_a_run_released_before_norms_were_kept_reads_its_specification(self):
        from .orders import WorkOrder

        self.the_day()
        self.edit_the_specification()
        WorkOrder.objects.filter(pk=self.tape_run.pk).update(norms=None)
        day = self.row(daily_against_target(TODAY), "E-1", "D")
        self.assertEqual((day["norm_percent"], day["over_norm"], day["masterbatch_norm"]),
                         (Decimal("2.50"), Decimal("4.17"), Decimal("2.5")))
        tape = next(row for row in stage_wastage(TODAY, TODAY) if row["stage"] == "tape")
        self.assertEqual((tape["allowed_kg"], tape["over_kg"]), (Decimal("4.400"), Decimal("3.600")))

    def test_the_kept_norms_are_not_set_through_the_api(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(User.objects.create_superuser("root"))
        url = f"/api/manufacturing/work-orders/{self.tape_run.pk}/"
        client.patch(url, {"norms": {"waste": {"tape": "9"}}}, format="json")
        self.tape_run.refresh_from_db()
        self.assertEqual(self.tape_run.norms["waste"], {"tape": "3.000"})


class TargetsAndTheReportsOverTheApiTests(TargetTestCase):
    """The planner sets targets; the floor reads the day against them; money is shown to who may see it."""

    URL = "/api/manufacturing/production-targets/"

    def setUp(self):
        super().setUp()
        from django.core.management import call_command

        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        from django.contrib.auth.models import Group, User
        from rest_framework.test import APIClient

        user, made = User.objects.get_or_create(username=role.replace(" ", "_"))
        if made:
            user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_planner_sets_and_takes_back_a_target_the_floor_cannot(self):
        from django.utils import timezone

        planner, floor = self.as_("Production Planner"), self.as_("Production Supervisor")
        ahead = str(timezone.localdate() + datetime.timedelta(days=3))
        body = {"work_centre": self.extruder.pk, "machine": self.e1.pk, "shift": self.night.pk,
                "quantity": "110", "uom": self.kg.pk, "valid_from": ahead, "note": "Night crew short"}
        self.assertEqual(floor.post(self.URL, body, format="json").status_code, 403)
        made = planner.post(self.URL, body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["machine_code"], made.json()["shift_code"], made.json()["quantity"]),
                         ("E-1", "N", "110.000"))
        # Nobody may change one: no right to, and no method for it.
        self.assertIn(planner.patch(f"{self.URL}{made.json()['id']}/", {"quantity": "120"},
                                    format="json").status_code, (403, 405))
        self.assertEqual(floor.get(f"{self.URL}{made.json()['id']}/").status_code, 200)
        twin = planner.post(self.URL, body, format="json")
        self.assertEqual(twin.status_code, 400)
        self.assertIn("already stands", str(twin.json()))
        wrong = planner.post(self.URL, body | {"machine": self.l17.pk, "valid_from": str(MAY)}, format="json")
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("belongs to WEAVE", str(wrong.json()))
        # O817: and from a day gone by, beside the date it names.
        past = str(timezone.localdate() - datetime.timedelta(days=1))
        backdated = planner.post(self.URL, body | {"shift": self.day.pk, "valid_from": past}, format="json")
        self.assertEqual(backdated.status_code, 400)
        self.assertIn("it would re-read every day since against itself", str(backdated.json()["valid_from"]))
        self.assertEqual(floor.delete(f"{self.URL}{made.json()['id']}/").status_code, 403)
        self.assertEqual(planner.delete(f"{self.URL}{made.json()['id']}/").status_code, 204)
        standing = planner.delete(f"{self.URL}{self.ext_target.pk}/")
        self.assertEqual(standing.status_code, 400)
        self.assertIn("Supersede it", str(standing.json()))

    def test_the_day_against_target_is_the_floors_to_read_and_not_the_fitters(self):
        self.the_day()
        url = "/api/manufacturing/work-centres/against-target/?day=2026-06-01"
        self.assertEqual(self.as_("Maintenance").get(url).status_code, 403)
        rows = self.as_("Production Supervisor").get(url).json()
        day = next(row for row in rows if row["machine"] == "E-1" and row["shift"] == "D")
        self.assertEqual((day["made"], day["waste_percent"], day["norm_percent"], day["over_norm"],
                          day["attainment_percent"]), ("112.0000", "6.67", "3.00", "3.67", "93.33"))
        self.assertEqual(self.as_("Production Supervisor").get(
            "/api/manufacturing/work-centres/against-target/?day=1st").status_code, 400)

    def test_the_rupees_lost_are_for_who_may_see_what_stock_is_worth(self):
        self.the_day()
        url = "/api/manufacturing/work-centres/stage-wastage/?start=2026-06-01&end=2026-06-01"
        with_money = next(row for row in self.as_("Production Supervisor").get(url).json() if row["stage"] == "tape")
        self.assertEqual((with_money["lost_kg"], with_money["over_kg"]), ("8.000", "2.720"))
        self.assertIn("lost_value", with_money)
        without = next(row for row in self.as_("Quality Inspector").get(url).json() if row["stage"] == "tape")
        self.assertEqual(without["lost_kg"], "8.000")
        self.assertNotIn("lost_value", without)
        self.assertNotIn("over_value", without)
        backwards = self.as_("Production Supervisor").get(
            "/api/manufacturing/work-centres/stage-wastage/?start=2026-06-02&end=2026-06-01")
        self.assertEqual(backwards.status_code, 400)

    def test_an_entry_says_its_shift_and_operator_through_the_api(self):
        self.the_day()
        entry = ProductionEntry.objects.filter(work_order=self.tape_run, quantity_produced__gt=0).first()
        read = self.as_("Production Supervisor").get(f"/api/manufacturing/production-entries/{entry.pk}/").json()
        self.assertIn("shift", read)
        made = self.as_("Production Supervisor").post("/api/manufacturing/production-entries/", {
            "work_order": self.tape_run.pk, "entry_date": "2026-06-01", "warehouse": self.plant.pk,
            "quantity_produced": "10", "quantity_scrapped": "0", "uom": self.kg.pk, "machine": self.e1.pk,
            "shift": self.night.pk, "operator": self.night_operator.pk}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["shift_code"], made.json()["operator_name"]), ("N", "Night operator"))


class OutputBookedWithNoShiftTests(TargetTestCase):
    """
    O816: output booked on a targeted machine naming no shift (the office entry leaves shift optional, and no doff
    says one) was a row of its own with no target, while each shift of the machine read 0% of 120 beside it. Worked
    in calc_w3-fix/scenarios.py: E-1 made its whole day, 240 kg, entered by hand: one row, 240 of 240, 100.00%. With
    56 kg doffed on the day shift and 90 kg entered by hand, the day shift reads 56 of 120 (46.67%) and the 90 kg is
    read against the night shift's 120 it could only have been made on: 75.00%.
    """

    def by_hand(self, kg):
        from apps.inventory.models import Lot

        lot = Lot.objects.create(item=self.tape_run.item, code=f"BY-HAND-{kg}")
        entry = ProductionEntry.objects.create(
            work_order=self.tape_run, entry_date=TODAY, warehouse=self.plant, quantity_produced=Decimal(kg),
            uom=self.kg, machine=self.e1, lot=lot, memo="Typed from the shift's sheet")
        entry.post()
        return entry

    def test_a_whole_day_entered_with_no_shift_reads_against_both_shifts(self):
        self.by_hand("240")
        rows = [row for row in daily_against_target(TODAY) if row["machine"] == "E-1"]
        self.assertEqual([(row["shift"], row["made"], row["target"], row["target_unit"], row["attainment_percent"])
                          for row in rows],
                         [("", Decimal("240.000"), Decimal("240.000"), "kg", Decimal("100.00"))])

    def test_what_no_shift_holds_is_read_against_the_shifts_that_booked_nothing(self):
        record_tape(self.tx, self.operator, self.e1, "60.0", 8, self.bobbin, ON, at=at(TODAY, 10))
        self.by_hand("90")
        rows = [row for row in daily_against_target(TODAY) if row["machine"] == "E-1"]
        self.assertEqual([(row["shift"], row["made"], row["target"], row["attainment_percent"]) for row in rows],
                         [("D", Decimal("56.000"), Decimal("120.000"), Decimal("46.67")),
                          ("", Decimal("90.000"), Decimal("120.000"), Decimal("75.00"))])

    def test_with_every_shift_booked_it_has_none_to_be_read_against(self):
        self.the_day()
        self.by_hand("30")
        rows = [row for row in daily_against_target(TODAY) if row["machine"] == "E-1"]
        self.assertEqual([(row["shift"], row["target"], row["attainment_percent"]) for row in rows],
                         [("D", Decimal("120.000"), Decimal("93.33")), ("N", Decimal("120.000"), Decimal("46.67")),
                          ("", None, None)])
