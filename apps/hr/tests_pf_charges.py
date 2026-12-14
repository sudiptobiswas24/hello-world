"""
The EPF administration charge and EDLI, the employer's on the month (O536), in tests_statutory's plant with
June's files marked (tests_statutory_files):

  A and B each file 15,000 of EPF wages and 15,000 of EDLI wages (the pension ceiling of 15,000 by default).
  The month: 30,000 each. Administration 0.50% = 150, under the least of 500: 500. EDLI 0.50% = 150.
  The members' PF lines: 1,800 + 1,800 each, 7,200; PF payable for June 7,200 + 650 = 7,850.

Worked in calc_g94/o536.py, the plain-Python table these numbers came from.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from .payroll import PayRun, statutory_liabilities
from .pf_charges import PfMonthCharge
from .statutory import FigureKind, StatutoryFigure
from .tests_statutory import JUNE
from .tests_statutory_files import FilesTestCase


class PfMonthChargeTests(FilesTestCase):
    def run_of(self, *people):
        run = PayRun.objects.create(period_start=JUNE[0], period_end=JUNE[1], pay_date=JUNE[1])
        run.calculate(employees=list(people))
        run.post()
        return run

    def booked(self):
        rows = PfMonthCharge.objects.filter(period=JUNE[0]).order_by("pk")
        return [(row.admin_booked, row.edli_booked) for row in rows]

    def june_owed(self):
        """June's PF payable as the liabilities report reads it today, after any void."""
        return next(row["deducted"] for row in statutory_liabilities()
                    if row["account"] == self.pf_payable and row["period"] == JUNE[0])

    def test_the_month_pays_the_least_charge_and_edli_on_its_wages(self):
        run = self.run_for(*JUNE)
        row = PfMonthCharge.objects.get()
        self.assertEqual((row.run, row.epf_wages, row.edli_wages, row.admin, row.edli, row.admin_booked,
                          row.edli_booked), (run, Decimal("30000"), Decimal("30000"), Decimal("500"),
                                             Decimal("150"), Decimal("500"), Decimal("150")))
        self.assertEqual((row.expense_account, row.liability_account), (self.employer, self.pf_payable))
        self.assertEqual(self.balance(self.pf_payable), Decimal("-7850"))
        self.assertEqual(self.june_owed(), Decimal("7850"))
        # The figures it was worked at, as the run kept them on its PF lines.
        self.assertEqual({kind: term[2] for kind, term in row.terms.items()},
                         {"pf_admin_rate": "0.5", "pf_admin_minimum": "500", "edli_rate": "0.5"})

    def test_the_challan_that_paid_it_clears_the_month(self):
        self.run_for(*JUNE)
        self.remit(self.pf_payable, "7850")
        self.assertEqual(self.balance(self.pf_payable), Decimal("0"))
        # And not a rupee more: the challan is the month's charge and its members' shares.
        with self.assertRaisesMessage(ValidationError, "owes 0.00 for June 2026"):
            self.remit(self.pf_payable, "1")

    def test_two_runs_of_the_month_and_the_first_voided(self):
        first = self.run_of(self.a)
        self.run_of(self.b)
        first.void()
        # A alone: 500 and 75; B adds no charge and 75 of EDLI; A voided takes its 75 of EDLI back off, and the
        # least a month stays, now B's.
        self.assertEqual(self.booked(), [(Decimal("500"), Decimal("75")), (Decimal("0"), Decimal("75")),
                                         (Decimal("0"), Decimal("-75"))])
        self.assertEqual(PfMonthCharge.objects.order_by("pk").last().voided, True)
        self.assertEqual(self.balance(self.pf_payable), Decimal("-4175"))
        self.assertEqual(self.june_owed(), Decimal("4175"))

    def test_the_only_run_voided_takes_it_all_back(self):
        run = self.run_for(*JUNE)
        run.void()
        self.assertEqual(self.booked(), [(Decimal("500"), Decimal("150")), (Decimal("-500"), Decimal("-150"))])
        self.assertEqual((self.balance(self.pf_payable), self.balance(self.employer)), (Decimal("0"), Decimal("0")))

    def test_a_void_weighs_what_the_charge_comes_off_by(self):
        first = self.run_of(self.a)
        self.run_of(self.b)
        # 7,850 owed; without A it is B's 3,600 and 575. 4,200 paid over is more than that, though not more than
        # the 4,250 the run's own lines leave.
        self.remit(self.pf_payable, "4200")
        with self.assertRaisesMessage(ValidationError, "would leave 4175.00 deducted"):
            first.void()

    def test_above_the_least_and_rounded_to_the_rupee_once(self):
        for kind, value in ((FigureKind.PF_ADMIN_RATE, "1.7"), (FigureKind.EDLI_RATE, "0.5025")):
            StatutoryFigure.objects.create(kind=kind, effective_from=JUNE[0], value=Decimal(value), source="test",
                                           confirmed_on=JUNE[0])
        self.run_for(*JUNE)
        # 1.7% of 30,000 is 510, above 500; 0.5025% of 30,000 is 150.75, 151 to the rupee.
        row = PfMonthCharge.objects.get()
        self.assertEqual((row.admin, row.edli), (Decimal("510"), Decimal("151")))

    def test_refused_while_a_figure_waits(self):
        StatutoryFigure.objects.create(kind=FigureKind.EDLI_RATE, effective_from=JUNE[0], value=Decimal("0.6"),
                                       source="test")
        with self.assertRaisesMessage(ValidationError, "EDLI, the employer's contribution, per cent of the month's "
                                                       "EDLI wages of 0.6 from 01 Jun 2026 is not confirmed"):
            self.run_for(*JUNE)
        self.assertFalse(PfMonthCharge.objects.exists())

    def test_refused_where_no_line_is_the_employers_share(self):
        # The charge is booked where the employer's share is; a run with none has nowhere, and posts nothing.
        # go_live_check says so first.
        from .statutory_check import statutory_gaps

        said = "no active pay component marked 'Provident fund, the employer's share"
        def saying():
            pf = next(missing for engine, _used, missing in statutory_gaps(JUNE[1]) if engine == "PF")
            return [gap for gap in pf if gap.startswith(said)]

        self.assertEqual(saying(), [])
        self.pf_er.statutory = ""
        self.pf_er.save()
        self.assertEqual(len(saying()), 1)
        with self.assertRaisesMessage(ValidationError, "no line of it is marked as the employer's share"):
            self.run_for(*JUNE)
        self.assertFalse(PayRun.objects.filter(status="posted").exists())
        self.assertFalse(PfMonthCharge.objects.exists())
        self.assertEqual(self.balance(self.pf_payable), Decimal("0"))

    def test_a_share_named_pension_alone_is_where_it_is_booked(self):
        # The whole 12% named as pension (the ECR files it as it is): the charge goes where that line went.
        self.pf_er.statutory = "eps"
        self.pf_er.save()
        self.run_for(*JUNE)
        row = PfMonthCharge.objects.get()
        self.assertEqual((row.admin, row.edli, row.expense_account, row.liability_account),
                         (Decimal("500"), Decimal("150"), self.employer, self.pf_payable))

    def test_a_figure_the_month_was_charged_at_stays(self):
        self.run_for(*JUNE)
        rate = StatutoryFigure.objects.get(kind=FigureKind.PF_ADMIN_RATE)
        rate.value = Decimal("0.65")
        with self.assertRaises(ValidationError):
            rate.save()

    def test_a_charge_booked_is_neither_edited_nor_deleted(self):
        self.run_for(*JUNE)
        row = PfMonthCharge.objects.get()
        with self.assertRaisesMessage(ValidationError, "it is not edited"):
            row.save()
        with self.assertRaisesMessage(ValidationError, "it is not deleted"):
            row.delete()
