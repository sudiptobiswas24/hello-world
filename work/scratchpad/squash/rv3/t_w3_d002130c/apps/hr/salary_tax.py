"""
Income tax deducted from salary (O716): section 392 of the Income-tax Act 2025, 192 of the 1961 Act before it.

Each month the employer estimates the year's tax on the person's salary and deducts what is left of it, spread over
the months left (the estimate the law asks of the employer, and the way the Board's circulars work it):

    the year's salary  = paid in the year before this month (here, from a previous employer, and from the old
                         payroll where the books opened mid-year)
                       + this month's (every run of it, this one too)
                       + the regular monthly salary for each month left after this one (not for a leaver)
    the year's tax     = the schedule's tax on that, less the standard deduction (and, under the old regime, the
                         deductions the accountant verified), with the rebate, surcharge and cess
    this month's tax   = (the year's tax - deducted before this month, everywhere) / (months left, this one too),
                         less what an earlier run of this month deducted; never below nothing

A schedule is one row per regime and tax year (SalaryTaxSchedule), confirmed by the Controller before anything
posts at it, as every statutory figure here is. A slip keeps the schedule's term and what it was worked from
(kept_terms["salary_tax"]), so a posted month is never worked out again from a schedule changed since.

Worked by hand before the code: calc_g134/salary_tds.py (the scenario table the tests assert).
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q

from apps.core.models import AuditModel, lock_rows, to_date

from .statutory import CONFIRMER, Confirmed, refuse_if_kept, refuse_unconfirmed

ONE_HUNDRED = Decimal("100")
RUPEE = Decimal("1")
# What a slip's tax was worked from, in the order its line keeps them (kept_terms["worked"]): for Form 16, and for
# anyone asking why a month deducted what it did.
WORKED = ("regime", "paid_before", "this_month", "regular", "months_left", "income", "year_tax", "deducted_before",
          "deducted_this_month", "without_pan")


class Regime(models.TextChoices):
    NEW = "new", "New regime (the default)"
    OLD = "old", "Old regime, chosen by the employee"


def tax_year_start(day):
    """1 April of the tax year `day` falls in."""
    day = to_date(day)
    return datetime.date(day.year if day.month >= 4 else day.year - 1, 4, 1)


def months_left_after(day):
    """The months of the tax year after `day`'s month: 11 in April, none in March."""
    return (3 - to_date(day).month) % 12


def parse_bands(text, what):
    """
    "above rate" a line, ascending: the bands of a schedule as the screen and the statutory file give them, read
    into [(above, rate)]. Refused in words beside its field where a line does not read, a band is out of order, or
    a rate is below nothing or above a hundred.
    """
    bands = []
    for number, line in enumerate((text or "").strip().splitlines(), start=1):
        if not line.strip():
            continue
        parts = line.replace(",", "").split()
        try:
            above, rate = (Decimal(part) for part in parts)
        except (ValueError, ArithmeticError):
            raise ValidationError(f"{what}, line {number}: \"{line.strip()}\" is not an amount and a per cent, "
                                  "such as 400000 5.") from None
        if not (Decimal("0") <= rate <= ONE_HUNDRED) or above < 0:
            raise ValidationError(f"{what}, line {number}: the amount is below nothing or the per cent is not "
                                  "between 0 and 100.")
        if bands and above <= bands[-1][0]:
            raise ValidationError(f"{what}, line {number}: each band starts above the one before it.")
        bands.append((above, rate))
    return bands


def bands_text(bands):
    return "\n".join(f"{above.normalize():f} {rate.normalize():f}" for above, rate in bands)


class SalaryTaxSchedule(Confirmed, AuditModel):
    """
    One regime's income-tax schedule for salary from a tax year's first day: the slabs, the surcharge, the standard
    deduction, the rebate and the cess, as the Finance Act for the year gives them. A row a posted run was paid at
    is not changed or deleted; a later year is a row of its own.
    """

    FIGURES = ("regime", "effective_from", "slabs", "surcharge", "standard_deduction", "rebate_income_limit",
               "rebate_max", "rebate_marginal_relief", "cess_percent", "no_pan_percent")
    KEPT_UNDER = "salary_tax"

    regime = models.CharField(max_length=8, choices=Regime.choices)
    effective_from = models.DateField(help_text="The tax year's first day, 1 April.")
    slabs = models.TextField(help_text="One band a line, the income above which it applies and its per cent, "
                                       "ascending from 0: \"0 0\", \"400000 5\", ...")
    surcharge = models.TextField(blank=True, help_text="The surcharge's bands the same way, from the first income "
                                                       "it applies above: \"5000000 10\", ...")
    standard_deduction = models.DecimalField(max_digits=12, decimal_places=2)
    rebate_income_limit = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="The income at or below which the rebate takes off the tax.")
    rebate_max = models.DecimalField(max_digits=12, decimal_places=2, help_text="The most the rebate takes off.")
    rebate_marginal_relief = models.BooleanField(
        default=False, help_text="Above the rebate's limit, the tax is at most the income over it (the new regime).")
    cess_percent = models.DecimalField(max_digits=6, decimal_places=2,
                                       help_text="Health and education cess, per cent of the tax and surcharge.")
    no_pan_percent = models.DecimalField(
        max_digits=6, decimal_places=2,
        help_text="Without a PAN, tax is deducted at the higher of the average rate and this per cent.")
    source = models.CharField(max_length=255, blank=True, help_text="The Finance Act, or who confirmed it.")

    class Meta:
        ordering = ["regime", "-effective_from"]
        permissions = [("confirm_salarytaxschedule", "Can confirm a salary tax schedule as the law's")]
        constraints = [
            models.UniqueConstraint(fields=["regime", "effective_from"], name="salary_tax_schedule_once_a_year"),
            models.CheckConstraint(check=Q(standard_deduction__gte=0) & Q(rebate_income_limit__gte=0)
                                   & Q(rebate_max__gte=0) & Q(cess_percent__gte=0) & Q(no_pan_percent__gte=0),
                                   name="salary_tax_schedule_not_negative"),
        ]

    def __str__(self):
        return f"Salary tax, {self.get_regime_display().split(' (')[0].split(',')[0].lower()}, from " \
               f"{self.effective_from}"

    def term(self):
        return [self.pk, self.effective_from.isoformat(), self.regime]

    def clean(self):
        problems = {}
        for name, what in (("slabs", "Slabs"), ("surcharge", "Surcharge")):
            try:
                bands = parse_bands(getattr(self, name), what)
            except ValidationError as error:
                problems[name] = error.messages
                continue
            if name == "slabs" and (not bands or bands[0][0] != 0):
                problems[name] = ["Slabs start from 0, the band below the first taxed one."]
        if self.effective_from and to_date(self.effective_from) != tax_year_start(self.effective_from):
            problems["effective_from"] = ["A schedule is a tax year's: it starts on 1 April."]
        if problems:
            raise ValidationError(problems)

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.effective_from = to_date(self.effective_from)
        self.clean()
        self.slabs = bands_text(parse_bands(self.slabs, "Slabs"))
        self.surcharge = bands_text(parse_bands(self.surcharge, "Surcharge"))
        if self.pk is not None:
            lock_rows(self, refresh=False)
            stored = SalaryTaxSchedule.objects.get(pk=self.pk)
            if stored.figures() != self.figures():
                refuse_if_kept(self.KEPT_UNDER, stored.pk, f"{stored}", "changed")
            self.clear_if_changed(stored)
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        lock_rows(self, refresh=False, deleting=True)
        self.refuse_delete_if_kept()
        return super().delete(*args, **kwargs)

    # -- the arithmetic ---------------------------------------------------

    def slab_tax(self, income):
        """The slabs' tax on `income`, before rebate, surcharge and cess."""
        bands = parse_bands(self.slabs, "Slabs")
        tax = Decimal("0")
        for n, (above, rate) in enumerate(bands):
            top = bands[n + 1][0] if n + 1 < len(bands) else None
            if income > above:
                upto = income if top is None else min(income, top)
                tax += (upto - above) * rate / ONE_HUNDRED
        return tax

    def _with_surcharge(self, income, tax):
        """The tax with its surcharge, relieved at each band's edge to no more than the income over it."""
        bands = parse_bands(self.surcharge, "Surcharge")
        band = next((b for b in reversed(bands) if income > b[0]), None)
        if band is None:
            return tax
        above, rate = band
        charged = tax * (ONE_HUNDRED + rate) / ONE_HUNDRED
        # Marginal relief: at most the tax (and surcharge) at the band's edge, plus the income over the edge.
        edge = self._rebated(above, self.slab_tax(above))
        below = next((b for b in reversed(bands) if above > b[0]), None)
        at_edge = edge * (ONE_HUNDRED + below[1]) / ONE_HUNDRED if below else edge
        return min(charged, at_edge + (income - above))

    def _rebated(self, income, tax):
        if income <= self.rebate_income_limit:
            return max(Decimal("0"), tax - self.rebate_max)
        if self.rebate_marginal_relief:
            return min(tax, income - self.rebate_income_limit)
        return tax

    def tax_on(self, income, without_pan=False):
        """The year's tax on a taxable `income`, to the rupee: rebate, surcharge, cess; and section 206AA's rule."""
        income = max(Decimal("0"), income)
        tax = self._with_surcharge(income, self._rebated(income, self.slab_tax(income)))
        tax = tax * (ONE_HUNDRED + self.cess_percent) / ONE_HUNDRED
        if without_pan and tax > 0:
            tax = max(tax, income * self.no_pan_percent / ONE_HUNDRED)
        return tax.quantize(RUPEE, rounding=ROUND_HALF_UP)


def schedule_for(regime, day):
    """
    The schedule of `regime` standing on `day`: the latest from that day or before, once confirmed; refused in words
    while none stands or it waits. A schedule stands until the next replaces it, as every dated figure here does:
    a run in a tax year whose Finance Act has not been entered yet is worked at last year's, and the later months
    of the year correct it once the new one is confirmed (each month works the year's tax out again). Refusing it
    would have stopped April's wages. go_live_check says when last year's still stands.
    """
    row = SalaryTaxSchedule.objects.filter(regime=regime, effective_from__lte=to_date(day)) \
        .order_by("-effective_from").first()
    if row is None:
        raise ValidationError(
            f"There is no salary tax schedule for the {Regime(regime).label.split(' (')[0].split(',')[0].lower()} "
            f"from {to_date(day):%d %b %Y} or before, so the tax on salary cannot be worked out: load it (python "
            f"manage.py setup_statutory) and have {CONFIRMER} confirm it, under People > Salary tax.")
    if row.confirmed_on is None:
        refuse_unconfirmed(f"{row}", None, "People > Salary tax")
    return row


class EmployeeTaxYear(AuditModel):
    """
    What one person's tax on salary for one tax year rests on beyond this payroll: the regime they chose, what a
    previous employer paid and deducted in the year (their Form 12B), the deductions the accountant verified under
    the old regime, and, where the books opened mid-year, what the old payroll paid and deducted before them.
    Without a row the person is on the new regime with nothing else.
    """

    employee = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="tax_years")
    year_start = models.DateField(help_text="The tax year's first day, 1 April.")
    regime = models.CharField(max_length=8, choices=Regime.choices, default=Regime.NEW)
    previous_salary = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"),
                                          help_text="Salary from a previous employer in the year.")
    previous_tax = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"),
                                       help_text="Tax that employer deducted in the year.")
    brought_salary = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"),
                                         help_text="Salary the old payroll paid in the year before the books opened.")
    brought_tax = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"),
                                      help_text="Tax the old payroll deducted in the year before the books opened.")
    deductions = models.DecimalField(
        max_digits=14, decimal_places=2, default=Decimal("0"),
        help_text="Under the old regime only: the year's deductions and exemptions the accountant verified, "
                  "professional tax among them.")
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-year_start", "employee__employee_number"]
        constraints = [
            models.UniqueConstraint(fields=["employee", "year_start"], name="employee_tax_year_once"),
            models.CheckConstraint(check=Q(previous_salary__gte=0) & Q(previous_tax__gte=0) & Q(brought_salary__gte=0)
                                   & Q(brought_tax__gte=0) & Q(deductions__gte=0),
                                   name="employee_tax_year_not_negative"),
        ]

    def __str__(self):
        return f"{self.employee}, tax year from {self.year_start:%d %b %Y}"

    def locked_before_it(self):
        """The person, as save() holds them first: a pay run reads this (hold_the_employee, O20)."""
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "employee")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from .models import hold_the_employee

        hold_the_employee(*self.locked_before_it())
        self.year_start = to_date(self.year_start)
        if self.year_start != tax_year_start(self.year_start):
            raise ValidationError({"year_start": "A tax year starts on 1 April."})
        if self.regime == Regime.NEW and self.deductions:
            raise ValidationError({"deductions": "The new regime takes no deductions beyond the standard one."})
        if self.pk is not None:
            lock_rows(self, refresh=False)
            stored = EmployeeTaxYear.objects.get(pk=self.pk)
            # The regime is chosen once a year (R3): a slip of the year posted under it holds it.
            if (stored.regime, stored.employee_id, stored.year_start) != (self.regime, self.employee_id,
                                                                           self.year_start) \
                    and posted_tax_lines(stored.employee_id, stored.year_start).exists():
                raise ValidationError({"regime": f"{stored.employee} was paid under the {stored.regime} regime "
                                                 "in this tax year already; the regime is chosen once a year."})
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from .models import hold_the_employee

        hold_the_employee(*self.locked_before_it())
        lock_rows(self, refresh=False, deleting=True)
        if posted_tax_lines(self.employee_id, self.year_start).exists():
            raise ValidationError(f"{self} is what posted slips were taxed on; it is not deleted.")
        return super().delete(*args, **kwargs)


def posted_tax_lines(employee_id, year_start):
    from .payroll import PayRunStatus, PayslipLine, Statutory

    return PayslipLine.objects.filter(
        payslip__employee_id=employee_id, payslip__run__status=PayRunStatus.POSTED,
        payslip__run__period_end__gte=year_start,
        payslip__run__period_end__lt=year_start.replace(year=year_start.year + 1),
        kept_statutory=Statutory.TDS)


def _salary_of(slip):
    """What a slip paid that is salary for income tax: its earnings that count, less earnings taken back."""
    from .payroll import income_tax_earnings

    return income_tax_earnings(slip.lines.all())


def salary_tds_return(start, end):
    """
    The quarter's statement of tax deducted from salary (Form 24Q, Form 138 from 1 April 2026), Annexure I: a row
    for each posted slip of the quarter that deducted tax, with the person, their PAN, the salary it paid, the tax
    and the challan that paid that month's tax over (O717). A working list for the return preparer, as the
    vendors' quarter's list is; not the file the return utility takes.
    """
    from .payroll import PayRunStatus, PayslipLine, Statutory, StatutoryRemittance

    start, end = to_date(start), to_date(end)
    lines = PayslipLine.objects.filter(
        kept_statutory=Statutory.TDS, payslip__run__status=PayRunStatus.POSTED,
        payslip__run__period_end__gte=start, payslip__run__period_end__lte=end,
    ).select_related("payslip__run", "payslip__employee__party", "component").prefetch_related(
        "payslip__lines__component").order_by("payslip__run__period_end", "payslip__employee__employee_number", "pk")
    rows = []
    for line in lines:
        slip, person = line.payslip, line.payslip.employee
        month = slip.run.period_end.replace(day=1)
        paid = StatutoryRemittance.objects.filter(
            liability_account_id=line.component.liability_account_id, period=month).order_by("pk").first()
        details = getattr(person, "pay_details", None)
        rows.append({
            "line": line.pk, "employee": person.employee_number, "name": person.party.name,
            "pan": (details.pan if details is not None and details.pan else "PANNOTAVBL"),
            "month": f"{month:%Y-%m}", "paid_on": slip.run.pay_date, "salary": _salary_of(slip),
            "tax": line.amount,
            "challan": f"{paid.bsr_code}/{paid.challan_serial}" if paid is not None and paid.bsr_code else "",
            "challan_date": paid.challan_date if paid is not None else None,
        })
    # And each leaver's full-and-final settlement dated in the quarter that deducted tax (L34): its taxable part is
    # the salary it paid.
    from .settlement import FullAndFinalSettlement

    for settlement in FullAndFinalSettlement.objects.filter(
            voided_at__isnull=True, tds__gt=0, date__gte=start, date__lte=end).select_related(
            "employee__party").order_by("date", "pk"):
        person, month = settlement.employee, settlement.date.replace(day=1)
        paid = StatutoryRemittance.objects.filter(liability_account_id=settlement.tds_account_id,
                                                  period=month).order_by("pk").first()
        details = getattr(person, "pay_details", None)
        rows.append({
            "line": None, "settlement": settlement.pk, "employee": person.employee_number, "name": person.party.name,
            "pan": (details.pan if details is not None and details.pan else "PANNOTAVBL"),
            "month": f"{month:%Y-%m}", "paid_on": settlement.date, "salary": settlement.taxable,
            "tax": settlement.tds,
            "challan": f"{paid.bsr_code}/{paid.challan_serial}" if paid is not None and paid.bsr_code else "",
            "challan_date": paid.challan_date if paid is not None else None,
        })
    return rows


def salary_tax_year(year_start, employee=None):
    """
    Each person's tax year as the fourth quarter's Annexure II and their Form 16 (Form 130 from 1 April 2026),
    Part B, read it (O717): salary here and outside, the standard deduction and the old regime's verified
    deductions, the taxable income, the year's tax at the schedule standing at the year's end (or today, before
    it), and what was deducted here and outside. Worked from the posted slips, as the slips worked it.
    """
    from django.utils import timezone

    from .models import Employee
    from .payroll import PayRunStatus, Payslip, PayslipLine, Statutory

    year_start = to_date(year_start)
    end = min(year_start.replace(year=year_start.year + 1) - datetime.timedelta(days=1), timezone.localdate())
    slips = Payslip.objects.filter(run__status=PayRunStatus.POSTED, run__period_end__gte=year_start,
                                   run__period_end__lte=year_start.replace(year=year_start.year + 1, day=1)
                                   - datetime.timedelta(days=1)).prefetch_related("lines__component")
    people = Employee.objects.filter(pk__in=slips.values("employee")).select_related("party").order_by(
        "employee_number")
    if employee is not None:
        people = people.filter(pk=employee.pk)
    rows = []
    for person in people:
        mine = [slip for slip in slips if slip.employee_id == person.pk]
        declared = EmployeeTaxYear.objects.filter(employee=person, year_start=year_start).first()
        regime = declared.regime if declared else Regime.NEW
        schedule = schedule_for(regime, end)
        from .settlement import FullAndFinalSettlement

        # A leaver's settlement of the year paid salary and deducted tax as well (L34).
        settled = list(FullAndFinalSettlement.objects.filter(
            employee=person, voided_at__isnull=True, date__gte=year_start,
            date__lt=year_start.replace(year=year_start.year + 1)))
        here = sum((_salary_of(slip) for slip in mine), Decimal("0")) + sum(
            (settlement.taxable for settlement in settled), Decimal("0"))
        outside = (declared.previous_salary + declared.brought_salary) if declared else Decimal("0")
        deductions = declared.deductions if declared and regime == Regime.OLD else Decimal("0")
        income = max(Decimal("0"), here + outside - schedule.standard_deduction - deductions)
        details = getattr(person, "pay_details", None)
        deducted = PayslipLine.objects.filter(payslip__in=[slip.pk for slip in mine],
                                              kept_statutory=Statutory.TDS).aggregate(total=models.Sum("amount"))
        # Each sum at the paisa: SQLite gives a Sum without its scale (7800 where PostgreSQL gives 7800.00), and the
        # API says a figure as the database would have to.
        paisa = Decimal("0.01")
        rows.append({
            "employee": person.employee_number, "employee_id": person.pk, "name": person.party.name,
            "pan": details.pan if details is not None and details.pan else "PANNOTAVBL", "regime": regime,
            "salary_here": here.quantize(paisa), "salary_outside": outside.quantize(paisa),
            "standard_deduction": schedule.standard_deduction.quantize(paisa),
            "deductions": deductions.quantize(paisa), "income": income.quantize(paisa),
            "tax": schedule.tax_on(income, without_pan=not (details is not None and details.pan)).quantize(paisa),
            "deducted_here": ((deducted["total"] or Decimal("0"))
                              + sum((settlement.tds for settlement in settled), Decimal("0"))).quantize(paisa),
            "deducted_outside": ((declared.previous_tax + declared.brought_tax) if declared
                                 else Decimal("0")).quantize(paisa),
        })
    return rows
