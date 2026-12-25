"""
Payroll, and the ledger it has to reach.

HR modelled people and their days off and posted nothing, ever — which
for most companies in this size range leaves the single largest expense
line out of the accounts entirely.

What this does not do, said plainly rather than left to be discovered:
it does not calculate statutory tax. PAYE bands, national insurance
thresholds, state withholding and their dozen jurisdictions are a
product in themselves, they change every year, and a wrong one is worse
than none because it looks authoritative. Tax here is a pay component
like any other — a fixed amount or a percentage somebody supplies — and
the entry it posts is correct whatever produced the number.

The shape of the entry, which is the part that has to be right:

    Dr  Wages expense            gross earnings
    Dr  Employer cost expense    employer's own contributions
        Cr  Each deduction's liability account
        Cr  Employer contribution liabilities
        Cr  Net pay payable      what actually reaches people

Net pay payable is a control account, so it has to clear. Paying a run
settles it; until then the balance is what the company owes its staff,
and a payroll module that leaves a permanent balance there has lost
track of somebody's wages.
"""

import datetime
from collections import Counter
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP, Decimal
from itertools import groupby

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from apps.accounting.models import (
    JournalEntry,
    JournalLine,
    PaymentDirection,
    round_money,
)
from apps.core.models import (
    AuditModel,
    documents_it_answers_to,
    Company,
    correction_date,
    DocumentSequence,
    lock_rows,
    serialised,
    to_date,
)

from .calendars import working_days
from .models import Employee, EmploymentStatus, LeaveRequest, LeaveStatus, hold_the_employee
from .statutory import (
    BONUS_CEILING,
    BONUS_CEILING_LABEL,
    CEILINGS,
    CONFIRMER,
    MONTH_CHARGE_FIGURES,
    Confirmed,
    FigureKind,
    bonus_ceiling,
    pension_stops,
    read_figure,
    refuse_if_kept,
    refuse_unconfirmed,
)


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

class ComponentKind(models.TextChoices):
    EARNING = "earning", "Earning"
    DEDUCTION = "deduction", "Employee deduction"
    EMPLOYER_COST = "employer_cost", "Employer cost"


class ComponentBasis(models.TextChoices):
    FIXED = "fixed", "Fixed amount"
    PERCENT_OF_GROSS = "percent", "Percentage of its base (taxable gross unless named)"
    PER_HOUR = "per_hour", "Rate per hour"
    PER_UNIT = "per_unit", "Rate per unit produced"
    PER_OVERTIME_HOUR = "overtime", "Rate per overtime hour on the attendance register"
    SLAB = "slab", "Amount from a slab of its base"
    OVERTIME_ORDINARY = "ot_ordinary", "Overtime hours at the multiple of the ordinary rate of wages"
    # Income tax on salary (O716): the year's tax on the year's salary, spread over the months left (salary_tax.py).
    SALARY_TAX = "salary_tax", "Income tax on the year's salary, a month's share"


# The bases that pay the attendance register's overtime. A line of either carries the hours it paid (quantity), which
# the run compares with the register (PayRun.overtime_unpaid, hr4).
OVERTIME_BASES = (ComponentBasis.PER_OVERTIME_HOUR, ComponentBasis.OVERTIME_ORDINARY)


class Rounding(models.TextChoices):
    PAISA = "paisa", "To the paisa"
    RUPEE = "rupee", "To the nearest rupee"
    RUPEE_UP = "rupee_up", "Up to the next rupee"


class Statutory(models.TextChoices):
    """Which statutory line a component is, for the monthly files (statutory_files.py)."""

    NONE = "", "Not a statutory line"
    PF = "pf", "Provident fund, the employee's share"
    PF_EMPLOYER = "pf_employer", "Provident fund, the employer's share (pension inside it unless named)"
    EPS = "eps", "Pension (EPS), the employer's share named on its own"
    ESI = "esi", "ESI, the employee's share"
    ESI_EMPLOYER = "esi_employer", "ESI, the employer's share"
    PT = "pt", "Professional tax"
    LWF = "lwf", "Labour welfare fund, the employee's share"
    LWF_EMPLOYER = "lwf_employer", "Labour welfare fund, the employer's share"
    TDS = "tds", "Income tax deducted from salary (TDS)"


PF_KINDS = (Statutory.PF, Statutory.PF_EMPLOYER, Statutory.EPS)
# The levies whose schedules are the law's slabs: read only once the Controller confirms them.
SLAB_LEVIES = (Statutory.PT, Statutory.LWF, Statutory.LWF_EMPLOYER)
# The welfare fund's two shares. A state whose schedule the fund does not hold is not charged it, in words
# (O547); professional tax for such a state stays refused (review L4), as it was.
WELFARE_FUND = (Statutory.LWF, Statutory.LWF_EMPLOYER)
# ESI's shares are the law's dated rates, not a rate typed per person, and its coverage ceiling the dated
# figure (statutory.FigureKind): one source, read by the slip's period and kept on its line.
ESI_RATES = {Statutory.ESI: FigureKind.ESI_EMPLOYEE_RATE, Statutory.ESI_EMPLOYER: FigureKind.ESI_EMPLOYER_RATE}


# What piece work can be counted in, registered by the modules that record
# output (manufacturing registers metres and kilograms woven), so payroll
# imports none of them. code -> (label, counter); counter(employee, up_to)
# returns [(date, quantity)] for everything the person made up to and
# including that date that still stands.
PIECE_MEASURES = {}


def register_piece_measure(code, label, counter):
    PIECE_MEASURES[code] = (label, counter)


class PayComponent(AuditModel):
    """
    One line that can appear on a payslip.

    Earnings, deductions and employer costs are one model because they
    differ only in which way the entry faces. Three models would mean
    three calculations, three posting paths, and the third would drift.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=16, choices=ComponentKind.choices)
    basis = models.CharField(
        max_length=16, choices=ComponentBasis.choices, default=ComponentBasis.FIXED
    )
    expense_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Where an earning or an employer cost is charged. A department's "
                  "cost centre overrides it for that department's staff.",
    )
    recoverable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="What a former employee owes of this component that their final pay may not take "
                  "back: a receivable (O28, the owner's decision of 9 October).",
    )
    liability_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="What a deduction or employer contribution is owed into — tax "
                  "payable, pension payable.",
    )
    measure = models.CharField(
        max_length=32, blank=True,
        help_text="For piece work, what is counted: a measure the production "
                  "side records against a person, such as metres woven.",
    )
    is_taxable = models.BooleanField(
        default=True,
        help_text="Counts towards the gross that percentage components are worked "
                  "out from. An expense reimbursement is pay that is not.",
    )
    income_tax = models.BooleanField(
        default=True,
        help_text="An earning that is salary for income tax (O716): every earning but an expense reimbursement, "
                  "which is no income. Apart from taxable gross above: a paid bonus is taken of nothing and is "
                  "salary all the same.",
    )
    reduces_for_unpaid_leave = models.BooleanField(
        default=False,
        help_text="Prorate this down for unpaid days in the period. True for salary; "
                  "false for a fixed allowance that is paid regardless.",
    )
    sequence = models.PositiveIntegerField(
        default=100,
        help_text="Order on the payslip, and the order components are worked out in "
                  "— a percentage can only be taken of what has been computed "
                  "before it.",
    )
    is_active = models.BooleanField(default=True)
    is_ordinary_wages = models.BooleanField(
        default=False,
        help_text="Part of the ordinary rate of wages overtime is paid at: basic and dearness "
                  "allowance, not bonus, overtime or reimbursement. Fixed, hourly and piece earnings.",
    )
    ceiling_figure = models.CharField(
        max_length=32, blank=True,
        choices=[("", "Its own ceiling, if any")] + [(k.value, k.label) for k in CEILINGS]
        + [(BONUS_CEILING, BONUS_CEILING_LABEL)],
        help_text="Cap the base at this dated figure, as it stood on the last day of the run's period, "
                  "instead of a ceiling of its own. The bonus rule also pays it only while a month's wages "
                  "are within the dated eligibility ceiling.",
    )

    # Statutory contributions are not a percentage of everything paid.
    # Provident fund is 12% of basic and the allowances paid to all, on
    # wages capped at 15,000; ESI applies only to those earning up to
    # 21,000, decided once for each six-month contribution period, and
    # rounds up to the rupee; professional tax is a slab, with a
    # different figure in February. Taken of the whole taxable gross, PF
    # on a loom operator with overtime came out 876 a month too high.
    # The rules are set here per component; the rates stay data.
    base_components = models.ManyToManyField(
        "self", symmetrical=False, blank=True, related_name="+",
        help_text="What a percentage or slab is taken of: these components' amounts on "
                  "the slip. Empty means the taxable gross so far.",
    )
    base_ceiling = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="The base is capped here: 15,000 for provident fund.",
    )
    coverage_components = models.ManyToManyField(
        "self", symmetrical=False, blank=True, related_name="+",
        help_text="What decides whether it applies at all. Empty means the base. ESI "
                  "leaves overtime out of deciding, and charges on it all the same.",
    )
    coverage_ceiling = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="Applies only while what decides coverage is at or under this: "
                  "21,000 for ESI.",
    )
    coverage_period_months = models.PositiveSmallIntegerField(
        default=1,
        help_text="Coverage is decided by the first slip in each block of this many "
                  "months from April, and holds for the block: 6 for ESI.",
    )
    rounding = models.CharField(max_length=8, choices=Rounding.choices,
                                default=Rounding.PAISA)
    statutory = models.CharField(
        max_length=16, choices=Statutory.choices, blank=True, default="",
        help_text="Which statutory line this is, so the monthly PF and ESI files know "
                  "which of the slip's lines to read.",
    )
    remit_by_day = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Day of the following month what is owed must be paid over: 15 for "
                  "PF and ESI, 7 for TDS.",
    )

    class Meta:
        ordering = ["sequence", "code"]
        # Which statutory line a component is decides which law's figures gate it (the PT and LWF schedules, the
        # ESI rates): a fact the setup laid down, changed by the Controller only (relink), never by an edit.
        permissions = [("relink_paycomponent", "Can change which statutory line a pay component is")]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def round(self, amount):
        if self.rounding == Rounding.RUPEE:
            return amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if self.rounding == Rounding.RUPEE_UP:
            return amount.quantize(Decimal("1"), rounding=ROUND_CEILING)
        return round_money(amount)

    def clean(self):
        if self.coverage_period_months not in (1, 2, 3, 4, 6, 12):
            raise ValidationError(
                f"{self.code}: a coverage period divides the year: 1, 2, 3, 4, 6 or 12 months."
            )
        if self.remit_by_day is not None and not 1 <= self.remit_by_day <= 28:
            raise ValidationError(f"{self.code}: pay it over by a day from 1 to 28.")
        if self.ceiling_figure and self.base_ceiling is not None:
            raise ValidationError(f"{self.code}: its base is capped at a ceiling of its own or at the dated "
                                  f"{self.get_ceiling_figure_display()}, not both.")
        if self.ceiling_figure and self.basis not in (ComponentBasis.PERCENT_OF_GROSS, ComponentBasis.SLAB):
            raise ValidationError(f"{self.code}: only what is taken of a base has a ceiling.")
        if self.statutory in ESI_RATES and (self.coverage_ceiling is not None or self.basis !=
                                            ComponentBasis.PERCENT_OF_GROSS):
            raise ValidationError(f"{self.code}: ESI is a percentage at the dated ESI rate, covered up to the dated "
                                  "ESI ceiling (People > Statutory figures), not a ceiling of its own.")
        if self.ceiling_figure == BONUS_CEILING and self.coverage_ceiling is not None:
            raise ValidationError(f"{self.code}: the bonus rule's eligibility is the dated ceiling, not one of "
                                  "its own.")
        if self.is_ordinary_wages and (self.kind != ComponentKind.EARNING or self.basis not in (
                ComponentBasis.FIXED, ComponentBasis.PER_HOUR, ComponentBasis.PER_UNIT)):
            raise ValidationError(f"{self.code}: the ordinary rate of wages is made of fixed, hourly and piece "
                                  "earnings.")
        if self.basis in (ComponentBasis.PER_OVERTIME_HOUR, ComponentBasis.OVERTIME_ORDINARY) \
                and self.kind != ComponentKind.EARNING:
            raise ValidationError(f"{self.code}: overtime is something earned.")
        if self.basis == ComponentBasis.PER_UNIT:
            if self.kind != ComponentKind.EARNING:
                raise ValidationError(f"{self.code}: piece work is something earned.")
            if self.measure not in PIECE_MEASURES:
                raise ValidationError(
                    f"{self.code} is paid per unit and counts "
                    f"{self.measure or 'nothing'}; what can be counted is "
                    f"{', '.join(sorted(PIECE_MEASURES)) or 'nothing yet'}."
                )
        elif self.measure:
            raise ValidationError(
                f"{self.code} is not paid per unit, so it counts nothing; "
                f"{self.measure} would be read by nobody."
            )
        if (self.basis == ComponentBasis.SALARY_TAX) != (self.statutory == Statutory.TDS) or (
                self.basis == ComponentBasis.SALARY_TAX and self.kind != ComponentKind.DEDUCTION):
            raise ValidationError(f"{self.code}: income tax on salary is a deduction worked out on the year's "
                                  "salary, marked as TDS, and nothing else is.")
        if self.basis == ComponentBasis.SALARY_TAX and self.is_active and PayComponent.objects.filter(
                basis=ComponentBasis.SALARY_TAX, is_active=True).exclude(pk=self.pk).exists():
            raise ValidationError(f"{self.code}: one component deducts the tax on salary; another is active.")
        if self.kind == ComponentKind.EARNING and self.expense_account_id is None:
            raise ValidationError(f"{self.code} is an earning and needs an expense account.")
        if self.kind == ComponentKind.DEDUCTION and self.liability_account_id is None:
            raise ValidationError(
                f"{self.code} is a deduction; say what account the money is owed into."
            )
        if self.kind == ComponentKind.EMPLOYER_COST and (
            self.expense_account_id is None or self.liability_account_id is None
        ):
            raise ValidationError(
                f"{self.code} is an employer cost, so it is both an expense and "
                "something owed; it needs both accounts."
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def slab_on(self, base, day, state="", who=None):
        """
        (amount, kept term) for `base` on `day`, from the schedule that stood
        then: the slabs of `state` (or of every state), of the latest date
        on or before `day`; one for that month wins over every month's.
        Slabs for one state only serve a person whose state is not set;
        for several, the person's state decides, and it must be said.
        """
        schedule = self.schedule_on(day, state, who)
        # A schedule may hold bands for women beside its general ones (O461: Maharashtra exempts a woman's
        # salary up to 25,000, a man's up to 7,500). A woman takes the women's bands where it has them;
        # everyone else, and a woman where it has none, the general ones.
        women = [slab for slab in schedule if slab.for_women]
        schedule = women if women and getattr(who, "gender", "") == "female" else [
            slab for slab in schedule if not slab.for_women]
        if not schedule:
            return Decimal("0"), None
        day = to_date(day)
        rows = [slab for slab in schedule if slab.above < base and (slab.up_to is None or base <= slab.up_to)]
        dated = [slab for slab in rows if slab.month == day.month]
        general = [slab for slab in rows if slab.month is None]
        chosen = (dated or general or [None])[0]
        if chosen is None:
            return Decimal("0"), None
        since = schedule[0].effective_from
        return chosen.amount, [chosen.pk, since.isoformat() if since else None, chosen.state]

    def schedule_on(self, day, state="", who=None):
        """
        The bands of the schedule standing on `day` for `state` (slab_on's
        rule), empty when none stands; refused while a levy's schedule waits
        for the Controller's confirmation.
        """
        slabs = list(self.slabs.all())
        states = sorted({slab.state for slab in slabs if slab.state})
        mine = [slab for slab in slabs if state and slab.state == state] or [
            slab for slab in slabs if not slab.state]
        if not mine and states:
            if state and self.statutory in WELFARE_FUND:
                # The welfare fund with no schedule for this state (O547): nothing stands there, so nothing is
                # taken, and the run and go_live_check say so in words (PayRun.levies_not_taken,
                # statutory_check._schedules). West Bengal's fund is not Maharashtra's, and not every state
                # has one. Professional tax for a state it has no slabs for is refused below, as it was
                # (review L4): this is the fund's rule alone.
                return []
            if state or len(states) > 1:
                raise ValidationError(
                    f"{self.code} has slabs for {', '.join(states)} and {who or 'this person'} works in "
                    f"{state or 'no state said'}. Set the state they work in, or slabs for it.")
            mine = slabs
        day = to_date(day)
        stood = sorted({slab.effective_from for slab in mine
                        if slab.effective_from is None or slab.effective_from <= day},
                       key=lambda when: (when is not None, when))
        if not stood:
            return []
        schedule = [slab for slab in mine if slab.effective_from == stood[-1]]
        if self.statutory in SLAB_LEVIES and any(slab.confirmed_on is None for slab in schedule):
            # The schedule is the law's: none of it is deducted at until the Controller confirms it.
            first = schedule[0]
            refuse_unconfirmed(f"{self.get_statutory_display()} ({self.code}), the schedule"
                               + (f" of {first.state}" if first.state else ""),
                               first.effective_from, "People > Pay components")
        return schedule

    def has_no_schedule_for(self, state):
        """
        In words, the states this component's slabs are for when none of them
        could serve a person working in `state` (schedule_on's rule: that
        state's, or every state's, or a single state's for a person whose
        state is not said); "" when it serves `state`.
        """
        held = {slab.state for slab in self.slabs.all()}
        if "" in held or state in held or (not state and len(held) == 1):
            return ""
        return ("only for " + ", ".join(sorted(held))) if held else "for no state at all"

    def slab_for(self, base, month):
        """The slab amount for `base` in `month` of every state's undated schedule (the slabs as they were)."""
        return self.slab_on(base, datetime.date(2000, month, 1))[0]


# The legal limit on what one wage payment may lose to deductions, believed to be
# half the wages; the plant's accountant to confirm (the owner's decision on O28).
DEDUCTION_CAP = Decimal("0.5")


class PayComponentSlab(Confirmed, AuditModel):
    """
    One band of a slab component: over `above` and up to `up_to`, this
    amount; in `month` only, when it is set. Professional tax is the
    usual case — Maharashtra's 200 a month is 300 in February.

    A band of professional tax or the labour welfare fund is the law's:
    confirmed by the Controller (confirm_schedule, every band of one
    schedule at once) before any run deducts at it.
    """

    FIGURES = ("component_id", "above", "up_to", "month", "amount", "state", "effective_from", "for_women")

    component = models.ForeignKey(PayComponent, on_delete=models.CASCADE, related_name="slabs")
    above = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    up_to = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    month = models.PositiveSmallIntegerField(null=True, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    state = models.CharField(
        max_length=32, blank=True,
        help_text="The state whose schedule this band is of; blank is every state's.")
    effective_from = models.DateField(
        null=True, blank=True,
        help_text="The day the schedule this band is of applies from; blank is from the start. A pay run "
                  "reads the schedule that stood on the last day of its period.")
    for_women = models.BooleanField(
        default=False,
        help_text="A band of the schedule's bands for women, which a woman takes in place of the general ones "
                  "(Maharashtra's professional tax exempts a woman's salary up to 25,000).")

    class Meta:
        ordering = ["component", "state", "effective_from", "for_women", "month", "above"]
        constraints = [
            models.CheckConstraint(check=Q(amount__gte=0), name="slab_amount_not_negative"),
            models.CheckConstraint(check=Q(above__gte=0), name="slab_above_not_negative"),
            models.CheckConstraint(check=Q(up_to__isnull=True) | Q(up_to__gt=F("above")),
                                   name="slab_up_to_above_its_floor"),
            models.CheckConstraint(check=Q(month__isnull=True) | Q(month__gte=1, month__lte=12),
                                   name="slab_month_is_a_month"),
        ]

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.effective_from = to_date(self.effective_from)
        if self.pk is not None:
            lock_rows(self, refresh=False)
            stored = PayComponentSlab.objects.get(pk=self.pk)
            if [getattr(stored, f) for f in self.FIGURES] != [getattr(self, f) for f in self.FIGURES]:
                refuse_if_kept("slab", stored.pk, str(stored), "changed")
            self.clear_if_changed(stored)
        # Two bands over one wage: slab_for took the first, and tax was
        # under-deducted with nothing said. Bands of one component for one
        # month (or for every month) may touch, not overlap.
        others = PayComponentSlab.objects.filter(
            component_id=self.component_id, month=self.month, state=self.state,
            effective_from=self.effective_from, for_women=self.for_women).exclude(pk=self.pk)
        for other in others:
            starts_below_its_top = other.up_to is None or self.above < other.up_to
            its_start_below_my_top = self.up_to is None or other.above < self.up_to
            if starts_below_its_top and its_start_below_my_top:
                raise ValidationError(
                    f"Over {self.above} up to {self.up_to or 'anything'} overlaps the band over "
                    f"{other.above} up to {other.up_to or 'anything'}; a wage must fall in one band."
                )
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        # FOR UPDATE: the row is deleted, and a row being inserted that names it must wait (O257).
        lock_rows(self, refresh=False, deleting=True)
        self.refuse_delete_if_kept()
        return super().delete(*args, **kwargs)

    KEPT_UNDER = "slab"

    def schedule(self):
        """Every band of the schedule this band is of: its component, state and day."""
        return PayComponentSlab.objects.filter(component_id=self.component_id, state=self.state,
                                               effective_from=self.effective_from).order_by(
            "for_women", "month", "above", "pk")

    BAND_FIGURES = ("above", "up_to", "month", "amount", "for_women")

    def confirm_schedule(self, user, seen):
        """
        The Controller's word that this band's whole schedule is the law's, as
        they read it: `seen` is {"bands": [{"id", "above", "up_to", "month",
        "amount"}, ...]}, every band of the schedule as the screen showed it.
        Refused if a band is missing or has changed since (a band read at 0
        and edited to 999 by another was confirmed at 999: review p02), as a
        figure's and a rate's confirmation are.
        """
        from apps.accounting.dated_rates import _same

        read = {str(band.get("id")): band for band in (seen or {}).get("bands") or [] if isinstance(band, dict)}
        with transaction.atomic():
            bands = list(self.schedule())
            lock_rows(*bands, refresh=False)
            bands = list(self.schedule())
            if set(read) != {str(band.pk) for band in bands}:
                raise ValidationError(
                    f"Confirm the schedule {self} is of as you read it: send every band of it ({len(bands)}) with "
                    "the figures the screen showed. Read it again, and confirm what it says now.")
            moved = [f"{band.above}-{band.up_to or 'and over'}" for band in bands
                     if not all(_same(getattr(band, name), read[str(band.pk)].get(name)) for name in self.BAND_FIGURES)]
            if moved:
                raise ValidationError(f"The schedule is not what was read: the bands {', '.join(moved)} differ. Read it "
                                      "again, and confirm what it says now.")
            waiting = [band for band in bands if band.confirmed_on is None]
            if not waiting:
                raise ValidationError(f"The schedule {self} is of is already confirmed.")
            for band in waiting:
                band.confirm(user)
        return bands

    def __str__(self):
        top = self.up_to if self.up_to is not None else "and over"
        dated = f" from {self.effective_from}" if self.effective_from else ""
        women = " women" if self.for_women else ""
        return (f"{self.component.code}{' ' + self.state if self.state else ''}{dated}{women} {self.above}-{top}: "
                f"{self.amount}")


class EmployeeCompensation(AuditModel):
    """
    What one person is paid under one component, and from when.

    Dated rather than overwritten, so last month's payslip can still be
    explained after this month's rise. A rate that is simply edited makes
    every historical payslip unreproducible.
    """

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="compensation")
    component = models.ForeignKey(PayComponent, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="The period amount for a fixed component, the percentage for a "
                  "percentage one, the hourly rate for an hourly one.",
    )
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["employee", "component", "-effective_from"]
        constraints = [
            models.CheckConstraint(
                check=Q(effective_to__isnull=True)
                | Q(effective_to__gte=models.F("effective_from")),
                name="compensation_dates_in_order",
            ),
            # A deduction is held positive and subtracted; a negative one
            # would be an earning nobody agreed to, and a negative salary
            # a debt. Neither has a meaning, so neither is storable.
            models.CheckConstraint(
                check=Q(amount__gt=0), name="compensation_amount_positive"
            ),
        ]

    def __str__(self):
        return f"{self.employee} {self.component.code} {self.amount} from {self.effective_from}"

    def covers(self, on_date):
        on_date = to_date(on_date)
        if on_date < self.effective_from:
            return False
        return self.effective_to is None or on_date <= self.effective_to

    def clean(self):
        self.effective_from = to_date(self.effective_from)
        self.effective_to = to_date(self.effective_to)
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("effective_to cannot precede effective_from.")
        if self.component.statutory in ESI_RATES and self.amount != 1:
            raise ValidationError(
                f"{self.component.code} is taken at the dated ESI rate (People > Statutory figures), not a rate "
                f"typed for {self.employee}. Give it as 1: they are insured.")
        if self.component.basis == ComponentBasis.OVERTIME_ORDINARY and self.amount != 1:
            raise ValidationError(
                f"{self.component.code} is paid at a multiple of {self.employee}'s ordinary rate of wages, worked "
                "out from their pay; it is not a rate typed for them. Give it as 1: they are paid overtime.")
        overlapping = EmployeeCompensation.objects.filter(
            employee=self.employee, component=self.component,
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=self.effective_from)
        )
        if self.effective_to is not None:
            overlapping = overlapping.filter(effective_from__lte=self.effective_to)
        if self.pk:
            overlapping = overlapping.exclude(pk=self.pk)
        clash = overlapping.first()
        if clash is not None:
            # Two rates in force at once means whichever the query happens
            # to return first decides somebody's pay.
            raise ValidationError(
                f"{self.employee} already has {self.component.code} at {clash.amount} "
                f"from {clash.effective_from}; close that off before opening another."
            )

    def paid_to(self, besides=()):
        """
        The last day a posted pay run paid on this rate, or None.

        Asked of the row as stored: what somebody has since typed into
        this object is not what was paid on. `besides`: slips known to
        have paid another rate over these dates (the months a back-dated
        revision keeps, paid at the rate it replaced, O720).
        """
        stored = EmployeeCompensation.objects.filter(pk=self.pk).first() if self.pk else None
        if stored is None:
            return None
        runs = PayRun.objects.filter(
            status=PayRunStatus.POSTED, period_end__gte=stored.effective_from,
            payslips__employee_id=stored.employee_id,
            payslips__lines__component_id=stored.component_id,
        )
        if stored.effective_to is not None:
            runs = runs.filter(period_start__lte=stored.effective_to)
        if besides:
            runs = runs.exclude(pk__in=Payslip.objects.filter(pk__in=besides).values("run_id"))
        last = runs.order_by("-period_end").values_list("period_end", flat=True).first()
        if last is not None and stored.effective_to is not None:
            # A rate that ended inside a run's period was paid on to its own
            # last day, and the next rate from the day after.
            last = min(last, stored.effective_to)
        return last, stored

    def locked_before_it(self):
        """The person (or the two, moved), as save() holds them first (hold_the_employee, O20)."""
        return documents_it_answers_to(self, "employee")

    @transaction.atomic
    def save(self, *args, **kwargs):
        # The person first: what posted runs paid on this rate is read next, and a run posting
        # at that moment paid 13,500 on a rate that then read 14,000 (O20).
        hold_the_employee(*self.locked_before_it())
        # Dated, not overwritten - the docstring's promise, kept here: a
        # rate a posted run paid on keeps its figure and its start, and
        # is only closed off, not before the last day it was paid on.
        paid = self.paid_to()
        # A back-dated revision closes the rate it replaces inside the months paid on it (O720): what those
        # months paid is kept by the revision, month by month, and the difference paid as arrears.
        if paid is not None and paid[0] is not None and not getattr(self, "_revision", None):
            last, stored = paid
            if (self.amount != stored.amount or self.component_id != stored.component_id
                    or self.employee_id != stored.employee_id
                    or to_date(self.effective_from) != stored.effective_from):
                raise ValidationError(
                    f"{stored} has been paid on, to {last}. Close it off and give the "
                    "new rate its own row from when it starts.")
            if self.effective_to is not None and to_date(self.effective_to) < last:
                raise ValidationError(
                    f"{stored} was paid on it to {last}; it cannot end before that.")
        self.clean()
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        hold_the_employee(*self.locked_before_it())
        # A revision's new rate, withdrawn: the months it keeps were paid at the rate it replaced, not on this
        # one; any other posted run over its dates paid on it, and it stays (review of O720).
        revision = getattr(self, "_revision", None)
        paid = self.paid_to(besides=list(revision.months.values_list("source_id", flat=True)) if revision else ())
        if paid is not None and paid[0] is not None:
            raise ValidationError(f"{paid[1]} has been paid on, to {paid[0]}; it stays.")
        return super().delete(*args, **kwargs)


class PayRunStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    CALCULATED = "calculated", "Calculated"
    POSTED = "posted", "Posted"
    VOIDED = "voided", "Voided"


class PayRun(AuditModel):
    """
    One payroll period for a set of people.

    Calculating and posting are separate because a payroll is checked
    before it is committed. A calculated run can be recalculated as many
    times as somebody likes; a posted one is immutable like every other
    posted document here, and is corrected by voiding it.
    """

    number = models.CharField(max_length=32, blank=True)
    period_start = models.DateField()
    period_end = models.DateField()
    pay_date = models.DateField()
    name = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=16, choices=PayRunStatus.choices, default=PayRunStatus.DRAFT
    )
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    voided_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-period_start", "-id"]
        permissions = [("post_payrun", "Can post a pay run to the ledger")]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="pay_run_number_unique"
            ),
            models.CheckConstraint(
                check=Q(period_end__gte=models.F("period_start")),
                name="pay_period_ends_after_it_starts",
            ),
        ]

    def __str__(self):
        return self.number or self.name or f"Draft pay run {self.pk}"

    @property
    def posted(self):
        return self.status == PayRunStatus.POSTED

    def is_voided(self):
        return self.voided_at is not None

    def gross(self):
        return sum((slip.gross() for slip in self.payslips.all()), Decimal("0"))

    def net(self):
        return sum((slip.net() for slip in self.payslips.all()), Decimal("0"))

    def employer_cost(self):
        return sum((slip.employer_cost() for slip in self.payslips.all()), Decimal("0"))

    def total_cost(self):
        """What the company spends, which is not what anybody receives."""
        return self.gross() + self.employer_cost()

    # -- calculation -----------------------------------------------------

    @serialised("status")
    def calculate(self, employees=None, hours=None):
        """
        Work out every payslip in this run, replacing whatever was there.

        Recalculating is deliberately destructive: a half-updated payroll
        where some slips reflect the new salary and some the old is worse
        than one that is simply wrong, because nothing about it says
        which is which.
        """
        if self.status in (PayRunStatus.POSTED, PayRunStatus.VOIDED):
            raise ValidationError("A posted pay run cannot be recalculated. Void it first.")
        self.period_start = to_date(self.period_start)
        self.period_end = to_date(self.period_end)
        self.pay_date = to_date(self.pay_date)

        hours = hours or {}
        people = employees if employees is not None else self._eligible_employees()
        # Employed on any day of the period. Asked of its first and last days
        # only, somebody hired on 8 June and gone on the 19th was on no run
        # at all, and ten days' wages were never paid.
        people = [
            person for person in people
            if to_date(person.hire_date) <= self.period_end
            and (person.termination_date is None or to_date(person.termination_date) >= self.period_start)
        ]
        people += self._leavers_owing(people, among=employees)
        undated = sorted(person.employee_number for person in people
                         if person.employment_status == EmploymentStatus.TERMINATED and not person.termination_date)
        if undated:
            # O302: a row from before the rule (Employee.clean) is not paid as if employed, nor left off unsaid.
            raise ValidationError(f"{', '.join(undated)}: terminated with no leaving date. Set the day they left "
                                  "(terminate), and work the run out again.")
        if not people:
            raise ValidationError("Nobody is employed during this period.")

        self._refuse_pension_members_without_a_birth_date(people)
        Payslip.objects.filter(run=self).delete()
        for person in people:
            slip = Payslip.objects.create(run=self, employee=person)
            slip.calculate(hours=hours.get(person))
        self.status = PayRunStatus.CALCULATED
        super().save(update_fields=[
            "period_start", "period_end", "pay_date", "status", "updated_at",
        ])
        return list(self.payslips.all())

    def _refuse_pension_members_without_a_birth_date(self, people):
        """
        Every member on a pension component of their own with no date of birth, named in one refusal (review
        RP11): the slip names one at a time, and a plant with 200 missing dates tried 200 times.
        """
        from .pay_details import EmployeePayDetails

        members = set(EmployeeCompensation.objects.filter(
            employee__in=people, component__statutory=Statutory.EPS, component__is_active=True,
            effective_from__lte=self.period_end).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=self.period_start)).values_list("employee_id", flat=True))
        dated = set(EmployeePayDetails.objects.filter(employee_id__in=members, date_of_birth__isnull=False)
                    .values_list("employee_id", flat=True))
        missing = sorted(person.employee_number for person in people if person.pk in members - dated)
        if missing:
            raise ValidationError(
                f"No date of birth on {', '.join(missing)}: their pension share stops the month after 58, and this "
                "run cannot tell. Enter it in their pay details.")

    def _leavers_owing(self, people, among=None):
        """
        People who left before this period and still owe piece work back (O31):
        a run posted before their leaving date was set had no final slip to
        take it from, and no run after included them. On this run their slip
        is final; it has no wages, so what is owed is a receivable (O28).
        """
        on = {person.pk for person in people}
        found = []
        candidates = Employee.objects.all() if among is None else Employee.objects.filter(
            pk__in=[person.pk for person in among])
        for person in candidates.filter(
                termination_date__lt=self.period_start,
                compensation__component__basis=ComponentBasis.PER_UNIT).distinct():
            if person.pk in on:
                continue
            probe = Payslip(run=self, employee=person)
            components = {row.component for row in EmployeeCompensation.objects.filter(
                employee=person, component__basis=ComponentBasis.PER_UNIT).select_related("component")}
            if any(probe.piece_work(component)[0] < 0 for component in components):
                found.append(person)
        return found

    def skipped(self, among=None):
        """
        People employed on some day of the period with no slip on this run, in employee-number order (O305):
        a joiner whose pay row was forgotten had no slip and nothing said so. Derived, so it is true after any
        recalculation; the calculate action answers with it. `among`: the people the run was worked out for,
        where it was asked for some (calculate(employees=)). Somebody not chosen was not skipped, and the answer
        "no pay set up for the period" blamed their pay rows (O365).
        """
        people = Employee.objects.filter(hire_date__lte=self.period_end).filter(
            Q(termination_date__isnull=True) | Q(termination_date__gte=self.period_start))
        if among is not None:
            people = people.filter(pk__in=[person.pk for person in among])
        return list(people.exclude(payslips__run=self).select_related("party").order_by("employee_number"))

    def overtime_unpaid(self):
        """
        Overtime on the register for people on this run that their slip paid nothing for, in words (hr4): the run
        passed it in silence while the overtime register listed the hours as worked. What was paid is what the
        slip's overtime lines carry (their quantity, the hours each paid), not whether a row was in force: a row at
        the ordinary rate with nothing of the person's marked as ordinary wages is in force and pays nothing.
        Derived, so it is true after any recalculation; the calculate action answers with it.
        """
        from .attendance import paid_overtime_by

        said = []
        slips = list(self.payslips.select_related("employee__party").prefetch_related("lines").order_by(
            "employee__employee_number"))
        # Everyone's register at once: the run's own page asks this, and its reads may not grow with the run.
        registers = paid_overtime_by([slip.employee for slip in slips], self.period_start, self.period_end)
        for slip in slips:
            register = registers.get(slip.employee_id, [])
            owed = sum((hours for _day, hours in register), Decimal("0"))
            paid = sum((line.quantity or Decimal("0") for line in slip.lines.all()
                        if line.kind == ComponentKind.EARNING and line.basis in OVERTIME_BASES), Decimal("0"))
            if paid >= owed:
                continue
            short = "" if not paid else f"{format((owed - paid).normalize(), 'f')} h of the "
            said.append(
                f"{slip.employee.employee_number} {slip.employee.party.name}: {short}overtime on the register ("
                + ", ".join(f"{day:%d-%m-%Y} {format(hours.normalize(), 'f')} h" for day, hours in register)
                + ") is paid nothing on their payslip. Overtime is paid by an overtime component in force on the "
                "day, and one at the ordinary rate only while a component marked as ordinary wages is in force too.")
        return said

    def levies_not_taken(self):
        """
        The welfare fund on a person's pay that this run takes nothing for, because the fund has no
        schedule for the state they work in, in words (O547): a Karnataka
        employee of a plant whose welfare fund holds West Bengal's and Maharashtra's slabs pays neither, and
        the run says so rather than passing in silence. Derived from the slabs as they stand.
        """
        rows = EmployeeCompensation.objects.filter(
            employee__payslips__run=self, component__statutory__in=WELFARE_FUND, component__is_active=True,
            effective_from__lte=self.period_end,
        ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=self.period_start)).select_related(
            "employee__party", "component").prefetch_related("component__slabs").order_by(
            "employee__employee_number", "component__sequence", "component__code")
        found = []
        for row in rows:
            state = row.employee.work_state
            held = row.component.has_no_schedule_for(state) if state else ""
            if held:
                sentence = (
                    f"{row.component.code} is not taken from {row.employee.employee_number} "
                    f"{row.employee.party.name}: it has a schedule {held}, and they work in {state}. If {state} "
                    f"levies it, add {state}'s slabs under People > Pay components; if it does not, a slab of "
                    f"nothing for {state}, confirmed by {CONFIRMER}, says so.")
                if sentence not in found:
                    found.append(sentence)
        return found

    def _eligible_employees(self):
        """Everyone with pay in force at any point in the period."""
        return Employee.objects.filter(
            compensation__effective_from__lte=self.period_end,
        ).filter(
            Q(compensation__effective_to__isnull=True)
            | Q(compensation__effective_to__gte=self.period_start)
        ).distinct()

    # -- posting ---------------------------------------------------------

    # The Payment of Wages Act's outer limit: wages are paid by the tenth day after the wage period ends.
    PAY_WITHIN_DAYS = 10

    def _check_pay_date(self):
        """
        The pay date the entry is booked on is near the period (O308): June 2026 with a pay date of 30 June 2062,
        a typed year, booked wages 36 years ahead, and its void was then allowed only on that day. Never before
        the period starts, and never later than the Act's ten days after the period, or than today when it is
        paid late. Not correction_date: a run is rightly posted on the 8th for a pay date of the 11th, a day
        still to come, which that rule refuses.
        """
        pay_date, start = to_date(self.pay_date), to_date(self.period_start)
        # A late run is booked on a day that has come (review 3): max(today, end) + 10 let June, posted on
        # 23 October, be booked on 2 November, a day still to come.
        latest = max(timezone.localdate(), to_date(self.period_end) + datetime.timedelta(days=self.PAY_WITHIN_DAYS))
        if pay_date < start:
            raise ValidationError({"pay_date": [f"A pay date of {pay_date} is before the period starts ({start})."]})
        if pay_date > latest:
            raise ValidationError({"pay_date": [
                f"A pay date of {pay_date} is past {latest}: wages are paid within {self.PAY_WITHIN_DAYS} days of "
                "the period's end, or today if late. Is the year right?"]})

    @serialised("status")
    def post(self, memo=""):
        if self.status == PayRunStatus.POSTED:
            raise ValidationError("This pay run is already posted.")
        if self.status == PayRunStatus.VOIDED:
            raise ValidationError("A voided pay run cannot be posted again.")
        self._check_pay_date()
        from .bonus import refuse_a_run_of_a_declared_year

        refuse_a_run_of_a_declared_year(self, "posted")
        slips = list(self.payslips.prefetch_related("lines"))
        if not slips:
            raise ValidationError("Cannot post a pay run with no payslips.")
        # A former employee's slip owing something back has no lines and is
        # still the record of it (O28, O31).
        if not any(slip.lines.exists() or slip.recoverable for slip in slips):
            # Otherwise this posts an entry with no lines, which balances
            # trivially and records nothing, against a run that looks as
            # though payroll was done.
            raise ValidationError(
                "Nobody on this run is owed anything. Check the compensation in force "
                "before posting a payroll that pays nothing."
            )
        # What is posted is what these people are owed as it posts. Their
        # leave, register, hours, rates and output can have moved since the
        # run was calculated, and another run of theirs been posted; each
        # slip is worked out again with them held, so none of it moves
        # until the entry is made.
        lock_rows(*(slip.employee for slip in slips))
        from .minimum_wages import check_payslip

        for slip in slips:
            slip.check_current()
            # Never below the minimum wage for the days it pays (L33), worked out as it posts.
            check_payslip(slip)
        # Somebody owed nothing was not paid, and a posted run keeps only the
        # slips it paid. An empty one held the period: somebody on June's run
        # with no pay set up was refused June's pay as paid already, and the
        # register and leave read their June as paid on.
        for slip in slips:
            if not slip.lines.exists() and not slip.recoverable:
                slip.delete()
        slips = [slip for slip in slips if slip.pk is not None]
        self._check_not_already_paid()

        if not self.number:
            self.number = DocumentSequence.next_for(
                "hr.payrun", self.pay_date, name="Pay Runs", prefix="PAY-"
            )
        label = memo or f"Payroll {self.number} for {self.period_start}..{self.period_end}"

        debits, credits = {}, {}

        def add(bucket, key, amount):
            # Debits are keyed (account, centre): wages read by the
            # department's cost centre in the analytic view. Credits are
            # what is owed, by account alone.
            account = key[0] if isinstance(key, tuple) else key
            if account is None or not amount:
                return
            bucket[key] = bucket.get(key, Decimal("0")) + amount

        net_total, owed_by, recovered = Decimal("0"), [], []
        # Lines whose accounts are kept below, written once the loop is done and in key order: slips come
        # by employee and a slip's lines in no order at all, and the sentinel refused line 283 written
        # after 284 on PostgreSQL (g21's pg-b lane).
        to_keep = []
        for slip in slips:
            department = slip.employee.department
            centre = department.centre if department is not None else None
            for line in slip.lines.all():
                account = line.resolve_account()
                # Where it landed is a fact from here on, not something a
                # later reader recomputes: a department can be moved to a
                # different cost centre and this entry must not follow it.
                # And what it is owed into: the liabilities report reads this,
                # not the component, whose account can be changed later.
                # An advance recovered is a receivable cleared, not a sum owed over to anyone.
                owed_into = None if ComponentKind.EARNING in (line.kind, line.component.kind) or line.advance_id else (
                    account if line.kind == ComponentKind.DEDUCTION
                    else _employer_owes_into(line, slip)
                )
                if (line.posted_account_id != getattr(account, "pk", None)
                        or line.posted_liability_account_id != getattr(owed_into, "pk", None)):
                    line.posted_account = account
                    line.posted_liability_account = owed_into
                    to_keep.append(line)
                if line.kind == ComponentKind.EARNING:
                    add(debits, (account, centre), line.amount)
                elif line.kind == ComponentKind.DEDUCTION and line.advance_id:
                    # Against the person, as the payment that gave it was.
                    recovered.append((account, slip.employee.party, line.amount))
                elif line.kind == ComponentKind.DEDUCTION:
                    add(credits, account, line.amount)
                else:
                    add(debits, (account, centre), line.amount)
                    add(credits, owed_into, line.amount)
            net_total += slip.net()
            if slip.recoverable:
                # What the final pay could not take back: owed by the former
                # employee, out of the wages it was charged to (O28).
                component = slip.recoverable_component
                if component.recoverable_account_id is None:
                    raise ValidationError(
                        f"{slip.employee} leaves owing {slip.recoverable} of {component.code} that their final "
                        f"pay may not take back, and {component.code} has no account for what a former "
                        "employee owes. Set its recoverable account, then post.")
                probe = PayslipLine(payslip=slip, component=component, kind=ComponentKind.DEDUCTION)
                add(credits, probe.resolve_account(), slip.recoverable)
                owed_by.append((component.recoverable_account, slip.employee.party, slip.recoverable))

        for line in sorted(to_keep, key=lambda kept: kept.pk):
            super(PayslipLine, line).save(update_fields=["posted_account", "posted_liability_account", "updated_at"])

        add(credits, _net_pay_account(), net_total)

        entry = JournalEntry.objects.create(
            date=self.pay_date, reference=self.number, memo=label[:255]
        )
        for (account, centre), amount in debits.items():
            JournalLine.objects.create(
                entry=entry, account=account, debit=round_money(amount),
                description=label[:255], cost_centre=centre,
            )
        for account, amount in credits.items():
            JournalLine.objects.create(
                entry=entry, account=account, credit=round_money(amount),
                description=label[:255],
            )
        for account, party, amount in owed_by:
            JournalLine.objects.create(entry=entry, account=account, party=party, debit=amount,
                                       description=f"Owed back by a former employee: {label}"[:255])
        for account, party, amount in recovered:
            JournalLine.objects.create(entry=entry, account=account, party=party, credit=amount,
                                       description=f"Advance recovered: {label}"[:255])
        entry.post()

        self.journal_entry = entry
        self.status = PayRunStatus.POSTED
        self.posted_at = timezone.now()
        super().save(update_fields=[
            "number", "journal_entry", "status", "posted_at", "updated_at",
        ])
        # The month's EPF administration charge and EDLI, worked again with this run in it (O536).
        from .pf_charges import book_the_month

        book_the_month(self, self.pay_date)
        return entry

    def _check_not_already_paid(self):
        """
        Nobody is paid twice for the same days.

        A second run over an overlapping period is the double-processing
        shape: it posts a second set of wages, a second set of
        liabilities, and nothing about either entry says the two are the
        same fortnight.
        """
        people = [slip.employee_id for slip in self.payslips.all()]
        clashing = PayRun.objects.filter(
            status=PayRunStatus.POSTED,
            voided_at__isnull=True,
            period_start__lte=self.period_end,
            period_end__gte=self.period_start,
            payslips__employee_id__in=people,
        ).exclude(pk=self.pk).distinct().first()
        if clashing is not None:
            raise ValidationError(
                f"{clashing} already paid some of these people for "
                f"{clashing.period_start}..{clashing.period_end}, which overlaps this "
                "period. Void it, or narrow this run."
            )

    @serialised("status", "voided_entry")
    @takes_back
    def void(self, on_date=None, memo=""):
        """
        Reverse a posted run.

        Written with post(), because a payroll that can only go forwards
        means the first mistake is corrected by a hand-written journal
        that nothing ties back to the run it is fixing.
        """
        if self.status != PayRunStatus.POSTED:
            raise ValidationError("Only a posted pay run can be voided.")
        if self.is_voided():
            raise ValidationError("This pay run has already been voided.")
        on_date = correction_date(on_date, self.pay_date, f"{self} is not voided on", "it was paid")
        from .bonus import refuse_a_run_of_a_declared_year

        # The same check as post(): the year's bonus was declared on what its runs came to.
        refuse_a_run_of_a_declared_year(self, "voided")
        # A month whose difference a revision's arrears have paid (O720): voided and worked out again, it would be
        # paid at the new rate on top of its arrears.
        from .arrears import ArrearsMonth

        settled = ArrearsMonth.objects.filter(source__run=self, paid_on__run__status=PayRunStatus.POSTED,
                                              revision__withdrawn_at__isnull=True).select_related(
            "paid_on__run").first()
        if settled is not None:
            raise ValidationError(f"{settled.paid_on.run} paid the arrears of a revision on this run's months; "
                                  "void that run first.")
        # A leaver's full-and-final settlement was worked on this run's final slip, its tax on what it paid (L34).
        from .settlement import FullAndFinalSettlement

        settled = FullAndFinalSettlement.objects.filter(last_payslip__run=self, voided_at__isnull=True).first()
        if settled is not None:
            raise ValidationError(f"{settled} was worked out on this run's final slip. Void it first.")
        paid = next((slip for slip in self.payslips.all() if slip.is_paid()), None)
        if paid is not None:
            raise ValidationError(
                f"{paid.employee} has already been paid from this run. Reverse the "
                "payment before voiding the payroll that owed it."
            )
        # What a leaver was left owing is settled against this run's entry (O215): voided under a receipt
        # or a write-off, the receivable would read below nothing. Decided under the run's lock, which a
        # settlement takes first too.
        from .shortfalls import ShortfallSettlement

        settled = next((settlement for settlement in ShortfallSettlement.objects.filter(
            payslip__run=self).select_related("payment", "payslip__employee") if settlement.stands()), None)
        if settled is not None:
            raise ValidationError(
                f"{settled} settles what this run left {settled.payslip.employee} owing. Void it before "
                "voiding the run that made the shortfall.")
        # The month's dues paid over stand on what its runs deducted, as a slip's pay stands on
        # the slip. Voided under them, June's run left 7,200 paid to the EPFO against nothing
        # owed, and June gone from the report. Each account held as a remittance holds it.
        shares = {}
        for line in PayslipLine.objects.filter(payslip__run=self, posted_liability_account__isnull=False):
            shares[line.posted_liability_account] = shares.get(line.posted_liability_account, Decimal("0")) + line.amount
        # And what the month's EPF administration charge and EDLI come off by without it (O536): the challan
        # paid them too. Worked under the lock, since another run of the month posted or voided moves it; the
        # account it is owed into is the month's first booking's, a fact once booked.
        from .pf_charges import book_the_month, change_without, month_account

        lock_rows(*shares, month_account(self))
        charged = change_without(self)
        if charged is not None:
            shares[charged[0]] = shares.get(charged[0], Decimal("0")) - charged[1]
        month = _month_of(self.period_end)
        for account, share in sorted(shares.items(), key=lambda pair: pair[0].code):
            paid_over, left = remitted(account, month), _deducted(account, month) - share
            if paid_over > left:
                raise ValidationError(
                    f"{paid_over} of {account} for {month:%B %Y} has been paid over; voided, this run "
                    f"would leave {left} deducted for it. A payment that did not go through is voided first; while "
                    "it stands, so does this run.")
        self.voided_entry = self.journal_entry.create_reversal(
            entry_date=on_date,
            memo=memo or f"Void of payroll {self.number}",
        )
        self.status = PayRunStatus.VOIDED
        self.voided_at = timezone.now()
        super().save(update_fields=["voided_entry", "status", "voided_at", "updated_at"])
        book_the_month(self, on_date, voided=True)
        return self.voided_entry

    def unpaid_net(self):
        """
        What this run still owes its people.

        Asked of each slip rather than filtered in the database, because
        a slip whose payment was voided is owed again and a `payment
        IS NULL` filter cannot see that.
        """
        return sum(
            (slip.net() for slip in self.payslips.all() if not slip.is_paid()),
            Decimal("0"),
        )

    def delete(self, *args, **kwargs):
        # Posted, it is in the ledger and is reversed by voiding it; voided, it
        # is the record of what was paid and taken back. Deleted, its slips
        # went and its entries stayed, owed to nobody.
        stored = PayRun.objects.filter(pk=self.pk).values_list("status", flat=True).first()
        if stored in (PayRunStatus.POSTED, PayRunStatus.VOIDED):
            raise ValidationError(f"{self} has been posted: it is voided, not deleted.")
        return super().delete(*args, **kwargs)

    @transaction.atomic
    def save(self, *args, **kwargs):
        previous = PayRun.objects.filter(pk=self.pk).first() if self.pk else None
        # Edited only while it is being worked out. Voided, it is the record of what was paid
        # and taken back, as fixed as when it stood: a voided June run moved to May turned the
        # statutory report as of 10 July from June owing 1,000.00 into May owing it. post() and
        # void() write their own fields past this, through AuditModel.save().
        if previous is not None and previous.status not in (PayRunStatus.DRAFT, PayRunStatus.CALCULATED):
            raise ValidationError(
                f"Cannot modify a {previous.get_status_display().lower()} pay run. "
                + ("Void it and raise another." if previous.status == PayRunStatus.POSTED
                   else "It is the record of what was paid and taken back; raise another.")
            )
        moved = (previous is not None and previous.status == PayRunStatus.CALCULATED
                 and (to_date(self.period_start), to_date(self.period_end))
                 != (previous.period_start, previous.period_end))
        if moved:
            # Its slips were worked out for the days it covered; for any
            # others it is calculated again. Stretched to June and July after
            # June was calculated, it posted June's pay for both months, and
            # then refused July's run as paid already.
            self.status = PayRunStatus.DRAFT
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "status"}
        super().save(*args, **kwargs)
        if moved:
            self.payslips.all().delete()


def _employer_owes_into(line, slip):
    """
    What an employer contribution is owed into. A pension line marked provident fund past 58 (O236) is owed
    where the slip's employer provident fund share is, not into pension payable: the EPFO is paid it as EPF,
    and the books said EPS payable 1,250.00 for a member whose ECR filed no EPS.
    """
    if line.kept_statutory == Statutory.PF_EMPLOYER and line.component.statutory == Statutory.EPS:
        share = next((other for other in slip.lines.all() if other.component.statutory == Statutory.PF_EMPLOYER
                      and other.kind == ComponentKind.EMPLOYER_COST), None)
        if share is None:
            raise ValidationError(f"{slip.employee} is past 58 and their pension share goes to the provident fund, "
                                  "but the slip has no employer provident fund share to say which account. Give "
                                  "them one.")
        return share.component.liability_account
    return line.component.liability_account


def _net_pay_account():
    account = Company.get().net_pay_account
    if account is None:
        raise ValidationError(
            "The company has no net pay payable account configured; there is nowhere "
            "to record what payroll owes its staff."
        )
    return account


def pay_runs_owed(period):
    """
    [sentence]: pay runs still to post whose pay date, the day their entry is booked on, falls in `period`, for
    the period's close to refuse on (O310). Closed first, the June run could only be posted with a July pay date.
    """
    runs = list(PayRun.objects.filter(
        status__in=[PayRunStatus.DRAFT, PayRunStatus.CALCULATED],
        pay_date__gte=period.start_date, pay_date__lte=period.end_date).order_by("pay_date", "pk"))
    if not runs:
        return []
    shown = ", ".join(f"{run.number or run.name or run.pk} ({run.get_status_display().lower()}, paid {run.pay_date})"
                      for run in runs[:5]) + (f" and {len(runs) - 5} more" if len(runs) > 5 else "")
    return [f"{len(runs)} pay run(s) are still to post or delete: {shown}."]


MONTHLY_RATE, WAGES_SO_FAR = "monthly rate", "wages so far"


def income_tax_earnings(rows):
    """
    Salary for income tax among slip lines: earnings that count, less earnings taken back (a voided roll's piece
    work). The month's tax (Payslip._salary_tax) and the leaver's settlement (settlement._tax) both read it.
    """
    return sum((line.amount if line.kind == ComponentKind.EARNING else -line.amount for line in rows
                if line.income_tax and (line.kind == ComponentKind.EARNING
                                        or line.component.kind == ComponentKind.EARNING)),
               Decimal("0"))


class Payslip(AuditModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payslips")
    run = models.ForeignKey(PayRun, on_delete=models.CASCADE, related_name="payslips")
    payment = models.ForeignKey(
        "accounting.Payment", null=True, blank=True, on_delete=models.PROTECT,
        related_name="payslips", editable=False,
        help_text="What settled the net pay. Until it is set, net pay payable holds "
                  "this slip's balance.",
    )
    hours = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, editable=False,
        help_text="Hours handed in for hourly pay when the run was calculated; empty when "
                  "they were read from approved timesheets. Posting works the slip out "
                  "again from these.",
    )
    note = models.CharField(max_length=255, blank=True)
    recoverable = models.DecimalField(
        max_digits=18, decimal_places=2, default=0, editable=False,
        help_text="Taken back beyond what a final pay may lose: owed by the former employee (O28).",
    )
    recoverable_component = models.ForeignKey(
        PayComponent, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
    )
    kept_paid_days = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, editable=False,
        help_text="Working days employed less unpaid leave and absences, as the slip was worked out (O5).",
    )
    kept_esi_days = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, editable=False,
        help_text="The days wages were paid for, as the slip was worked out: what the ESI return files (O460). "
                  "Paid by the month, every day of the month employed less unpaid days, weekly offs and "
                  "holidays included; paid by attendance, the working days paid.",
    )
    kept_ncp_days = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, editable=False,
        help_text="Unpaid leave and absences as the slip was worked out: the ECR's NCP days (O5).",
    )
    kept_coverage = models.JSONField(
        null=True, blank=True, editable=False,
        help_text="How a month paid in shorter runs was read against each coverage ceiling, by component: "
                  "'monthly rate' or 'wages so far' (O451). The month's first posted run decides it; the "
                  "runs after it read it here, never from compensation entered since.",
    )

    class Meta:
        ordering = ["employee"]
        permissions = [("view_own_payslip", "Can read one's own payslips (my-payslips)")]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "employee"], name="one_payslip_per_employee_per_run"
            ),
        ]

    def __str__(self):
        return f"{self.employee} {self.run}"

    # Totals are computed from the lines rather than stored, the same way
    # an invoice's are. The lines themselves are frozen when the run is
    # calculated, so a rise next month does not restate this month.
    def _total(self, kind, taxable_only=False):
        total = Decimal("0")
        for line in self.lines.all():
            if line.kind != kind:
                continue
            if taxable_only and not line.is_taxable:
                continue
            total += line.amount
        return round_money(total)

    def gross(self):
        return self._total(ComponentKind.EARNING)

    def taxable_gross(self):
        return self._total(ComponentKind.EARNING, taxable_only=True)

    def deductions(self):
        return self._total(ComponentKind.DEDUCTION)

    def employer_cost(self):
        return self._total(ComponentKind.EMPLOYER_COST)

    def net(self):
        return round_money(self.gross() - self.deductions())

    def is_paid(self):
        """
        Settled, and still settled.

        A voided payment credits net pay payable straight back, so the
        wages are owed again — but the slip went on pointing at it and
        reading as paid, so unpaid_net() said zero while the control
        account said four thousand. Whether somebody has been paid is a
        question about the payment, not about the pointer to it.
        """
        if self.payment_id is None or self.payment.is_voided():
            return False
        # Paid by a bank file whose transfer to this person came back (bank_file.py). Read off the
        # slip's transfers, which a list prefetches with the slips (SLIP_PAYMENT_READS): filtered in
        # the database it was a query a slip, 600 for a run of 600.
        return not any(row.is_returned() for row in self.transfers.all() if row.file.payment_id == self.payment_id)

    # -- working out what somebody earned --------------------------------

    def period_working_days(self):
        return Decimal(working_days(
            self.run.period_start, self.run.period_end,
            pattern=self.employee.working_days,
            region=self.employee.holiday_region,
        ))

    def days_employed(self, start=None, end=None):
        """
        Working days in this period the person was actually employed for,
        or in the part of it from `start` to `end`.

        A joiner halfway through the month is owed half a month, and
        paying them a full salary because the run happened to include
        them is the kind of error nobody reports.
        """
        start = max(start or self.run.period_start, self.employee.hire_date)
        end = end or self.run.period_end
        if self.employee.termination_date:
            end = min(end, self.employee.termination_date)
        if end < start:
            return Decimal("0")
        return Decimal(working_days(
            start, end,
            pattern=self.employee.working_days,
            region=self.employee.holiday_region,
        ))

    def unpaid_leave_days(self, start=None, end=None):
        """
        Approved days in this period, or in the part of it from `start` to
        `end`, under a policy that does not pay.

        This is the join between the two halves of the module: leave
        knows the days, payroll knows what a day costs, and neither is
        much use without the other.
        """
        start, end = start or self.run.period_start, end or self.run.period_end
        total = Decimal("0")
        for request in LeaveRequest.objects.filter(
            employee=self.employee,
            status=LeaveStatus.APPROVED,
            policy__is_paid=False,
            start_date__lte=end,
            end_date__gte=start,
        ).select_related("policy"):
            overlap_start = max(request.start_date, start)
            overlap_end = min(request.end_date, end)
            days = Decimal(working_days(
                overlap_start, overlap_end,
                pattern=self.employee.working_days,
                region=self.employee.holiday_region,
            ))
            # Half a day off is half a day unpaid, as it was half a day off the allowance.
            total += days / 2 if request.half_day else days
        return total

    def half_paid_days(self, start=None, end=None):
        """
        The half of each approved day of half-pay leave in the period (O719): taken from the days paid for, as
        half a day's pay is not paid, and not from the days wages were paid on (the ECR's and ESIC's days), as
        half a day's pay was.
        """
        start, end = start or self.run.period_start, end or self.run.period_end
        total = Decimal("0")
        for request in LeaveRequest.objects.filter(
            employee=self.employee, status=LeaveStatus.APPROVED, policy__is_paid=True,
            policy__leave_type="half_pay", start_date__lte=end, end_date__gte=start,
        ):
            days = Decimal(working_days(
                max(request.start_date, start), min(request.end_date, end),
                pattern=self.employee.working_days, region=self.employee.holiday_region,
            ))
            total += (days / 2 if request.half_day else days) / 2
        return total

    def absent_days(self, start=None, end=None):
        """Days the attendance register shows the person away without leave, a half day as a half."""
        from .attendance import absent_days

        return absent_days(self.employee, start or self.run.period_start, end or self.run.period_end)

    def paid_days(self, start=None, end=None):
        """Working days employed in the period, or from `start` to `end`, less unpaid leave and absences."""
        earned = (self.days_employed(start, end) - self.unpaid_leave_days(start, end) - self.absent_days(start, end)
                  - self.half_paid_days(start, end))
        return max(earned, Decimal("0"))

    def paid_proportion(self):
        """
        The fraction of a full period's pay this person has earned.

        Days employed, less unpaid leave and absences, over the days the
        period holds. A day-rated worker is paid on the register alone,
        so an unmarked working day of theirs stops the run rather than
        passing as present.
        """
        from .attendance import unmarked_days

        full = self.period_working_days()
        if full <= 0:
            return Decimal("0")
        if self.employee.paid_by_attendance:
            missing = unmarked_days(self.employee, self.run.period_start, self.run.period_end)
            if missing:
                raise ValidationError(
                    f"{self.employee} is paid by attendance and "
                    f"{'1 working day in this period is' if len(missing) == 1 else f'{len(missing)} working days in this period are'}"
                    f" not marked, the first {missing[0]:%d-%m-%Y}. Mark the register before the run."
                )
        earned = self.paid_days()
        if earned <= 0:
            return Decimal("0")
        return min(earned / full, Decimal("1"))

    @transaction.atomic
    def calculate(self, hours=None):
        """
        Build this slip's lines from the compensation in force.

        Hours handed in are kept with the slip, to the hundredth as a
        timesheet keeps them, and the slip is worked out from what is
        kept: posting works it out again from the same figure.
        """
        self.lines.all().delete()
        self.hours = None if hours is None else Decimal(hours).quantize(Decimal("0.01"))
        for line in self.work_out(self.hours):
            line.save()
        # The months of arrears this slip pays (O720): its own, until its run is voided or it is worked out again.
        from .arrears import ArrearsMonth

        ArrearsMonth.objects.filter(paid_on=self).exclude(pk__in=self._arrears).update(paid_on=None)
        ArrearsMonth.objects.filter(pk__in=self._arrears).update(paid_on=self)
        # Kept as worked out, with the lines: a working pattern or holiday
        # region edited after the run restated a posted month's days on its
        # ESI and ECR files (O5). The register's days move the lines too, so
        # check_current refuses a post they have moved under.
        away = self.unpaid_leave_days() + self.absent_days()
        self.kept_paid_days, self.kept_ncp_days = self.days_employed() - away, away
        self.kept_esi_days = self.days_paid_for(away)
        super().save(update_fields=["hours", "kept_paid_days", "kept_ncp_days", "kept_esi_days", "kept_coverage",
                                    "recoverable", "recoverable_component", "updated_at"])
        return list(self.lines.all())

    def days_paid_for(self, away):
        """
        The days wages were paid for (O460), `away` the unpaid working days. ESIC counts the days paid, and a
        month's salary pays its weekly offs and holidays: Raju, paid his whole October, was filed with the 22
        days he was rostered, where his October was 31 days paid. A day-rated worker is paid the days worked.
        """
        if self.employee.paid_by_attendance:
            return self.days_employed() - away
        start = max(self.run.period_start, self.employee.hire_date)
        end = self.run.period_end
        if self.employee.termination_date:
            end = min(end, self.employee.termination_date)
        if end < start:
            return Decimal("0")
        return max(Decimal((end - start).days + 1) - away, Decimal("0"))

    def esi_days(self):
        """The days the ESI return files for this slip: as worked out, or for a slip from before they were kept, now."""
        if self.kept_esi_days is not None:
            return self.kept_esi_days
        return self.days_paid_for(self.kept_days()[1])

    def kept_days(self):
        """(paid days, NCP days): as worked out, or for a slip from before they were kept, read now."""
        if self.kept_paid_days is not None and self.kept_ncp_days is not None:
            return self.kept_paid_days, self.kept_ncp_days
        away = self.unpaid_leave_days() + self.absent_days()
        return self.days_employed() - away, away

    def check_current(self):
        """
        Refuse when the slip is not what working it out now would give.

        Calculating and posting are apart so a payroll can be checked, and
        everything it read could move in between. Unpaid leave approved
        after June was calculated was posted unseen at 4,400.00 instead
        of 3,400.00; a rate edited from 5,000 to 5,100 was posted at 5,000
        and the row then held as paid on at 5,100. Two fortnights
        calculated before either posted each paid September's piece work
        from nothing, 1,250.00 for 850.00. Asked by post() with the
        person held, so nothing it reads moves until the entry is made.
        """
        kept = (self.recoverable, self.recoverable_component_id)
        now, then = self.work_out(self.hours), list(self.lines.select_related("component"))
        if Counter(map(_as_worked_out, now)) == Counter(map(_as_worked_out, then)) \
                and (self.recoverable, self.recoverable_component_id) == kept:
            return
        before, after = _by_component(then), _by_component(now)
        moved = [component for component in sorted(set(before) | set(after), key=lambda c: (c.sequence, c.code))
                 if before.get(component) != after.get(component)]
        what = (f"{moved[0].name} was worked out at {before.get(moved[0], Decimal('0.00'))} and comes to "
                f"{after.get(moved[0], Decimal('0.00'))} now" if moved else "its lines are not made up as they were")
        raise ValidationError(
            f"{self.employee}'s pay has changed since this run was calculated: {what}. "
            "Calculate the run again, and check it, before posting it."
        )

    def work_out(self, hours=None):
        """
        The lines this slip comes to from what is in force now, unsaved.

        Components are worked out in sequence order, so a percentage
        component can only ever be taken of what has already been
        computed. A percentage of a gross that later grows is a number
        that was right when it was calculated and wrong when it was
        posted.

        A rate changed inside the period is two rows of one component,
        and each is paid for the part of the period it was in force: a
        rise on the 16th of a 22-day June paid both 4,400 and 5,500 in
        full, 9,900.00 where 4,950.00 was owed. Each is a line of its own,
        at its own rate.
        """
        proportion = self.paid_proportion()
        # The dated figures each component was worked out at, kept on its lines (kept_terms), and the
        # overtime hours each rate row paid for (its line's quantity).
        self._kept, self._hours, self._bonus_wages = {}, {}, {}
        self._arrears = []
        self.kept_coverage = None
        rows = EmployeeCompensation.objects.filter(
            employee=self.employee,
            component__is_active=True,
            effective_from__lte=self.run.period_end,
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=self.run.period_start)
        ).select_related("component").prefetch_related(
            # What each component is taken of, covered by and banded at,
            # read with the rows rather than asked once per component.
            "component__base_components", "component__coverage_components", "component__slabs",
        ).order_by("component__sequence", "component__code", "effective_from")

        running_taxable = Decimal("0")
        computed = {}
        lines = []
        for _component, group in groupby(rows, key=lambda row: row.component_id):
            group = list(group)
            component = group[0].component
            if component.basis == ComponentBasis.SALARY_TAX:
                continue  # Everyone's, worked out once every earning is (O716): below, not from a rate row.
            if component.basis == ComponentBasis.PER_UNIT:
                # Piece work is worked out once, at each day's own rate,
                # however many rows it has.
                amount, quantity, row, here, made_here = self.piece_work(component, split=True)
                owed = [(row, amount, quantity)]
                if amount < here:
                    # The period's own work is wages, and what is taken back for
                    # earlier runs is a deduction beside them, on every run:
                    # netted, the recovery came off their PF and ESI wages, which
                    # read what was earned in the period (O28 for a leaver, O213).
                    back = (amount - here, quantity - made_here)
                    if not self.is_final() and amount < 0:
                        # Outside a final run it comes off the period's piece
                        # work only, and the rest waits for the next run.
                        back = (-here, -made_here)
                    owed = [(row, here, made_here), (row, *back)]
            else:
                # Each rate is taken of the gross before the component, not
                # of what its own earlier rate added to it.
                before = running_taxable
                # Rounded once, for the component, not once a rate: 1,000 up to the rupee,
                # closed on 9 June and opened again on the 10th, paid 319 + 682 = 1,001. Each
                # line is what the running total rounds to less what the lines before it took.
                owed, unrounded, taken = [], Decimal("0"), Decimal("0")
                # A slab is a month's figure (professional tax, the welfare fund): what other posted runs of
                # the month took of it comes off, once, however many rates the component has (review RP5).
                rebate = self._month_before(component)[1] if self._a_months_figure(component) else 0
                for row in group:
                    unrounded += self._amount_for(row, proportion, before, hours, computed)
                    so_far = component.round(max(unrounded - rebate, Decimal("0")))
                    owed.append((row, so_far - taken, None))
                    taken = so_far
                self.__dict__.setdefault("_unrounded", {})[component.pk] = unrounded
            marked, label = component.statutory or "", component.name
            if component.statutory in PF_KINDS:
                # The ECR files EPS wages at the pension ceiling of the month (O222), and none from the
                # month after the member turns 58: the date of birth read is kept with it.
                kept = self._terms(component.pk)
                kept["eps_ceiling"] = read_figure(
                    "PF", FigureKind.EPS_WAGE_CEILING, self.run.period_end, self.employee.work_state)[1]
                if component.statutory == Statutory.PF:
                    # The month's administration charge and EDLI are the establishment's, worked on the month's
                    # wages as a run posts (pf_charges.py, O536); the figures are the month's, read here with the
                    # ceilings and kept, so a run is refused while one waits and a figure it used is not edited.
                    for figure in MONTH_CHARGE_FIGURES:
                        kept[figure] = read_figure("PF", figure, self.run.period_end, self.employee.work_state)[1]
                details = getattr(self.employee, "pay_details", None)
                born = details.date_of_birth if details is not None else None
                kept["born"] = born.isoformat() if born else None
                if component.statutory == Statutory.EPS:
                    if born is None:
                        raise ValidationError(
                            f"No date of birth on {self.employee}: {component.code} is the pension share, which "
                            "stops the month after 58, and this run cannot tell. Enter it in their pay details.")
                    if pension_stops(born, self.run.period_end):
                        # Past 58 the whole employer share is the provident fund's.
                        marked, label = Statutory.PF_EMPLOYER, f"{component.name}, to provident fund past 58"
            for row, amount, quantity in owed:
                amount, kind = component.round(amount), component.kind
                rate = self.__dict__.get("_rates", {}).get(row.pk, row.amount)
                if component.basis in OVERTIME_BASES and amount > 0:
                    # The hours the line paid, which the run compares with the register (hr4).
                    quantity = self._hours.get(row.pk)
                    if component.basis == ComponentBasis.OVERTIME_ORDINARY:
                        rate = (amount / quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                if amount < 0 and component.basis == ComponentBasis.PER_UNIT:
                    # A roll voided after it was paid is taken back from the
                    # wages it was charged to, within the deduction cap
                    # (_within_the_deduction_cap); what the cap leaves waits
                    # for the next run, and somebody leaving has none.
                    amount, quantity, kind = -amount, -quantity, ComponentKind.DEDUCTION
                if amount <= 0:
                    continue
                if kind == component.kind:
                    computed[component.pk] = computed.get(component.pk, Decimal("0")) + amount
                lines.append(PayslipLine(
                    payslip=self,
                    component=component,
                    kind=kind,
                    description=label if kind == component.kind else f"{component.name}, taken back",
                    # Frozen: the rate, the basis and the account as they stood
                    # when this slip was worked out. All three can change, and
                    # a payslip that restates itself afterwards cannot be
                    # reconciled to the entry that paid it.
                    rate=rate,
                    basis=component.basis,
                    is_taxable=component.is_taxable,
                    income_tax=component.income_tax,
                    amount=amount,
                    quantity=quantity,
                    base_ceiling=self._ceiling(component),
                    kept_statutory=marked,
                    kept_base=sorted(other.pk for other in component.base_components.all()),
                    kept_terms=self._kept.get(component.pk) or None,
                ))
                if kind == ComponentKind.EARNING and component.is_taxable:
                    running_taxable += amount
            if component.basis == ComponentBasis.FIXED and component.kind == ComponentKind.EARNING:
                # A back-dated revision's months, each a line of the component (O720): wages of the month they
                # are paid in, so what is taken of the component is taken of them too.
                from .arrears import arrears_owed

                for month in arrears_owed(self, component):
                    self._arrears.append(month.pk)
                    computed[component.pk] = computed.get(component.pk, Decimal("0")) + month.arrears
                    lines.append(PayslipLine(
                        payslip=self, component=component, kind=component.kind,
                        description=f"{component.name}, arrears {month.period_start:%b %Y}",
                        rate=month.revision.amount, basis=component.basis, is_taxable=component.is_taxable,
                        income_tax=component.income_tax, amount=month.arrears, quantity=None,
                        base_ceiling=self._ceiling(component), kept_statutory=marked,
                        kept_base=sorted(other.pk for other in component.base_components.all()),
                        kept_terms=self._kept.get(component.pk) or None,
                    ))
                    if component.is_taxable:
                        running_taxable += month.arrears
        lines += self._salary_tax(lines)
        lines = self._employer_share_total_first(lines)
        self.recoverable, self.recoverable_component = Decimal("0"), None
        lines = self._within_the_deduction_cap(lines)
        lines += self._advance_recoveries(lines)
        earned = sum((line.amount for line in lines if line.kind == ComponentKind.EARNING), Decimal("0.00"))
        deducted = sum((line.amount for line in lines if line.kind == ComponentKind.DEDUCTION), Decimal("0.00"))
        if deducted > earned:
            # Refused, not capped. Below nothing, the slip posted a debit to net
            # pay payable that no payment out can clear; capped, what was not
            # deducted would be dropped with nothing to carry it to a next run.
            # A pay below nothing is a debt, which a payslip has no meaning for.
            raise ValidationError(
                f"{self.employee} would be paid below nothing: {deducted} deducted against {earned} "
                f"earned for {self.run.period_start}..{self.run.period_end}. Change what is deducted "
                "from them for this period, or leave them off this run."
            )
        return lines

    def _salary_tax(self, lines):
        """
        The line of income tax this slip deducts (O716; salary_tax.py says how), or none: once every earning line
        is worked out, for everybody whenever a salary tax component is active, at the confirmed schedule of the
        regime the person chose for the year. What it was worked from is kept on the line, so a posted month is
        read as it was worked, and a later month counts what posted months deducted.
        """
        from .salary_tax import EmployeeTaxYear, Regime, months_left_after, schedule_for, tax_year_start

        component = PayComponent.objects.filter(basis=ComponentBasis.SALARY_TAX, is_active=True).first()
        if component is None:
            return []
        end = self.run.period_end
        year, month = tax_year_start(end), end.replace(day=1)
        declared = EmployeeTaxYear.objects.filter(employee=self.employee, year_start=year).first()
        regime = declared.regime if declared else Regime.NEW
        schedule = schedule_for(regime, end)
        # What posted runs of the year paid and deducted, this slip's own run left out: before this month, and
        # earlier runs of it (a fortnight's), whose tax this month's share is topped up from.
        posted = PayslipLine.objects.filter(
            payslip__employee=self.employee, payslip__run__status=PayRunStatus.POSTED,
            payslip__run__period_end__gte=year, payslip__run__period_end__lte=end).exclude(payslip__run=self.run)

        before = list(posted.filter(payslip__run__period_end__lt=month).select_related("component"))
        earlier = list(posted.filter(payslip__run__period_end__gte=month).select_related("component"))
        deducted_before = sum((line.amount for line in before if line.kept_statutory == Statutory.TDS),
                              Decimal("0"))
        deducted_earlier = sum((line.amount for line in earlier if line.kept_statutory == Statutory.TDS),
                               Decimal("0"))
        left = 0 if self.is_final() else months_left_after(end)
        # Each month left at the salary standing on its first day: a rise entered ahead is known (O716). A fixed
        # amount is a pay period's, so a month's is it times this run's month over its period, as ESI coverage
        # scales it (_monthly_rate): 1 for a month's run, about 2 for a fortnight's.
        firsts = [(end.replace(day=1) + datetime.timedelta(days=32 * n)).replace(day=1) for n in range(1, left + 1)]
        following = (month + datetime.timedelta(days=32)).replace(day=1)
        scale = Decimal((following - month).days) / Decimal((self.run.period_end - self.run.period_start).days + 1)
        regular = sum((self._regular_salary(first) for first in firsts), Decimal("0")) * scale
        outside = (declared.previous_salary + declared.brought_salary) if declared else Decimal("0")
        outside_tax = (declared.previous_tax + declared.brought_tax) if declared else Decimal("0")
        deductions = declared.deductions if declared and regime == Regime.OLD else Decimal("0")
        paid = income_tax_earnings(before) + outside
        this_month = income_tax_earnings(earlier) + income_tax_earnings(lines)
        income = paid + this_month + regular - schedule.standard_deduction - deductions
        details = getattr(self.employee, "pay_details", None)
        without_pan = not (details is not None and details.pan)
        year_tax = schedule.tax_on(income, without_pan=without_pan)
        due = max(Decimal("0"), year_tax - deducted_before - outside_tax)
        share = (due / (left + 1)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        amount = component.round(max(Decimal("0"), share - deducted_earlier))
        if amount <= 0:
            return []
        # A flat list in WORKED's order: kept terms are compared as tuples (_as_worked_out).
        worked = [regime, f"{paid:.2f}", f"{this_month:.2f}", f"{regular:.2f}", left, f"{max(income, 0):.2f}",
                  f"{year_tax:.2f}", f"{deducted_before + outside_tax:.2f}", f"{deducted_earlier:.2f}", without_pan]
        return [PayslipLine(
            payslip=self, component=component, kind=ComponentKind.DEDUCTION, description=component.name,
            rate=amount, basis=component.basis, is_taxable=component.is_taxable, income_tax=False, amount=amount,
            quantity=None,
            base_ceiling=None, kept_statutory=Statutory.TDS, kept_base=[],
            kept_terms={"salary_tax": schedule.term(), "worked": worked})]

    def _regular_salary(self, day):
        """
        A month's regular salary for income tax as it stands on `day`, a month left in the tax year (O716): each
        fixed earning in force that day at its month's rate, and each percentage earning of those. Piece work and
        overtime are not projected: they are counted as they are paid.
        """
        rows = EmployeeCompensation.objects.filter(
            employee=self.employee, component__is_active=True, component__kind=ComponentKind.EARNING,
            component__income_tax=True, effective_from__lte=day).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=day)).select_related("component").prefetch_related(
            "component__base_components").order_by("component__sequence", "component__code", "-effective_from")
        fixed, total = {}, Decimal("0")
        for row in rows:
            component = row.component
            if component.pk in fixed:
                continue  # The latest rate standing at the period's end.
            if component.basis == ComponentBasis.FIXED:
                fixed[component.pk] = row.amount
            elif component.basis == ComponentBasis.PERCENT_OF_GROSS:
                named = [base.pk for base in component.base_components.all()]
                base = sum((amount for pk, amount in fixed.items() if not named or pk in named), Decimal("0"))
                fixed[component.pk] = base * row.amount / Decimal("100")
            else:
                continue
            total += fixed[component.pk]
        return total

    def _span(self, row):
        """The first and last day of this period that `row`'s rate was in force on."""
        start = max(self.run.period_start, row.effective_from)
        end = self.run.period_end if row.effective_to is None else min(self.run.period_end, row.effective_to)
        return start, end

    def _part(self, amount, start, end):
        """
        `amount`, a whole period's worth, for the days from `start` to
        `end`: in proportion to the working days employed, the day basis
        joiners and leavers are paid on. Multiplied before it is divided.
        """
        employed = self.days_employed()
        return amount * self.days_employed(start, end) / employed if employed > 0 else Decimal("0")

    def piece_work(self, component, split=False):
        """
        (amount, quantity, rate row) owed for piece work on this run.

        Paid by difference: everything the person has made up to the end
        of the period, each day at the rate in force that day, less what
        posted runs have already paid them for it. So a roll voided after
        payday is taken back from the next run, and one entered late is
        paid in it, and nothing needs remembering which run paid which
        roll. What is taken back is a deduction beside the period's own
        earning, within the deduction cap, and what the cap leaves waits
        for the next run; on the slip of somebody leaving, which has no
        next, it is owed back (work_out()).

        Output on a day no rate covers was not piece work, and is not
        paid. Runs are worked in order: once a later period has paid
        piece work, an earlier one cannot be calculated behind it.
        """
        label, counter = PIECE_MEASURES.get(component.measure, (None, None))
        if counter is None:
            raise ValidationError(f"Nothing counts {component.measure} for {component.code}.")
        paid_lines = PayslipLine.objects.filter(
            component=component, payslip__employee=self.employee,
            payslip__run__status=PayRunStatus.POSTED,
        ).exclude(payslip__run=self.run)
        later = paid_lines.filter(payslip__run__period_end__gt=self.run.period_end).first()
        if later is not None:
            raise ValidationError(
                f"{later.payslip.run} has already paid {self.employee} {component.code} "
                f"for a later period. Piece work is paid in order; void that run first."
            )
        rates = list(EmployeeCompensation.objects.filter(
            employee=self.employee, component=component,
        ).order_by("effective_from"))
        earned, made, here, made_here = Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0")
        for day, quantity in counter(self.employee, self.run.period_end):
            row = next((rate for rate in rates if rate.covers(day)), None)
            if row is not None:
                earned += quantity * row.amount
                made += quantity
                if day >= self.run.period_start:
                    here += quantity * row.amount
                    made_here += quantity
        # What a final run took back counts against what was paid.
        paid_amount, paid_quantity = Decimal("0"), Decimal("0")
        for kind, amount, quantity in paid_lines.values_list("kind", "amount", "quantity"):
            sign = -1 if kind == ComponentKind.DEDUCTION else 1
            paid_amount += sign * amount
            paid_quantity += sign * (quantity or Decimal("0"))
        # And what a final run left owed as a receivable was taken back too.
        paid_amount -= Payslip.objects.filter(
            employee=self.employee, run__status=PayRunStatus.POSTED, recoverable_component=component,
        ).exclude(run=self.run).aggregate(total=Sum("recoverable"))["total"] or Decimal("0")
        in_force = next((rate for rate in reversed(rates)
                         if rate.effective_from <= self.run.period_end), rates[-1])
        if split:
            return (round_money(earned) - paid_amount, made - paid_quantity, in_force,
                    round_money(here), made_here)
        return round_money(earned) - paid_amount, made - paid_quantity, in_force

    def _within_the_deduction_cap(self, lines):
        """
        A wage payment takes back no more than the legal limit on what it
        may lose: deductions together at most DEDUCTION_CAP of the wages,
        the same limit advances are recovered within. What the cap leaves
        waits for the next run, which pays by difference (piece_work()); a
        leaver has no next run, so on a final slip it is owed by the former
        employee (`recoverable`), posted as a receivable (O28, O213).
        """
        earned = sum((line.amount for line in lines if line.kind == ComponentKind.EARNING), Decimal("0"))
        taken = [line for line in lines
                 if line.kind == ComponentKind.DEDUCTION and line.component.kind == ComponentKind.EARNING]
        others = sum((line.amount for line in lines
                      if line.kind == ComponentKind.DEDUCTION and line not in taken), Decimal("0"))
        # Down, never up: a legal ceiling is not passed by a paisa (166.665 is 166.66).
        allowed = max((earned * DEDUCTION_CAP).quantize(Decimal("0.01"), rounding=ROUND_DOWN) - others,
                      Decimal("0"))
        kept = []
        for line in lines:
            if line in taken:
                take = min(line.amount, allowed)
                allowed -= take
                if take < line.amount and self.is_final():
                    self.recoverable += line.amount - take
                    self.recoverable_component = line.component
                line.amount = take
                if not take:
                    continue
            kept.append(line)
        return kept

    def _advance_recoveries(self, lines):
        """
        A deduction line for each advance or loan this slip recovers from
        (advances.py): the instalment, or what is left if less, and on a
        final slip all that is left; never past the deduction cap, the
        rest waiting for the next run, or on a final slip staying owed on
        the advance, a receivable already (O28).
        """
        from .advances import advances_to_recover

        advances = advances_to_recover(self)
        if not advances:
            return []
        earned = sum((line.amount for line in lines if line.kind == ComponentKind.EARNING), Decimal("0"))
        deducted = sum((line.amount for line in lines if line.kind == ComponentKind.DEDUCTION), Decimal("0"))
        room = max((earned * DEDUCTION_CAP).quantize(Decimal("0.01"), rounding=ROUND_DOWN) - deducted, Decimal("0"))
        found = []
        for advance in advances:
            left = advance.balance()
            # An instalment is a month's (decided 15 October, review A7): what other posted runs of the month
            # took of it comes off; a final slip takes all that is left, within the cap.
            month_taken = advance.taken_in_month(self.run)
            take = min(left if self.is_final() else min(max(advance.instalment - month_taken, 0), left), room)
            if take <= 0:
                continue
            room -= take
            found.append(PayslipLine(
                payslip=self, component=advance.component, kind=ComponentKind.DEDUCTION,
                description=f"{advance.component.name}: {advance.get_kind_display().lower()} of {advance.amount}",
                rate=advance.instalment, basis=advance.component.basis, is_taxable=advance.component.is_taxable,
                amount=take, kept_statutory="", kept_base=[], advance=advance,
                kept_terms={"month_before": ["0.00", f"{month_taken:.2f}"]} if month_taken else None,
            ))
        return found

    def _employer_share_total_first(self, lines):
        """
        O237: where the pension is a component of its own, the employer's provident fund share is the
        employer's whole contribution, worked out first and rounded once, less the pension. 3.67% and 8.33%
        of 15,000 rounded apart came to 551 + 1,250 = 1,801 for the 12%, which is 1,800; now 550 + 1,250.
        The total is kept on the line (employer_total).
        """
        unrounded = self.__dict__.get("_unrounded", {})
        employer = [line for line in lines if line.component.statutory == Statutory.PF_EMPLOYER
                    and line.kind == ComponentKind.EMPLOYER_COST]
        pension = [line for line in lines if line.component.statutory == Statutory.EPS
                   and line.kind == ComponentKind.EMPLOYER_COST]
        if len(employer) != 1 or len(pension) != 1 or not {
                employer[0].component_id, pension[0].component_id} <= set(unrounded):
            return lines
        # Of the month, as each share is (O301): the month's total rounded once, less what the month's other
        # runs took of both shares. Taken of this run's total alone, the second fortnight of 8,000 booked PF-ER
        # 1,216 where 256 is right: 2,760 for the month's 1,800.
        before = sum((self._month_before(line.component)[1] for line in (employer[0], pension[0])
                      if self._a_months_figure(line.component)), Decimal("0"))
        total = employer[0].component.round(
            unrounded[employer[0].component_id] + unrounded[pension[0].component_id]) - before
        employer[0].amount = total - pension[0].amount
        employer[0].kept_terms = {**(employer[0].kept_terms or {}), "employer_total": f"{total:.2f}"}
        return [line for line in lines if line.amount > 0]

    def _month_before(self, component):
        """
        (base, taken): what this person's other posted runs whose period ends in this run's month paid
        `component`'s base on, and what they took of it. A slab (professional tax per month, the welfare fund
        per its months) is owed once a period on the period's wages, however many runs pay them (decided 15
        October, review RP5): two fortnights of June took the welfare fund twice, 6 and 30 for 3 and 15. Kept
        on the line as month_before, so its register and its void read what it was worked out from. A run of
        the month voided is not counted: the month is owed again, and the next run of it takes it.
        """
        cache = self.__dict__.setdefault("_month", {})
        if component.pk not in cache:
            first = self.run.period_end.replace(day=1)
            following = (first + datetime.timedelta(days=32)).replace(day=1)
            slips = Payslip.objects.filter(
                employee=self.employee, run__status=PayRunStatus.POSTED, run__period_end__gte=first,
                run__period_end__lt=following).exclude(run=self.run).prefetch_related("lines")
            named = {other.pk for other in component.base_components.all()}
            base = taken = Decimal("0")
            for slip in slips:
                for line in slip.lines.all():
                    if line.component_id == component.pk and line.kind == component.kind:
                        taken += line.amount
                    elif line.kind == ComponentKind.EARNING and (
                            line.component_id in named if named else line.is_taxable):
                        base += line.amount
            cache[component.pk] = (base, taken)
        return cache[component.pk]

    def _a_months_figure(self, component):
        """Whether `component` is owed once a month whatever number of runs pay it: a slab, or a share capped at
        a wage ceiling (O301)."""
        return component.basis == ComponentBasis.SLAB or (
            component.basis == ComponentBasis.PERCENT_OF_GROSS
            and (component.ceiling_figure or component.base_ceiling is not None))

    def _terms(self, component_id):
        """What the dated figures `component_id` is worked out at on this slip: kept on its lines."""
        return self.__dict__.setdefault("_kept", {}).setdefault(component_id, {})

    def _ceiling(self, component):
        """The cap on `component`'s base this period: its own, or the dated figure on the period's last day (O222)."""
        if not component.ceiling_figure:
            return component.base_ceiling
        if component.ceiling_figure == BONUS_CEILING:
            value, terms = bonus_ceiling(self.employee, self.run.period_end)
            kept = self._terms(component.pk)
            for name, term in terms.items():
                kept[name] = term
            return round_money(value)
        value, term = read_figure("PF", component.ceiling_figure, self.run.period_end, self.employee.work_state)
        self._terms(component.pk)[component.ceiling_figure] = term
        return round_money(value)

    def _overtime_at_ordinary_rate(self, row, start, end):
        """
        Overtime at the multiple (dated data, default 2) of the ordinary
        rate of wages, for the hours the register shows from `start` to
        `end`. The ordinary rate is made of the components marked as
        ordinary wages in force on the day the overtime was worked: a
        period's fixed figure over the working days the person's pattern
        gives the period, an hourly rate times their hours a day, and
        piece work at the daily average of what was earned on the days
        worked in the month before (the Factories Act, s.59(2)), or in this
        period if none were. A day's rate over their hours a day is the
        hour's. Totalled first, divided last, rounded once by the
        component.

        The rate is the agreed one, not what the period earned: a joiner on
        the 16th, or a month cut by unpaid leave, is paid less salary for
        it, and an hour of theirs is still worth the agreed figure over the
        period's working days (13,500 over October's 27 is 500 a day for
        all of them; what a joiner on the 16th earned, 7,000, over the 27
        would be 259). It is the same divisor proration pays salary by, so a
        day-rated worker's day of overtime matches a day of their wage. A
        rate changed inside the period is read on the day the overtime was
        worked.
        """
        from .attendance import paid_overtime

        # Less hours taken as time off (compoff.py, L35).
        worked = paid_overtime(self.employee, start, end)
        # The hours this row paid: those of days some ordinary wages of the person's were in force. A day with
        # none is paid nothing, and its hours are not the line's (the run says them, hr4).
        paid = self.__dict__.setdefault("_hours", {})
        paid[row.pk] = Decimal("0")
        if not worked:
            return Decimal("0")
        multiplier, term = read_figure("Overtime", FigureKind.OVERTIME_MULTIPLIER, self.run.period_end,
                                       self.employee.work_state)
        hours_a_day = self.employee.hours_a_day
        if not hours_a_day or hours_a_day <= 0:
            # A row from before Employee.save refused it (review RP7): said, not a bare division by nothing.
            raise ValidationError(f"{self.employee} has a working day of {hours_a_day} hours, and their overtime is "
                                  "paid at a day's rate over it. Set their hours a day, then calculate the run.")
        kept = self._terms(row.component_id)
        kept["overtime_multiplier"], kept["hours_a_day"] = term, f"{hours_a_day.normalize():f}"
        ordinary = list(EmployeeCompensation.objects.filter(
            employee=self.employee, component__is_ordinary_wages=True, component__is_active=True,
        ).select_related("component"))
        full, averages, wages = self.period_working_days(), {}, Decimal("0")
        for day, hours in worked:
            per_day = Decimal("0")
            for component_id in sorted({other.component_id for other in ordinary}):
                rates = [other for other in ordinary if other.component_id == component_id and other.covers(day)]
                if not rates:
                    continue
                rate = rates[0]
                if rate.component.basis == ComponentBasis.PER_UNIT:
                    if component_id not in averages:
                        averages[component_id] = self._piece_day_average(rate.component)
                    per_day += averages[component_id][0]
                elif rate.component.basis == ComponentBasis.PER_HOUR:
                    per_day += rate.amount * hours_a_day
                elif full > 0:
                    per_day += rate.amount / full
            if per_day > 0:
                paid[row.pk] += hours
            wages += hours * per_day
        if averages:
            kept["piece_days_of"] = ",".join(sorted({month for _a, month in averages.values()}))
        return wages * multiplier / hours_a_day

    def _piece_day_average(self, component):
        """(a day's piece earnings on average, the month it was read from) for overtime's ordinary rate."""
        _label, counter = PIECE_MEASURES[component.measure]
        rates = list(EmployeeCompensation.objects.filter(employee=self.employee, component=component))
        this_month = self.run.period_start.replace(day=1)
        before = this_month - datetime.timedelta(days=1)
        for first, last in ((before.replace(day=1), before), (self.run.period_start, self.run.period_end)):
            by_day = {}
            for day, quantity in counter(self.employee, last):
                rate = next((r for r in rates if r.covers(day)), None) if day >= first else None
                if rate is not None:
                    by_day[day] = by_day.get(day, Decimal("0")) + quantity * rate.amount
            if by_day:
                return sum(by_day.values(), Decimal("0")) / len(by_day), f"{first:%Y-%m}"
        return Decimal("0"), "none"

    def is_final(self):
        """Whether the person leaves inside this run's period, so no run of theirs comes after it."""
        left = self.employee.termination_date
        return left is not None and to_date(left) <= self.run.period_end

    def worked_hours(self, start=None, end=None):
        """
        Hours signed off for this person within the period, or from
        `start` to `end` inside it.

        Read from approved timesheets rather than handed in from outside.
        Hours that arrive as an argument came from a spreadsheet, and
        nothing in this system could then say where a number on a payslip
        came from.
        """
        from .timesheets import approved_hours

        return approved_hours(self.employee, start or self.run.period_start, end or self.run.period_end)

    def _sum_of(self, component, named, computed, running_taxable):
        """What `named` components came to on this slip; the taxable gross if none."""
        if not named:
            return running_taxable
        late = [other.code for other in named if other.sequence >= component.sequence]
        if late:
            # Equal counts as not before: which of two at one sequence is
            # worked out first is an accident of their codes.
            raise ValidationError(
                f"{component.code} is taken of {', '.join(late)}, which do not come before "
                f"it on the slip (sequence {component.sequence} or later); give them a lower sequence."
            )
        return sum((computed.get(other.pk, Decimal("0")) for other in named), Decimal("0"))

    def _block_start(self, months):
        """The first day of the contribution period this run falls in, counted from April."""
        end = self.run.period_end
        since_april = (end.month - 4) % 12
        start_offset = since_april - since_april % months
        year = end.year if end.month >= 4 else end.year - 1
        month = 4 + start_offset
        return datetime.date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)

    def _is_covered(self, component, computed, running_taxable):
        """
        Whether a component with a coverage ceiling applies to this
        person in this run. Decided by the first posted slip in the
        contribution period, when there is one: ESI covers somebody for
        the whole period they were covered at the start of, and a rise in
        July does not end it until October.
        """
        ceiling = self._coverage_ceiling(component)
        if ceiling is None:
            return True
        deciding = list(component.coverage_components.all()) or list(
            component.base_components.all())
        start = self._block_start(component.coverage_period_months)
        first = Payslip.objects.filter(
            employee=self.employee, run__status=PayRunStatus.POSTED,
            run__period_end__gte=start, run__period_end__lte=self.run.period_end,
        ).exclude(run=self.run).order_by("run__period_end").first()
        # The ceiling is on a month's wages (O301, decided), not a run's: two fortnights of 12,000 are a
        # month of 24,000. The deciding month is the first of the contribution period with a posted run;
        # its wages are every posted run of that month and, when this run is of that month, this one.
        month = (first.run.period_end if first is not None else self.run.period_end).replace(day=1)
        following = (month + datetime.timedelta(days=32)).replace(day=1)
        wanted = {other.pk for other in deciding}
        # A month paid in runs shorter than itself is decided from the monthly wage rate at its first run
        # (O358, decided), not from wages paid: those are not all known at the first run, and read from the
        # posted runs a void and redo changed the answer and the second run asked the first to be worked out again.
        month_runs = [slip.run for slip in Payslip.objects.filter(
            employee=self.employee, run__status=PayRunStatus.POSTED,
            run__period_end__gte=month, run__period_end__lt=following).exclude(run=self.run).select_related("run")]
        if month <= self.run.period_end < following:
            month_runs.append(self.run)
        opening = min(month_runs, key=lambda run: (run.period_start, run.pk or 0), default=None)
        # Somebody paid by the hour or the piece that month has no monthly rate to read: their fixed earnings
        # are 0 or part of it, and read as covered whatever they earned (O367, decided). Theirs is the month's
        # wages so far at each run, the same sum a whole-month run reads below.
        if opening is not None and (opening.period_start > month
                                    or opening.period_end < following - datetime.timedelta(days=1)) \
                and self._coverage_read_by(component, deciding, month, following) == MONTHLY_RATE:
            return self._monthly_rate(deciding, opening, month, following) <= ceiling
        # Wages are what was earned: a line of a deciding component taken back as a deduction (a roll voided
        # after payday) is not wages and does not add to them (O368), as this run's computed holds only earnings.
        lines = PayslipLine.objects.filter(
            payslip__employee=self.employee, payslip__run__status=PayRunStatus.POSTED,
            payslip__run__period_end__gte=month, payslip__run__period_end__lt=following,
            kind=ComponentKind.EARNING,
        ).exclude(payslip__run=self.run)
        wages = sum((line.amount for line in lines if (line.component_id in wanted if wanted else line.is_taxable)),
                    Decimal("0"))
        if month <= self.run.period_end < following:
            wages += self._sum_of(component, deciding, computed, running_taxable)
        return wages <= ceiling

    def _coverage_ceiling(self, component):
        """What a month's wages may be for `component` to apply: its own, or the dated ESI or bonus eligibility."""
        if component.statutory in ESI_RATES:
            engine, kind = "ESI", FigureKind.ESI_WAGE_CEILING
        elif component.ceiling_figure == BONUS_CEILING:
            engine, kind = "Bonus", FigureKind.BONUS_ELIGIBILITY
        else:
            return component.coverage_ceiling
        value, term = read_figure(engine, kind, self.run.period_end, self.employee.work_state)
        self._terms(component.pk)[kind.value] = term
        return value

    def _percent(self, row):
        """
        The percentage `row` is taken at on this slip: ESI's dated rate of the
        period's last day; a bonus rate typed for the person, refused outside
        the dated least and most; otherwise the rate typed. Kept on the line.
        """
        component, end, state = row.component, self.run.period_end, self.employee.work_state
        rate = row.amount
        if component.statutory in ESI_RATES:
            kind = ESI_RATES[component.statutory]
            rate, term = read_figure("ESI", kind, end, state)
            self._terms(component.pk)[kind.value] = term
        elif component.ceiling_figure == BONUS_CEILING:
            least, least_term = read_figure("Bonus", FigureKind.BONUS_MINIMUM_PERCENT, end, state)
            most, most_term = read_figure("Bonus", FigureKind.BONUS_MAXIMUM_PERCENT, end, state)
            if not least <= rate <= most:
                raise ValidationError(
                    f"{component.code} is paid to {self.employee} at {rate.normalize():f}%, and the law's bonus on "
                    f"{end:%d %b %Y} is from {least.normalize():f}% to {most.normalize():f}% of wages. Correct their "
                    "rate.")
            kept = self._terms(component.pk)
            kept[FigureKind.BONUS_MINIMUM_PERCENT.value], kept[FigureKind.BONUS_MAXIMUM_PERCENT.value] = \
                least_term, most_term
        self.__dict__.setdefault("_rates", {})[row.pk] = rate
        return rate

    def _coverage_read_by(self, component, deciding, month, following):
        """
        How the month is read against `component`'s ceiling, by its monthly rate or by its wages so far, kept
        on this slip (kept_coverage). A fact of the month decided once (O451): a posted run of the month that
        kept it decides it for the runs after it. Asked of the compensation each time, a piece rate entered
        after the month's first run posted read the second run by wages so far while the first had been read
        by rate. A month with no posted run that kept it (one posted before it was kept) asks the compensation.
        """
        key = str(component.pk)
        slips = Payslip.objects.filter(
            employee=self.employee, run__status=PayRunStatus.POSTED, kept_coverage__has_key=key,
            run__period_end__gte=month, run__period_end__lt=following,
        ).exclude(run=self.run).order_by("run__period_start", "run__pk")
        first = slips.only("kept_coverage").first()
        if first is not None:
            read = first.kept_coverage[key]
        else:
            read = WAGES_SO_FAR if self._paid_by_rate(deciding, month, following) else MONTHLY_RATE
        self.kept_coverage = {**(self.kept_coverage or {}), key: read}
        return read

    def _paid_by_rate(self, deciding, month, following):
        """
        Whether this person has an hourly or piece rate among the deciding earnings (every taxable earning when
        none is named) in force on any day of the month from `month` to `following`, so that the month's
        coverage is read from wages so far and not from a monthly rate (O367).
        """
        last = following - datetime.timedelta(days=1)
        rows = EmployeeCompensation.objects.filter(
            employee=self.employee, component__kind=ComponentKind.EARNING,
            component__basis__in=(ComponentBasis.PER_HOUR, ComponentBasis.PER_UNIT),
            effective_from__lte=last).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=month))
        rows = rows.filter(component__in=deciding) if deciding else rows.filter(component__is_taxable=True)
        return rows.exists()

    def _monthly_rate(self, deciding, opening, month, following):
        """
        The month's wage rate at `opening`, the month's first run (O358): the fixed period amounts of the
        deciding components (every taxable fixed earning when none is named) in force on its first day employed,
        times the days of the month over the days of that run's period. Fortnights of 8,000 in June: 16,000.
        """
        on = max(to_date(opening.period_start), to_date(self.employee.hire_date))
        rows = EmployeeCompensation.objects.filter(
            employee=self.employee, component__basis=ComponentBasis.FIXED, component__kind=ComponentKind.EARNING,
            effective_from__lte=on).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=on))
        rows = rows.filter(component__in=deciding) if deciding else rows.filter(component__is_taxable=True)
        rate = sum((row.amount for row in rows), Decimal("0"))
        days = (to_date(opening.period_end) - to_date(opening.period_start)).days + 1
        return rate * Decimal((following - month).days) / Decimal(days)

    def _amount_for(self, row, proportion, running_taxable, hours, computed=None):
        """
        What `row` pays on this slip: the whole period's worth when its rate
        was in force for all of the period, and otherwise the part it was in
        force for. What is dated is read for those days: hours on a
        timesheet, overtime in the register. A salary is paid for the days
        paid under the rate, as a joiner's is; anything else is the period's
        figure at this rate in proportion to the working days employed
        under it.
        """
        component = row.component
        start, end = self._span(row)
        whole = (start, end) == (self.run.period_start, self.run.period_end)
        if component.basis in (ComponentBasis.PERCENT_OF_GROSS, ComponentBasis.SLAB):
            computed = computed or {}
            if not self._is_covered(component, computed, running_taxable):
                return Decimal("0")
            base = self._sum_of(component, list(component.base_components.all()),
                                computed, running_taxable)
            ceiling = self._ceiling(component)
            earlier_base = Decimal("0")
            if ceiling is not None:
                if component.basis == ComponentBasis.PERCENT_OF_GROSS:
                    # A wage ceiling is a month's (O301, decided): the month's base is this run's and what other
                    # posted runs of the month paid on, capped once, and what they took comes off in calculate,
                    # as a slab's does. Two fortnights of June at 8,000 took PF on 8,000 each, 1,920, where 12%
                    # of the month's 15,000 is 1,800. Taken off what was taken, not off the room left, so a run
                    # of the month voided and worked out again still comes to the month's figure.
                    earlier_base, earlier_taken = self._month_before(component)
                    if earlier_base or earlier_taken:
                        self._terms(component.pk)["month_before"] = [f"{earlier_base:.2f}", f"{earlier_taken:.2f}"]
                    base += earlier_base
                base = min(base, ceiling)
            if component.ceiling_figure == BONUS_CEILING:
                # The wages this run counted for the bonus, kept on the line (bonus.py): the month's wages up
                # to the ceiling less what its earlier runs counted, for the days this rate stood. The year's
                # statement adds these up; worked back from a rounded accrual, 6,543.21 read 6,543.22.
                here = base - min(earlier_base, ceiling)
                here = here if whole else self._part(here, start, end)
                wages = self.__dict__.setdefault("_bonus_wages", {})
                wages[component.pk] = wages.get(component.pk, Decimal("0")) + here
                self._terms(component.pk)["bonus_wages"] = f"{round_money(wages[component.pk]):.2f}"
            if component.basis == ComponentBasis.SLAB:
                # The band of the month's wages: this run's base and what other posted runs of the month paid on.
                earlier_base, earlier_taken = self._month_before(component)
                if earlier_base or earlier_taken:
                    self._terms(component.pk)["month_before"] = [f"{earlier_base:.2f}", f"{earlier_taken:.2f}"]
                amount, term = component.slab_on(base + earlier_base, self.run.period_end, self.employee.work_state,
                                                 self.employee)
                if term is not None:
                    self._terms(component.pk)["slab"] = term
            else:
                amount = base * self._percent(row) / Decimal("100")
            return amount if whole else self._part(amount, start, end)
        if component.basis == ComponentBasis.OVERTIME_ORDINARY:
            return self._overtime_at_ordinary_rate(row, start, end)
        if component.basis == ComponentBasis.PER_OVERTIME_HOUR:
            from .attendance import overtime_hours

            # The hours this row paid, its line's quantity (hr4).
            worked = overtime_hours(self.employee, start, end)
            self.__dict__.setdefault("_hours", {})[row.pk] = worked
            return worked * row.amount
        if component.basis == ComponentBasis.PER_HOUR:
            worked = Decimal(hours) if hours is not None else self.worked_hours()
            if not worked:
                raise ValidationError(
                    f"{component.code} is paid by the hour and {self.employee} has no "
                    "approved hours in this period. Approve their timesheet, or pass "
                    "the hours in explicitly."
                )
            if whole:
                return worked * row.amount
            if hours is not None:
                # Handed in for the period, with no days to them.
                return self._part(worked * row.amount, start, end)
            return self.worked_hours(start, end) * row.amount
        if component.reduces_for_unpaid_leave:
            if whole:
                return row.amount * proportion
            full = self.period_working_days()
            return row.amount * self.paid_days(start, end) / full if full > 0 else Decimal("0")
        if proportion <= 0:
            # Somebody who was employed for none of this period is owed
            # nothing, whatever the component says it pays regardless.
            return Decimal("0")
        return row.amount if whole else self._part(row.amount, start, end)

    def pay(self, payment):
        """
        Settle this slip's net against a payment, clearing the control
        account.

        Net pay payable exists to be emptied. A payroll that posts the
        liability and never clears it leaves a balance that grows by a
        month's wages every month and that nobody can explain.
        """
        with transaction.atomic():
            # The money first, then the slip (rereview 5): the order hold_the_money_first gives
            # mark_paid and return_transfer, and the order Payment.void takes them in.
            lock_rows(payment)
            lock_rows(self, refresh=False)
            self.refresh_from_db(fields=["payment"])
            if not self.run.posted:
                raise ValidationError("A pay run must be posted before it can be paid.")
            if self.is_paid():
                raise ValidationError(f"{self.employee} has already been paid for this run.")
            if payment.is_voided():
                raise ValidationError("That payment has been voided; it settles nothing.")
            # Each of these used to mark the slip paid while net pay payable
            # went on saying the wages were owed: the slip and the control
            # account have to be asked the same question.
            if not payment.posted:
                raise ValidationError("That payment has not been posted; nothing has left the bank.")
            if payment.direction != PaymentDirection.DISBURSEMENT:
                raise ValidationError("Wages are settled by money paid out, not money received.")
            if payment.counterpart_account_id != _net_pay_account().pk:
                raise ValidationError(
                    f"That payment was booked against {payment.counterpart_account}, not net pay "
                    "payable, so it does not clear what this slip owes."
                )
            if payment.party_id != self.employee.party_id:
                raise ValidationError(
                    f"That payment was made to {payment.party}, not {self.employee}."
                )
            base = Company.get().base_currency_id
            if payment.currency_id not in (None, base):
                raise ValidationError("Net pay is owed in the base currency; pay it in that currency.")
            other = what_the_payment_settles(payment, besides=self)
            if other is not None:
                raise ValidationError(f"That payment already settles {other}.")
            expected = self.net()
            if round_money(payment.amount) != expected:
                raise ValidationError(
                    f"This payment is {payment.amount} and {self.employee}'s net pay is "
                    f"{expected}. Pay the net, or split the payment."
                )
            self.payment = payment
            super().save(update_fields=["payment", "updated_at"])
            return self


def what_the_payment_settles(payment, besides=None):
    """
    Anything other than `besides` that `payment` already settles, or None: one check for every path that pays
    pay with a payment (a slip, a salary file, a full and final settlement). Each asked only its own kind, so one
    payment of 20,000 settled a leaver's last slip and their settlement both, and net pay payable still owed
    20,000 while the two read paid (review of L34).
    """
    from apps.accounting.settlement import allocations_of

    from .advances import SalaryAdvance
    from .bank_file import SalaryTransferFile
    from .gratuity import GratuityPayout
    from .settlement import FullAndFinalSettlement

    for model, field in ((Payslip, "payment"), (SalaryTransferFile, "payment"),
                         (FullAndFinalSettlement, "payment"), (GratuityPayout, "payment"),
                         (SalaryAdvance, "payment")):
        found = model.objects.filter(**{field: payment})
        if isinstance(besides, model) and besides.pk:
            found = found.exclude(pk=besides.pk)
        if isinstance(besides, SalaryTransferFile) and model is Payslip:
            found = found.exclude(pk__in=besides.rows.values("payslip_id"))
        first = found.order_by("pk").first()
        if first is not None:
            return first
    allocated = allocations_of(payment)
    return allocated[0] if allocated else None


def hold_the_money_first(payment, document, *state):
    """
    The payment, then the pay it settles, and `state` of `document` read again under its lock
    (rereview 5 and 6). Payment.void holds the payment, and its follow-up the bank file or the slip
    after it (bank_file.refuse_void_under_a_returned_transfer); a file marked paid, a transfer
    returned or a slip paid with that same payment held the file, the transfer or the slip first and
    waited on the payment, and PostgreSQL ended one of the two as a deadlock rather than a refusal
    in words. Every path that pays or returns pay therefore takes the money first, as an allocation
    does (apps/core/lock_order.py ranks the payment before the file, the transfer and the slip).
    """
    lock_rows(payment)
    lock_rows(document, refresh=False)
    if state:
        document.refresh_from_db(fields=list(state))


# What Payslip.is_paid() reads, for a list that asks it of every slip to prefetch with them.
SLIP_PAYMENT_READS = ("payment__journal_entry__reversed_by", "transfers__file",
                      "transfers__returned_by__journal_entry__reversed_by")


def posted_slip_over(employee, first, last=None, **narrower):
    """
    The earliest payslip of `employee` in a posted run whose period touches
    `first`..`last` (with no `last`, any day from `first` on), or None.

    What a posted run paid on is not changed under it, and the register,
    leave, timesheets and somebody's start and leaving dates each ask this
    before they change; asked here once, so a rule about what counts as paid
    on is one rule. `narrower` filters the slips further: a timesheet asks
    only of slips that paid by the hour.
    """
    slips = Payslip.objects.filter(employee=employee, run__status=PayRunStatus.POSTED,
                                   run__period_end__gte=first, **narrower)
    if last is not None:
        slips = slips.filter(run__period_start__lte=last)
    return slips.select_related("run").order_by("run__period_start").first()


class PayslipLine(AuditModel):
    payslip = models.ForeignKey(Payslip, on_delete=models.CASCADE, related_name="lines")
    component = models.ForeignKey(PayComponent, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=16, choices=ComponentKind.choices, editable=False)
    basis = models.CharField(max_length=16, choices=ComponentBasis.choices, editable=False)
    description = models.CharField(max_length=255)
    rate = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="What the component was set to when this slip was worked out. Kept "
                  "so the payslip can still be explained after the next rise.",
    )
    is_taxable = models.BooleanField(default=True, editable=False)
    income_tax = models.BooleanField(
        default=True, editable=False,
        help_text="Whether the component was salary for income tax when the slip was worked out (O716): a later "
                  "month's tax counts the posted months as they were paid.")
    base_ceiling = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="The wage ceiling the component capped its base at when the slip was worked "
                  "out: the ECR files the PF wages as they stood for the month (O6).",
    )
    kept_statutory = models.CharField(
        max_length=16, blank=True, editable=False,
        help_text="Which statutory contribution the component was marked as when the slip was "
                  "worked out (R7): re-marked later, a filed month's ECR named nobody.",
    )
    kept_base = models.JSONField(
        null=True, blank=True, editable=False,
        help_text="The components it was taken of, as listed then (R7): the files read the base "
                  "as it stood for the month.",
    )
    kept_terms = models.JSONField(
        null=True, blank=True, editable=False,
        help_text="The dated figures the law set that the line was worked out at, each [row, from, value]: "
                  "the wage ceilings, the slab schedule, the overtime multiple. The files and registers read "
                  "these, never today's table.",
    )
    advance = models.ForeignKey(
        "hr.SalaryAdvance", null=True, blank=True, on_delete=models.PROTECT, related_name="recoveries",
        editable=False, help_text="The advance or loan this deduction recovers.",
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    quantity = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True, editable=False,
        help_text="On piece work, the units this line pays for: what was made to "
                  "the end of the period less what earlier runs paid.",
    )
    posted_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="Where this line actually landed when the run posted, frozen so a "
                  "reversal gives it back to the same place.",
    )
    posted_liability_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="On a deduction or employer contribution, what it was owed into when "
                  "the run posted: what the liabilities report counts it against.",
    )

    class Meta:
        ordering = ["component__sequence", "component__code"]
        constraints = [
            # Which way a line faces is its kind, not its sign. A negative
            # earning would be a deduction charged to a wages account, and
            # it would post backwards.
            models.CheckConstraint(check=Q(amount__gt=0), name="payslip_line_amount_positive"),
        ]

    def __str__(self):
        return f"{self.description} {self.amount}"

    def resolve_account(self):
        """
        Which account this line charges.

        A department's cost centre beats the component's own account, so
        wages land against the team that incurred them rather than in one
        undivided payroll expense. Once posted, the frozen answer wins:
        moving a department to another cost centre must not restate the
        entries it has already produced.
        """
        if self.posted_account_id:
            return self.posted_account
        if self.advance_id:
            # Where the advance was given: its posted payment's account (review RP4), not the component's now.
            return self.advance.receivable_account
        if self.kind == ComponentKind.DEDUCTION and self.component.kind == ComponentKind.DEDUCTION:
            return self.component.liability_account
        # An earning, an employer cost, or an earning taken back (a final
        # run's piece work), which goes back to where the earning was charged.
        department = self.payslip.employee.department
        if department is not None and department.cost_centre_id:
            return department.cost_centre
        return self.component.expense_account


def _as_worked_out(line):
    """What a payslip line says about somebody's pay: two workings of a slip are compared on it."""
    terms = tuple(sorted((key, tuple(value) if isinstance(value, list) else value)
                         for key, value in (line.kept_terms or {}).items()))
    return (line.component_id, line.kind, line.basis, line.is_taxable, line.rate, line.amount, line.quantity,
            line.base_ceiling, line.kept_statutory, tuple(line.kept_base or ()), terms, line.advance_id)


def _by_component(lines):
    totals = {}
    for line in lines:
        totals[line.component] = totals.get(line.component, Decimal("0.00")) + line.amount
    return totals


def _month_of(day):
    day = to_date(day)
    return datetime.date(day.year, day.month, 1)


def _deducted(account, period):
    """What posted runs for `period` owe into `account`, with the month's EPF administration charge and EDLI."""
    from .pf_charges import charged_into

    from .settlement import settlement_tds

    period = _month_of(period)
    following = (period + datetime.timedelta(days=32)).replace(day=1)
    # And what a leaver's full-and-final settlement dated in the month deducted (L34).
    return (PayslipLine.objects.filter(
        posted_liability_account=account, payslip__run__status=PayRunStatus.POSTED,
        payslip__run__period_end__gte=period, payslip__run__period_end__lt=following,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")) + charged_into(account, period) + settlement_tds(
        account, period)


class StatutoryRemittance(AuditModel):
    """
    Money paid over to the PF, ESI or tax authority, against one month's
    liability on one account.

    A payment against PF payable said that something was paid, never for
    which month, so nobody could say whether June was settled or what
    was due by the 15th. Recorded against the month, with the same
    questions asked of the payment as a payslip asks: posted, paid out,
    booked against this account, and not spent twice.
    """

    payment = models.ForeignKey(
        "accounting.Payment", on_delete=models.PROTECT, related_name="remittances"
    )
    liability_account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+"
    )
    period = models.DateField(help_text="The month the deductions were made for.")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    # The challan as the bank's counterfoil gives it (O717): the quarterly statement of tax on salary quotes it for
    # each month's deduction. Asked of a remittance of tax on salary; for PF and ESI, what the portal gives.
    bsr_code = models.CharField(max_length=7, blank=True, help_text="The bank branch's BSR code, seven digits.")
    challan_serial = models.CharField(max_length=5, blank=True, help_text="The challan's serial number.")
    challan_date = models.DateField(null=True, blank=True, help_text="The day the bank received it.")

    class Meta:
        ordering = ["-period", "liability_account", "id"]
        constraints = [
            models.CheckConstraint(check=Q(amount__gt=0), name="remittance_amount_positive"),
        ]

    def __str__(self):
        return f"{self.liability_account.code} {self.period:%b %Y} {self.amount}"

    def _refuse_without_its_challan(self):
        """
        Tax on salary paid over names its challan (O717): the quarter's statement quotes the BSR code, the day and
        the serial number against every month's deduction, and a deposit without them is a statement that cannot
        be filed. Given for any other due, they are checked as given.
        """
        import re

        tax = PayComponent.objects.filter(statutory=Statutory.TDS, liability_account=self.liability_account_id)
        if tax.exists() and not (self.bsr_code and self.challan_serial and self.challan_date):
            raise ValidationError({"bsr_code": "Tax on salary paid over is a challan: give its BSR code, serial "
                                               "number and date from the bank's counterfoil."})
        if self.bsr_code and not re.fullmatch(r"\d{7}", self.bsr_code):
            raise ValidationError({"bsr_code": "A BSR code is seven digits."})
        if self.challan_serial and not re.fullmatch(r"\d{1,5}", self.challan_serial):
            raise ValidationError({"challan_serial": "A challan's serial number is up to five digits."})

    def locked_before_it(self):
        """
        The payment, then the liability account, as save() takes them (the lock order ranks the payment
        first, O258): an edit through the API holds them before the remittance (O37).
        """
        return [self.payment if self.payment_id else None,
                self.liability_account if self.liability_account_id else None]

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError(
                "A remittance is not edited: it is the record of money paid over for its month. A "
                "payment that did not go through is voided, and the one that did is recorded."
            )
        self.period = _month_of(self.period)
        self.amount = round_money(Decimal(self.amount))
        payment = self.payment
        # What is left on the payment and owed on the account for the month
        # are both read below; another remittance could spend either. lock_rows() takes the payment
        # first, by the lock order's rank (O258).
        lock_rows(payment, self.liability_account)
        if not payment.posted:
            raise ValidationError("That payment has not been posted; nothing has left the bank.")
        if payment.is_voided():
            raise ValidationError("That payment has been voided; it pays nothing over.")
        if payment.direction != PaymentDirection.DISBURSEMENT:
            raise ValidationError("A remittance is money paid out, not money received.")
        if payment.counterpart_account_id != self.liability_account_id:
            raise ValidationError(
                f"That payment was booked against {payment.counterpart_account}, not "
                f"{self.liability_account}, so it does not clear this liability."
            )
        base = Company.get().base_currency_id
        if payment.currency_id not in (None, base):
            raise ValidationError("Statutory dues are paid in the base currency.")
        self._refuse_without_its_challan()
        used = payment.remittances.aggregate(total=Sum("amount"))["total"] or Decimal("0")
        if used + self.amount > payment.amount:
            raise ValidationError(
                f"That payment is {payment.amount} and {used} of it is already accounted "
                f"for; {self.amount} more would pay over money that never left the bank."
            )
        owed = _deducted(self.liability_account, self.period) - remitted(
            self.liability_account, self.period)
        if self.amount > owed:
            raise ValidationError(
                f"{self.liability_account} owes {owed} for {self.period:%B %Y}; "
                f"{self.amount} is more than was deducted. Check the month."
            )
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        """
        Not while its payment stands: it is the record of what that money
        paid. Deleted, June's 7,200 to the EPFO stayed paid over in the
        ledger, the report said June was owed again, and the run it was
        deducted by could then be voided under it - the hole the void's own
        guard closes. A payment that bounced paid nothing over, and its
        remittance then counts for nothing and goes.
        """
        lock_rows(self.payment, self.liability_account)
        if not self.payment.is_voided():
            raise ValidationError(
                f"{self.payment.number} paid {self.amount} over against {self.liability_account} for "
                f"{self.period:%B %Y}, and this is the record of it: it stays while the payment stands. A "
                "payment that did not go through is voided, and its remittance can then go.")
        return super().delete(*args, **kwargs)


def remitted(account, period, as_of=None):
    """
    Paid over against `account` for `period`, by payments that still stand;
    or, `as_of` a day, by payments made by then and not voided by then. As
    of 10 July, June's PF paid over on the 15th read as paid already.
    """
    rows = StatutoryRemittance.objects.filter(
        liability_account=account, period=_month_of(period)
    ).select_related("payment__voided_entry", "payment__journal_entry")
    if as_of is None:
        return sum((row.amount for row in rows if not row.payment.is_voided()), Decimal("0"))
    return sum((row.amount for row in rows if _stood_on(row.payment, to_date(as_of))), Decimal("0"))


def _stood_on(payment, day):
    """Made by `day` and not yet voided on it: the payment as the ledger stood that day."""
    if to_date(payment.payment_date) > day:
        return False
    if payment.voided_entry_id:
        return to_date(payment.voided_entry.date) > day
    return not payment.journal_entry.reversed_by.filter(date__lte=day).exists()


def statutory_liabilities(as_of=None):
    """
    Per liability account and month: what payroll deducted and the
    company owes on top, what has been paid over, what is left, and by
    when it was due.

    Read from the posted lines, each against the account it was owed
    into when its run posted, and from remittances whose payments still
    stand: a voided run owes nothing and a bounced payment paid nothing.
    """
    as_of = to_date(as_of) or timezone.localdate()
    # A run voided since `as_of` was owed on it, as a payment returned since
    # had paid over: voided in August, June read as never deducted in July.
    lines = PayslipLine.objects.filter(
        posted_liability_account__isnull=False,
        payslip__run__status__in=(PayRunStatus.POSTED, PayRunStatus.VOIDED),
        payslip__run__period_end__lte=as_of,
    ).filter(
        Q(payslip__run__voided_entry__isnull=True) | Q(payslip__run__voided_entry__date__gt=as_of)
    ).select_related("posted_liability_account", "component", "payslip__run")
    rows, due_days = {}, {}
    for line in lines:
        key = (line.posted_liability_account, _month_of(line.payslip.run.period_end))
        rows[key] = rows.get(key, Decimal("0")) + line.amount
        day = line.component.remit_by_day
        if day is not None:
            due_days[key] = min(due_days.get(key, day), day)
    # The months' EPF administration charges and EDLI (O536): a post's change counts as its run's lines do,
    # a void's from the day it was voided.
    from .pf_charges import PfMonthCharge

    for charge in PfMonthCharge.objects.filter(run__period_end__lte=as_of).exclude(
            voided=True, date__gt=as_of).select_related("liability_account"):
        key = (charge.liability_account, charge.period)
        rows[key] = rows.get(key, Decimal("0")) + charge.booked()
    result = []
    for (account, period), deducted in sorted(rows.items(),
                                              key=lambda item: (item[0][1], item[0][0].code)):
        paid = remitted(account, period, as_of)
        following = (period + datetime.timedelta(days=32)).replace(day=1)
        due = following.replace(day=due_days[(account, period)]) \
            if (account, period) in due_days else None
        outstanding = deducted - paid
        result.append({
            "account": account, "period": period, "deducted": deducted, "remitted": paid,
            "outstanding": outstanding, "due_date": due,
            "overdue": bool(due and outstanding > 0 and as_of > due),
        })
    return result
