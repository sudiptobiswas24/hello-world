"""
Where the sales side's own money lands and which charge is freight: one record, kept by the controller.

On this side rather than on `Company` (as ManufacturingSettings is): a module's settings belong to the module.
Each posting that reads one keeps what it read, so a setting changed later moves nothing already booked.
"""

from django.core.exceptions import ValidationError
from django.db import models

from apps.core.models import AuditModel, the_one


class SalesSettings(AuditModel):
    freight_charge = models.ForeignKey(
        "accounting.ChargeType", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The charge an invoice bills freight under. A line of it is freight: billed only on 'paid' terms, "
                  "and taxed as the goods it carries (part of the supply's value).")

    class Meta:
        verbose_name = "sales settings"
        verbose_name_plural = "sales settings"

    def __str__(self):
        return "Sales settings"

    def save(self, *args, **kwargs):
        if self._state.adding and SalesSettings.objects.exists():
            raise ValidationError("There is one set of sales settings; change it rather than adding another.")
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        return the_one(cls)

    NAMES = {}

    @classmethod
    def account(cls, name, why):
        """The account `name` names, refused in words where none is set: `why` says what waits on it."""
        account = getattr(cls.get(), f"{name}_account")
        if account is None:
            raise ValidationError(f"The sales settings name no {cls.NAMES[name]} account, and {why}.")
        return account
