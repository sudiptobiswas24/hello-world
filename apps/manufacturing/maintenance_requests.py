"""
A fault reported from the floor (L11): the operator at a station says what is wrong with a loom, in their own words,
signed by their PIN, and the fitters' office decides what to do about it.

A request is not a job. The operator does not know how long the repair takes, who should do it or whether it is a
fault at all; maintenance does. So the request keeps what the operator said, and a job is raised on it when
maintenance takes it up (`take_up`), with the request's words as the job's fault. Its state is read off the request
and its job, never stored beside them:

    open      nobody has acted on it, or the job raised on it was cancelled or deleted
    in hand   its job is on the board
    done      its job was completed
    declined  maintenance said no, and why (undone by `undo_decline`)
    withdrawn whoever raised it took it back, and why: raised on the wrong loom, or twice

A stoppage the station books is the downtime, as before; a request rests on none, so a request that the machine has
stopped says so and is still only words until a fitter looks. What the operator said is never edited and a request
is never deleted: it is a record of what the floor told the office, and when.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import AuditModel, check_login_acts, lock_rows, serialised, to_date


class RequestState(models.TextChoices):
    OPEN = "open", "Open"
    IN_HAND = "in_hand", "In hand"
    DONE = "done", "Done"
    DECLINED = "declined", "Declined"
    WITHDRAWN = "withdrawn", "Withdrawn"


def _words(text):
    return " ".join(str(text or "").split())


class MaintenanceRequest(AuditModel):
    machine = models.ForeignKey("manufacturing.Machine", on_delete=models.PROTECT, related_name="maintenance_requests")
    station = models.ForeignKey(
        "manufacturing.LoomStation", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The station it was raised at; blank when raised in the office on the operator's behalf.")
    raised_by = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="+",
                                  help_text="Who reported it: at a station, whoever's PIN is signed in.")
    raised_at = models.DateTimeField(default=timezone.now, editable=False)
    fault = models.CharField(max_length=255, help_text="What is wrong, in the words of whoever saw it.")
    machine_stopped = models.BooleanField(default=False, help_text="The machine has stopped for it.")
    job = models.ForeignKey(
        "manufacturing.MaintenanceJob", null=True, blank=True, on_delete=models.SET_NULL, related_name="requests",
        editable=False, help_text="The latest job raised on it. A job cancelled or deleted leaves it open again.")
    declined_at = models.DateTimeField(null=True, blank=True, editable=False)
    declined_reason = models.CharField(max_length=255, blank=True, editable=False)
    declined_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", editable=False)
    withdrawn_at = models.DateTimeField(null=True, blank=True, editable=False)
    withdrawn_reason = models.CharField(max_length=255, blank=True, editable=False)

    WHAT_WAS_SAID = ("machine_id", "station_id", "raised_by_id", "fault", "machine_stopped")

    class Meta:
        ordering = ["-raised_at", "-id"]

    def __str__(self):
        return f"Request {self.pk or '(new)'} on {self.machine.code}"

    # -- what it is now: read, never stored --------------------------------

    def state(self):
        """What it is now, from the request and its job as they stand in hand."""
        if self.withdrawn_at is not None:
            return RequestState.WITHDRAWN
        if self.declined_at is not None:
            return RequestState.DECLINED
        if self.job_id is None or self.job.cancelled_at is not None:
            return RequestState.OPEN
        if self.job.done_on is not None:
            return RequestState.DONE
        return RequestState.IN_HAND

    # -- raised, and never rewritten ---------------------------------------

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk is None:
            # Stamped as it is kept, from the clock as it reads now: a default is the clock read at import.
            self.raised_at = timezone.now()
            self._check_raised()
        elif not getattr(self, "_deciding", False):
            stored = type(self).objects.select_for_update(no_key=True).filter(pk=self.pk).values(
                *self.WHAT_WAS_SAID).first()
            if stored is not None and stored != {name: getattr(self, name) for name in self.WHAT_WAS_SAID}:
                raise ValidationError("What was reported is kept as it was said; withdraw it, saying why, and raise "
                                      "it again as it should read.")
        super().save(*args, **kwargs)

    def _check_raised(self):
        self.fault = _words(self.fault)
        if not self.fault:
            raise ValidationError({"fault": "Say what is wrong with it."})
        if self.station_id is not None and not self.station.machines.filter(pk=self.machine_id).exists():
            raise ValidationError({"machine": f"{self.station} does not serve {self.machine.code}."})
        day = to_date(self.raised_at) or timezone.localdate()
        if not self.raised_by.is_working_on(day):
            raise ValidationError({"raised_by": f"{self.raised_by} is not employed on {day:%d %b %Y}."})

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is what the floor reported; withdraw it, saying why. It is not deleted.")

    def _state_under_lock(self):
        """The state with its job read again under a lock: a job cancelled a moment ago leaves it open now."""
        if self.job_id is not None:
            lock_rows(self.job)
        return self.state()

    def _decided(self, fields):
        self.write_past_its_guard(fields, flag="_deciding")

    # -- what the office does with it --------------------------------------

    @serialised("declined_at", "withdrawn_at", "job")
    def take_up(self, due_on, planned_minutes, technician=None, by=None):
        """Raise a job on it: on its machine, due on a day, with the request's words as the fault."""
        from .maintenance import MaintenanceJob

        check_login_acts(by)
        state = self._state_under_lock()
        if state != RequestState.OPEN:
            raise ValidationError(f"{self} is {state.label.lower()}; only an open request is taken up.")
        due_on = to_date(due_on)
        if due_on is None:
            raise ValidationError({"due_on": "Say the day it is to be done."})
        raised_on = to_date(self.raised_at)
        if due_on < raised_on:
            raise ValidationError({"due_on": f"It was reported on {raised_on:%d %b %Y}; the job is not due before."})
        self.job = MaintenanceJob.objects.create(
            work_centre=self.machine.work_centre, machine=self.machine, due_on=due_on,
            planned_minutes=planned_minutes, fault=self.fault, technician=technician,
            notes=f"Reported by {self.raised_by.employee_number} at {timezone.localtime(self.raised_at):%d %b %Y %H:%M}"[:255],
            created_by=by, updated_by=by)
        self._decided(["job"])
        return self.job

    @serialised("declined_at", "withdrawn_at", "job")
    def decline(self, reason, by=None):
        """Not a fault, or reported already: off the list, with why, and undone if that was wrong."""
        check_login_acts(by)
        state = self._state_under_lock()
        if state != RequestState.OPEN:
            raise ValidationError(f"{self} is {state.label.lower()}; only an open request is declined.")
        reason = _words(reason)
        if not reason:
            raise ValidationError({"reason": "Say why, so whoever reported it is told."})
        self.declined_at, self.declined_reason, self.declined_by = timezone.now(), reason[:255], by
        self._decided(["declined_at", "declined_reason", "declined_by"])

    @serialised("declined_at", "withdrawn_at", "job")
    def undo_decline(self, by=None):
        check_login_acts(by)
        if self.withdrawn_at is not None or self.declined_at is None:
            raise ValidationError(f"{self} was not declined.")
        self.declined_at, self.declined_reason, self.declined_by = None, "", None
        self._decided(["declined_at", "declined_reason", "declined_by"])

    @serialised("declined_at", "withdrawn_at", "job")
    def withdraw(self, reason, by=None):
        """Raised by mistake: on the wrong loom, or twice. Final; a job on the board is cancelled first."""
        check_login_acts(by)
        state = self._state_under_lock()
        if state == RequestState.IN_HAND:
            raise ValidationError(f"{self} has {self.job} on the board; cancel the job first.")
        if state in (RequestState.DONE, RequestState.WITHDRAWN):
            raise ValidationError(f"{self} is {state.label.lower()}; there is nothing to withdraw.")
        reason = _words(reason)
        if not reason:
            raise ValidationError({"reason": "Say why it is withdrawn."})
        self.withdrawn_at, self.withdrawn_reason = timezone.now(), reason[:255]
        self._decided(["withdrawn_at", "withdrawn_reason"])


def raise_request(machine, raised_by, fault, machine_stopped=False, station=None, by=None):
    """What a station or the office calls: the request, refused in words where it may not be raised."""
    return MaintenanceRequest.objects.create(machine=machine, station=station, raised_by=raised_by, fault=fault,
                                             machine_stopped=machine_stopped, created_by=by, updated_by=by)


def standing_for(machines):
    """Open and in-hand requests on these machines, newest first: what a station shows as already reported."""
    rows = MaintenanceRequest.objects.filter(
        machine__in=machines, withdrawn_at__isnull=True, declined_at__isnull=True,
    ).select_related("machine", "job", "raised_by__party")
    return [row for row in rows if row.state() in (RequestState.OPEN, RequestState.IN_HAND)]
