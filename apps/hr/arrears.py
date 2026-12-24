"""
A pay revision dated back into months already paid (O720).

The revision is a new rate row from its own date: the rate it replaces is closed the day before, though posted
runs paid on it after that, because what those runs paid is kept here as a fact per month (ArrearsMonth: what the
month's slip paid, what the new rate makes it, the difference, and the tax year it belongs to). The next run of
the person pays each month's difference as an arrears line of the component, and posting it is what pays it.

Section 89 relief: a month's arrears are salary received in the year they are paid and due in the year the month
belongs to; each month keeps both, which is what Form 10E's Annexure I asks year by year.

The reverse is withdrawing the revision before a posted run has paid any of it: the new row goes, the old row is
open again as it stood, and a run calculated with the arrears is refused at post until it is worked out again
(check_current). Once paid, a revision stands; a wrong one is put right by another.
"""
import datetime

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import AuditModel, documents_it_answers_to, lock_rows

from .models import hold_the_employee


def tax_year_of(day):
    """The first calendar year of the April-March tax year `day` falls in."""
    return day.year if day.month >= 4 else day.year - 1


class PayRevision(AuditModel):
    employee = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="pay_revisions")
    component = models.ForeignKey("hr.PayComponent", on_delete=models.PROTECT, related_name="+",
                                  help_text="A fixed earning: salary, an allowance.")
    amount = models.DecimalField(max_digits=18, decimal_places=4, help_text="The revised amount a period.")
    effective_from = models.DateField(help_text="The day the revision applies from, though months from it are paid.")
    note = models.CharField(max_length=255, blank=True)
    replaced = models.ForeignKey("hr.EmployeeCompensation", null=True, on_delete=models.SET_NULL, related_name="+",
                                 editable=False, help_text="The rate it replaced, closed the day before.")
    replaced_amount = models.DecimalField(max_digits=18, decimal_places=4, null=True, editable=False)
    new_rate = models.ForeignKey("hr.EmployeeCompensation", null=True, on_delete=models.SET_NULL, related_name="+",
                                 editable=False)
    withdrawn_at = models.DateTimeField(null=True, blank=True, editable=False)
    withdrawn_by = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                     editable=False)

    class Meta:
        ordering = ["-effective_from", "employee"]
        permissions = [("withdraw_payrevision", "Can withdraw a pay revision whose arrears are not yet paid")]
        constraints = [models.CheckConstraint(check=models.Q(amount__gt=0), name="pay_revision_amount_positive")]

    def __str__(self):
        return f"{self.employee} {self.component.code} {self.amount.normalize():f} from {self.effective_from}"

    def locked_before_it(self):
        """The person, as every change to what a run reads holds them first (O20)."""
        return documents_it_answers_to(self, "employee")

    @transaction.atomic
    def save(self, *args, **kwargs):
        hold_the_employee(*self.locked_before_it())
        if self.pk is not None:
            stored = PayRevision.objects.filter(pk=self.pk).values(
                "employee_id", "component_id", "amount", "effective_from").first()
            if stored != {"employee_id": self.employee_id, "component_id": self.component_id,
                          "amount": self.amount, "effective_from": self.effective_from}:
                raise ValidationError("A pay revision is not edited: withdraw it before its arrears are paid, "
                                      "and enter the right one.")
            return super().save(*args, **kwargs)
        super().save(*args, **kwargs)
        self._enter()

    def _enter(self):
        from .payroll import ComponentBasis, ComponentKind, EmployeeCompensation, PayRunStatus, Payslip

        component, day = self.component, self.effective_from
        if component.basis != ComponentBasis.FIXED or component.kind != ComponentKind.EARNING:
            raise ValidationError({"component": [
                f"{component.code} is not a fixed earning; arrears are worked for a fixed rate a period."]})
        standing = EmployeeCompensation.objects.filter(
            employee=self.employee, component=component, effective_from__lte=day, effective_to__isnull=True).first()
        if standing is None:
            raise ValidationError({"effective_from": [
                f"{self.employee} has no open {component.code} rate on {day:%d-%m-%Y} to revise. A rate ended or "
                "not yet started is changed on their pay rows."]})
        if standing.effective_from >= day:
            raise ValidationError({"effective_from": [
                f"{standing} starts on {standing.effective_from:%d-%m-%Y}; a revision starts after the rate it "
                "replaces."]})
        if self.amount <= standing.amount:
            raise ValidationError({"amount": [
                f"A revision back-dated is a rise: {format(self.amount.normalize(), 'f')} is not above "
                f"{format(standing.amount.normalize(), 'f')}. Pay taken back is a deduction agreed with the person."]})
        slips = list(Payslip.objects.filter(
            employee=self.employee, run__status=PayRunStatus.POSTED, run__period_end__gte=day,
        ).select_related("run").order_by("run__period_start", "pk"))
        split = next((slip for slip in slips if slip.run.period_start < day), None)
        if split is not None:
            raise ValidationError({"effective_from": [
                f"{split.run} paid {split.run.period_start:%d-%m-%Y} to {split.run.period_end:%d-%m-%Y} whole; a "
                "revision into a paid period starts on its first day."]})
        self.replaced, self.replaced_amount = standing, standing.amount
        standing.effective_to = day - datetime.timedelta(days=1)
        standing._revision = self
        standing.save()
        self.new_rate = EmployeeCompensation(employee=self.employee, component=component, amount=self.amount,
                                             effective_from=day, note=f"Revised from {day:%d-%m-%Y}",
                                             created_by=self.created_by, updated_by=self.updated_by)
        self.new_rate.save()
        super().save(update_fields=["replaced", "replaced_amount", "new_rate"])
        for slip in slips:
            lines = base_lines(slip, component)
            if not lines:
                continue
            # What the month stands at before this revision: what the slip paid on the rate, and what revisions
            # still standing already owe it (a second revision entered before the first one's arrears are paid
            # builds on the first, which no posted slip was paid at). Total first, divide last: each line's paid
            # figure scaled to the new rate, never a per-day rate multiplied up.
            owed = sum((month.arrears for month in ArrearsMonth.objects.filter(
                source=slip, revision__component=component, revision__withdrawn_at__isnull=True)),
                start=self.amount * 0)
            paid = sum((line.amount for line in lines), start=self.amount * 0) + owed
            due = component.round(sum((self.amount * line.amount / line.rate for line in lines),
                                      start=self.amount * 0))
            if due <= paid:
                continue
            ArrearsMonth.objects.create(
                revision=self, source=slip, period_start=slip.run.period_start, period_end=slip.run.period_end,
                paid=paid, due=due, arrears=due - paid, tax_year=tax_year_of(slip.run.period_end),
                created_by=self.created_by, updated_by=self.updated_by)

    def paid_months(self):
        from .payroll import PayRunStatus

        return self.months.filter(paid_on__run__status=PayRunStatus.POSTED)

    @transaction.atomic
    def withdraw(self, by=None):
        """
        The reverse of entering it, before any of its arrears are paid: the new rate goes, the rate it replaced is
        open again, and its months are no longer owed. A run calculated with them is worked out again before it
        posts (check_current refuses it).
        """
        hold_the_employee(*self.locked_before_it())
        lock_rows(self)  # and read again: two presses of Withdraw do not both go
        if self.withdrawn_at is not None:
            raise ValidationError(f"{self} is already withdrawn.")
        later = PayRevision.objects.filter(replaced_id=self.new_rate_id, withdrawn_at__isnull=True).first() \
            if self.new_rate_id else None
        if later is not None:
            raise ValidationError(
                f"{later} was entered on top of this revision's rate and its months count this one's arrears; "
                "withdraw it first.")
        paid = self.paid_months().select_related("paid_on__run").first()
        if paid is not None:
            raise ValidationError(
                f"{paid.paid_on.run} has paid this revision's arrears; it stands. Void that run first, or enter "
                "another revision to put it right.")
        # Both rate rows in key order before either is written: the old row is the lower key.
        lock_rows(*[row for row in (self.replaced, self.new_rate) if row is not None], refresh=False)
        if self.new_rate is not None:
            self.new_rate._revision = self
            self.new_rate.delete()
            self.new_rate = None
        if self.replaced is not None:
            self.replaced.effective_to = None
            self.replaced._revision = self
            self.replaced.save()
        self.months.update(paid_on=None)
        self.withdrawn_at, self.withdrawn_by, self.updated_by = timezone.now(), by, by
        super().save(update_fields=["withdrawn_at", "withdrawn_by", "updated_by", "updated_at", "new_rate"])
        return self

    @transaction.atomic
    def delete(self, *args, **kwargs):
        hold_the_employee(*self.locked_before_it())
        raise ValidationError("A pay revision is withdrawn, not deleted: its months are a record of what was owed.")


class ArrearsMonth(AuditModel):
    """One paid period's difference under a revision: a fact of the day the revision was entered."""

    revision = models.ForeignKey(PayRevision, on_delete=models.PROTECT, related_name="months", editable=False)
    source = models.ForeignKey("hr.Payslip", on_delete=models.PROTECT, related_name="+", editable=False,
                               help_text="The posted slip that paid the period at the old rate.")
    period_start = models.DateField(editable=False)
    period_end = models.DateField(editable=False)
    paid = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    due = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    arrears = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    tax_year = models.PositiveIntegerField(editable=False, help_text="The tax year the period belongs to (s.89).")
    paid_on = models.ForeignKey("hr.Payslip", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                editable=False, help_text="The slip that pays it; paid once its run is posted.")

    class Meta:
        ordering = ["revision", "period_start"]

    def __str__(self):
        return f"Arrears {self.period_start:%b %Y}: {self.arrears}"

    def received_in(self):
        """The tax year the arrears were received in: the paying run's pay date, once posted; else None."""
        from .payroll import PayRunStatus

        slip = self.paid_on
        if slip is None or slip.run.status != PayRunStatus.POSTED:
            return None
        return tax_year_of(slip.run.pay_date)

    def delete(self, *args, **kwargs):
        raise ValidationError("A month's arrears are a fact of the revision; withdraw the revision instead.")


def base_lines(slip, component):
    """
    The slip's own lines of `component` for its period: its earning lines less those paying an earlier
    revision's arrears for other months (each matched to the month it paid, by amount and rate).
    """
    from .payroll import ComponentKind

    lines = [line for line in slip.lines.all()
             if line.component_id == component.pk and line.kind == ComponentKind.EARNING]
    for month in ArrearsMonth.objects.filter(paid_on=slip, revision__component=component).select_related("revision"):
        match = next((line for line in lines if line.quantity is None and line.amount == month.arrears
                      and line.rate == month.revision.amount), None)
        if match is not None:
            lines.remove(match)
    return lines


def arrears_owed(slip, component):
    """
    The months of standing revisions this slip pays for `component`: not paid by another live run, their own
    period paid before this run's, and the slip that paid them at the old rate still posted.
    """
    from django.db.models import Q

    from .payroll import PayRunStatus

    return list(ArrearsMonth.objects.filter(
        revision__employee=slip.employee, revision__component=component, revision__withdrawn_at__isnull=True,
        source__run__status=PayRunStatus.POSTED, period_end__lt=slip.run.period_start,
    ).filter(
        Q(paid_on__isnull=True) | Q(paid_on__run__status=PayRunStatus.VOIDED) | Q(paid_on_id=slip.pk)
        if slip.pk else Q(paid_on__isnull=True) | Q(paid_on__run__status=PayRunStatus.VOIDED)
    ).order_by("period_start", "pk"))
