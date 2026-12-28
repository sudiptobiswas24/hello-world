"""
The EPF administration charge and the EDLI contribution: the employer's, on the month, not on any one person (O536).

EPFO's challan for a month carries, beside the members' shares, the administration charge, a per cent of the
month's EPF wages with a least a month (A/c 2), and the EDLI contribution, a per cent of the month's EDLI wages
(A/c 21). EDLI's own administration charge (A/c 22) is nil and is not worked. Both are worked as the portal
works the challan from the ECR: on the month's totals of the wages the ECR files, a member a month in whole
rupees (statutory_files.month_pf_wages), each charge rounded to the rupee once. Worked a person at a time, the
paise of each would have left PF payable short of the challan, and the least a month cannot be a person's.

They are the month's, and a month can be paid by more than one run, and a run voided. So each post and each
void of a run of the month books the change it makes to the month's charge, worked again over the month's
standing runs (PfMonthCharge, one row a change), and what the month's rows have booked is then the charge of
the runs that stand, in whatever order they were posted and voided. Two runs of 15,000 each, the first voided:
the least a month stays, half the EDLI comes off.

The figures are those the month's latest standing run kept on its PF lines (statutory.MONTH_CHARGE_FIGURES),
read with the ceilings when it was worked out: a run is refused while one waits for the Controller, and a
figure a posted run used is not edited under it. A month whose standing runs were all worked out before the
figures were kept is charged nothing here.

Booked where the month's first booking found the employer's provident fund share (its expense account,
Schedule III's contribution to provident and other funds, and its liability account), so one PF challan
clears one account; the month's later changes follow it there. No cost centre: the charge is the
establishment's, not a department's.
"""

from collections import namedtuple
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Sum

from apps.core.models import AuditModel, to_date

from .payroll import ComponentKind, PayRunStatus, PayslipLine, Statutory, _month_of
from .statutory import MONTH_CHARGE_FIGURES, FigureKind
from .statutory_files import month_pf_wages

RUPEE = Decimal("1")

Owed = namedtuple("Owed", "epf_wages edli_wages admin edli terms")


class PfMonthCharge(AuditModel):
    """
    One change to a month's EPF administration charge and EDLI, booked by the post or the void of one of its
    runs: the month's figures as they then stood, and what this change booked. Booked, it is a fact: neither
    edited nor deleted; the run's void books the next change.
    """

    run = models.ForeignKey("hr.PayRun", on_delete=models.PROTECT, related_name="pf_month_charges")
    period = models.DateField(help_text="The month, its first day.")
    voided = models.BooleanField(default=False, help_text="Booked by the run's void, not by its post.")
    date = models.DateField(help_text="The day it was booked on: the run's pay date, or the day it was voided.")
    epf_wages = models.DecimalField(max_digits=18, decimal_places=2,
                                    help_text="The month's EPF wages as the ECR files them, after this change.")
    edli_wages = models.DecimalField(max_digits=18, decimal_places=2,
                                     help_text="The month's EDLI wages as the ECR files them, after this change.")
    admin = models.DecimalField(max_digits=18, decimal_places=2,
                                help_text="The month's administration charge after this change.")
    edli = models.DecimalField(max_digits=18, decimal_places=2, help_text="The month's EDLI after this change.")
    admin_booked = models.DecimalField(max_digits=18, decimal_places=2, help_text="What this change booked of it.")
    edli_booked = models.DecimalField(max_digits=18, decimal_places=2, help_text="What this change booked of it.")
    terms = models.JSONField(default=dict, blank=True,
                             help_text="The figures it was worked at, as the month's latest run kept them.")
    expense_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    liability_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    entry = models.OneToOneField("accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+")

    class Meta:
        ordering = ["-period", "pk"]

    def __str__(self):
        return (f"EPF administration charge and EDLI for {self.period:%B %Y}: {self.admin_booked + self.edli_booked} "
                f"on {self.run.number}{' voided' if self.voided else ''}")

    def booked(self):
        return self.admin_booked + self.edli_booked

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError(f"{self} was booked: it is not edited. The run's void books the next change.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} was booked: it is not deleted. The run's void books the next change.")


def _rupee(amount):
    return Decimal(amount).quantize(RUPEE, rounding=ROUND_HALF_UP)


def owed(run, excluding=None):
    """
    What `run`'s month owes as an Owed, worked on its standing runs (less `excluding`), or None where no
    standing PF line kept the month's figures.
    """
    members = month_pf_wages(run, excluding=excluding)
    kept = [line for line, _epf, _edli in members
            if all((line.kept_terms or {}).get(kind) for kind in MONTH_CHARGE_FIGURES)]
    if not kept:
        return None
    latest = max(kept, key=lambda line: (line.payslip.run.period_end, line.payslip.run_id, line.pk))
    terms = {kind: latest.kept_terms[kind] for kind in MONTH_CHARGE_FIGURES}
    figure = {kind: Decimal(terms[kind][2]) for kind in MONTH_CHARGE_FIGURES}
    epf_wages = Decimal(sum(epf for _line, epf, _edli in members))
    edli_wages = Decimal(sum(edli for _line, _epf, edli in members))
    admin = max(figure[FigureKind.PF_ADMIN_MINIMUM], _rupee(epf_wages * figure[FigureKind.PF_ADMIN_RATE] / 100))
    edli = _rupee(edli_wages * figure[FigureKind.EDLI_RATE] / 100)
    return Owed(epf_wages, edli_wages, admin, edli, terms)


def _booked(month):
    totals = PfMonthCharge.objects.filter(period=month).aggregate(admin=Sum("admin_booked"), edli=Sum("edli_booked"))
    return totals["admin"] or Decimal("0"), totals["edli"] or Decimal("0")


def _accounts(run):
    """
    (expense, liability) where `run`'s employer provident fund share was booked, the pension's where the whole
    share is named as pension (the ECR takes that as it is): read for the month's first booking.
    """
    # The component marked as the share, not every line kept as it: a pension line past 58 is kept as the
    # provident fund's and owed into its account, but booked to the pension's own expense.
    for marked in (Statutory.PF_EMPLOYER, Statutory.EPS):
        pairs = sorted({(line.posted_account, line.posted_liability_account) for line in PayslipLine.objects.filter(
            payslip__run=run, component__statutory=marked, kind=ComponentKind.EMPLOYER_COST,
            posted_liability_account__isnull=False).select_related("posted_account", "posted_liability_account")},
            key=lambda pair: (pair[0].code, pair[1].code))
        if pairs:
            break
    if len(pairs) != 1:
        found = "; ".join(f"{expense} and {liability}" for expense, liability in pairs)
        raise ValidationError(
            f"{run} pays provident fund, and the month's EPF administration charge and EDLI are booked where the "
            "employer's provident fund share is: "
            + (f"it was booked to more than one pair of accounts ({found}). Book the share to one, then post."
               if pairs else "no line of it is marked as the employer's share (Statutory: Provident fund, the "
                             "employer's share, or Pension). Mark its component under People > Pay components, "
                             "then post."))
    return pairs[0]


def month_account(run):
    """The liability account `run`'s month's charge is owed into, its first booking's, or None before one."""
    first = PfMonthCharge.objects.filter(period=_month_of(run.period_end)).order_by("pk").first()
    return first.liability_account if first is not None else None


def change_without(run):
    """
    (liability account, what the month's charge moves by) were posted `run` voided, or None where its month has
    booked none: for the void's guard to weigh against what has been paid over.
    """
    account = month_account(run)
    if account is None:
        return None
    after = owed(run, excluding=run)
    admin, edli = _booked(_month_of(run.period_end))
    return account, ((after.admin + after.edli) if after else Decimal("0")) - admin - edli


@transaction.atomic
def book_the_month(run, on_date, voided=False):
    """
    Book the change `run`'s post (or void) makes to its month's EPF administration charge and EDLI, once its
    status is written: the month's charge over its standing runs, less what the month's rows booked. Returns
    the row, or None where nothing moved.
    """
    if run.status != (PayRunStatus.VOIDED if voided else PayRunStatus.POSTED):
        raise AssertionError(f"{run} is booked into its month's charge once it is {'voided' if voided else 'posted'}.")
    month = _month_of(run.period_end)
    first = PfMonthCharge.objects.filter(period=month).order_by("pk").first()
    now = owed(run)
    if first is None and now is None:
        return None
    expense, liability = (first.expense_account, first.liability_account) if first else _accounts(run)
    # Read without a lock of its own: post() and void() hold the run, and every transaction that locks a row runs
    # one at a time across the plant (lock_rows), so no other post, void or remittance moves the month between this
    # read and the row below. Locking the account here would take it after the run's entry held its period, against
    # the lock order; the void's guard holds it before.
    booked_admin, booked_edli = _booked(month)
    admin, edli = (now.admin, now.edli) if now else (Decimal("0"), Decimal("0"))
    admin_change, edli_change = admin - booked_admin, edli - booked_edli
    if not admin_change and not edli_change:
        return None
    from apps.accounting.models import JournalEntry, JournalLine

    on_date = to_date(on_date)
    label = f"{run.number} {'voided' if voided else 'posted'}: {month:%B %Y}"
    entry = JournalEntry.objects.create(date=on_date, reference=run.number,
                                        memo=f"EPF administration charge and EDLI, {label}"[:255])
    for what, change in (("EPF administration charge", admin_change), ("EDLI", edli_change)):
        if not change:
            continue
        # A charge that comes off is taken back out of the expense: Dr the liability, Cr the expense.
        rising = change > 0
        JournalLine.objects.create(entry=entry, account=expense if rising else liability, debit=abs(change),
                                   description=f"{what}, {label}"[:255])
        JournalLine.objects.create(entry=entry, account=liability if rising else expense, credit=abs(change),
                                   description=f"{what}, {label}"[:255])
    entry.post()
    return PfMonthCharge.objects.create(
        run=run, period=month, voided=voided, date=on_date,
        epf_wages=now.epf_wages if now else Decimal("0"), edli_wages=now.edli_wages if now else Decimal("0"),
        admin=admin, edli=edli, admin_booked=admin_change, edli_booked=edli_change,
        terms=now.terms if now else {}, expense_account=expense, liability_account=liability, entry=entry)


def charged_into(account, month):
    """What the month's EPF administration charge and EDLI booked into `account` (PayslipLine's deductions beside)."""
    totals = PfMonthCharge.objects.filter(liability_account=account, period=_month_of(month)).aggregate(
        admin=Sum("admin_booked"), edli=Sum("edli_booked"))
    return (totals["admin"] or Decimal("0")) + (totals["edli"] or Decimal("0"))
