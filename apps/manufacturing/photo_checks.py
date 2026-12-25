"""
Photo checks (L11): the photographs a routing step asks for, taken on the station tablet and kept on the run.

A step names its checks one a line (`RoutingOperation.photo_checks`), and release copies them to the run with the
step's instructions, so a run reads what it was started on. At the station the operator, signed in by PIN, takes each
on the tablet's camera; the photo is kept on this row, not as a loose attachment, so nobody removes it through the
attachments list. A photo is never edited or deleted: one taken badly is voided, saying why, and taken again. A run
is not closed while a check of its steps has no standing photo, and a photo is not voided on a closed run (reopen
it first), so a closed run always holds every photo it asked for.
"""

import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.attachments import check_content, check_file
from apps.core.models import AuditModel, check_login_acts, lock_rows, serialised, to_date

from .routing import PHOTO_CHECK_LENGTH, photo_checks_in

PHOTO_KINDS = (".jpg", ".jpeg", ".png")


def _path(photo, filename):
    extension = os.path.splitext(filename)[1].lower()
    return f"photo-checks/{photo.operation.work_order_id}/{uuid.uuid4().hex}{extension}"


class PhotoCheck(AuditModel):
    operation = models.ForeignKey("manufacturing.WorkOrderOperation", on_delete=models.PROTECT, related_name="photos")
    check_name = models.CharField(max_length=PHOTO_CHECK_LENGTH, help_text="Which of the step's checks it shows.")
    photo = models.FileField(upload_to=_path, editable=False)
    taken_by = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="+",
                                 help_text="Whoever's PIN was signed in at the station.")
    taken_at = models.DateTimeField(default=timezone.now, editable=False)
    station = models.ForeignKey("manufacturing.LoomStation", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="+", editable=False)
    machine = models.ForeignKey("manufacturing.Machine", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="+", editable=False)
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    void_reason = models.CharField(max_length=255, blank=True, editable=False)
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="+", editable=False)

    AS_TAKEN = ("operation_id", "check_name", "photo", "taken_by_id", "station_id", "machine_id")

    class Meta:
        ordering = ["operation__work_order", "operation__sequence", "check_name", "-taken_at", "-id"]
        constraints = [models.UniqueConstraint(
            fields=["operation", "check_name"], condition=models.Q(voided_at__isnull=True),
            name="one_standing_photo_per_check")]

    def __str__(self):
        return f"{self.check_name} on {self.operation.work_order.number}"

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk is None:
            self.taken_at = timezone.now()
            self._check_taken()
        elif not getattr(self, "_voiding", False):
            stored = PhotoCheck.objects.filter(pk=self.pk).values(*self.AS_TAKEN).first() or {}
            if any(str(stored.get(name) or "") != str(getattr(self, name) or "") for name in self.AS_TAKEN):
                raise ValidationError("A photo is kept as it was taken; void it, saying why, and take it again.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is not deleted; void it, saying why, and take it again.")

    def _check_taken(self):
        operation = self.operation
        run = operation.work_order
        if run.status != "released":
            raise ValidationError(f"{run.number} is {run.get_status_display().lower()}; a photo check is taken "
                                  "while the run is released.")
        if self.check_name not in photo_checks_in(operation.photo_checks):
            asked = photo_checks_in(operation.photo_checks)
            raise ValidationError({"check_name": [
                f"{operation.sequence} {operation.name} on {run.number} asks no check {self.check_name!r}"
                + (f"; it asks {', '.join(asked)}." if asked else "; it asks none.")]})
        if PhotoCheck.objects.filter(operation=operation, check_name=self.check_name, voided_at__isnull=True).exists():
            raise ValidationError({"check_name": [
                f"{self.check_name!r} on {run.number} is already taken; void that photo, saying why, to take it again."]})
        day = to_date(self.taken_at)
        if not self.taken_by.is_working_on(day):
            raise ValidationError({"taken_by": [f"{self.taken_by} is not employed on {day:%d %b %Y}."]})
        if self.machine_id is not None and self.machine.work_centre_id != operation.work_centre_id:
            raise ValidationError(f"{self.machine.code} is not in {operation.work_centre}, where "
                                  f"{operation.sequence} {operation.name} runs.")
        if self.station_id is not None and self.machine_id is not None \
                and not self.station.machines.filter(pk=self.machine_id).exists():
            raise ValidationError(f"{self.station} does not serve {self.machine.code}.")

    def state(self):
        return "void" if self.voided_at is not None else "standing"

    @serialised("voided_at")
    def void(self, reason, by=None):
        """Taken back, saying why, while the run is open. Its reverse is the check taken again."""
        check_login_acts(by)
        reason = " ".join(str(reason or "").split())
        if self.voided_at is not None:
            raise ValidationError(f"{self} is already void.")
        if not reason:
            raise ValidationError({"reason": ["Say why the photo is voided."]})
        run = self.operation.work_order
        lock_rows(run)
        if run.status != "released":
            raise ValidationError(f"{run.number} is {run.get_status_display().lower()}; reopen it before voiding "
                                  "a photo it was closed on.")
        self.voided_at, self.void_reason, self.voided_by = timezone.now(), reason[:255], by
        self.write_past_its_guard(["voided_at", "void_reason", "voided_by"], flag="_voiding")
        return self


def take_photo(operation, check, uploaded, taken_by, station=None, machine=None, by=None):
    """
    One check's photo, from the tablet's camera. The file is read as well as named: a photograph is what a dispute
    about a run is argued from, and a file named .jpg that is something else is not one.
    """
    if uploaded is None:
        raise ValidationError({"photo": ["Take the photo first."]})
    check_file(uploaded.name, uploaded.size)
    extension = os.path.splitext(uploaded.name or "")[1].lower()
    if extension not in PHOTO_KINDS:
        raise ValidationError({"photo": [f"A photo check is kept as {', '.join(PHOTO_KINDS)}; {uploaded.name!r} "
                                         "is not."]})
    check_content(uploaded.name, uploaded)
    check = " ".join(str(check or "").split())
    with transaction.atomic():
        # The run held while the photo is kept: a close in the same moment reads it, or refuses for want of it.
        lock_rows(operation.work_order)
        photo = PhotoCheck(operation=operation, check_name=check, taken_by=taken_by, station=station, machine=machine,
                           created_by=by, updated_by=by)
        photo.photo.save(uploaded.name, uploaded, save=False)
        try:
            photo.save()
        except ValidationError:
            photo.photo.delete(save=False)
            raise
        return photo


def checks_of(work_order):
    """Every check the run's steps ask, in step order, with its standing photo or none."""
    standing = {(photo.operation_id, photo.check_name): photo for photo in PhotoCheck.objects.filter(
        operation__work_order=work_order, voided_at__isnull=True).select_related("taken_by__party")}
    rows = []
    for operation in work_order.operations.order_by("sequence", "id"):
        for check in photo_checks_in(operation.photo_checks):
            rows.append((operation, check, standing.get((operation.pk, check))))
    return rows


def checks_untaken(work_order):
    return [(operation, check) for operation, check, photo in checks_of(work_order) if photo is None]
