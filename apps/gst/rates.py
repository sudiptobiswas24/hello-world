"""
The GST rate the law sets for an HSN from a day, as dated rows (L14).

A line's tax is the plant's Tax rows (accounting.Tax) its item names; what
the law sets is a rate for a heading from a date, and when the next rate
notification changes it (as Notification 9/2025-CT(Rate) did on 22
September 2025), a line dated before the day keeps the old rate and one
dated on or after takes the new: the time of supply decides, not the day
the line was typed or posted. A GstRate row says "from this day, goods of
this HSN (or every HSN under this prefix) bear this rate"; the longest
prefix with a row standing on the document's day decides. A rate dated
after a document never applies to it.

The rows are the plant's to enter, as the TDS rates are: nothing is
seeded, and an HSN with no row is not checked. A row the accountant has not
confirmed refuses what it would decide, in the dated-rate words, so a rate
typed and not checked decides nothing.

What asks them: refuse_rates_not_in_force() refuses a document whose lines
carry another rate than the one standing on its day. The e-invoice asks it
before the payload is built (einvoice.build), so the portal is never sent
a rate the law did not set that day. Posting does not ask it yet: the hook
belongs to accounting.gst.refuse_untaxed_lines (listed in the report).
"""

import datetime
import re
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.accounting.dated_rates import DatedRate, standing
from apps.core.models import AuditModel, to_date

ZERO = Decimal("0")
SCREEN = "GST rates"
_HSN = re.compile(r"^[0-9]{2,8}$")


class GstRate(DatedRate, AuditModel):
    """What the law sets for an HSN heading from a day: the rate of GST (IGST, or CGST and SGST together)."""

    hsn = models.CharField(max_length=8, help_text="The HSN or SAC, or the leading digits of a heading it covers: "
                                                   "6305 covers 63053300.")
    description = models.CharField(max_length=255, blank=True, help_text="The goods, as the schedule names them.")
    applies_from = models.DateField(help_text="The first day the notification sets this rate for.")
    rate_percent = models.DecimalField(max_digits=7, decimal_places=4,
                                       help_text="The whole rate: IGST, or CGST and SGST added together.")
    authority = models.CharField(max_length=255, blank=True,
                                 help_text="Where it comes from: the notification, its schedule and entry.")
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    confirmed_on = models.DateField(null=True, blank=True, editable=False,
                                    help_text="When the accountant confirmed it. Until then no document is checked "
                                              "against it, and one it would decide is refused.")

    FIGURES = ("hsn", "applies_from", "rate_percent")
    TAKEN_WORDS = "An invoice was registered on the portal"

    class Meta:
        ordering = ["hsn", "-applies_from"]
        verbose_name = "GST rate"
        permissions = [("confirm_gstrate", "Can confirm a GST rate as the law's")]
        constraints = [
            models.UniqueConstraint(fields=["hsn", "applies_from"], name="one_gst_rate_an_hsn_a_day"),
            models.CheckConstraint(check=Q(rate_percent__gte=0) & Q(rate_percent__lte=100),
                                   name="gst_rate_a_percentage"),
        ]

    def __str__(self):
        return f"HSN {self.hsn} {self.rate_percent.normalize():f}% from {self.applies_from}"

    def save(self, *args, **kwargs):
        self.hsn = (self.hsn or "").strip()
        if not _HSN.match(self.hsn):
            raise ValidationError({"hsn": ["An HSN or SAC is two to eight digits."]})
        if self.rate_percent is not None and not ZERO <= Decimal(self.rate_percent) <= 100:
            raise ValidationError({"rate_percent": ["A rate is a percentage, nothing to 100."]})
        return super().save(*args, **kwargs)

    def span_end(self):
        later = GstRate.objects.filter(hsn=self.hsn, applies_from__gt=self.applies_from).order_by(
            "applies_from").first()
        return later.applies_from - datetime.timedelta(days=1) if later is not None else None

    def taken(self):
        """
        Whether an invoice of its days, with a line under its heading, was registered on the portal: the rate was
        then a fact the e-invoice was checked against, and is corrected by a new row, not an edit.
        """
        if self.pk is None:
            return False
        from apps.sales.models import InvoiceLine

        lines = InvoiceLine.objects.filter(invoice__einvoice__irn__gt="", hsn_code__startswith=self.hsn,
                                           invoice__invoice_date__gte=self.applies_from)
        end = self.span_end()
        if end is not None:
            lines = lines.filter(invoice__invoice_date__lte=end)
        return lines.exists()


def _rows_for(hsn):
    """The rows of the longest prefix of `hsn` that has any, or None."""
    hsn = (hsn or "").strip()
    for length in range(len(hsn), 1, -1):
        rows = GstRate.objects.filter(hsn=hsn[:length])
        if rows.exists():
            return rows
    return None


def rate_in_force(hsn, day):
    """
    The confirmed rate the law sets for `hsn` on `day`, from the longest prefix with a row on or before it; None
    where no row covers it. A row standing on the day and not confirmed is refused in words.
    """
    rows = _rows_for(hsn)
    if rows is None or not rows.filter(applies_from__lte=day).exists():
        return None
    row = standing(rows, day, f"GST on HSN {hsn}", "checked", SCREEN,
                   figure=lambda row: f"{row.rate_percent.normalize():f}% ({row.hsn})")
    return row


def refuse_rates_not_in_force(rated, day, what):
    """
    Refuse `what` when a line carries another rate than the law's on `day`. `rated` is [(label, hsn, rate)]; a
    line whose HSN no row covers is left alone, as one at no rate is (nil, exempt, zero-rated under bond: their
    nature is asked elsewhere).
    """
    day = to_date(day)
    wrong = []
    for label, hsn, rate in rated:
        if not hsn or not rate:
            continue
        row = rate_in_force(hsn, day)
        if row is not None and Decimal(rate) != row.rate_percent:
            wrong.append(f"{label} (HSN {hsn}) is taxed at {Decimal(rate).normalize():f}%, and from "
                         f"{row.applies_from:%d %b %Y} the law sets {row.rate_percent.normalize():f}%"
                         + (f" ({row.authority})" if row.authority else ""))
    if wrong:
        raise ValidationError(f"{what} carries a rate the law did not set on {day:%d %b %Y}: " + "; ".join(wrong)
                              + ". Correct the line's taxes, or the rate under Settings > GST rates if it is "
                                "the rate that is wrong.")

