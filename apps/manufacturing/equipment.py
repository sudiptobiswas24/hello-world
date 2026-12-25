"""
The equipment register (L11): what the plant owns that a fitter keeps running, with who sold it, its maker's
serial, its warranty and its papers.

A loom or an extruder is already a `Machine`, but a machine is what a routing schedules: its bank, its speed, its
hours. The register is a fitter's record of the same steel, and of steel no routing names: the compressor, the
chiller, the generator, the transformer. So it is its own row, kept by Maintenance, pointing at the machine where
the thing is one. The process engineer keeps the machine's rates; neither edits the other's.

**Where it stands** is the machine's bank when it names a machine, and the bank it serves otherwise: never both
said and different. **Its warranty** is read off the day it ends, against the day it is asked (warranty_on); a
status is never stored, or it would read "in warranty" for ever the day after it lapsed. **Its papers** (the
invoice, the warranty card, the manual, the service contract) are files kept with the record
(apps/core/attachments.py). A record with papers is retired, not deleted, so they are not left belonging to nothing.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.core.models import AuditModel

ENDING_WITHIN_DAYS = 30


class WarrantyStatus(models.TextChoices):
    NONE = "none", "No warranty recorded"
    IN = "in", "In warranty"
    ENDING = "ending", "Warranty ending"
    OUT = "out", "Out of warranty"


class Equipment(AuditModel):
    code = models.CharField(max_length=32, unique=True, help_text="The tag painted on it.")
    name = models.CharField(max_length=255)
    machine = models.OneToOneField(
        "manufacturing.Machine", null=True, blank=True, on_delete=models.PROTECT, related_name="equipment",
        help_text="The production machine this is, where it is one: a loom, a tape line. Blank for what no routing "
                  "names, such as a compressor.")
    work_centre = models.ForeignKey(
        "manufacturing.WorkCentre", null=True, blank=True, on_delete=models.PROTECT, related_name="equipment",
        help_text="The bank it stands in or serves, where it names no machine. A machine's own bank otherwise.")
    maker = models.CharField(max_length=128, blank=True)
    model_number = models.CharField(max_length=64, blank=True)
    serial_number = models.CharField(max_length=64, blank=True, help_text="As the maker's plate says it.")
    vendor = models.ForeignKey(
        "core.Party", null=True, blank=True, on_delete=models.PROTECT, related_name="equipment_sold",
        help_text="Who sold it, and who is called under its warranty.")
    bought_on = models.DateField(null=True, blank=True)
    installed_on = models.DateField(null=True, blank=True)
    warranty_until = models.DateField(null=True, blank=True, help_text="The last day the warranty covers.")
    warranty_terms = models.CharField(max_length=255, blank=True,
                                      help_text="What it covers: parts and labour, parts only, the motor only.")
    is_active = models.BooleanField(default=True, help_text="Off once it is sold or scrapped; its papers stay.")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["code"]
        verbose_name_plural = "equipment"
        constraints = [
            models.CheckConstraint(
                check=Q(warranty_until__isnull=True) | Q(bought_on__isnull=True) | Q(warranty_until__gte=F("bought_on")),
                name="equipment_warranty_after_bought"),
            models.CheckConstraint(
                check=Q(installed_on__isnull=True) | Q(bought_on__isnull=True) | Q(installed_on__gte=F("bought_on")),
                name="equipment_installed_after_bought"),
            models.UniqueConstraint(fields=["maker", "serial_number"], condition=~Q(serial_number=""),
                                    name="equipment_one_per_maker_serial"),
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def save(self, *args, **kwargs):
        self._check()
        super().save(*args, **kwargs)

    def _check(self):
        """What the constraints hold, said in words before the database refuses it; and where it stands."""
        if self.bought_on and self.warranty_until and self.warranty_until < self.bought_on:
            raise ValidationError({"warranty_until": f"The warranty cannot end on {self.warranty_until:%d %b %Y}, "
                                                     f"before it was bought on {self.bought_on:%d %b %Y}."})
        if self.bought_on and self.installed_on and self.installed_on < self.bought_on:
            raise ValidationError({"installed_on": f"It cannot have been installed on {self.installed_on:%d %b %Y}, "
                                                   f"before it was bought on {self.bought_on:%d %b %Y}."})
        self.serial_number = self.serial_number.strip()
        self.maker = self.maker.strip()
        if self.serial_number and Equipment.objects.exclude(pk=self.pk).filter(
                maker=self.maker, serial_number=self.serial_number).exists():
            raise ValidationError({"serial_number": f"{self.maker or 'A maker'}'s serial {self.serial_number} is "
                                                    "already in the register."})
        if self.machine_id and self.work_centre_id and self.machine.work_centre_id != self.work_centre_id:
            raise ValidationError({"work_centre": f"{self.machine.code} stands in {self.machine.work_centre}; leave "
                                                  "the bank blank, it is the machine's."})

    def delete(self, *args, **kwargs):
        from apps.core.attachments import attachments_of

        if attachments_of(Equipment, self.pk).exists():
            raise ValidationError(f"{self} has papers kept with it; retire it (Active off) and they stay with it.")
        return super().delete(*args, **kwargs)

    def stands_in(self):
        return self.machine.work_centre if self.machine_id else self.work_centre

    def warranty_on(self, day=None):
        """The warranty's state on a day (today), and the days left to its last day: (status, days or None)."""
        if self.warranty_until is None:
            return WarrantyStatus.NONE, None
        day = day or timezone.localdate()
        left = (self.warranty_until - day).days
        if left < 0:
            return WarrantyStatus.OUT, left
        if left < ENDING_WITHIN_DAYS:
            return WarrantyStatus.ENDING, left
        return WarrantyStatus.IN, left

    def warranty_said(self, day=None):
        """For a fitter deciding whom to call: "Under warranty with X until 9 Apr 2027", or why not."""
        status, _left = self.warranty_on(day)
        if status == WarrantyStatus.NONE:
            return "No warranty recorded."
        with_whom = f" with {self.vendor.name}" if self.vendor_id else ""
        if status == WarrantyStatus.OUT:
            return f"Out of warranty since {self.warranty_until + datetime.timedelta(days=1):%d %b %Y}."
        return f"Under warranty{with_whom} until {self.warranty_until:%d %b %Y}."


def warranties_ending(day=None, within=ENDING_WITHIN_DAYS):
    """Active equipment whose warranty ends within `within` days of `day`, soonest first: whom to call while it pays."""
    day = day or timezone.localdate()
    return Equipment.objects.filter(
        is_active=True, warranty_until__gte=day, warranty_until__lt=day + datetime.timedelta(days=within),
    ).select_related("machine", "work_centre", "vendor").order_by("warranty_until", "code")
