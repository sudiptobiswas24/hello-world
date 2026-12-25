"""
Half-pair punches (O734): a row of the biometric reader's file with only a time in or only a time out. Not guessed
at (attendance.import_punches), and kept here so the morning checks follow it up until the day is entered by hand.

Open while the person has no attendance day for it and nobody has said why it needs none: derived, never stored
(a day entered, or the reader's next file pairing it, settles it; the day deleted opens it again). Dismissed with
a reason (the person was on leave, or the punch was somebody else's card); its reverse, reopened. Never deleted:
it is what the reader's file said.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.core.models import AuditModel, serialised, update_or_create_held

from .models import Employee


class HalfPunch(AuditModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="half_punches")
    on = models.DateField()
    time_in = models.TimeField(null=True, blank=True, editable=False)
    time_out = models.TimeField(null=True, blank=True, editable=False)
    dismissed_at = models.DateTimeField(null=True, blank=True, editable=False)
    dismissed_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-on", "employee_id"]
        constraints = [
            models.UniqueConstraint(fields=["employee", "on"], name="one_half_punch_a_day"),
            models.CheckConstraint(check=models.Q(time_in__isnull=True) | models.Q(time_out__isnull=True),
                                   name="half_punch_is_half"),
        ]
        permissions = [("dismiss_halfpunch", "Can dismiss a half punch as needing no attendance day")]

    def __str__(self):
        return f"{self.employee} on {self.on:%d-%m-%Y}: punched {'in' if self.time_in else 'out'} only"

    def is_open(self):
        from .attendance import AttendanceDay

        return self.dismissed_at is None and not AttendanceDay.objects.filter(
            employee_id=self.employee_id, on=self.on).exists()

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is what the reader's file said: dismiss it instead.")

    @serialised("dismissed_at")
    def dismiss(self, reason):
        if self.dismissed_at is not None:
            raise ValidationError(f"{self} was dismissed: {self.dismissed_reason}")
        reason = " ".join((reason or "").split())
        if not reason:
            raise ValidationError({"reason": ["Say why the day needs no entry."]})
        self.dismissed_at, self.dismissed_reason = timezone.now(), reason[:255]
        self.write_past_its_guard(["dismissed_at", "dismissed_reason"])
        return self

    @serialised("dismissed_at")
    def reopen(self):
        if self.dismissed_at is None:
            raise ValidationError(f"{self} is not dismissed.")
        self.dismissed_at, self.dismissed_reason = None, ""
        self.write_past_its_guard(["dismissed_at", "dismissed_reason"])
        return self


def keep_half_punch(employee, day, time_in, time_out):
    """For the punch file: the half punch kept (the file read again says it again, and the times are its)."""
    update_or_create_held(HalfPunch, employee=employee, on=day, defaults={"time_in": time_in, "time_out": time_out})


def open_half_punches(before=None):
    """Half punches with no day entered and not dismissed, of days before `before` (the plant's today)."""
    from .attendance import AttendanceDay

    before = before or timezone.localdate()
    return HalfPunch.objects.filter(dismissed_at__isnull=True, on__lt=before).exclude(
        Exists(AttendanceDay.objects.filter(employee=OuterRef("employee"), on=OuterRef("on"))))
