"""
A person's papers, their training, and the Factories Act's accidents.

- EmployeeDocument: an identity paper or a certificate the plant must hold for a person, with its expiry where it
  has one: Aadhaar, PAN, a driving licence for whoever drives the forklift or the truck, the certificate of
  fitness of a young person or of a worker in a hazardous process (Factories Act ss.69 and 41C; OSH Code s.23 and
  the rules' periodic medical examination). Renewed, not edited forward: the new paper is its own record, the old
  one points to it, as a licence does (apps/core/licences.py). Taking the renewal off puts the old one back on
  the calendar. Lapsing within its reminder days, or lapsed, while the person is in service: the morning checks.
- TrainingRecord: a course a person attended, its hours and trainer, and how long it holds where it lapses (a
  forklift or first-aid course): what the OSH Code s.6(1)(e) and the Factories Act s.111A's training is shown by.
  A lapsing course is in the same morning check.
- Accident: the Factories Act s.88 and rule's Form 18 (the OSH Code s.10): an accident that killed someone or
  kept them from work for 48 hours or more is reported to the Inspector, within the state rule's hours, and is
  entered in the register of accidents and dangerous occurrences. Drafted, then reported (the Form 18's figures
  are kept as reported); the return to work is entered on a reported accident, the only thing that changes after.
  Reverse: void with the reason, refused once a return was entered against it before the void is asked (take the
  return off first). Never deleted once reported.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.core.models import AuditModel, serialised, to_date

from .models import Employee

# Factories Act rules (Form 18): the report is sent within 12 hours of an accident; a state rule may say fewer
# (Maharashtra: 4 hours of a fatal one). Kept on each report as the hours it was held to.
REPORT_WITHIN_HOURS = 12
# s.88(1): an accident is reportable if it kept the person from work for 48 hours or more after it, or killed them.
REPORTABLE_AFTER_HOURS = 48


class DocumentKind(models.TextChoices):
    AADHAAR = "aadhaar", "Aadhaar"
    PAN = "pan", "PAN card"
    PASSPORT = "passport", "Passport"
    DRIVING_LICENCE = "driving_licence", "Driving licence"
    MEDICAL_FITNESS = "medical_fitness", "Certificate of medical fitness"
    AGE_CERTIFICATE = "age_certificate", "Certificate of age"
    OTHER = "other", "Other"


# Papers that lapse: given without an expiry, they are refused.
EXPIRING = {DocumentKind.PASSPORT, DocumentKind.DRIVING_LICENCE, DocumentKind.MEDICAL_FITNESS}


class EmployeeDocument(AuditModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="documents")
    kind = models.CharField(max_length=20, choices=DocumentKind.choices)
    number = models.CharField(max_length=64, blank=True, help_text="The paper's own number, as issued.")
    issued_by = models.CharField(max_length=128, blank=True,
                                 help_text="The office or the certifying surgeon that issued it.")
    issued_on = models.DateField()
    expires_on = models.DateField(null=True, blank=True, help_text="Empty for a paper that does not lapse.")
    remind_days = models.PositiveSmallIntegerField(default=30, help_text="How long before it lapses to renew it.")
    renewed_by = models.OneToOneField("self", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="renews", editable=False)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["employee", "kind", "-issued_on", "-id"]
        constraints = [
            models.CheckConstraint(check=Q(expires_on__isnull=True) | Q(expires_on__gte=F("issued_on")),
                                   name="employee_document_lapses_after_issue"),
            # A renewed licence keeps its number: the same issue entered twice is the duplicate, as a licence's.
            models.UniqueConstraint(fields=["kind", "number", "issued_on"], condition=~Q(number=""),
                                    name="employee_document_issued_once"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} of {self.employee}"

    def status(self, on=None):
        on = on or timezone.localdate()
        if self.renewed_by_id:
            return "renewed"
        if self.expires_on is None:
            return "valid"
        if self.expires_on < on:
            return "lapsed"
        return "due" if self.expires_on - datetime.timedelta(days=self.remind_days) <= on else "valid"

    def save(self, *args, **kwargs):
        self.issued_on, self.expires_on = to_date(self.issued_on), to_date(self.expires_on)
        if self.issued_on is None:
            raise ValidationError({"issued_on": ["Say when it was issued."]})
        if self.issued_on > timezone.localdate():
            raise ValidationError({"issued_on": ["A paper is entered once it has been issued."]})
        if self.kind in EXPIRING and self.expires_on is None:
            raise ValidationError({"expires_on": [f"A {self.get_kind_display().lower()} lapses: say when."]})
        if self.expires_on is not None and self.expires_on < self.issued_on:
            raise ValidationError({"expires_on": ["It lapses after it was issued."]})
        self.number = " ".join((self.number or "").split())
        super().save(*args, **kwargs)

    @serialised("renewed_by")
    def renew(self, issued_on, expires_on=None, number="", issued_by="", note=""):
        """The new paper, its own record; this one points to it and leaves the calendar."""
        if self.renewed_by_id:
            raise ValidationError(f"{self} was renewed on {self.renewed_by.issued_on}; renew that one.")
        issued_on = to_date(issued_on)
        if issued_on is None or issued_on <= self.issued_on:
            raise ValidationError({"issued_on": f"A renewal is issued after {self.issued_on}, when this one was."})
        with transaction.atomic():
            renewal = EmployeeDocument.objects.create(
                employee=self.employee, kind=self.kind, number=number or self.number,
                issued_by=issued_by or self.issued_by, issued_on=issued_on, expires_on=to_date(expires_on),
                remind_days=self.remind_days, note=note)
            self.renewed_by = renewal
            self.write_past_its_guard(["renewed_by"])
        return renewal

    @transaction.atomic
    def delete(self, *args, **kwargs):
        """Entered in error: the paper it renewed, if any, goes back on the calendar. A renewed one is kept."""
        if self.renewed_by_id:
            raise ValidationError(f"{self} was renewed by a later paper; take that off first.")
        renews = EmployeeDocument.objects.filter(renewed_by=self).first()
        if renews is not None:
            renews.renewed_by = None
            renews.write_past_its_guard(["renewed_by"])
        return super().delete(*args, **kwargs)


class TrainingKind(models.TextChoices):
    INDUCTION = "induction", "Induction"
    SAFETY = "safety", "Safety"
    FIRST_AID = "first_aid", "First aid"
    FIRE = "fire", "Fire fighting"
    MACHINE = "machine", "Machine or equipment"
    SKILL = "skill", "Skill"
    OTHER = "other", "Other"


class TrainingRecord(AuditModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="training")
    kind = models.CharField(max_length=12, choices=TrainingKind.choices)
    course = models.CharField(max_length=255)
    trained_on = models.DateField()
    hours = models.DecimalField(max_digits=6, decimal_places=2, help_text="Hours attended.")
    trainer = models.CharField(max_length=128, blank=True)
    valid_until = models.DateField(null=True, blank=True,
                                   help_text="For a course that lapses (forklift, first aid): when it is due again.")
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-trained_on", "-id"]
        constraints = [
            models.CheckConstraint(check=Q(hours__gt=0), name="training_takes_some_hours"),
            models.CheckConstraint(check=Q(valid_until__isnull=True) | Q(valid_until__gt=F("trained_on")),
                                   name="training_holds_after_it_was_given"),
        ]

    def __str__(self):
        return f"{self.course} for {self.employee}, {self.trained_on}"

    def save(self, *args, **kwargs):
        self.trained_on, self.valid_until = to_date(self.trained_on), to_date(self.valid_until)
        self.course = " ".join((self.course or "").split())
        if not self.course:
            raise ValidationError({"course": ["Say what the course was."]})
        if self.trained_on is None or self.trained_on > timezone.localdate():
            raise ValidationError({"trained_on": ["Training is entered once it was given."]})
        if self.hours is None or self.hours <= 0:
            raise ValidationError({"hours": ["Say how many hours it took."]})
        if self.valid_until is not None and self.valid_until <= self.trained_on:
            raise ValidationError({"valid_until": ["It holds until after the day it was given."]})
        if not self.employee.is_employed_on(self.trained_on):
            raise ValidationError({"trained_on": [f"{self.employee} was not employed on {self.trained_on}."]})
        super().save(*args, **kwargs)


def in_service(day):
    return Employee.objects.filter(hire_date__lte=day).filter(
        Q(termination_date__isnull=True) | Q(termination_date__gte=day))


def papers_due(day):
    """
    [(kind, record)] for people in service on `day`: papers lapsed or within their reminder days and not renewed,
    and the latest course of each person and course that lapses within 30 days or has lapsed.
    """
    day = to_date(day)
    people = in_service(day)
    found = [("document", paper) for paper in EmployeeDocument.objects.filter(
        employee__in=people, renewed_by__isnull=True, expires_on__isnull=False).select_related("employee__party")
        .order_by("expires_on", "pk") if paper.status(day) in ("due", "lapsed")]
    latest = {}
    for course in TrainingRecord.objects.filter(employee__in=people).order_by("trained_on", "pk"):
        latest[(course.employee_id, course.kind, course.course.lower())] = course
    found += [("training", course) for course in sorted(latest.values(), key=lambda c: (c.valid_until or day, c.pk))
              if course.valid_until is not None and course.valid_until <= day + datetime.timedelta(days=30)]
    return found


class AccidentStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    REPORTED = "reported", "Reported"
    VOIDED = "voided", "Voided"


class Accident(AuditModel):
    """An accident or dangerous occurrence in the factory: Form 18 sent, the register of accidents read off it."""

    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="accidents",
                                 help_text="The person hurt, if on the rolls; a contract worker is named instead.")
    injured_name = models.CharField(max_length=255, blank=True,
                                    help_text="The person hurt if not on the rolls (a contract worker, a visitor).")
    occurred_on = models.DateField()
    occurred_time = models.TimeField(help_text="The plant's clock.")
    place = models.CharField(max_length=255, help_text="The department and the machine or place.")
    cause = models.TextField(help_text="How it happened.")
    injury = models.CharField(max_length=255, blank=True, help_text="The nature of the injury and the part hurt.")
    fatal = models.BooleanField(default=False)
    dangerous_occurrence = models.BooleanField(
        default=False, help_text="A dangerous occurrence of the rules' schedule (a boiler, a fire, a collapse), "
                                 "with or without anyone hurt.")
    stopped_work_on = models.DateField(null=True, blank=True, help_text="When the person stopped work because of it.")
    stopped_work_time = models.TimeField(null=True, blank=True)
    first_aid = models.CharField(max_length=255, blank=True, help_text="The first aid or treatment given, and where.")
    witnesses = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=AccidentStatus.choices, default=AccidentStatus.DRAFT,
                              editable=False)
    report_due_at = models.DateTimeField(null=True, blank=True, editable=False,
                                         help_text="Within the rule's hours of the accident, kept as reported.")
    report_within_hours = models.PositiveSmallIntegerField(default=REPORT_WITHIN_HOURS)
    reported_on = models.DateField(null=True, blank=True, editable=False)
    reported_to = models.CharField(max_length=255, blank=True,
                                   help_text="The Inspector's office (and the ESI office where the person is "
                                             "insured) it was sent to.")
    returned_on = models.DateField(null=True, blank=True, editable=False,
                                   help_text="The day the person returned to work: entered after the report.")
    void_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-occurred_on", "-occurred_time", "-id"]
        permissions = [("report_accident", "Can report an accident (Form 18)"),
                       ("void_accident", "Can void an accident report")]

    def __str__(self):
        return f"Accident {self.pk} to {self.who() or 'nobody'}, {self.occurred_on:%d %b %Y} {self.occurred_time:%H:%M}"

    def occurred_at(self):
        """The moment, on the plant's clock."""
        return timezone.make_aware(datetime.datetime.combine(self.occurred_on, self.occurred_time))

    def who(self):
        return str(self.employee) if self.employee_id else self.injured_name

    def days_lost(self):
        """Calendar days from the accident's day to the return, the return's day not counted; None while away."""
        if self.returned_on is None:
            return None
        return max((self.returned_on - self.occurred_on).days - 1, 0)

    def save(self, *args, **kwargs):
        if self.pk and not getattr(self, "_moving", False):
            stored = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if stored != AccidentStatus.DRAFT:
                raise ValidationError(f"{self} is {stored}; what was reported stands. Void it and enter it again.")
        if not self.employee_id and not " ".join((self.injured_name or "").split()) and not self.dangerous_occurrence:
            raise ValidationError({"employee": ["Say who was hurt: a person on the rolls, or their name."]})
        if self.employee_id and self.injured_name:
            raise ValidationError({"injured_name": ["Name someone not on the rolls only; the employee is named."]})
        self.occurred_on, self.stopped_work_on = to_date(self.occurred_on), to_date(self.stopped_work_on)
        if self.occurred_on is None or self.occurred_time is None:
            raise ValidationError({"occurred_on": ["Say the day and the time it happened."]})
        if self.occurred_at() > timezone.now():
            raise ValidationError({"occurred_on": ["An accident is entered once it has happened."]})
        if self.employee_id and not self.employee.is_employed_on(self.occurred_on):
            raise ValidationError({"employee": [f"{self.employee} was not employed then."]})
        if (self.stopped_work_time is not None) != (self.stopped_work_on is not None):
            raise ValidationError({"stopped_work_on": ["Give the day and the time work stopped, or neither."]})
        if self.stopped_work_on is not None and (self.stopped_work_on, self.stopped_work_time) < (
                self.occurred_on, self.occurred_time):
            raise ValidationError({"stopped_work_on": ["Work stopped at or after the accident."]})
        for name in ("place", "cause"):
            setattr(self, name, " ".join((getattr(self, name) or "").split()))
            if not getattr(self, name):
                raise ValidationError({name: ["Form 18 asks it."]})
        if not self.report_within_hours:
            raise ValidationError({"report_within_hours": ["Say the hours the state's rule allows."]})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != AccidentStatus.DRAFT:
            raise ValidationError(f"{self} was reported: void it instead.")
        return super().delete(*args, **kwargs)

    def _move(self, fields):
        self.write_past_its_guard(fields, flag="_moving")

    @serialised("status")
    def report(self, reported_on=None, reported_to=""):
        """Form 18 sent: its figures stand from here, and the hours it was due in are kept."""
        if self.status != AccidentStatus.DRAFT:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}.")
        reported_to = " ".join((reported_to or self.reported_to or "").split())
        if not reported_to:
            raise ValidationError({"reported_to": ["Say which Inspector's office it was sent to."]})
        occurred = self.occurred_on
        day = to_date(reported_on) or timezone.localdate()
        if day < occurred or day > timezone.localdate():
            raise ValidationError({"reported_on": [f"Reported between {occurred} and today."]})
        self.status, self.reported_on, self.reported_to = AccidentStatus.REPORTED, day, reported_to
        self.report_due_at = self.occurred_at() + datetime.timedelta(hours=self.report_within_hours)
        self._move(["status", "reported_on", "reported_to", "report_due_at"])
        return self

    @serialised("status", "returned_on")
    def returned(self, on_date):
        """The person came back to work: the register's days lost. None takes a return entered wrongly off."""
        if self.status != AccidentStatus.REPORTED:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; a return is entered on a "
                                  "reported accident.")
        if self.fatal:
            raise ValidationError(f"{self} was fatal.")
        if not self.employee_id and not self.injured_name:
            raise ValidationError(f"{self} hurt nobody.")
        day = to_date(on_date)
        if day is not None and (day < self.occurred_on or day > timezone.localdate()):
            raise ValidationError({"returned_on": [f"Returned between {self.occurred_on} and today."]})
        self.returned_on = day
        self._move(["returned_on"])
        return self

    @serialised("status", "returned_on")
    def void(self, reason=""):
        """Entered wrongly: kept, voided with the reason. Refused while a return is entered on it."""
        if self.status == AccidentStatus.VOIDED:
            raise ValidationError(f"{self} has already been voided.")
        if self.status == AccidentStatus.DRAFT:
            raise ValidationError(f"{self} is a draft: delete it instead.")
        reason = " ".join((reason or "").split())
        if not reason:
            raise ValidationError({"reason": ["Say why it is voided: the register keeps it."]})
        if self.returned_on is not None:
            raise ValidationError(f"A return on {self.returned_on} is entered on {self}; take it off first.")
        self.status, self.void_reason = AccidentStatus.VOIDED, reason[:255]
        self._move(["status", "void_reason"])
        return self

    def form_18(self):
        """The report's figures in Form 18's order, as it was (or would be) sent."""
        from apps.core.models import Company

        company = Company.get()
        person = self.employee
        return {
            "factory": company.name, "status": self.status,
            "injured": self.who(), "employee_number": person.employee_number if person else "",
            "job_title": person.job_title if person else "",
            "department": str(person.department) if person and person.department_id else "",
            # The employee's own: read off their bank details, which hold no such field, it was always blank (hr13).
            "esi_number": (person.esi_number or "") if person else "",
            "occurred_on": self.occurred_on, "occurred_at": self.occurred_time.strftime("%H:%M"), "place": self.place,
            "cause": self.cause, "injury": self.injury, "fatal": self.fatal,
            "dangerous_occurrence": self.dangerous_occurrence,
            "stopped_work_on": self.stopped_work_on,
            "stopped_work_at": self.stopped_work_time.strftime("%H:%M") if self.stopped_work_time else "",
            "first_aid": self.first_aid, "witnesses": self.witnesses,
            # A moment, which the screen writes in the plant's own time and the app's form (hr13).
            "report_due_at": self.report_due_at,
            "reported_on": self.reported_on, "reported_to": self.reported_to,
        }


def accident_register(start, end):
    """The register of accidents and dangerous occurrences for a span: every report, voided ones marked."""
    rows = []
    for accident in Accident.objects.filter(
            status__in=(AccidentStatus.REPORTED, AccidentStatus.VOIDED), occurred_on__range=(start, end)
    ).select_related("employee__party").order_by("occurred_on", "occurred_time", "pk"):
        day = accident.occurred_on
        rows.append({"id": accident.pk, "occurred_on": day, "who": accident.who(), "place": accident.place,
                     "injury": accident.injury, "fatal": accident.fatal,
                     "dangerous_occurrence": accident.dangerous_occurrence, "reported_on": accident.reported_on,
                     "late": bool(accident.report_due_at and accident.reported_on
                                  and accident.reported_on > to_date(accident.report_due_at)),
                     "returned_on": accident.returned_on, "days_lost": accident.days_lost(),
                     "status": accident.status, "void_reason": accident.void_reason})
    return rows
