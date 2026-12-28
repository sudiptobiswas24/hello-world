"""
The law's figures loaded from statutory/ (setup_statutory), used by nothing
that posts until the Controller confirms them, go_live_check's line per
engine, and the bonus rule (g24 brief fix_statutory, decisions 1, 2 and 5).

Numbers (worked in /home/user/work/calc_fix_statutory/calc.py):
  West Bengal professional tax on 25,000: 130 in September 2026 (the old
  schedule, 15,000 to 25,000), 100 in October (the schedule of 1 October
  2026, 20,000 to 30,000).
  Welfare fund: 3 from the employee and 30 from the employer in June and
  December, nothing in November.
  Bonus at 8.33% of wages capped at the higher of 7,000 and the minimum wage
  (a test row of 9,500 + VDA 1,058 = 10,558), only up to 21,000 a month:
    12,000 -> 8.33% of 10,558 = 879.48;  9,000 -> 749.70;  21,000 -> 879.48;
    21,000.01 -> none;  a minimum wage of 6,500 -> the floor, 583.10;
  the flat 7,000 ceiling a posted August run kept stays 583.10.
"""

import datetime
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from apps.accounting.models import TcsRate, TdsRate, TdsSection
from apps.accounting.statutory_load import rows

from .payroll import ComponentBasis, ComponentKind, PayComponent, PayComponentSlab, Rounding, Statutory
from .pay_details import EmployeePayDetails
from .statutory import BONUS_CEILING, MONTH_CHARGE_FIGURES, FigureKind, MinimumWage, Skill, StatutoryFigure
from .statutory_check import statutory_gaps
from .tests_dated_figures import DatedFiguresTestCase

D = datetime.date


class LoadedTestCase(DatedFiguresTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.wb = PayComponent.objects.create(code="PTWB", name="Professional tax", kind=ComponentKind.DEDUCTION,
                                              basis=ComponentBasis.SLAB, liability_account=self.pt_payable,
                                              sequence=95, statutory=Statutory.PT)
        self.wb.base_components.set([self.basic])
        self.lwf = [PayComponent.objects.create(
            code=code, name=code, kind=kind, basis=ComponentBasis.SLAB, liability_account=self.pt_payable,
            expense_account=self.employer if kind == ComponentKind.EMPLOYER_COST else None, sequence=97,
            statutory=statutory) for code, kind, statutory in (
                ("LWF", ComponentKind.DEDUCTION, Statutory.LWF),
                ("LWF-ER", ComponentKind.EMPLOYER_COST, Statutory.LWF_EMPLOYER))]

    def load(self):
        out = StringIO()
        call_command("setup_statutory", stdout=out)
        return out.getvalue()

    def in_role(self, role):
        user = User.objects.create_user(f"{role.replace(' ', '_')}-{User.objects.count()}")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def confirm_everything(self):
        controller = User.objects.create_user("controller-all")
        controller.groups.add(Group.objects.get(name="Controller"))
        from .salary_tax import SalaryTaxSchedule

        for model in (StatutoryFigure, MinimumWage, TdsRate, TcsRate, SalaryTaxSchedule):
            for row in model.objects.filter(confirmed_on__isnull=True):
                row.confirm(controller)
        for band in PayComponentSlab.objects.filter(confirmed_on__isnull=True):
            band.confirm(controller)
        return controller


class SetupStatutoryTests(LoadedTestCase):
    def test_every_file_is_loaded_unconfirmed_with_its_source_and_run_again_adds_nothing(self):
        said = self.load()
        from .management.commands.setup_statutory import FIGURE_FILES

        figures = sum(len(rows(name)) for name in FIGURE_FILES)
        self.assertEqual(StatutoryFigure.objects.count(), figures)
        self.assertEqual(MinimumWage.objects.count(), len(rows("minimum_wages")))
        self.assertEqual(TdsRate.objects.count(), len(rows("tds_rates")))
        self.assertEqual(TcsRate.objects.count(), len(rows("tcs_rates")))
        self.assertEqual(self.wb.slabs.count(), len(rows("professional_tax")))
        # Each share's rows in the file, West Bengal's and Maharashtra's (O547), not a count typed here.
        self.assertEqual([component.slabs.count() for component in self.lwf],
                         [sum(row["share"] == share for row in rows("labour_welfare_fund"))
                          for share in ("employee", "employer")])
        self.assertEqual(sorted(set(self.lwf[0].slabs.values_list("state", flat=True))), ["MH", "WB"])
        for model in (StatutoryFigure, MinimumWage, TdsRate, TcsRate, PayComponentSlab):
            self.assertFalse(model.objects.filter(confirmed_on__isnull=False).exclude(
                pk__in=PayComponentSlab.objects.filter(component=self.pt).values("pk")
                if model is PayComponentSlab else []).exists(), model)
        self.assertFalse(StatutoryFigure.objects.filter(source="").exists())
        contractor = TdsSection.objects.get(code="194C")
        self.assertEqual((contractor.section_1961, contractor.section_2025), ("194C", "393(1)"))
        self.assertIn("waiting for the Controller to confirm", said)
        again = self.load()
        self.assertIn("0 loaded", again)
        self.assertEqual(StatutoryFigure.objects.count(), figures)

    def test_a_levy_with_no_component_is_named_not_loaded(self):
        self.wb.is_active = False
        self.wb.save()
        self.assertIn("Professional tax: no active pay component", self.load())
        self.assertFalse(PayComponentSlab.objects.filter(component=self.wb).exists())

    def test_maharashtras_schedule_loads_with_its_womens_bands_and_is_confirmed_from_the_list(self):
        """O461 and O468: the file's Maharashtra rows, confirmed as the slab list showed them, tax men and women apart."""
        self.load()
        controller = self.in_role("Controller")
        read = controller.get("/api/hr/pay-component-slabs/", {"component": self.wb.pk}).json()
        mine = [row for row in read if row["state"] == "MH"]
        self.assertEqual({(row["above"], row["up_to"], row["month"], row["amount"], row["for_women"])
                          for row in mine},
                         {("0.00", "25000.00", None, "0.00", True), ("0.00", "7500.00", None, "0.00", False),
                          ("10000.00", None, 2, "300.00", False), ("10000.00", None, None, "200.00", False),
                          ("25000.00", None, 2, "300.00", True), ("25000.00", None, None, "200.00", True),
                          ("7500.00", "10000.00", None, "175.00", False)})
        # What the button sends: the bands the row it is on carried, as this list read them.
        url = f"/api/hr/pay-component-slabs/{mine[0]['id']}/confirm/"
        band = PayComponentSlab.objects.get(pk=mine[-1]["id"])
        band.amount += 1
        band.save()
        self.assertEqual(controller.post(url, {"bands": mine[0]["schedule_bands"]}, format="json").status_code, 400)
        band.amount -= 1
        band.save()
        answer = controller.post(url, {"bands": mine[0]["schedule_bands"]}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(len(answer.json()), 7)
        man, woman = self.worker("MM", work_state="MH", gender="male"), self.worker("MW", work_state="MH", gender="female")
        for person in (man, woman):
            self.paid(person, self.basic, "12000")
            self.paid(person, self.wb, "1")
        october = self.month_run(2026, 10, post=False, employees=[man, woman])
        self.assertEqual(self.line(october, man, self.wb).amount, Decimal("200.00"))
        self.assertFalse(october.payslips.get(employee=woman).lines.filter(component=self.wb).exists())

    def test_a_loaded_schedule_is_paid_at_by_no_run_until_the_controller_confirms_it(self):
        self.load()
        person = self.worker("M", work_state="WB")
        self.paid(person, self.basic, "25000")
        self.paid(person, self.wb, "1")
        with self.assertRaisesMessage(ValidationError, "of WB from 01 Oct 2026 is not confirmed, so nothing that "
                                                       "posts may use it yet: the Controller confirms it"):
            self.month_run(2026, 10, post=False, employees=[person])
        band = self.wb.slabs.filter(effective_from=D(2026, 10, 1)).first()
        url = f"/api/hr/pay-component-slabs/{band.pk}/confirm/"
        controller = self.in_role("Controller")
        read = controller.get("/api/hr/pay-component-slabs/", {"component": self.wb.pk}).json()
        seen = {"bands": [row for row in read if row["effective_from"] == "2026-10-01"]}
        self.assertEqual(self.in_role("Payroll Officer").post(url, seen, format="json").status_code, 403)
        self.assertEqual(controller.post(url, {"bands": seen["bands"][1:]}, format="json").status_code, 400)
        answer = controller.post(url, seen, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(len(answer.json()), 5)
        self.assertFalse(self.wb.slabs.filter(effective_from=D(2026, 10, 1), confirmed_on__isnull=True).exists())
        october = self.month_run(2026, 10, employees=[person])
        self.assertEqual(self.line(october, person, self.wb).amount, Decimal("100.00"))
        with self.assertRaisesMessage(ValidationError, "of WB from 01 Apr 2008 is not confirmed"):
            self.month_run(2026, 9, post=False, employees=[person])
        old = self.wb.slabs.filter(effective_from=D(2008, 4, 1)).first()
        old.confirm_schedule(User.objects.get(username__startswith="Controller"), {"bands": [
            {"id": band.pk, **{name: getattr(band, name) for name in band.BAND_FIGURES}} for band in old.schedule()]})
        september = self.month_run(2026, 9, employees=[person])
        self.assertEqual(self.line(september, person, self.wb).amount, Decimal("130.00"))

    def test_a_loaded_ceiling_is_paid_at_by_no_run_until_the_controller_confirms_it(self):
        # 12% of basic 20,000 capped at the ceiling standing on 31 October 2026: 25,000 once confirmed, 2,400.00.
        self.load()
        self.pf.base_ceiling, self.pf.ceiling_figure, self.pf.statutory = None, FigureKind.EPF_WAGE_CEILING, \
            Statutory.PF
        self.pf.save()
        # The employer's share beside it, where the month's EPF administration charge and EDLI are booked (O536).
        self.pf_er.base_ceiling, self.pf_er.ceiling_figure, self.pf_er.statutory = \
            None, FigureKind.EPF_WAGE_CEILING, Statutory.PF_EMPLOYER
        self.pf_er.save()
        person = self.worker("P", work_state="WB")
        self.paid(person, self.basic, "20000")
        self.paid(person, self.pf, "12")
        self.paid(person, self.pf_er, "12")
        with self.assertRaisesMessage(ValidationError, "EPF wage ceiling, a month's wages of 25000 from 17 Sep 2026 "
                                                       "is not confirmed, so nothing that posts may use it yet"):
            self.month_run(2026, 10, post=False, employees=[person])
        controller = User.objects.create_user("controller-pf")
        for kind in (FigureKind.EPF_WAGE_CEILING, FigureKind.EPS_WAGE_CEILING):
            StatutoryFigure.objects.get(kind=kind, effective_from=D(2026, 9, 17)).confirm(controller)
        # The run reads the month's EPF administration charge and EDLI beside the ceilings (O536), loaded the same
        # way and waiting the same way.
        with self.assertRaisesMessage(ValidationError, "EPF administration charge, per cent of the month's EPF "
                                                       "wages of 0.5 from 01 Jun 2018 is not confirmed"):
            self.month_run(2026, 10, post=False, employees=[person])
        for kind in MONTH_CHARGE_FIGURES:
            StatutoryFigure.objects.get(kind=kind).confirm(controller)
        october = self.month_run(2026, 10, employees=[person])
        self.assertEqual(self.line(october, person, self.pf).amount, Decimal("2400.00"))

    def test_the_welfare_fund_is_june_and_december_at_three_and_thirty(self):
        self.load()
        self.confirm_everything()
        person = self.worker("W", work_state="WB")
        self.paid(person, self.basic, "9000")
        for component in self.lwf:
            self.paid(person, component, "1")
        june = self.month_run(2026, 6, employees=[person])
        november = self.month_run(2026, 11, post=False, employees=[person])
        self.assertEqual([self.line(june, person, c).amount for c in self.lwf], [Decimal("3.00"), Decimal("30.00")])
        self.assertFalse(november.payslips.get(employee=person).lines.filter(component__in=self.lwf).exists())

    def test_a_figure_is_confirmed_by_the_controller_only_and_changed_it_waits_again(self):
        self.load()
        rise = StatutoryFigure.objects.get(kind=FigureKind.EPF_WAGE_CEILING, effective_from=D(2026, 9, 17))
        url = f"/api/hr/statutory-figures/{rise.pk}/confirm/"
        seen = {"kind": rise.kind, "state": "", "effective_from": "2026-09-17", "value": "25000.0000"}
        self.assertEqual(self.in_role("Payroll Officer").post(url, seen, format="json").status_code, 403)
        moved = self.in_role("Controller").post(url, {**seen, "value": "21000"}, format="json")
        self.assertEqual(moved.status_code, 400)
        answer = self.in_role("Controller").post(url, seen, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        rise.refresh_from_db()
        self.assertIsNotNone(rise.confirmed_by)
        self.assertIsNotNone(rise.confirmed_on)
        rise.value = Decimal("24000")
        rise.save()
        rise.refresh_from_db()
        self.assertIsNone(rise.confirmed_on)


class GoLiveStatutoryTests(LoadedTestCase):
    def go_live(self):
        out = StringIO()
        try:
            call_command("go_live_check", stdout=out)
        except CommandError as error:
            return out.getvalue() + str(error)
        return out.getvalue()

    def test_each_engine_needs_a_confirmed_figure_covering_today_and_a_planted_gap_fails_by_name(self):
        for component, marked in ((self.pf, Statutory.PF), (self.pf_er, Statutory.PF_EMPLOYER),
                                  (self.esi, Statutory.ESI)):
            self.mark(component, marked)
        bonus = PayComponent.objects.create(
            code="BONUS", name="Bonus", kind=ComponentKind.EMPLOYER_COST, basis=ComponentBasis.PERCENT_OF_GROSS,
            expense_account=self.employer, liability_account=self.pf_payable, sequence=99,
            ceiling_figure=BONUS_CEILING)
        bonus.base_components.set([self.basic])
        from .models import Employee

        Employee.objects.update(employment_status="terminated")
        person = self.worker("G", work_state="WB")
        EmployeePayDetails.objects.create(employee=person, scheduled_employment="Bottling and packaging",
                                          wage_zone="A", skill=Skill.UNSKILLED)
        self.load()
        said = self.go_live()
        for engine in ("TDS", "TCS", "PF", "ESI", "PT", "LWF", "Bonus", "Minimum wage"):
            self.assertIn(f"FAIL  Statutory: {engine}: No confirmed figure covers today", said)
        self.confirm_everything()
        said = self.go_live()
        for engine in ("TDS", "TCS", "PF", "ESI", "PT", "LWF", "Bonus", "Minimum wage"):
            self.assertIn(f"ok    Statutory: {engine}: confirmed figures cover today", said)
        # The planted gap: the EPF ceiling standing today loses its confirmation.
        StatutoryFigure.objects.filter(kind=FigureKind.EPF_WAGE_CEILING, effective_from=D(2026, 9, 17)).update(
            confirmed_on=None, confirmed_by=None)
        said = self.go_live()
        self.assertIn("FAIL  Statutory: PF: No confirmed figure covers today for EPF wage ceiling, a month's wages "
                      "(loaded, not confirmed).", said)
        self.assertIn("ok    Statutory: ESI", said)
        self.assertEqual([engine for engine, used, missing in statutory_gaps(D(2026, 10, 26)) if missing], ["PF"])


class BonusRuleTests(LoadedTestCase):
    def setUp(self):
        super().setUp()
        controller = User.objects.create_user("controller-bonus")
        self.bonus_payable = self.pf_payable
        self.bonus = PayComponent.objects.create(
            code="BONUS", name="Bonus", kind=ComponentKind.EMPLOYER_COST, basis=ComponentBasis.PERCENT_OF_GROSS,
            expense_account=self.employer, liability_account=self.bonus_payable, sequence=99,
            rounding=Rounding.PAISA, ceiling_figure=BONUS_CEILING)
        self.bonus.base_components.set([self.basic])
        for kind, value in ((FigureKind.BONUS_FLOOR, "7000"), (FigureKind.BONUS_ELIGIBILITY, "21000"),
                            (FigureKind.BONUS_MINIMUM_PERCENT, "8.33"), (FigureKind.BONUS_MAXIMUM_PERCENT, "20")):
            StatutoryFigure.objects.create(kind=kind, effective_from=D(2025, 11, 21), value=Decimal(value),
                                           source="test row").confirm(controller)
        self.wage = MinimumWage.objects.create(state="WB", employment="Bottling and packaging", zone="A",
                                               skill=Skill.UNSKILLED, effective_from=D(2026, 7, 1),
                                               basic=Decimal("9500"), vda=Decimal("1058"), source="test row")
        self.wage.confirm(controller)
        MinimumWage.objects.create(state="WB", employment="Bottling and packaging", zone="A", skill=Skill.SKILLED,
                                   effective_from=D(2026, 7, 1), basic=Decimal("6500"),
                                   source="test row").confirm(controller)
        self.controller = controller

    def worker_on(self, code, basic, skill=Skill.UNSKILLED):
        person = self.worker(code, work_state="WB")
        EmployeePayDetails.objects.create(employee=person, scheduled_employment="Bottling and packaging",
                                          wage_zone="A", skill=skill)
        self.paid(person, self.basic, basic)
        self.paid(person, self.bonus, "8.33")
        return person

    def test_the_ceiling_is_the_higher_of_the_floor_and_the_minimum_wage_up_to_the_eligibility(self):
        people = {
            "12000": self.worker_on("A1", "12000"), "9000": self.worker_on("A2", "9000"),
            "21000": self.worker_on("A3", "21000"), "21000.01": self.worker_on("A4", "21000.01"),
            "floor": self.worker_on("A5", "12000", skill=Skill.SKILLED)}
        # 9,000 is below this minimum wage of 10,558 and is not posted (L33): its bonus is read as worked out.
        october = self.month_run(2026, 10, employees=[person for key, person in people.items() if key != "9000"])
        below = self.month_run(2026, 10, post=False, employees=[people["9000"]])
        with self.assertRaisesMessage(ValidationError, "short by 1558"):
            below.post()
        amounts = {key: [line.amount for line in (below if key == "9000" else october).payslips.get(
            employee=person).lines.filter(component=self.bonus)] for key, person in people.items()}
        self.assertEqual(amounts, {"12000": [Decimal("879.48")], "9000": [Decimal("749.70")],
                                   "21000": [Decimal("879.48")], "21000.01": [], "floor": [Decimal("583.10")]})
        line = self.line(october, people["12000"], self.bonus)
        self.assertEqual(line.base_ceiling, Decimal("10558.00"))
        self.assertEqual(line.kept_terms["minimum_wage"], [self.wage.pk, "2026-07-01", "10558"])
        self.assertEqual(line.kept_terms["bonus_floor"][2], "7000")
        self.assertEqual(line.kept_terms["bonus_eligibility"][2], "21000")
        self.wage.vda = Decimal("1100")
        with self.assertRaisesMessage(ValidationError, "is what"):
            self.wage.save()

    def test_a_vda_revision_waiting_for_confirmation_stops_the_month_it_covers_only(self):
        person = self.worker_on("B1", "12000")
        MinimumWage.objects.create(state="WB", employment="Bottling and packaging", zone="A",
                                   skill=Skill.UNSKILLED, effective_from=D(2027, 1, 1), basic=Decimal("9500"),
                                   vda=Decimal("1200"), source="test row")
        december = self.month_run(2026, 12, post=False, employees=[person])
        self.assertEqual(self.line(december, person, self.bonus).amount, Decimal("879.48"))
        with self.assertRaisesMessage(ValidationError, "The minimum wage for Bottling and packaging, unskilled, in "
                                                       "WB A of 10700 from 01 Jan 2027 is not confirmed"):
            self.month_run(2027, 1, post=False, employees=[person])

    def test_without_a_scheduled_employment_or_skill_the_bonus_is_refused_in_words(self):
        person = self.worker("C1", work_state="WB")
        self.paid(person, self.basic, "12000")
        self.paid(person, self.bonus, "8.33")
        with self.assertRaisesMessage(ValidationError, "state, scheduled employment or skill is not set"):
            self.month_run(2026, 10, post=False, employees=[person])

    def test_a_run_posted_at_the_flat_ceiling_keeps_it_when_the_component_takes_the_rule(self):
        person = self.worker_on("D1", "12000")
        self.bonus.ceiling_figure, self.bonus.base_ceiling = "", Decimal("7000")
        self.bonus.save()
        august = self.month_run(2026, 8, employees=[person])
        self.bonus.ceiling_figure, self.bonus.base_ceiling = BONUS_CEILING, None
        self.bonus.save()
        september = self.month_run(2026, 9, employees=[person])
        kept = self.line(august, person, self.bonus)
        self.assertEqual((kept.amount, kept.base_ceiling), (Decimal("583.10"), Decimal("7000.00")))
        self.assertEqual(self.line(september, person, self.bonus).amount, Decimal("879.48"))
        kept.refresh_from_db()
        self.assertEqual((kept.amount, kept.base_ceiling), (Decimal("583.10"), Decimal("7000.00")))


    def test_a_bonus_rate_outside_the_laws_least_and_most_is_refused_and_the_terms_are_kept(self):
        person = self.worker_on("E1", "12000")
        october = self.month_run(2026, 10, post=False, employees=[person])
        kept = self.line(october, person, self.bonus).kept_terms
        self.assertEqual((kept["bonus_minimum_percent"][2], kept["bonus_maximum_percent"][2]), ("8.33", "20"))
        high = self.worker_on("E2", "12000")
        from .payroll import EmployeeCompensation

        EmployeeCompensation.objects.filter(employee=high, component=self.bonus).update(amount=Decimal("25"))
        with self.assertRaisesMessage(ValidationError, "at 25%, and the law's bonus on 31 Oct 2026 is from 8.33% "
                                                       "to 20% of wages"):
            self.month_run(2026, 10, post=False, employees=[high])

    def test_a_figure_a_posted_run_kept_says_why_it_stays_and_the_delete_says_the_same(self):
        """
        O567: the screens offered Delete on a minimum wage or a figure a posted run was paid at, and the server
        refused it. The record now says why (kept_because) in the words the delete refuses in; a row the run did
        not read, or one whose run is voided, says nothing and goes.
        """
        person = self.worker_on("K1", "12000")
        officer = self.in_role("Payroll Officer")
        floor = StatutoryFigure.objects.get(kind=FigureKind.BONUS_FLOOR)
        rows = {f"/api/hr/minimum-wages/{self.wage.pk}/": self.wage, f"/api/hr/statutory-figures/{floor.pk}/": floor}
        for url in rows:
            self.assertEqual(officer.get(url).json()["kept_because"], "", url)

        october = self.month_run(2026, 10, employees=[person])
        for url, row in rows.items():
            why = officer.get(url).json()["kept_because"]
            self.assertEqual(why, f"{row} is what {october} was paid at; it is not deleted. Void that run first, or "
                                  "give the new figure a row of its own from the day it applies.")
            refused = officer.delete(url)
            self.assertEqual(refused.status_code, 400, url)
            self.assertIn(why, str(refused.json()))
        # A list says it of every row: the floor the run read, and not a later one it did not.
        later = StatutoryFigure.objects.create(kind=FigureKind.BONUS_FLOOR, effective_from=D(2026, 11, 1),
                                               value=Decimal("7500"), source="test row")
        said = {row["id"]: row["kept_because"] for row in officer.get(
            "/api/hr/statutory-figures/", {"kind": FigureKind.BONUS_FLOOR, "page_size": 50}).json()}
        self.assertTrue(said[floor.pk])
        self.assertEqual(said[later.pk], "")
        self.assertEqual(officer.delete(f"/api/hr/statutory-figures/{later.pk}/").status_code, 204)

        # Voided, the run keeps nothing: the figure may go, as the server allows.
        october.void(on_date=october.period_end)
        self.assertEqual(officer.get(f"/api/hr/minimum-wages/{self.wage.pk}/").json()["kept_because"], "")


class AKeptSlabStaysTests(LoadedTestCase):
    def test_a_slab_a_posted_run_kept_says_why_it_stays_and_the_delete_says_the_same(self):
        """
        O570: the slab list offered to remove a band a posted run was paid at, and the server refused it. The band
        now says why (kept_because, Confirmed's rule from O567) in the words the delete refuses in; a band the run
        did not read says nothing and goes, and once the run is voided the kept band may go too.
        """
        bands = [PayComponentSlab.objects.create(component=self.wb, state="WB", effective_from=D(2026, 4, 1),
                                                 above=Decimal(above), up_to=up_to and Decimal(up_to),
                                                 amount=Decimal(amount), confirmed_on=D(2026, 3, 31))
                 for above, up_to, amount in (("0", "10000", "0"), ("10000", None, "110"))]
        low, high = bands
        person = self.worker("S1", work_state="WB")
        self.paid(person, self.basic, "12000")
        self.paid(person, self.wb, "1")
        officer = self.in_role("Payroll Officer")
        for band in bands:
            self.assertEqual(officer.get(f"/api/hr/pay-component-slabs/{band.pk}/").json()["kept_because"], "")

        october = self.month_run(2026, 10, employees=[person])
        line = self.line(october, person, self.wb)
        self.assertEqual((line.amount, line.kept_terms["slab"][0]), (Decimal("110.00"), high.pk))
        why = officer.get(f"/api/hr/pay-component-slabs/{high.pk}/").json()["kept_because"]
        high.refresh_from_db()  # the band as stored, 10000.00 and 110.00, as the server words it
        self.assertEqual(why, f"{high} is what {october} was paid at; it is not deleted. Void that run first, or give "
                              "the new figure a row of its own from the day it applies.")
        refused = officer.delete(f"/api/hr/pay-component-slabs/{high.pk}/")
        self.assertEqual(refused.status_code, 400)
        self.assertIn(why, str(refused.json()))
        # The list the screen reads says it of every band: the one the run read, and not the one it did not.
        said = {row["id"]: row["kept_because"] for row in officer.get(
            "/api/hr/pay-component-slabs/", {"component": self.wb.pk}).json()}
        self.assertEqual(said, {low.pk: "", high.pk: why})
        self.assertEqual(officer.delete(f"/api/hr/pay-component-slabs/{low.pk}/").status_code, 204)

        # Voided, the run keeps nothing: the band may go, as the server allows.
        october.void(on_date=october.period_end)
        self.assertEqual(officer.get(f"/api/hr/pay-component-slabs/{high.pk}/").json()["kept_because"], "")
        self.assertEqual(officer.delete(f"/api/hr/pay-component-slabs/{high.pk}/").status_code, 204)


class TheListsAskWhichRunKeptEachRowOnceTests(LoadedTestCase):
    """
    O586: the statutory-figure list, the minimum-wage list and the slab panel said why each row stays
    (kept_because, O567, O570) by asking kept_by() of every row: a query a row, the shape O568 took off the rate
    lists. Now each viewset asks it of the whole page in its one query (with_kept), and a delete still asks fresh.
    """

    def setUp(self):
        super().setUp()
        self.officer = self.in_role("Payroll Officer")

    def counted(self, url, params):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.officer.get(url, params)  # the login's rights, read once
        with CaptureQueriesContext(connection) as asked:
            answer = self.officer.get(url, params)
        self.assertEqual(answer.status_code, 200, answer.content)
        return asked, answer.json()

    def test_the_figure_and_wage_lists_ask_the_same_at_two_rows_and_at_five(self):
        def figure(day):
            StatutoryFigure.objects.create(kind=FigureKind.BONUS_FLOOR, state="WB", effective_from=day,
                                           value=Decimal("7000"), source="test row")

        def wage(day):
            MinimumWage.objects.create(state="WB", employment="Bottling and packaging", zone="A",
                                       skill=Skill.UNSKILLED, effective_from=day, basic=Decimal("9500"),
                                       vda=Decimal("1058"), source="test row")

        for make, url, params in ((figure, "/api/hr/statutory-figures/", {"kind": FigureKind.BONUS_FLOOR,
                                                                          "state": "WB"}),
                                  (wage, "/api/hr/minimum-wages/", {"state": "WB"})):
            with self.subTest(url=url):
                for month in (1, 2):
                    make(D(2026, month, 1))
                asked, rows = self.counted(url, params)
                self.assertEqual([row["kept_because"] for row in rows], ["", ""])
                for month in (3, 4, 5):
                    make(D(2026, month, 1))
                with self.assertNumQueries(len(asked)):
                    rows = self.officer.get(url, params).json()
                self.assertEqual(len(rows), 5)

    def test_the_slab_panel_asks_which_run_kept_its_bands_once_and_says_so(self):
        bands = [PayComponentSlab.objects.create(component=self.wb, state="WB", effective_from=D(2026, 4, 1),
                                                 above=Decimal(above), up_to=up_to and Decimal(up_to),
                                                 amount=Decimal(amount), confirmed_on=D(2026, 3, 31))
                 for above, up_to, amount in (("0", "10000", "0"), ("10000", None, "110"))]
        person = self.worker("S1", work_state="WB")
        self.paid(person, self.basic, "12000")
        self.paid(person, self.wb, "1")
        october = self.month_run(2026, 10, employees=[person])
        high = PayComponentSlab.objects.get(pk=bands[1].pk)

        def kept_asked(asked):
            return sum("hr_payslipline" in query["sql"] for query in asked.captured_queries)

        asked, rows = self.counted("/api/hr/pay-component-slabs/", {"component": self.wb.pk})
        self.assertEqual(kept_asked(asked), 1)
        self.assertEqual({row["id"]: row["kept_because"] for row in rows},
                         {bands[0].pk: "", high.pk: high.kept_because()})
        self.assertIn(f"is what {october} was paid at", high.kept_because())
        for above, up_to in (("0", "10000"), ("10000", "20000"), ("20000", None)):
            PayComponentSlab.objects.create(component=self.wb, state="WB", effective_from=D(2027, 4, 1),
                                            above=Decimal(above), up_to=up_to and Decimal(up_to), amount=Decimal("0"))
        asked, rows = self.counted("/api/hr/pay-component-slabs/", {"component": self.wb.pk})
        self.assertEqual((len(rows), kept_asked(asked)), (5, 1))
        # A delete asks fresh, under the row's lock, whatever a list said.
        self.assertEqual(self.officer.delete(f"/api/hr/pay-component-slabs/{high.pk}/").status_code, 400)

    def test_the_slab_panel_reads_each_schedule_once_for_the_page(self):
        """
        O591: each band's schedule_bands (what Confirm schedule sends back, O468) was read once a band. Now the
        page's schedules are read in one query: the same count at 2 bands and at 5, two schedules among them,
        and each band carries exactly its own schedule's bands, in the order schedule() reads them.
        """
        url, params = "/api/hr/pay-component-slabs/", {"component": self.wb.pk}

        def band(day, above, up_to):
            return PayComponentSlab.objects.create(component=self.wb, state="WB", effective_from=day,
                                                   above=Decimal(above), up_to=up_to and Decimal(up_to),
                                                   amount=Decimal("0"))

        first = [band(D(2026, 4, 1), "0", "10000"), band(D(2026, 4, 1), "10000", None)]
        asked, rows = self.counted(url, params)
        for month, above, up_to in ((4, "0", "10000"), (4, "10000", "20000"), (4, "20000", None)):
            band(D(2027, month, 1), above, up_to)
        with self.assertNumQueries(len(asked)):
            rows = self.officer.get(url, params).json()
        self.assertEqual(len(rows), 5)
        for row in rows:
            own = PayComponentSlab.objects.get(pk=row["id"]).schedule()
            self.assertEqual([other["id"] for other in row["schedule_bands"]], [other.pk for other in own])
        self.assertEqual([other["id"] for other in next(r for r in rows if r["id"] == first[0].pk)["schedule_bands"]],
                         [first[0].pk, first[1].pk])


class EsiReadsTheDatedRatesTests(LoadedTestCase):
    """
    ESI at the dated rates: 0.75% and 3.25% (test rows from 2000), the employee's share 1% from
    1 October 2026 (an illustrative change, not the gazette's). Basic 12,000, rounded up to the rupee:
    September 90 and 390, October 120 and 390. 22,000 is past the dated 21,000: no ESI.
    """

    def setUp(self):
        super().setUp()
        self.mark(self.esi, Statutory.ESI)
        self.mark(self.esi_er, Statutory.ESI_EMPLOYER)
        self.rise = StatutoryFigure.objects.create(kind=FigureKind.ESI_EMPLOYEE_RATE, effective_from=D(2026, 10, 1),
                                                   value=Decimal("1"), source="test row", confirmed_on=D(2026, 9, 1))
        self.insured = self.worker("I", work_state="WB")
        self.paid(self.insured, self.basic, "12000")
        for component in (self.esi, self.esi_er):
            self.paid(self.insured, component, "1")

    def test_a_run_before_the_change_and_a_run_after_it_each_read_their_own_rate(self):
        september = self.month_run(2026, 9, employees=[self.insured])
        october = self.month_run(2026, 10, employees=[self.insured])
        lines = lambda run: [(line.amount, line.rate) for line in (  # noqa: E731
            self.line(run, self.insured, self.esi), self.line(run, self.insured, self.esi_er))]
        self.assertEqual(lines(september), [(Decimal("90.00"), Decimal("0.7500")), (Decimal("390.00"),
                                                                                       Decimal("3.2500"))])
        self.assertEqual(lines(october), [(Decimal("120.00"), Decimal("1.0000")), (Decimal("390.00"),
                                                                                     Decimal("3.2500"))])
        kept = self.line(september, self.insured, self.esi).kept_terms
        self.assertEqual(kept["esi_employee_rate"][2], "0.75")
        self.assertEqual(kept["esi_ceiling"][2], "21000")
        old = StatutoryFigure.objects.get(kind=FigureKind.ESI_EMPLOYEE_RATE, effective_from=D(2000, 1, 1))
        old.value = Decimal("0.8")
        with self.assertRaisesMessage(ValidationError, "is what"):
            old.save()
        self.assertEqual(self.line(september, self.insured, self.esi).rate, Decimal("0.7500"))

    def test_past_the_dated_ceiling_there_is_no_esi_and_a_typed_rate_is_refused(self):
        rich = self.worker("R", work_state="WB")
        self.paid(rich, self.basic, "22000")
        self.paid(rich, self.esi, "1")
        october = self.month_run(2026, 10, post=False, employees=[rich])
        self.assertFalse(october.payslips.get(employee=rich).lines.filter(component=self.esi).exists())
        with self.assertRaisesMessage(ValidationError, "Give it as 1: they are insured"):
            self.paid(self.worker("T"), self.esi, "0.75")
        self.esi.coverage_ceiling = Decimal("21000")
        with self.assertRaisesMessage(ValidationError, "not a ceiling of its own"):
            self.esi.save()

    def test_an_unconfirmed_rate_stops_the_month_it_covers(self):
        StatutoryFigure.objects.filter(pk=self.rise.pk).update(confirmed_on=None)
        self.month_run(2026, 9, post=False, employees=[self.insured])
        with self.assertRaisesMessage(ValidationError, "ESI, the employee's share, per cent of wages of 1 from "
                                                       "01 Oct 2026 is not confirmed"):
            self.month_run(2026, 10, post=False, employees=[self.insured])


class EveryFigureIsReadTests(LoadedTestCase):
    def test_audit_invariants_reports_a_figure_no_engine_reads(self):
        from apps.core.management.commands.audit_invariants import Command

        command = Command()
        self.assertEqual(command.unread_figures("\n".join(f"FigureKind.{kind.name}" for kind in FigureKind), ""), [])
        planted = "\n".join(f"FigureKind.{kind.name}" for kind in FigureKind if kind != FigureKind.ESI_EMPLOYER_RATE)
        self.assertEqual([detail for _shape, detail in command.unread_figures(planted, "")],
                         ["The statutory figure \"ESI, the employer's share, per cent of wages\" is loaded and "
                          "confirmed but no engine reads it."])
        # A mention in the go-live check alone is not a read.
        self.assertEqual(len(command.unread_figures(planted + "\nFigureKind.ESI_EMPLOYER_RATE",
                                                    "FigureKind.ESI_EMPLOYER_RATE")), 1)


class TheStatutoryLinkIsTheControllersTests(LoadedTestCase):
    """Review finding 1 (p03): unmarking a levy walked round the unconfirmed gate and hid it from go-live."""

    def test_a_payroll_officer_cannot_relink_and_the_controllers_relink_is_recorded(self):
        from apps.core.history import RecordEvent

        url = f"/api/hr/pay-components/{self.wb.pk}/"
        refused = self.in_role("Payroll Officer").patch(url, {"statutory": ""}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("is the Controller's to change", refused.content.decode())
        self.assertEqual(self.in_role("Payroll Officer").post(url + "relink/", {"statutory": ""},
                                                              format="json").status_code, 403)
        renamed = self.in_role("Payroll Officer").patch(url, {"name": "Professional tax (WB)"}, format="json")
        self.assertEqual(renamed.status_code, 200, renamed.content)
        answer = self.in_role("Controller").post(url + "relink/", {"statutory": ""}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.wb.refresh_from_db()
        self.assertEqual(self.wb.statutory, "")
        self.assertTrue(RecordEvent.objects.filter(object_id=self.wb.pk, action="relink",
                                                   summary="statutory pt to none").exists())

    def test_go_live_counts_professional_tax_from_where_people_work_not_from_the_link(self):
        from .models import Employee

        Employee.objects.update(employment_status="terminated")
        self.worker("Q", work_state="WB")
        PayComponent.objects.filter(pk=self.wb.pk).update(statutory="")
        [(used, missing)] = [(used, missing) for engine, used, missing in statutory_gaps(D(2026, 10, 26))
                             if engine == "PT"]
        self.assertTrue(used)
        self.assertEqual(missing, ["no active pay component marked 'Professional tax' for WB"])


class EveryEngineAsksWhatItReadsTests(LoadedTestCase):
    """Review finding 2 (p04): the bonus line asked two of the four figures the bonus reads."""

    def test_every_figure_the_pay_run_reads_is_in_its_engines_go_live_line(self):
        import re
        from pathlib import Path

        from .statutory import ENGINE_FIGURES, read_figure

        source = (Path(__file__).parent / "payroll.py").read_text() + (Path(__file__).parent / "statutory.py").read_text()
        for engine, kind in re.findall(r'read_figure\(\s*"(\w+)", FigureKind\.(\w+)', source):
            self.assertIn(FigureKind[kind], ENGINE_FIGURES[engine], (engine, kind))
        with self.assertRaisesMessage(AssertionError, "which ENGINE_FIGURES does not list for it"):
            read_figure("ESI", FigureKind.BONUS_FLOOR, D(2026, 10, 31))


class TheWelfareFundIsItsStatesTests(LoadedTestCase):
    """
    O547: the welfare fund file held West Bengal only, so a Maharashtra plant failed go_live_check with
    nothing to confirm, worded as 'LWF MH (not confirmed)' over West Bengal's slabs. Maharashtra's figures
    (statutory/labour_welfare_fund.csv, not confirmed): 25 from the employee and 75 from the employer in
    June and December; West Bengal's 3 and 30. A state with no slabs has none, and is told so.
    """

    go_live = GoLiveStatutoryTests.go_live

    def gaps(self, day=D(2026, 11, 11)):
        return {engine: missing for engine, used, missing in statutory_gaps(day)}

    def welfare(self, code, state):
        from .models import Employee

        Employee.objects.update(employment_status="terminated")
        person = self.worker(code, work_state=state)
        self.paid(person, self.basic, "9000")
        for component in self.lwf:
            self.paid(person, component, "1")
        return person

    def test_a_maharashtra_run_with_the_fund_on_it_is_refused_until_its_schedule_is_confirmed_and_then_takes_it(self):
        person = self.welfare("MH1", "MH")
        self.load()
        with self.assertRaisesMessage(ValidationError, "the schedule of MH from 18 Mar 2024 is not confirmed"):
            self.month_run(2026, 6, post=False, employees=[person])
        self.assertEqual(self.gaps()["LWF"], ["LWF MH (not confirmed)", "LWF-ER MH (not confirmed)"])
        self.confirm_everything()
        self.assertEqual(self.gaps()["LWF"], [])
        june = self.month_run(2026, 6, employees=[person])
        self.assertEqual([self.line(june, person, c).amount for c in self.lwf], [Decimal("25.00"), Decimal("75.00")])
        self.assertEqual(june.levies_not_taken(), [])
        november = self.month_run(2026, 11, post=False, employees=[person])
        self.assertFalse(november.payslips.get(employee=person).lines.filter(component__in=self.lwf).exists())

    def test_west_bengals_unconfirmed_slabs_are_named_as_west_bengals(self):
        self.welfare("WB1", "WB")
        self.load()
        self.assertEqual(self.gaps()["LWF"], ["LWF WB (not confirmed)", "LWF-ER WB (not confirmed)"])

    def test_a_state_with_no_slabs_has_none_and_the_fund_is_not_taken_in_words(self):
        person = self.welfare("KA1", "KA")
        self.load()
        self.confirm_everything()
        none = ("LWF KA (none: its schedule is only for MH, WB, so nothing is taken from people who work in KA; "
                "add KA's slabs, or a slab of nothing for KA if it levies none)")
        self.assertEqual(self.gaps()["LWF"], [none, none.replace("LWF KA", "LWF-ER KA")])
        self.assertIn("FAIL  Statutory: LWF: No confirmed figure covers today for LWF KA (none: its schedule is "
                      "only for MH, WB", self.go_live())
        # The run is not refused: nothing is taken, and it says so, to the payroll officer who works it out.
        start, end = D(2026, 6, 1), D(2026, 6, 30)
        officer = self.in_role("Payroll Officer")
        made = officer.post("/api/hr/pay-runs/", {"period_start": start, "period_end": end, "pay_date": end},
                            format="json")
        self.assertEqual(made.status_code, 201, made.content)
        said = officer.post(f"/api/hr/pay-runs/{made.json()['id']}/calculate/", {"employees": [person.pk]},
                            format="json")
        self.assertEqual(said.status_code, 200, said.content)
        self.assertEqual(said.json()["not_taken"], [
            f"{code} is not taken from KA1 KA1: it has a schedule only for MH, WB, and they work in KA. If KA "
            "levies it, add KA's slabs under People > Pay components; if it does not, a slab of nothing for KA, "
            "confirmed by the Controller, says so." for code in ("LWF", "LWF-ER")])
        from .payroll import PayslipLine

        self.assertEqual(list(PayslipLine.objects.filter(payslip__run=made.json()["id"]).values_list(
            "component__code", flat=True)), ["BASIC"])
        # Karnataka said to levy none (a slab of nothing, confirmed): the check clears and the words go.
        for component in self.lwf:
            PayComponentSlab.objects.create(component=component, state="KA", effective_from=D(2026, 1, 1),
                                            above=Decimal("0"), amount=Decimal("0"))
        self.assertEqual(self.gaps()["LWF"], ["LWF KA (not confirmed)", "LWF-ER KA (not confirmed)"])
        for band in PayComponentSlab.objects.filter(confirmed_on__isnull=True):
            band.confirm(User.objects.get(username="controller-all"))
        self.assertEqual(self.gaps()["LWF"], [])
        from .payroll import PayRun

        run = PayRun.objects.get(pk=made.json()["id"])
        self.assertEqual(run.levies_not_taken(), [])
        run.calculate(employees=[person])
        self.assertFalse(run.payslips.get(employee=person).lines.filter(component__in=self.lwf).exists())
