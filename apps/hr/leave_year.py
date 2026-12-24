"""
The leave year's end (O719): what each person had left of an allowance on 31 December carries into the next
year up to the policy's limit, and the rest lapses. Kept as a fact per person, so the next year's balance
reads the carry the close made, and reopening the year puts back exactly what was there before it.

Once a year is closed under a policy its leave and its allowances stand as they were closed: a request in
it is not raised, approved, cancelled or sent back, and its entitlements are not changed; the next year's
carry is the close's figure. Reopening is the reverse, refused while it would take back days the next year
has already spent, or while the next year is itself closed.
"""
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import AuditModel, lock_rows


def standing_close(policy_id, year):
    """The close standing for this policy and year, or None."""
    if policy_id is None or year is None:
        return None
    return LeaveYearClose.objects.filter(policy_id=policy_id, year=year, reopened_at__isnull=True).first()


def refuse_if_closed(policy_id, year, doing):
    """
    Shared by every path that changes a leave year's days: a request raised, approved, sent back, cancelled,
    rejected or deleted, and an entitlement made, changed or deleted. The closing balance was read from them.
    `doing` ends the sentence as it is ("change its allowances"): an "it" added here read "...to change its
    allowances it." (hr7).
    """
    close = standing_close(policy_id, year)
    if close is not None:
        raise ValidationError(
            f"{close.policy.code} leave for {year} is closed: what was left carried into {year + 1} and the rest "
            f"lapsed. Reopen {year} under Leave year ends to {doing}.")


class LeaveYearClose(AuditModel):
    """One policy's year closed: each person's balance on 31 December, what carried and what lapsed."""

    policy = models.ForeignKey("hr.LeavePolicy", on_delete=models.PROTECT, related_name="year_closes")
    year = models.PositiveIntegerField()
    reopened_at = models.DateTimeField(null=True, blank=True, editable=False)
    reopened_by = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+", editable=False)

    class Meta:
        ordering = ["-year", "policy"]
        permissions = [("reopen_leaveyearclose", "Can reopen a closed leave year")]
        constraints = [models.UniqueConstraint(fields=["policy", "year"], condition=Q(reopened_at__isnull=True),
                                               name="one_standing_close_a_policy_year")]

    def __str__(self):
        return f"{self.policy.code} {self.year} closed" + (" (reopened)" if self.reopened_at else "")

    @classmethod
    def close(cls, policy, year, by=None):
        """
        Close `year` under `policy`, for everyone employed on 1 January of the next year. Refused before the
        year has ended, while any request in it waits for a decision, and when it is already closed.
        """
        from .models import Employee, LeaveEntitlement, LeaveRequest, LeaveStatus, hold_the_employee, leave_taken

        year = int(year)
        if timezone.localdate() <= datetime.date(year, 12, 31):
            raise ValidationError(f"{year} has not ended; its leave is closed from 1 January {year + 1}.")
        first, last, next_day = datetime.date(year, 1, 1), datetime.date(year, 12, 31), datetime.date(year + 1, 1, 1)
        with transaction.atomic():
            people = list(Employee.objects.filter(hire_date__lte=last).filter(
                Q(termination_date__isnull=True) | Q(termination_date__gte=next_day)).order_by("pk"))
            # Every person whose balance is read is held, as a request of theirs holds them (O20): a request
            # approved as the year closes would otherwise spend days the close has just carried.
            hold_the_employee(*people)
            lock_rows(policy, refresh=False)
            if standing_close(policy.pk, year) is not None:
                raise ValidationError(f"{policy.code} leave for {year} is already closed.")
            waiting = LeaveRequest.objects.filter(policy=policy, start_date__year=year,
                                                  status=LeaveStatus.PENDING).select_related("employee").first()
            if waiting is not None:
                raise ValidationError(
                    f"{waiting.employee}'s {policy.code} leave from {waiting.start_date:%d-%m-%Y} waits for a "
                    f"decision; decide every request in {year} before closing it.")
            # The next year's rows in key order, before any is written: the people are walked in theirs.
            list(LeaveEntitlement.objects.select_for_update(no_key=True).filter(policy=policy, year=year + 1)
                 .order_by("pk").values_list("pk", flat=True))
            close = cls.objects.create(policy=policy, year=year, created_by=by, updated_by=by)
            for person in people:
                entitled = policy.entitlement_for(person, year, as_of=last)
                taken = leave_taken(person, policy, year, statuses=(LeaveStatus.APPROVED,))
                balance = (entitled - taken).quantize(Decimal("0.01"))
                carried = min(max(balance, Decimal("0")), policy.carry_over_limit)
                lapsed = max(balance - carried, Decimal("0"))
                row = LeaveEntitlement.objects.filter(employee=person, policy=policy, year=year + 1).first()
                made = row is None
                before = Decimal("0") if made else row.carried_over
                if made and carried:
                    row = LeaveEntitlement(employee=person, policy=policy, year=year + 1, days=None,
                                           note=f"Carried from {year}", created_by=by)
                if row is not None and (carried or not made):
                    row.carried_over = carried
                    row.updated_by = by
                    row._by_close = True
                    row.save()
                LeaveYearCloseLine.objects.create(
                    close=close, employee=person, entitled=entitled, taken=taken, balance=balance,
                    carried=carried, lapsed=lapsed, carried_before=before, made_entitlement=made and bool(carried))
        return close

    def reopen(self, by=None):
        """
        The reverse: each next-year carry goes back to what stood before the close, and a row the close made
        for it alone goes. Refused while the next year is closed, and while taking the carry back would leave
        anyone's next year overdrawn under a policy that does not allow it.
        """
        from .models import LeaveEntitlement, hold_the_employee, leave_balance

        with transaction.atomic():
            lines = list(self.lines.select_related("employee").order_by("employee_id"))
            hold_the_employee(*[line.employee for line in lines])
            lock_rows(self)
            # The next year's rows in key order, before any is written: the people are walked in theirs.
            list(LeaveEntitlement.objects.select_for_update(no_key=True).filter(policy=self.policy, year=self.year + 1)
                 .order_by("pk").values_list("pk", flat=True))
            if self.reopened_at is not None:
                raise ValidationError(f"{self.policy.code} leave for {self.year} is already open.")
            later = standing_close(self.policy_id, self.year + 1)
            if later is not None:
                raise ValidationError(f"{self.policy.code} leave for {self.year + 1} is closed too; reopen "
                                      f"{self.year + 1} first.")
            for line in lines:
                row = LeaveEntitlement.objects.filter(employee=line.employee, policy=self.policy,
                                                      year=self.year + 1).first()
                if row is None:
                    continue
                if not self.policy.allows_negative:
                    left = leave_balance(line.employee, self.policy, self.year + 1,
                                         as_of=datetime.date(self.year + 1, 12, 31))
                    after = left - (row.carried_over - line.carried_before)
                    if after < 0:
                        raise ValidationError(
                            f"{line.employee} has already taken {self.year + 1}'s {self.policy.code} days the "
                            f"carry from {self.year} gave: taking it back leaves "
                            f"{format(after.normalize(), 'f')}. Cancel that leave first.")
                row._by_close = True
                if line.made_entitlement and row.days is None:
                    row.delete()
                else:
                    row.carried_over = line.carried_before
                    row.updated_by = by
                    row.save()
            self.reopened_at = timezone.now()
            self.reopened_by = by
            self.updated_by = by
            super().save(update_fields=["reopened_at", "reopened_by", "updated_by", "updated_at"])
        return self

    def delete(self, *args, **kwargs):
        raise ValidationError("A closed leave year is a record of what carried and lapsed; reopen it instead.")


class LeaveYearCloseLine(AuditModel):
    """One person's figures at a close, as they were read: never worked out again."""

    close = models.ForeignKey(LeaveYearClose, on_delete=models.CASCADE, related_name="lines", editable=False)
    employee = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="+", editable=False)
    entitled = models.DecimalField(max_digits=6, decimal_places=2, editable=False)
    taken = models.DecimalField(max_digits=6, decimal_places=2, editable=False)
    balance = models.DecimalField(max_digits=6, decimal_places=2, editable=False)
    carried = models.DecimalField(max_digits=6, decimal_places=2, editable=False)
    lapsed = models.DecimalField(max_digits=6, decimal_places=2, editable=False)
    carried_before = models.DecimalField(max_digits=6, decimal_places=2, editable=False,
                                         help_text="The next year's carry before the close, put back on reopening.")
    made_entitlement = models.BooleanField(default=False, editable=False,
                                           help_text="The close made the next year's row for its carry alone.")

    class Meta:
        ordering = ["close", "employee"]

    def __str__(self):
        return f"{self.close}: {self.employee} carried {self.carried}, lapsed {self.lapsed}"

    def delete(self, *args, **kwargs):
        raise ValidationError("A closed leave year's figures stand; reopen the year instead.")
