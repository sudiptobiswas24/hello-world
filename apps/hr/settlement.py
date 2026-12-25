"""
Full-and-final settlement (L34): what a leaver is owed and owes, on one posted document.

The Code on Wages 2019 s.17(2): wages of a person removed, dismissed, retrenched or resigning are paid within two
working days of the day they left. What is settled, each worked out on the leaving day and kept:

- Leave encashed: the paid earned leave (policies of the vacation kind) unused on the leaving day, at a month's
  wages over 26 a day (OSH Code s.32(1)(vii); the Factories Act s.79's wages for leave). Wages are the Code's
  (s.2(y)): basic and dearness allowance, the components marked ordinary wages, as gratuity reads them.
- Notice short: the days of the notice required that were not served, at a month's wages over 30 a calendar day:
  paid by the plant when it gave the short notice, recovered from the person when they did, never past what the
  settlement pays them besides gratuity (Payment of Gratuity Act s.13: gratuity is not set off).
- Gratuity: gratuity_due on the leaving day, after five years or on death or disablement, against the provision the
  runs accrued; none where a GratuityPayout stands (it paid it), and none paid by a payout while this stands.
- Advances and loans: what the final slip could not take, recovered after the notice, within what is left.
- Bonus: the accounting year's so far, at the dated least per cent, against what the runs accrued; the year's
  statement counts it as paid, and its declaration as accrued (bonus.py).
- The last salary: the final slip, worked and paid by its run, which must be posted first; its net is shown.
- Income tax on the whole (TDS): the tax year's tax on everything paid and this, less everything deducted; leave
  encashment is exempt up to the least of itself, ten months' wages and the dated limit (s.10(10AA)(ii));
  gratuity within the Act's ceiling is exempt (s.10(10)(ii)).

Posted as made: Dr the leave and notice pay expense, the gratuity provision, bonus payable (and the bonus expense for
any difference); Cr notice recovered, the advance receivable, TDS payable, and net pay payable for the net, paid by a
payment against net pay (pay()). Reverse: void, which reverses the entry, refused while its payment stands, while a
bonus declaration of its year stands, or while what it deducted has been paid over. The edits it stands on are
refused under it: the leaving date, the final run's void, a leave request of the year, an advance's void, a
gratuity payout. Never edited or deleted.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.accounting.models import round_money
from apps.core.models import (AuditModel, Company, correction_date, documents_it_answers_to, lock_rows, serialised,
                              takes_back, to_date)

from .gratuity import LeavingReason

# Days a month's wages is divided by: 26 working days for leave (as gratuity's 15/26), 30 calendar days for notice.
LEAVE_DIVISOR = Decimal("26")
NOTICE_DIVISOR = Decimal("30")
# Code on Wages s.17(2): within two working days of leaving.
DUE_WITHIN_WORKING_DAYS = 2
# s.10(10AA)(ii): exempt up to ten months' average salary (wages last drawn here).
LEAVE_EXEMPT_MONTHS = 10
# The components the settlement's own amounts are booked through (setup_payroll seeds them).
LEAVE_CODE, NOTICE_PAY_CODE, NOTICE_RECOVERY_CODE = "LEAVE-ENC", "NOTICE-PAY", "NOTICE-REC"


class NoticeBy(models.TextChoices):
    EMPLOYEE = "employee", "The employee (resigned)"
    EMPLOYER = "employer", "The employer"


def due_on(employee, left):
    """The second working day after the leaving day, on the person's working pattern and holidays."""
    from .calendars import WorkingCalendar

    calendar = WorkingCalendar(pattern=employee.working_days, region=employee.holiday_region or "")
    return calendar.offset_forward(left + datetime.timedelta(days=1), DUE_WITHIN_WORKING_DAYS - 1)


def wages_on(employee, day):
    """A month's basic and dearness allowance in force on `day` (gratuity.wage_components)."""
    from .gratuity import wage_components
    from .payroll import EmployeeCompensation

    total = Decimal("0")
    for row in EmployeeCompensation.objects.filter(employee=employee, component__in=wage_components(),
                                                   effective_from__lte=day):
        if row.covers(day):
            total += row.amount
    return total


def final_slip(employee, left):
    """The posted slip whose period holds the leaving day: the last salary."""
    from .payroll import Payslip, PayRunStatus

    return Payslip.objects.filter(employee=employee, run__status=PayRunStatus.POSTED, run__period_start__lte=left,
                                  run__period_end__gte=left).select_related("run").order_by("-run__period_end",
                                                                                            "-pk").first()


def standing_settlement(employee_id):
    return next((settlement for settlement in FullAndFinalSettlement.objects.filter(
        employee_id=employee_id, voided_at__isnull=True).order_by("pk")), None)


def refuse_under_a_settlement(employee_id, doing):
    """For each edit a standing settlement was worked out on: refused in words, naming it."""
    standing = standing_settlement(employee_id)
    if standing is not None:
        raise ValidationError(f"{standing} was worked out on it, so {doing} is refused. Void the settlement first.")


# The leave a leaver is paid for: earned leave, paid. Read by what the settlement pays (_leave) and by what its
# refusal says (hr8): told of a casual-leave year that "is part of the leave they are paid for", the clerk was told
# something untrue, since casual leave is never paid out.
ENCASHED = {"leave_type": "vacation", "is_paid": True}


def encashed(policy):
    return all(getattr(policy, name) == value for name, value in ENCASHED.items())


def refuse_while_the_year_before_is_open(employee, left):
    """
    Someone who leaves in a year was still here on its 1 January, so the close of the year before reads them and
    writes their carry into the leaving year (review of L34). Settled before that close, their unused days of last
    year were left out of what they were paid, and the close was then refused for the whole plant, because it
    changes an allowance a standing settlement was worked out on. So the settlement waits for that close, under
    every policy whose close would write a row of theirs: one with a carry and days left to carry, or a row of
    theirs for the leaving year already there.
    """
    from .leave_year import standing_close
    from .models import LeaveEntitlement, LeavePolicy, leave_balance

    year = left.year - 1
    if employee.hire_date > datetime.date(year, 12, 31):
        return
    for policy in LeavePolicy.objects.filter(is_active=True).order_by("code"):
        if standing_close(policy.pk, year) is not None:
            continue
        has_row = LeaveEntitlement.objects.filter(employee=employee, policy=policy, year=left.year).exists()
        carries = policy.carry_over_limit > 0 and leave_balance(
            employee, policy, year, as_of=datetime.date(year, 12, 31)) > 0
        if has_row or carries:
            if encashed(policy):
                said = (f"{policy.code} leave for {year} is not closed: what {employee} carries from it into "
                        f"{left.year} is part of the leave they are paid for on leaving.")
            else:
                said = (f"{policy.code} leave for {year} is not closed. {policy.code} is not paid out on leaving, but "
                        f"closing {year} writes what {employee} carries into {left.year}, and that close is "
                        "refused once this settlement stands.")
            raise ValidationError({"employee": f"{said} Close {policy.code} {year} first."})


def _component(code):
    from .payroll import PayComponent

    found = PayComponent.objects.filter(code=code, is_active=True).first()
    if found is None:
        raise ValidationError(f"No active pay component {code}: the settlement books through it "
                              "(python manage.py setup_payroll seeds it).")
    return found


def _leave(employee, left):
    """[(policy code, days)] of paid earned leave unused on the leaving day, and the days in all."""
    from .models import LeavePolicy, leave_balance

    refuse_while_the_year_before_is_open(employee, left)
    rows = []
    for policy in LeavePolicy.objects.filter(is_active=True, **ENCASHED).order_by("code"):
        days = leave_balance(employee, policy, left.year, as_of=left)
        if days > 0:
            rows.append([policy.code, f"{days:.2f}"])
    return rows, sum((Decimal(days) for _code, days in rows), Decimal("0"))


def _bonus(employee, left):
    """The accounting year's bonus so far, at the dated least per cent: a dict, or None if none was accrued."""
    from .bonus import _worked_out, bonus_owed, standing_declaration
    from .statutory import FigureKind, read_figure

    year = left.year if left.month >= 4 else left.year - 1
    person = _worked_out(year).get(employee.pk)
    if person is None or not person["accrued"]:
        return None
    declared = standing_declaration(year)
    if declared is not None:
        raise ValidationError(f"{declared} stands for the year {employee} left in; void it, settle, and declare again.")
    least, term = read_figure("Bonus", FigureKind.BONUS_MINIMUM_PERCENT, left)
    owed = bonus_owed(person["days"], person["wages"], least)
    return {"year": year, "days": person["days"], "wages": person["wages"], "owed": owed,
            "accrued": person["accrued"], "expense": person["expense"], "payable": person["payable"],
            "term": term}


def _tax(employee, left, taxable):
    """
    (TDS, the component, what it was worked from): the tax year's tax on all paid and `taxable`, less all deducted.
    The final slip projected nothing (is_final), so what is left of the year's tax is this.
    """
    from .payroll import ComponentBasis, PayComponent, PayRunStatus, PayslipLine, Statutory, income_tax_earnings
    from .salary_tax import EmployeeTaxYear, Regime, schedule_for, tax_year_start

    component = PayComponent.objects.filter(basis=ComponentBasis.SALARY_TAX, is_active=True).first()
    if component is None:
        return Decimal("0"), None, None
    year = tax_year_start(left)
    declared = EmployeeTaxYear.objects.filter(employee=employee, year_start=year).first()
    regime = declared.regime if declared else Regime.NEW
    schedule = schedule_for(regime, left)
    lines = list(PayslipLine.objects.filter(
        payslip__employee=employee, payslip__run__status=PayRunStatus.POSTED,
        payslip__run__period_end__gte=year, payslip__run__period_end__lte=datetime.date(year.year + 1, 3, 31),
    ).select_related("component"))
    outside = (declared.previous_salary + declared.brought_salary) if declared else Decimal("0")
    outside_tax = (declared.previous_tax + declared.brought_tax) if declared else Decimal("0")
    deductions = declared.deductions if declared and regime == Regime.OLD else Decimal("0")
    paid = income_tax_earnings(lines) + outside
    deducted = sum((line.amount for line in lines if line.kept_statutory == Statutory.TDS), Decimal("0")) + outside_tax
    income = paid + taxable - schedule.standard_deduction - deductions
    details = getattr(employee, "pay_details", None)
    without_pan = not (details is not None and details.pan)
    year_tax = schedule.tax_on(income, without_pan=without_pan)
    tds = component.round(max(Decimal("0"), year_tax - deducted))
    worked = {"salary_tax": schedule.term(), "regime": regime, "paid": f"{paid:.2f}", "settled": f"{taxable:.2f}",
              "income": f"{max(income, 0):.2f}", "year_tax": f"{year_tax:.2f}", "deducted": f"{deducted:.2f}",
              "without_pan": without_pan}
    return tds, component, worked


def work_out(employee, reason, notice_required_days=0, notice_given_on=None, notice_by=""):
    """
    Everything the settlement pays and takes, worked out on the leaving day: a dict, refused in words where it
    cannot be. Read only; FullAndFinalSettlement.save posts it, the preview shows it.
    """
    from .advances import SalaryAdvance
    from .gratuity import PAYABLE_AFTER_YEARS, WITHOUT_FIVE_YEARS, gratuity_due, service, standing_payout, \
        wage_components

    left = to_date(employee.termination_date)
    if left is None or left > timezone.localdate():
        raise ValidationError({"employee": f"{employee} has not left: the settlement is worked out on the leaving day."})
    slip = final_slip(employee, left)
    if slip is None:
        raise ValidationError({"employee": (
            f"No posted pay run pays {employee} up to {left:%d %b %Y}: work out and post their last salary first, "
            "so the settlement's tax counts it.")})
    wages = wages_on(employee, left)
    if wages <= 0:
        raise ValidationError({"employee": f"No basic or dearness allowance was in force for {employee} on {left}."})
    terms = {}
    # Leave
    leave_rows, leave_days = _leave(employee, left)
    leave = round_money(leave_days * wages / LEAVE_DIVISOR)
    terms["leave"] = leave_rows
    # Notice
    notice_required_days = int(notice_required_days or 0)
    notice_given_on = to_date(notice_given_on)
    if notice_required_days and notice_by not in NoticeBy.values:
        raise ValidationError({"notice_by": "Say who gave the notice: the employee or the employer."})
    if notice_given_on is not None and notice_given_on > left:
        raise ValidationError({"notice_given_on": f"Notice is given on or before the leaving day, {left}."})
    served = (left - notice_given_on).days + 1 if notice_given_on else 0
    short = max(notice_required_days - served, 0)
    notice_value = round_money(Decimal(short) * wages / NOTICE_DIVISOR)
    notice_pay = notice_value if notice_by == NoticeBy.EMPLOYER else Decimal("0.00")
    notice_owed = notice_value if notice_by == NoticeBy.EMPLOYEE else Decimal("0.00")
    # Gratuity
    gratuity, years, ceiling_figure, provision = Decimal("0.00"), 0, None, None
    completed, _months = service(to_date(employee.hire_date), left)
    if standing_payout(employee.pk) is not None:
        terms["gratuity"] = f"paid by {standing_payout(employee.pk)}"
    elif completed >= PAYABLE_AFTER_YEARS or reason in WITHOUT_FIVE_YEARS:
        due = gratuity_due(left, wage_components())
        row = next((r for r in due["rows"] if r["employee"] == employee.pk), None)
        if row is not None and row["owed"] > 0:
            gratuity, years, ceiling_figure = row["owed"], row["years"], due["ceiling_figure"]
            provision = _provision_account(employee)
    # Bonus
    bonus = _bonus(employee, left)
    bonus_owed = bonus["owed"] if bonus else Decimal("0.00")
    # Tax on the whole
    exempt = Decimal("0.00")
    if leave > 0:
        exempt = min(leave, wages * LEAVE_EXEMPT_MONTHS, _leave_exemption(left, terms))
    taxable = (leave - exempt) + notice_pay + bonus_owed
    tds, tax_component, worked = _tax(employee, left, taxable)
    terms["tax"] = worked
    pays = leave + notice_pay + bonus_owed
    if tds > pays + gratuity:
        raise ValidationError(f"The tax on the settlement, {tds}, is more than it pays {employee}.")
    room = max(pays - tds, Decimal("0.00"))
    notice_recovery = min(notice_owed, room)
    room -= notice_recovery
    recoveries = []
    for advance in SalaryAdvance.objects.filter(employee=employee, voided_at__isnull=True).select_related(
            "payment").order_by("recover_from", "pk"):
        left_on_it = advance.balance()
        take = min(left_on_it, room)
        if take > 0:
            recoveries.append((advance, take))
            room -= take
    recovered = sum((take for _advance, take in recoveries), Decimal("0.00"))
    net = pays + gratuity - tds - notice_recovery - recovered
    return {
        "employee": employee, "left_on": left, "due_on": due_on(employee, left), "wages": round_money(wages),
        "leave_days": leave_days, "leave_encashment": leave, "leave_exempt": exempt,
        "notice_served_days": served, "notice_short_days": short, "notice_pay": notice_pay,
        "notice_owed": notice_owed, "notice_recovery": notice_recovery,
        "gratuity_years": years, "gratuity": gratuity, "gratuity_figure": ceiling_figure, "provision": provision,
        "bonus": bonus, "bonus_owed": bonus_owed,
        "last_payslip": slip, "last_salary": slip.net(), "taxable": taxable, "tds": tds,
        "tax_component": tax_component, "recoveries": recoveries, "recovered": recovered, "net": net,
        "terms": terms,
    }


def _leave_exemption(left, terms):
    from .statutory import FigureKind, read_figure

    value, term = read_figure("Settlement", FigureKind.LEAVE_ENCASHMENT_EXEMPTION, left)
    terms["leave_exemption"] = term
    return value


def _provision_account(employee):
    """The gratuity provision the person's runs accrued into (the payout's rule): refused with none."""
    from .gratuity import PROVISION_CODE
    from .payroll import ComponentKind, PayRunStatus, PayslipLine

    line = PayslipLine.objects.filter(
        payslip__employee=employee, payslip__run__status=PayRunStatus.POSTED, kind=ComponentKind.EMPLOYER_COST,
        component__code=PROVISION_CODE, posted_liability_account__isnull=False).order_by(
        "-payslip__run__period_end", "-pk").first()
    if line is None:
        raise ValidationError({"employee": (
            f"No run accrued {employee}'s gratuity: there is no provision to draw it from. Give them the gratuity "
            "provision and post a run, or book their past service to it.")})
    return line.posted_liability_account


def figures(found):
    """The worked-out figures as text for the preview: Decimals exact, documents by id."""
    bonus = found["bonus"]
    return {
        "left_on": found["left_on"], "due_on": found["due_on"], "wages": found["wages"],
        "leave_days": found["leave_days"], "leave_encashment": found["leave_encashment"],
        "leave_exempt": found["leave_exempt"], "notice_served_days": found["notice_served_days"],
        "notice_short_days": found["notice_short_days"], "notice_pay": found["notice_pay"],
        "notice_owed": found["notice_owed"], "notice_recovery": found["notice_recovery"],
        "gratuity_years": found["gratuity_years"], "gratuity": found["gratuity"],
        "bonus_year": bonus["year"] if bonus else None, "bonus": found["bonus_owed"],
        "bonus_accrued": bonus["accrued"] if bonus else Decimal("0.00"),
        "last_payslip": found["last_payslip"].pk, "last_salary": found["last_salary"],
        "taxable": found["taxable"], "tds": found["tds"],
        # The advance's own figures besides its label, for a screen to say in its own forms (hr12).
        "recoveries": [{"advance": advance.pk, "label": advance.label(), "kind": advance.get_kind_display(),
                        "given": advance.amount, "recover_from": advance.recover_from, "amount": amount}
                       for advance, amount in found["recoveries"]],
        "net": found["net"],
    }


class FullAndFinalSettlement(AuditModel):
    """What a leaver was owed and owed back, posted on one entry; every figure kept as it was worked out."""

    employee = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="final_settlements")
    reason = models.CharField(max_length=16, choices=LeavingReason.choices)
    notice_required_days = models.PositiveSmallIntegerField(
        default=0, help_text="Days of notice the appointment or standing orders require.")
    notice_given_on = models.DateField(null=True, blank=True, help_text="The day notice was given, if any.")
    notice_by = models.CharField(max_length=8, choices=NoticeBy.choices, blank=True,
                                 help_text="Who gave it: short notice by the employee is recovered, by the employer "
                                           "paid.")
    date = models.DateField(null=True, blank=True,
                            help_text="The day it is posted on: not before the leaving day; the plant's today if "
                                      "left empty.")
    memo = models.CharField(max_length=255, blank=True)
    left_on = models.DateField(editable=False)
    due_on = models.DateField(editable=False, help_text="Two working days after the leaving day (Code on Wages s.17).")
    wages = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                help_text="A month's basic and dearness allowance on the leaving day.")
    leave_days = models.DecimalField(max_digits=8, decimal_places=2, editable=False)
    leave_encashment = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    leave_exempt = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    notice_short_days = models.PositiveSmallIntegerField(editable=False)
    notice_pay = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    notice_owed = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                      help_text="Notice short by the employee, in full; notice_recovery is what was "
                                                "taken of it.")
    notice_recovery = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    gratuity_years = models.PositiveSmallIntegerField(editable=False)
    gratuity = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    gratuity_figure = models.ForeignKey("hr.StatutoryFigure", null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="+", editable=False)
    bonus_year = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    bonus = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    bonus_accrued = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    last_payslip = models.ForeignKey("hr.Payslip", on_delete=models.PROTECT, related_name="+", editable=False)
    last_salary = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                      help_text="The final slip's net, as it stood: paid by its run.")
    taxable = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    tds = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    tds_account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+", editable=False)
    net = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    kept_terms = models.JSONField(default=dict, editable=False)
    journal_entry = models.ForeignKey("accounting.JournalEntry", on_delete=models.PROTECT, related_name="+",
                                      editable=False)
    payment = models.OneToOneField("accounting.Payment", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="final_settlement", editable=False)
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_entry = models.ForeignKey("accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)

    class Meta:
        ordering = ["-id"]
        permissions = [("void_fullandfinalsettlement", "Can void a full-and-final settlement"),
                       ("pay_fullandfinalsettlement", "Can pay a full-and-final settlement")]
        constraints = [models.CheckConstraint(check=Q(net__gte=0), name="final_settlement_net_not_negative")]

    def __str__(self):
        return f"Full and final {self.pk} of {self.employee}"

    def stands(self):
        return self.voided_at is None

    def is_paid(self):
        return self.payment_id is not None and not self.payment.is_voided()

    def days_late(self):
        """Working or not, the days past its due day it was paid, or is unpaid today; 0 on time."""
        if self.voided_at is not None:
            return 0
        paid = self.payment.payment_date if self.is_paid() else None
        day = paid or timezone.localdate()
        return max((day - self.due_on).days, 0) if self.net > 0 else 0

    def locked_before_it(self):
        """The person, as save() holds them (hold_the_employee)."""
        return documents_it_answers_to(self, "employee")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.accounting.models import JournalEntry, JournalLine

        from .models import hold_the_employee

        if self.pk is not None:
            raise ValidationError(f"{self} is the record of what was settled; void it and settle again.")
        hold_the_employee(*self.locked_before_it())
        employee = type(self.employee).objects.select_related("party").get(pk=self.employee_id)
        standing = standing_settlement(employee.pk)
        if standing is not None:
            raise ValidationError({"employee": f"{standing} stands. Void it before settling {employee} again."})
        found = work_out(employee, self.reason, self.notice_required_days, self.notice_given_on, self.notice_by)
        advances = [advance for advance, _take in found["recoveries"]]
        if advances:
            lock_rows(*advances)
        left = found["left_on"]
        self.date = correction_date(self.date, left, f"{employee}'s settlement is not posted on", "they left")
        bonus = found["bonus"]
        for name in ("left_on", "due_on", "wages", "leave_days", "leave_encashment", "leave_exempt",
                     "notice_short_days", "notice_pay", "notice_owed", "notice_recovery", "gratuity_years",
                     "gratuity", "last_payslip", "last_salary", "taxable", "tds", "net"):
            setattr(self, name, found[name])
        self.gratuity_figure_id = found["gratuity_figure"]
        self.bonus_year = bonus["year"] if bonus else None
        self.bonus = found["bonus_owed"]
        self.bonus_accrued = bonus["accrued"] if bonus else Decimal("0.00")
        terms = dict(found["terms"])
        if bonus:
            terms["bonus"] = {"days": f"{bonus['days']}", "wages": f"{bonus['wages']:.2f}", "least": bonus["term"]}
        self.kept_terms = terms
        label = (self.memo or f"Full and final settlement of {employee}, left {left:%d %b %Y}")[:255]
        entry = JournalEntry.objects.create(date=self.date, reference=employee.employee_number, memo=label)
        lines = []

        def book(account, debit=Decimal("0.00"), credit=Decimal("0.00"), party=None, what=""):
            if debit or credit:
                lines.append(JournalLine(entry=entry, account=account, debit=debit, credit=credit, party=party,
                                         description=f"{what}: {label}"[:255]))

        if found["leave_encashment"]:
            book(_component(LEAVE_CODE).expense_account, debit=found["leave_encashment"], what="Leave encashed")
        if found["notice_pay"]:
            book(_component(NOTICE_PAY_CODE).expense_account, debit=found["notice_pay"], what="Notice pay")
        if found["notice_recovery"]:
            book(_component(NOTICE_RECOVERY_CODE).liability_account, credit=found["notice_recovery"],
                 what="Notice short, recovered")
        if found["gratuity"]:
            book(found["provision"], debit=found["gratuity"], what="Gratuity")
        if bonus:
            from apps.accounting.models import Account

            payable, expense = Account.objects.get(pk=bonus["payable"]), Account.objects.get(pk=bonus["expense"])
            book(payable, debit=bonus["accrued"], what="Bonus accrued, paid")
            difference = found["bonus_owed"] - bonus["accrued"]
            if difference > 0:
                book(expense, debit=difference, what="Bonus owed above the accrual")
            elif difference < 0:
                book(expense, credit=-difference, what="Bonus accrued and not owed, taken back")
        if found["tds"]:
            account = found["tax_component"].liability_account
            if account is None:
                raise ValidationError(f"{found['tax_component'].code} has no account to owe the tax into.")
            self.tds_account = account
            book(account, credit=found["tds"], what="Income tax deducted")
        for advance, take in found["recoveries"]:
            book(advance.receivable_account, credit=take, party=employee.party, what=f"{advance} recovered")
        if found["net"]:
            from .payroll import _net_pay_account

            book(_net_pay_account(), credit=found["net"], what="Owed to the leaver")
        if not lines:
            raise ValidationError(f"Nothing is owed to or by {employee} beyond their last salary: nothing to settle.")
        for line in lines:
            line.save()
        entry.post()
        self.journal_entry = entry
        super().save(*args, **kwargs)
        for advance, take in found["recoveries"]:
            SettlementRecovery.objects.create(settlement=self, advance=advance, amount=take)

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is posted: void it instead.")

    def held_for_void(self):
        return [*([self.payment] if self.payment_id else []), *self.locked_before_it()]

    @serialised("voided_at", "payment", held_first="held_for_void")
    @takes_back
    def void(self, on_date=None, memo=""):
        """Owed again, its entry reversed: refused while its payment stands, or its bonus year is declared."""
        from .bonus import standing_declaration

        if self.voided_at is not None:
            raise ValidationError(f"{self} has already been voided.")
        if self.is_paid():
            raise ValidationError(f"{self.payment.number} paid {self}. Void that payment first.")
        if self.bonus_year is not None and standing_declaration(self.bonus_year) is not None:
            raise ValidationError(f"{standing_declaration(self.bonus_year)} counted this settlement's bonus as paid. "
                                  "Void it first.")
        if self.tds and self.tds_account_id:
            from .payroll import _deducted, _month_of, remitted

            month = _month_of(self.date)
            lock_rows(self.tds_account)
            paid_over, left = remitted(self.tds_account, month), _deducted(self.tds_account, month) - self.tds
            if paid_over > left:
                raise ValidationError(
                    f"{paid_over} of {self.tds_account} for {month:%B %Y} has been paid over; voided, this would "
                    f"leave {left} deducted for it. Void the remittance first.")
        on_date = correction_date(on_date, self.date, f"{self} is not voided on", "it was posted")
        self.voided_entry = self.journal_entry.create_reversal(entry_date=on_date,
                                                              memo=(memo or f"Void of {self}")[:255])
        self.voided_at = timezone.now()
        super().save(update_fields=["voided_at", "voided_entry", "updated_at"])
        return self

    def pay(self, payment):
        """Settle the net against a posted payment out to the person from net pay payable, of exactly the net."""
        from apps.accounting.models import PaymentDirection
        from .payroll import _net_pay_account, what_the_payment_settles

        with transaction.atomic():
            lock_rows(payment)
            lock_rows(self, refresh=False)
            self.refresh_from_db(fields=["payment", "voided_at"])
            if self.voided_at is not None:
                raise ValidationError(f"{self} has been voided: nothing of it is owed.")
            if self.is_paid():
                raise ValidationError(f"{self} has been paid by {self.payment.number}.")
            if self.net <= 0:
                raise ValidationError(f"{self} owes {self.employee} nothing to pay.")
            if not payment.posted or payment.is_voided():
                raise ValidationError({"payment": "That payment is not posted, or has been voided."})
            if payment.direction != PaymentDirection.DISBURSEMENT:
                raise ValidationError({"payment": "A settlement is paid by money paid out, not received."})
            if payment.counterpart_account_id != _net_pay_account().pk:
                raise ValidationError({"payment": (
                    f"That payment was booked against {payment.counterpart_account}, not net pay payable, where "
                    "the settlement owes the net.")})
            if payment.party_id != self.employee.party_id:
                raise ValidationError({"payment": f"That payment went to {payment.party}, not {self.employee}."})
            if payment.currency_id not in (None, Company.get().base_currency_id):
                raise ValidationError({"payment": "A settlement is paid in the base currency."})
            other = what_the_payment_settles(payment, besides=self)
            if other is not None:
                raise ValidationError({"payment": f"{payment.number} settles {other} already."})
            if round_money(payment.amount) != self.net:
                raise ValidationError({"payment": f"The payment is {payment.amount} and the net owed {self.net}."})
            correction_date(payment.payment_date, self.left_on, f"{self} is not paid on", "they left")
            self.payment = payment
            super().save(update_fields=["payment", "updated_at"])
            return self


class SettlementRecovery(AuditModel):
    """What a settlement took back of one advance or loan: comes off its balance while the settlement stands."""

    settlement = models.ForeignKey(FullAndFinalSettlement, on_delete=models.PROTECT, related_name="recoveries")
    advance = models.ForeignKey("hr.SalaryAdvance", on_delete=models.PROTECT, related_name="final_recoveries")
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["settlement", "id"]
        constraints = [models.CheckConstraint(check=Q(amount__gt=0), name="settlement_recovery_amount_positive")]

    def __str__(self):
        return f"{self.amount} of {self.advance} recovered by {self.settlement}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError(f"{self} is posted with its settlement; void the settlement instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is posted with its settlement; void the settlement instead.")


def recovered_by_settlements(advance):
    """What standing settlements took back of `advance`."""
    return SettlementRecovery.objects.filter(advance=advance, settlement__voided_at__isnull=True).aggregate(
        total=Sum("amount"))["total"] or Decimal("0.00")


def settled_bonus(year):
    """{employee id: (bonus paid, difference booked)} of standing settlements of accounting year `year`."""
    return {row.employee_id: (row.bonus, row.bonus - row.bonus_accrued) for row in
            FullAndFinalSettlement.objects.filter(bonus_year=year, voided_at__isnull=True)}


def settlement_tds(account, month):
    """What standing settlements dated in `month` deducted into `account` (the month's TDS to pay over)."""
    following = (month + datetime.timedelta(days=32)).replace(day=1)
    return FullAndFinalSettlement.objects.filter(
        tds_account=account, voided_at__isnull=True, date__gte=month, date__lt=following).aggregate(
        total=Sum("tds"))["total"] or Decimal("0.00")

