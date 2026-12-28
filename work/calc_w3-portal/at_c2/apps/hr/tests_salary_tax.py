"""
O716, income tax on salary: the scenario table worked by hand (calc_g134/salary_tds.py) asserted on the engine and
on posted pay runs month by month, and its refusals. Tax year 2026-27, the schedules statutory/salary_tax.csv loads.
"""

import calendar
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.accounting.models import Account, AccountType

from .models import EmployeeCompensation, EmployeePayDetails
from .payroll import ComponentBasis, ComponentKind, PayComponent, PayRun, Rounding, Statutory
from .salary_tax import WORKED, EmployeeTaxYear, Regime, SalaryTaxSchedule, parse_bands
from .tests_payroll import PayrollTestCase

D = Decimal
NEW = dict(regime=Regime.NEW, slabs="0 0\n400000 5\n800000 10\n1200000 15\n1600000 20\n2000000 25\n2400000 30",
           surcharge="5000000 10\n10000000 15\n20000000 25", standard_deduction=D("75000"),
           rebate_income_limit=D("1200000"), rebate_max=D("60000"), rebate_marginal_relief=True,
           cess_percent=D("4"), no_pan_percent=D("20"))
OLD = dict(regime=Regime.OLD, slabs="0 0\n250000 5\n500000 20\n1000000 30",
           surcharge="5000000 10\n10000000 15\n20000000 25\n50000000 37", standard_deduction=D("50000"),
           rebate_income_limit=D("500000"), rebate_max=D("12500"), rebate_marginal_relief=False,
           cess_percent=D("4"), no_pan_percent=D("20"))
YEAR = datetime.date(2026, 4, 1)


def month_end(year, month):
    return datetime.date(year, month, calendar.monthrange(year, month)[1])


class TheScheduleTests(TestCase):
    """The year's tax on a taxable income, as the table works it (income after the standard deduction)."""

    def tax(self, income, figures=NEW, **more):
        return SalaryTaxSchedule(effective_from=YEAR, **figures).tax_on(D(income), **more)

    def test_the_tables_incomes(self):
        cases = {"525000": "0", "1245000": "46800", "2325000": "292500", "1785000": "163280", "1345000": "85020",
                 "1200000": "0"}
        self.assertEqual({income: f"{self.tax(income)}" for income in cases}, cases)

    def test_the_old_regime(self):
        self.assertEqual(self.tax("1120000", OLD), D("154440"))
        self.assertEqual(self.tax("500000", OLD), D("0"))  # the rebate takes its 12,500

    def test_the_surcharge_is_relieved_at_its_edge(self):
        # 50.1 lakh: slabs 10,83,000; with 10% surcharge 11,91,300; at most 10,80,000 + 10,000; with cess.
        self.assertEqual(self.tax("5010000"), D("1133600"))

    def test_without_a_pan_the_higher_of_the_average_rate_and_twenty_per_cent(self):
        self.assertEqual(self.tax("1245000", without_pan=True), D("249000"))
        self.assertEqual(self.tax("525000", without_pan=True), D("0"))  # nothing due, so nothing to raise

    def test_a_band_that_does_not_read_is_refused_in_words(self):
        for text, said in (("0 0\n400000", "is not an amount and a per cent"),
                           ("0 0\n400000 5\n300000 10", "starts above the one before it"),
                           ("0 0\n400000 105", "between 0 and 100")):
            with self.subTest(text=text), self.assertRaisesMessage(ValidationError, said):
                parse_bands(text, "Slabs")


class SalaryTaxTestCase(PayrollTestCase):
    def setUp(self):
        super().setUp()
        self.tds_payable = Account.objects.create(code="2480", name="TDS on salary payable",
                                                  account_type=AccountType.LIABILITY)
        self.tds = PayComponent.objects.create(
            code="TDS", name="Income tax on salary (TDS)", kind=ComponentKind.DEDUCTION,
            basis=ComponentBasis.SALARY_TAX, statutory=Statutory.TDS, rounding=Rounding.RUPEE, sequence=900,
            liability_account=self.tds_payable)
        controller = User.objects.create_user("controller")
        for figures in (NEW, OLD):
            SalaryTaxSchedule.objects.create(effective_from=YEAR, **figures).confirm(controller)

    def person(self, code, salary, since=YEAR, pan="ABCDE1234F", **kwargs):
        person = self.employee(code, hire=kwargs.pop("hire", datetime.date(2020, 1, 1)), **kwargs)
        if pan:
            EmployeePayDetails.objects.create(employee=person, pan=pan)
        self.pay(person, self.salary, salary, since=since)
        return person

    def month(self, year, month, post=True):
        end = month_end(year, month)
        run = PayRun.objects.create(period_start=end.replace(day=1), period_end=end, pay_date=end,
                                    name=f"{end:%B %Y}")
        run.calculate()
        if post:
            run.post()
        return run

    def tds_on(self, run, person):
        lines = run.payslips.get(employee=person).lines.filter(kept_statutory=Statutory.TDS)
        return sum((line.amount for line in lines), D("0"))

    def months(self, first, last):
        """Runs for each month from (year, month) `first` to `last`, posted; the run of each."""
        (year, month), runs = first, []
        while (year, month) <= last:
            runs.append(self.month(year, month))
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return runs


class AMonthsTaxTests(SalaryTaxTestCase):
    def test_a_50_000_a_month_nothing(self):
        person = self.person("A", "50000")
        self.assertEqual(self.tds_on(self.month(2026, 4), person), D("0"))

    def test_b_1_10_000_a_month_3_900_each_month_and_owed_to_the_payable(self):
        person = self.person("B", "110000")
        runs = self.months((2026, 4), (2026, 6))
        self.assertEqual([self.tds_on(run, person) for run in runs], [D("3900")] * 3)
        self.assertEqual(self.balance(self.tds_payable), D("-11700.00"))
        kept = runs[0].payslips.get().lines.get(kept_statutory=Statutory.TDS).kept_terms
        worked = dict(zip(WORKED, kept["worked"]))
        self.assertEqual((worked["income"], worked["year_tax"], kept["salary_tax"][2]),
                         ("1245000.00", "46800.00", "new"))

    def test_c_2_00_000_a_month(self):
        person = self.person("C", "200000")
        self.assertEqual(self.tds_on(self.month(2026, 4), person), D("24375"))

    def test_d_an_october_joiner_with_a_previous_employer(self):
        person = self.person("D", "200000", since=datetime.date(2026, 10, 1), hire=datetime.date(2026, 10, 1))
        EmployeeTaxYear.objects.create(employee=person, year_start=YEAR, previous_salary=D("1200000"),
                                       previous_tax=D("100000"))
        self.assertEqual(self.tds_on(self.month(2026, 10), person), D("32083"))

    def test_e_a_december_go_live_with_the_old_payrolls_year_brought_in(self):
        person = self.person("E", "200000")
        EmployeeTaxYear.objects.create(employee=person, year_start=YEAR, brought_salary=D("1600000"),
                                       brought_tax=D("195000"))
        self.assertEqual(self.tds_on(self.month(2026, 12), person), D("24375"))

    def test_f_a_rise_entered_in_october(self):
        person = self.person("F", "110000")
        runs = self.months((2026, 4), (2026, 9))
        EmployeeCompensation.objects.filter(employee=person).update(effective_to=datetime.date(2026, 9, 30))
        self.pay(person, self.salary, "200000", since=datetime.date(2026, 10, 1))
        runs.append(self.month(2026, 10))
        self.assertEqual([self.tds_on(run, person) for run in runs], [D("3900")] * 6 + [D("23313")])

    def test_f2_a_rise_entered_ahead_is_projected_from_its_month(self):
        # Entered in April for October: May to September at 1,10,000, October to March at 2,00,000; 1,63,280 / 12.
        person = self.person("F2", "110000")
        EmployeeCompensation.objects.filter(employee=person).update(effective_to=datetime.date(2026, 9, 30))
        self.pay(person, self.salary, "200000", since=datetime.date(2026, 10, 1))
        self.assertEqual(self.tds_on(self.month(2026, 4), person), D("13607"))

    def test_g_a_bonus_in_march_is_taxed_in_march_and_not_projected(self):
        person = self.person("G", "110000")
        runs = self.months((2026, 4), (2027, 2))
        self.assertEqual({self.tds_on(run, person) for run in runs}, {D("3900")})
        EmployeeCompensation.objects.create(employee=person, component=self.bonus, amount=D("100000"),
                                            effective_from=datetime.date(2027, 3, 1),
                                            effective_to=datetime.date(2027, 3, 31))
        self.assertEqual(self.tds_on(self.month(2027, 3), person), D("42120"))

    def test_h_the_old_regime_with_deductions_the_accountant_verified(self):
        person = self.person("H", "110000")
        EmployeeTaxYear.objects.create(employee=person, year_start=YEAR, regime=Regime.OLD, deductions=D("150000"))
        self.assertEqual(self.tds_on(self.month(2026, 4), person), D("12870"))

    def test_i_12_75_000_a_year_is_the_rebates_edge(self):
        person = self.person("I", "106250")
        self.assertEqual(self.tds_on(self.month(2026, 4), person), D("0"))

    def test_without_a_pan_twenty_per_cent_of_the_year(self):
        person = self.person("N", "110000", pan="")
        # The higher of 46,800 and 20% of 12,45,000: 2,49,000 over twelve months.
        self.assertEqual(self.tds_on(self.month(2026, 4), person), D("20750"))

    def test_a_reimbursement_is_not_salary_and_a_paid_bonus_is(self):
        person = self.person("R", "100000")
        refund = PayComponent.objects.create(
            code="REIMB", name="Travel reimbursed", kind=ComponentKind.EARNING, basis=ComponentBasis.FIXED,
            expense_account=self.wages, sequence=30, income_tax=False)
        self.pay(person, refund, "50000", since=YEAR)
        # 12L less 75,000 is 11.25L: no tax, the 50,000 a month of travel left out. Counted, it would be 17.25L.
        self.assertEqual(self.tds_on(self.month(2026, 4), person), D("0"))


class TwoRunsAMonthAndALeaverTests(SalaryTaxTestCase):
    def test_a_second_run_of_the_month_tops_the_months_share_up(self):
        # 2,00,000 a month paid as 1,00,000 a fortnight: a fixed amount is a pay period's. April's share is
        # 24,375 (case C) whatever the first half took: it projects 2,00,000 a month (its 1,00,000 over 15 of
        # April's 30 days) and takes 22,208 of 22.25 lakh's 2,66,500; the second takes the rest, 2,167.
        person = self.person("FN", "100000")
        first = PayRun.objects.create(period_start=datetime.date(2026, 4, 1), period_end=datetime.date(2026, 4, 15),
                                      pay_date=datetime.date(2026, 4, 15), name="First half")
        first.calculate()
        first.post()
        second = PayRun.objects.create(period_start=datetime.date(2026, 4, 16), period_end=datetime.date(2026, 4, 30),
                                       pay_date=datetime.date(2026, 4, 30), name="Second half")
        second.calculate()
        second.post()
        self.assertEqual((self.tds_on(first, person), self.tds_on(second, person)), (D("22208"), D("2167")))

    def test_a_leavers_last_slip_projects_nothing(self):
        # Leaving on 31 October at 2,00,000: April to September deducted 6 x 24,375 = 1,46,250 on a year projected
        # at 24 lakh. October's slip counts only the 14 lakh paid: 13.25 lakh taxable, 81,900, already passed.
        person = self.person("LV", "200000", termination_date=datetime.date(2026, 10, 31),
                             employment_status="terminated")
        runs = self.months((2026, 4), (2026, 10))
        self.assertEqual([self.tds_on(run, person) for run in runs], [D("24375")] * 6 + [D("0")])


class TheRefusalsTests(SalaryTaxTestCase):
    def test_no_schedule_at_all_is_refused_naming_where_it_is_loaded(self):
        SalaryTaxSchedule.objects.all().delete()
        self.person("Y", "110000")
        with self.assertRaisesMessage(ValidationError, "no salary tax schedule for the new regime from 30 Apr "
                                                       "2026 or before"):
            self.month(2026, 4)

    def test_a_new_tax_year_is_worked_at_last_years_until_its_own_is_entered(self):
        # April's wages are paid; the slip keeps which schedule it used, and the later months correct the tax.
        person = self.person("Y2", "110000", since=datetime.date(2027, 4, 1))
        run = self.month(2027, 4)
        self.assertEqual(self.tds_on(run, person), D("3900"))
        kept = run.payslips.get().lines.get(kept_statutory=Statutory.TDS).kept_terms["salary_tax"]
        self.assertEqual(kept[1], "2026-04-01")

    def test_an_unconfirmed_schedule_is_refused(self):
        SalaryTaxSchedule.objects.create(effective_from=datetime.date(2027, 4, 1), **NEW)
        self.person("U", "110000", since=datetime.date(2027, 4, 1))
        with self.assertRaisesMessage(ValidationError, "is not confirmed"):
            self.month(2027, 4)

    def test_the_regime_is_chosen_once_a_year(self):
        person = self.person("Q", "110000")
        chosen = EmployeeTaxYear.objects.create(employee=person, year_start=YEAR)
        self.month(2026, 4)
        chosen.regime = Regime.OLD
        with self.assertRaisesMessage(ValidationError, "the regime is chosen once a year"):
            chosen.save()

    def test_a_previous_employer_entered_between_calculating_and_posting_is_refused_at_posting(self):
        person = self.person("P", "110000")
        run = self.month(2026, 4, post=False)
        EmployeeTaxYear.objects.create(employee=person, year_start=YEAR, previous_salary=D("500000"))
        with self.assertRaisesMessage(ValidationError, "pay has changed since this run was calculated"):
            run.post()

    def test_a_used_schedule_is_not_changed(self):
        self.person("S", "110000")
        self.month(2026, 4)
        schedule = SalaryTaxSchedule.objects.get(regime=Regime.NEW)
        schedule.cess_percent = D("5")
        with self.assertRaisesMessage(ValidationError, "it is not changed"):
            schedule.save()

    def test_one_component_deducts_the_tax(self):
        with self.assertRaisesMessage(ValidationError, "another is active"):
            PayComponent.objects.create(
                code="TDS2", name="Another", kind=ComponentKind.DEDUCTION, basis=ComponentBasis.SALARY_TAX,
                statutory=Statutory.TDS, liability_account=self.tds_payable, sequence=901)


class LoadedAndAskedTests(PayrollTestCase):
    """O716 through the loader, the API as the people who use it, the go-live check and the import."""

    def setUp(self):
        super().setUp()
        from io import StringIO

        from django.core.management import call_command

        call_command("setup_roles", verbosity=0)
        call_command("setup_statutory", stdout=StringIO())

    def in_role(self, role):
        from django.contrib.auth.models import Group
        from rest_framework.test import APIClient

        person = User.objects.create_user(f"{role.replace(' ', '_')}-{User.objects.count()}")
        person.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(person)
        return client

    def test_the_file_loads_both_regimes_for_2026_27_unconfirmed(self):
        self.assertEqual(sorted(SalaryTaxSchedule.objects.values_list("regime", "effective_from", "confirmed_on")),
                         [("new", YEAR, None), ("old", YEAR, None)])
        new = SalaryTaxSchedule.objects.get(regime=Regime.NEW)
        self.assertEqual(new.tax_on(D("1245000")), D("46800"))

    def test_only_the_controller_confirms_a_schedule_and_payroll_keeps_the_tax_years(self):
        schedule = SalaryTaxSchedule.objects.get(regime=Regime.NEW)
        body = {name: (str(value) if not isinstance(value, bool) else value)
                for name, value in schedule.figures().items()}
        for role in ("Payroll Officer", "HR Admin", "Sales Rep"):
            self.assertEqual(self.in_role(role).post(f"/api/hr/salary-tax-schedules/{schedule.pk}/confirm/", body,
                                                     format="json").status_code, 403, role)
        done = self.in_role("Controller").post(f"/api/hr/salary-tax-schedules/{schedule.pk}/confirm/", body,
                                               format="json")
        self.assertEqual(done.status_code, 200, done.content)
        officer = self.in_role("Payroll Officer")
        person = self.employee("T1")
        made = officer.post("/api/hr/employee-tax-years/", {
            "employee": person.pk, "year_start": "2026-04-01", "regime": "old", "deductions": "150000.00"},
            format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(officer.get("/api/hr/salary-tax-schedules/").status_code, 200)
        self.assertEqual(self.in_role("Sales Rep").get("/api/hr/employee-tax-years/").status_code, 403)
        refused = officer.post("/api/hr/employee-tax-years/", {
            "employee": self.employee("T2").pk, "year_start": "2026-04-01", "regime": "new",
            "deductions": "1000.00"}, format="json")
        self.assertEqual((refused.status_code, "deductions" in refused.json()), (400, True), refused.json())

    def test_go_live_asks_the_schedule_and_names_who_has_no_pan(self):
        from io import StringIO

        from django.core.management import call_command

        from .statutory_check import statutory_gaps

        PayComponent.objects.create(
            code="TDS", name="Income tax on salary (TDS)", kind=ComponentKind.DEDUCTION,
            basis=ComponentBasis.SALARY_TAX, statutory=Statutory.TDS, sequence=900,
            liability_account=Account.objects.create(code="2480", name="TDS on salary payable",
                                                     account_type=AccountType.LIABILITY))
        day = datetime.date(2026, 12, 1)
        self.assertIn(("Salary tax", True, ["the new regime's salary tax schedule"]), statutory_gaps(day))
        SalaryTaxSchedule.objects.get(regime=Regime.NEW).confirm(User.objects.create_user("c"))
        self.assertIn(("Salary tax", True, []), statutory_gaps(day))
        person = self.employee("NOPAN")
        EmployeeTaxYear.objects.create(employee=person, year_start=YEAR, regime=Regime.OLD)
        self.assertIn(("Salary tax", True, ["the old regime's salary tax schedule"]), statutory_gaps(day))
        from django.core.management import CommandError

        out = StringIO()
        with self.assertRaises(CommandError):  # not ready: this plant has none of its files in
            call_command("go_live_check", stdout=out)
        self.assertIn("Employees with no PAN", out.getvalue())
        self.assertIn("NOPAN", out.getvalue())
        self.assertNotIn("Salary tax schedule", out.getvalue())
        # In the next tax year with no schedule of its own entered: last year's is used, and said.
        from apps.assets.tests import the_plants_day

        with the_plants_day(datetime.date(2027, 4, 10)), self.assertRaises(CommandError):
            call_command("go_live_check", stdout=(later := StringIO()))
        self.assertIn("None is loaded for the tax year from 01 Apr 2027: the one from 01 Apr 2026 is used.",
                      later.getvalue())

    def test_the_old_payrolls_year_comes_in_and_once(self):
        from apps.imports.importer import run

        person = self.employee("Y1")
        text = ("employee_number,year_start,regime,brought_salary,brought_tax\n"
                "Y1,2026-04-01,new,1600000,195000\n")
        report = run("salary_tax_years", text, commit=True)
        self.assertTrue(report.committed, report.errors)
        self.assertEqual(EmployeeTaxYear.objects.values_list("employee", "brought_salary", "brought_tax").get(),
                         (person.pk, D("1600000.00"), D("195000.00")))
        again = run("salary_tax_years", text, commit=True)
        self.assertEqual([(row, column) for row, column, _ in again.errors], [(2, "year_start")])
        wrong = run("salary_tax_years", "employee_number,year_start,regime\nY1,2027-04-01,middle\n", commit=True)
        self.assertEqual([(row, column) for row, column, _ in wrong.errors], [(2, "regime")])


class TheStatementAndTheYearTests(SalaryTaxTestCase):
    """O717: the deposit's challan, the quarter's statement (Annexure I), each person's year (Annexure II, Part B)."""

    def setUp(self):
        super().setUp()
        from apps.core.models import Company

        Company.objects.filter(pk=Company.get().pk).update(tan="PNED04821F")

    def payment_out(self, amount, month):
        from apps.accounting.models import Payment, PaymentDirection
        from apps.core.models import Party

        payment = Payment.objects.create(
            party=Party.objects.get_or_create(code="ITD", defaults={"name": "Income Tax Department"})[0],
            direction=PaymentDirection.DISBURSEMENT, payment_date=month_end(month.year, month.month)
            + datetime.timedelta(days=6), amount=D(amount), currency=self.usd, bank_account=self.bank,
            counterpart_account=self.tds_payable)
        payment.post()
        return payment

    def pay_over(self, amount, month, payment=None, **challan):
        from .payroll import StatutoryRemittance

        return StatutoryRemittance.objects.create(payment=payment or self.payment_out(amount, month),
                                                  liability_account=self.tds_payable, period=month,
                                                  amount=D(amount), **challan)

    def test_tax_on_salary_paid_over_names_its_challan(self):
        self.person("B", "110000")
        self.month(2026, 4)
        april = datetime.date(2026, 4, 1)
        payment = self.payment_out("3900", april)
        with self.assertRaisesMessage(ValidationError, "give its BSR code, serial number and date"):
            self.pay_over("3900", april, payment=payment)
        with self.assertRaisesMessage(ValidationError, "A BSR code is seven digits"):
            self.pay_over("3900", april, payment=payment, bsr_code="05103", challan_serial="42",
                          challan_date=datetime.date(2026, 5, 6))
        made = self.pay_over("3900", april, payment=payment, bsr_code="0510308", challan_serial="00042",
                             challan_date=datetime.date(2026, 5, 6))
        self.assertEqual(self.balance(self.tds_payable), D("0.00"))
        self.assertEqual((made.bsr_code, made.challan_serial), ("0510308", "00042"))

    def test_the_quarters_statement_lists_each_months_tax_with_its_challan(self):
        from .salary_tax import salary_tds_return

        person = self.person("B", "110000")
        self.months((2026, 4), (2026, 6))
        self.pay_over("3900", datetime.date(2026, 4, 1), bsr_code="0510308", challan_serial="00042",
                      challan_date=datetime.date(2026, 5, 6))
        rows = salary_tds_return(datetime.date(2026, 4, 1), datetime.date(2026, 6, 30))
        self.assertEqual([(row["month"], row["employee"], row["pan"], row["salary"], row["tax"], row["challan"])
                          for row in rows],
                         [("2026-04", "B", "ABCDE1234F", D("110000.00"), D("3900.00"), "0510308/00042"),
                          ("2026-05", "B", "ABCDE1234F", D("110000.00"), D("3900.00"), ""),
                          ("2026-06", "B", "ABCDE1234F", D("110000.00"), D("3900.00"), "")])
        self.assertEqual(rows[0]["challan_date"], datetime.date(2026, 5, 6))
        self.assertEqual(person.employee_number, "B")

    def test_the_year_reads_as_the_slips_worked_it(self):
        from apps.assets.tests import the_plants_day

        from .salary_tax import salary_tax_year

        self.person("B", "110000")
        with the_plants_day(datetime.date(2027, 4, 10)):
            self.months((2026, 4), (2027, 3))
            year = salary_tax_year(YEAR)
        self.assertEqual([(row["salary_here"], row["income"], row["tax"], row["deducted_here"]) for row in year],
                         [(D("1320000.00"), D("1245000.00"), D("46800"), D("46800.00"))])

    def test_the_endpoints_name_the_form_of_the_period_for_the_people_who_may_read_them(self):
        from io import StringIO

        from django.contrib.auth.models import Group
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        self.person("B", "110000")
        self.months((2026, 4), (2026, 4))

        def as_(role):
            person = User.objects.create_user(f"{role.replace(' ', '_')}-{User.objects.count()}")
            person.groups.add(Group.objects.get(name=role))
            client = APIClient()
            client.force_authenticate(person)
            return client

        officer = as_("Payroll Officer")
        quarter = officer.get("/api/hr/salary-tax-return/", {"from": "2026-04-01", "to": "2026-06-30"})
        self.assertEqual(quarter.status_code, 200, quarter.content)
        self.assertEqual((quarter.json()["form"], quarter.json()["tan"], len(quarter.json()["rows"])),
                         ("Form 138", "PNED04821F", 1))
        before = officer.get("/api/hr/salary-tax-return/", {"from": "2026-01-01", "to": "2026-03-31"})
        self.assertEqual((before.json()["form"], before.json()["year"]), ("Form 24Q", []))
        year = officer.get("/api/hr/salary-tax-statements/", {"year": "2026"})
        self.assertEqual((year.status_code, year.json()["certificate"], year.json()["year"]),
                         (200, "Form 130", "2026-27"))
        for role in ("Sales Rep", "Employee Self Service"):
            self.assertEqual(as_(role).get("/api/hr/salary-tax-return/",
                                           {"from": "2026-04-01", "to": "2026-06-30"}).status_code, 403, role)



class TheCertificateAndOnesOwnYearTests(SalaryTaxTestCase):
    """O718: Part B on paper for the Payroll Officer to hand out, and each person's own year and certificate."""

    def setUp(self):
        super().setUp()
        from django.core.management import call_command

        call_command("setup_roles", verbosity=0)
        self.b = self.person("B", "110000")
        self.c = self.person("C", "200000")
        self.months((2026, 4), (2026, 5))

    def as_(self, role, employee=None):
        from django.contrib.auth.models import Group
        from rest_framework.test import APIClient

        login = User.objects.create_user(f"{role.replace(' ', '_')}-{User.objects.count()}")
        login.groups.add(Group.objects.get(name=role))
        if employee is not None:
            employee.user = login
            employee.save(update_fields=["user"])
        client = APIClient()
        client.force_authenticate(login)
        return client

    def test_the_payroll_officer_prints_a_persons_part_b(self):
        officer = self.as_("Payroll Officer")
        made = officer.get("/api/hr/salary-tax-statements/certificate/", {"year": "2026", "employee": self.b.pk})
        self.assertEqual((made.status_code, made["Content-Type"]), (200, "application/pdf"), made.content[:200])
        self.assertTrue(made.content.startswith(b"%PDF"))
        nothing = officer.get("/api/hr/salary-tax-statements/certificate/", {"year": "2027", "employee": self.b.pk})
        self.assertEqual(nothing.status_code, 400)
        self.assertEqual(self.as_("Sales Rep").get("/api/hr/salary-tax-statements/certificate/", {
            "year": "2026", "employee": self.b.pk}).status_code, 403)

    def test_a_person_sees_their_own_year_and_no_one_elses(self):
        mine = self.as_("Employee Self Service", employee=self.b)
        read = mine.get("/api/hr/my-tax-year/", {"year": "2026"})
        self.assertEqual(read.status_code, 200, read.content)
        self.assertEqual([(row["employee"], row["salary_here"], row["deducted_here"]) for row in read.json()["rows"]],
                         [("B", "220000.00", "7800.00")])
        paper = mine.get("/api/hr/my-tax-year/pdf/", {"year": "2026"})
        self.assertEqual((paper.status_code, paper.content[:4]), (200, b"%PDF"))
        self.assertEqual(mine.get("/api/hr/salary-tax-statements/", {"year": "2026"}).status_code, 403)
        self.assertEqual(mine.get("/api/hr/salary-tax-statements/certificate/", {
            "year": "2026", "employee": self.c.pk}).status_code, 403)

    def test_part_b_prints_the_figures_the_year_statement_gives(self):
        """The paper says what the statement says: the layout is handed the year's figures, not worked again."""
        from unittest import mock

        from apps.core.documents import grouped
        from apps.hr import salary_tax_print

        with mock.patch.object(salary_tax_print, "render_document", return_value=b"%PDF") as drawn:
            salary_tax_print.tax_year_pdf(self.b, datetime.date(2026, 4, 1))
        laid_out = drawn.call_args.kwargs
        # Worked in calc_g134/o718_partb.py: two months of 1,10,000; less 75,000; nothing taxed under 4 lakh;
        # 3,900 deducted each month.
        self.assertEqual([amount for _, amount in laid_out["table"][1]],
                         [grouped(Decimal(x)) for x in ("220000.00", "0.00", "75000.00", "0.00", "145000.00", "0.00")])
        self.assertEqual([amount for _, amount in laid_out["totals"]], [Decimal("0.00"), Decimal("7800.00")])
        self.assertEqual(laid_out["number"], "2026-27-B")
        self.assertIn("Form 130", laid_out["heading"])
