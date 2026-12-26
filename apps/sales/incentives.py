"""
Export incentives (L37): RoDTEP and duty drawback, receivable on each shipping bill and cleared as customs credit them.

**The rate, as dated data.** Each scheme pays a share of the free-on-board value of the goods shipped, by tariff line:
RoDTEP at the rate Appendix 4R of the Foreign Trade Policy names for the line, duty drawback at the All Industry Rate
the drawback schedule names; most lines also cap it at so many rupees a unit (a kilogramme of sacks). Each rate is a
row from a day with its source (IncentiveRate), entered by the accountant from the notification: a change is a new
row, and a rate an incentive read is never changed under it.

**Booked on the shipping bill.** The FOB value and the customs exchange rate are typed on the shipping bill as customs
assessed them (not the rate the invoice booked). An incentive is booked on the bill, for a scheme and a tariff line,
at the rate in force on the bill's date: the FOB in rupees times the rate, or the quantity times the cap where that is
less, to the rupee (Customs Act s.154A: drawback and other sums due under the Act are rounded so). It posts
Dr the scheme's receivable / Cr export incentive income, and keeps the rate, the accounts and the figure it booked.
Corrections: voided (its entry reversed, dated by correction_date) while nothing has cleared it, and booked again.

**Cleared.** Drawback is paid into the bank (IncentiveClearing, received: Dr bank / Cr drawback receivable). RoDTEP
comes as a duty credit e-scrip in the customs ledger: the scrip names the shipping bills it credits (ScripLine), and
crediting it posts Dr RoDTEP scrips / Cr RoDTEP receivable. What customs credit short is written off (Dr income /
Cr receivable). Each clearing is reversed, never edited; a scrip is voided while nothing has used it.

**The scrip's sale or use.** A scrip is sold to another importer (Dr bank at the price, the difference from its face
to loss on scrips) or lapses unused after its expiry (Dr loss on scrips); or it pays basic customs duty on a bill of
entry, which purchasing books against the duty bill (purchasing.licences.pay_duty_with_scrip, through spend_on_duty
here). Each use is reversed, never edited.

**Not with an Advance Authorisation.** The All Industry Rates of drawback do not apply to goods exported in discharge
of an Advance Authorisation (the drawback schedule's general notes): a shipping bill filed under one takes no
drawback, and is not marked so while drawback stands on it.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.models import Account, JournalEntry, JournalLine, round_money
from apps.core.models import (
    AuditModel, correction_date, lock_rows, numbering_first, serialised, takes_back, to_date,
)

ZERO = Decimal("0")
HUNDRED = Decimal("100")


def to_the_rupee(amount):
    """Customs Act s.154A: drawback, refund and any other sum due to a person under the Act, to the nearest rupee."""
    return amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP) + 0


class Scheme(models.TextChoices):
    RODTEP = "rodtep", "RoDTEP"
    DRAWBACK = "drawback", "Duty drawback"


SOURCES = {Scheme.RODTEP: "Appendix 4R", Scheme.DRAWBACK: "the drawback schedule"}


def tariff_code(value):
    text = (value or "").strip().replace(" ", "").replace(".", "")
    if not text.isdigit() or len(text) != 8:
        raise ValidationError({"tariff_code": "A tariff line is its eight ITC-HS digits, 63053300."})
    return text


# -- The rate, as dated data --------------------------------------------------------------------------------------


class IncentiveRate(AuditModel):
    """What a scheme pays on a tariff line's exports, from a day: a share of the FOB, capped at so much a unit."""

    scheme = models.CharField(max_length=8, choices=Scheme.choices)
    tariff_code = models.CharField(max_length=8, help_text="The eight ITC-HS digits of the goods exported.")
    valid_from = models.DateField(help_text="Exports with a shipping bill dated on or after this day.")
    rate_percent = models.DecimalField(max_digits=6, decimal_places=3, help_text="Of the FOB value in rupees.")
    cap_per_unit = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True,
                                       help_text="Rupees a unit at most; blank where the line has no cap.")
    cap_unit = models.CharField(max_length=8, blank=True, help_text="The unit the cap is per, as the schedule "
                                                                    "says it: kg, pieces.")
    citation = models.CharField(max_length=255, help_text="The notification and its schedule entry.")
    confirmed = models.BooleanField(default=False, help_text="Confirmed by the accountant or the customs broker.")

    class Meta:
        ordering = ["scheme", "tariff_code", "-valid_from"]
        constraints = [
            models.UniqueConstraint(fields=["scheme", "tariff_code", "valid_from"], name="incentive_rate_once_a_day"),
            models.CheckConstraint(condition=Q(rate_percent__gte=0), name="incentive_rate_not_negative"),
            models.CheckConstraint(condition=Q(cap_per_unit__isnull=True) | Q(cap_per_unit__gt=0),
                                   name="incentive_cap_positive"),
        ]

    def __str__(self):
        cap = f", at most {self.cap_per_unit.normalize():f} a {self.cap_unit}" if self.cap_per_unit else ""
        return (f"{self.get_scheme_display()} {self.tariff_code} {self.rate_percent.normalize():f}%{cap} "
                f"from {self.valid_from:%d %b %Y}")

    def save(self, *args, **kwargs):
        self.tariff_code = tariff_code(self.tariff_code)
        self.cap_unit = (self.cap_unit or "").strip()
        if self.rate_percent is None or self.rate_percent < 0:
            raise ValidationError({"rate_percent": "A rate of nothing or more."})
        if self.cap_per_unit is not None and not self.cap_unit:
            raise ValidationError({"cap_unit": "Say what the cap is per: kg, pieces."})
        if not (self.citation or "").strip():
            raise ValidationError({"citation": "Say which notification the rate comes from."})
        if not self._state.adding:
            self.refuse_once_read("changed")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.refuse_once_read("deleted")
        return super().delete(*args, **kwargs)

    def refuse_once_read(self, doing):
        """The edit and the delete: a rate an incentive was booked at stands; a new one is a row from a later day."""
        booked = self.incentives.first()
        if booked is not None:
            raise ValidationError(f"{booked} was booked at this rate: it is not {doing}. Enter the new rate as a row "
                                  "from the day it applies.")

    @classmethod
    def on(cls, scheme, code, day):
        """The row in force for `scheme` and tariff line `code` on `day`, or None."""
        return cls.objects.filter(scheme=scheme, tariff_code=code, valid_from__lte=to_date(day)).order_by(
            "-valid_from").first()


# -- The incentive booked on a shipping bill ----------------------------------------------------------------------


def _settings_account(name, why):
    from .sales_settings import SalesSettings

    return SalesSettings.account(name, why)


class ExportIncentive(AuditModel):
    """
    RoDTEP or drawback receivable on one shipping bill for one tariff line, booked at its rate as it is made. What it
    booked is kept: the rate, the accounts, the figure. Never edited; voided while nothing has cleared it.
    """

    shipping_bill = models.ForeignKey("sales.ShippingBill", on_delete=models.PROTECT, related_name="incentives")
    scheme = models.CharField(max_length=8, choices=Scheme.choices)
    tariff_code = models.CharField(max_length=8, blank=True,
                                   help_text="The goods' eight ITC-HS digits; blank: the invoice's goods' own.")
    quantity = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True,
                                   help_text="Shipped, in the unit the rate's cap is per (the shipping bill's).")
    fob_inr = models.DecimalField(max_digits=18, decimal_places=2, blank=True,
                                  help_text="The FOB in rupees it is claimed on; blank: what the shipping bill has "
                                            "left under the scheme.")
    booked_on = models.DateField(blank=True, help_text="Blank: today at the plant.")
    rate = models.ForeignKey(IncentiveRate, on_delete=models.PROTECT, related_name="incentives", editable=False)
    rate_percent = models.DecimalField(max_digits=6, decimal_places=3, editable=False)
    cap_per_unit = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True, editable=False)
    cap_unit = models.CharField(max_length=8, blank=True, editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    receivable_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False)
    income_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    voided_on = models.DateField(null=True, blank=True, editable=False)
    void_reason = models.CharField(max_length=255, blank=True, editable=False)
    voided_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                     editable=False)

    class Meta:
        ordering = ["-booked_on", "-id"]
        verbose_name = "export incentive"
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="export_incentive_positive"),
            models.CheckConstraint(condition=Q(fob_inr__gt=0), name="export_incentive_fob_positive"),
            models.UniqueConstraint(fields=["shipping_bill", "scheme", "tariff_code"],
                                    condition=Q(voided_on__isnull=True), name="export_incentive_once_standing"),
        ]

    def __str__(self):
        return f"{self.get_scheme_display()} {self.amount} on {self.shipping_bill}"

    # -- figures --------------------------------------------------------
    def credited(self):
        """Credited on scrips that stand."""
        return sum((line.amount for line in self.scrip_lines.all() if line.scrip.status == ScripStatus.CREDITED), ZERO)

    def cleared(self, kind=None):
        return sum((row.amount for row in self.clearings.all()
                    if row.reversed_entry_id is None and (kind is None or row.kind == kind)), ZERO)

    def outstanding(self):
        """Still receivable: booked, less what scrips credited and what was received or written off."""
        if self.voided_on:
            return ZERO
        return round_money(self.amount - self.credited() - self.cleared())

    def unclaimed(self, besides=None):
        """What may still go on a scrip: outstanding, less what draft scrips (other than `besides`) name already."""
        drafts = sum((line.amount for line in self.scrip_lines.all()
                      if line.scrip.status == ScripStatus.DRAFT and line.pk != besides), ZERO)
        return self.outstanding() - drafts

    # -- booking --------------------------------------------------------
    @transaction.atomic
    def save(self, *args, **kwargs):
        if not self._state.adding:
            # Only its own steps write it, naming their fields; anything else is an edit of what it booked.
            if not kwargs.get("update_fields"):
                raise ValidationError(f"{self} is booked: void it and book it again.")
            return super().save(*args, **kwargs)
        self._book()
        super().save(*args, **kwargs)

    def _book(self):
        from .exports import ShippingBill

        numbering_first()
        bill = ShippingBill.objects.select_related("invoice").get(pk=self.shipping_bill_id)
        lock_rows(bill)
        invoice = bill.invoice
        name = f"SB {bill.sb_number}"
        if bill.fob is None or bill.customs_rate is None:
            raise ValidationError({"shipping_bill": f"Type the FOB value and the customs exchange rate on {name} "
                                                    "first, as customs assessed them."})
        if self.scheme == Scheme.DRAWBACK and bill.filed_under == "advance":
            raise ValidationError({"scheme": f"{name} is filed under an Advance Authorisation: the All Industry "
                                             "Rates of drawback do not apply to goods exported against one."})
        self.tariff_code = tariff_code(self.tariff_code or invoice_tariff(invoice))
        self.booked_on = to_date(self.booked_on) or timezone.localdate()
        if self.booked_on < bill.sb_date:
            raise ValidationError({"booked_on": f"{name} is dated {bill.sb_date:%d %b %Y}; nothing is booked on it "
                                                "before."})
        if self.booked_on > timezone.localdate():
            raise ValidationError({"booked_on": "That day has not come."})
        rate = IncentiveRate.on(self.scheme, self.tariff_code, bill.sb_date)
        scheme = Scheme(self.scheme).label
        if rate is None:
            raise ValidationError({"tariff_code": f"No {scheme} rate for {self.tariff_code} on {bill.sb_date:%d %b %Y}"
                                                  f": enter it from {SOURCES[self.scheme]}, with its source."})
        if not rate.rate_percent:
            raise ValidationError({"tariff_code": f"{rate}: the line earns nothing on {bill.sb_date:%d %b %Y}, so "
                                                  "there is nothing to book."})
        twin = ExportIncentive.objects.filter(shipping_bill=bill, scheme=self.scheme, tariff_code=self.tariff_code,
                                              voided_on__isnull=True).first()
        if twin is not None:
            raise ValidationError({"tariff_code": f"{twin} is booked already for {self.tariff_code}."})
        whole = bill.fob_inr()
        others = sum((row.fob_inr for row in ExportIncentive.objects.filter(
            shipping_bill=bill, scheme=self.scheme, voided_on__isnull=True)), ZERO)
        left = whole - others
        self.fob_inr = round_money(Decimal(self.fob_inr)) if self.fob_inr not in (None, "") else left
        if self.fob_inr <= 0 or self.fob_inr > left:
            raise ValidationError({"fob_inr": f"{name} is worth {whole} FOB in rupees, {left} of it not yet claimed "
                                              f"under {scheme}."})
        if rate.cap_per_unit is not None and (self.quantity is None or Decimal(self.quantity) <= 0):
            raise ValidationError({"quantity": f"The {scheme} rate for {self.tariff_code} is capped at "
                                               f"{rate.cap_per_unit.normalize():f} a {rate.cap_unit}: say how many "
                                               f"{rate.cap_unit} were shipped."})
        by_rate = self.fob_inr * rate.rate_percent / HUNDRED
        if rate.cap_per_unit is not None:
            by_rate = min(by_rate, Decimal(self.quantity) * rate.cap_per_unit)
        self.amount = round_money(to_the_rupee(by_rate))  # whole rupees, held at the column's two places
        if self.amount <= 0:
            raise ValidationError({"fob_inr": f"{scheme} on it comes to less than half a rupee: nothing to book."})
        self.rate, self.rate_percent, self.cap_per_unit, self.cap_unit = (rate, rate.rate_percent, rate.cap_per_unit,
                                                                          rate.cap_unit)
        why = f"{scheme} on {name} cannot be booked"
        self.receivable_account = _settings_account(f"{self.scheme}_receivable", why)
        self.income_account = _settings_account("export_incentive_income", why)
        memo = (f"{scheme} on {name} ({invoice.number}), {self.tariff_code} at {rate.rate_percent.normalize():f}%"
                f" of FOB {self.fob_inr}")[:255]
        entry = JournalEntry.objects.create(date=self.booked_on, reference=f"SB {bill.sb_number}", memo=memo)
        JournalLine.objects.create(entry=entry, account=self.receivable_account, debit=self.amount, description=memo)
        JournalLine.objects.create(entry=entry, account=self.income_account, credit=self.amount, description=memo)
        entry.post()
        self.journal_entry = entry

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is booked: void it instead.")

    @transaction.atomic
    @serialised("voided_on")
    @takes_back
    def void(self, reason="", on_date=None):
        """Booked wrong: its entry reversed, dated by correction_date, while nothing has cleared any of it."""
        if self.voided_on:
            raise ValidationError(f"{self} is void already.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why it is voided."})
        line = self.scrip_lines.exclude(scrip__status=ScripStatus.VOID).select_related("scrip").first()
        if line is not None:
            raise ValidationError(f"{self} is on scrip {line.scrip}: take it off, or void the scrip, first.")
        if self.clearings.filter(reversed_entry__isnull=True).exists():
            raise ValidationError(f"Some of {self} is received or written off: reverse that first.")
        day = correction_date(on_date, self.booked_on, f"{self} is not voided on", "it was booked")
        self.voided_entry = self.journal_entry.create_reversal(entry_date=day,
                                                               memo=f"Voided: {self.journal_entry.memo}"[:255])
        self.voided_on, self.void_reason = day, reason.strip()[:255]
        super().save(update_fields=["voided_on", "void_reason", "voided_entry", "updated_at"])
        return self

    @classmethod
    def stands_on_the_shipping_bill(cls, bill):
        """What freezes the shipping bill it is booked on (ShippingBill.refuse_once_read)."""
        return cls.objects.filter(shipping_bill=bill, voided_on__isnull=True).first()


def invoice_tariff(invoice):
    """The tariff line of the invoice's goods where they share one eight-digit code; blank otherwise."""
    codes = {(line.item.hsn_code or "").strip() for line in invoice.lines.select_related("item")
             if line.item_id}
    codes = {code for code in codes if len(code) == 8}
    return codes.pop() if len(codes) == 1 else ""


# -- Cleared: drawback into the bank, a shortfall written off ----------------------------------------------------


class ClearingKind(models.TextChoices):
    RECEIVED = "received", "Received"
    WRITTEN_OFF = "written_off", "Written off"


class IncentiveClearing(AuditModel):
    """Drawback customs paid into the bank, or what they never credited written off: reversed, never edited."""

    incentive = models.ForeignKey(ExportIncentive, on_delete=models.PROTECT, related_name="clearings", editable=False)
    kind = models.CharField(max_length=12, choices=ClearingKind.choices, editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    date = models.DateField(editable=False)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False,
                                help_text="The bank it came into, or the income the shortfall came off.")
    reference = models.CharField(max_length=64, blank=True, editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    reversed_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+", editable=False)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "export incentive cleared"
        verbose_name_plural = "export incentives cleared"
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="incentive_clearing_positive")]

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount} of {self.incentive}"

    def save(self, *args, **kwargs):
        if not self._state.adding and not kwargs.get("update_fields"):
            raise ValidationError(f"{self} is booked: reverse it and book it again.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is booked: reverse it.")

    @transaction.atomic
    @serialised("reversed_entry")
    @takes_back
    def reverse(self, on_date=None):
        """Booked wrong: its entry reversed, dated by correction_date; the incentive is receivable again."""
        if self.reversed_entry_id:
            raise ValidationError(f"{self} is reversed already.")
        day = correction_date(on_date, self.date, f"{self} is not reversed on", "it was booked")
        self.reversed_entry = self.journal_entry.create_reversal(entry_date=day,
                                                                 memo=f"Reversed: {self.journal_entry.memo}"[:255])
        super().save(update_fields=["reversed_entry", "updated_at"])
        return self


def _clear(incentive, kind, amount, account, day, reference, by, memo):
    entry = JournalEntry.objects.create(date=day, reference=(reference or f"SB {incentive.shipping_bill.sb_number}")
                                        [:64], memo=memo[:255])
    JournalLine.objects.create(entry=entry, account=account, debit=amount, description=memo[:255])
    JournalLine.objects.create(entry=entry, account=incentive.receivable_account, credit=amount,
                               description=memo[:255])
    entry.post()
    return IncentiveClearing.objects.create(incentive=incentive, kind=kind, amount=amount, date=day, account=account,
                                            reference=(reference or "")[:64], journal_entry=entry, created_by=by,
                                            updated_by=by)


def _held(incentive):
    lock_rows(incentive)
    return ExportIncentive.objects.select_related("shipping_bill").get(pk=incentive.pk)


@transaction.atomic
def receive_drawback(incentive, amount, bank_account, on_date=None, reference="", by=None):
    """Drawback customs paid into the bank: Dr bank / Cr drawback receivable, no more than is outstanding."""
    from apps.accounting.money import refuse_as_money_account

    incentive = _held(incentive)
    amount = round_money(Decimal(amount))
    if incentive.voided_on:
        raise ValidationError(f"{incentive} is void.")
    if incentive.scheme != Scheme.DRAWBACK:
        raise ValidationError(f"{incentive} comes as a duty credit scrip, not money: put it on the scrip.")
    if amount <= 0:
        raise ValidationError({"amount": "Say how much customs paid."})
    refuse_as_money_account(bank_account)
    left = incentive.unclaimed()
    if amount > left:
        raise ValidationError({"amount": f"{incentive} has {left} outstanding."})
    day = to_date(on_date) or timezone.localdate()
    if day < incentive.booked_on or day > timezone.localdate():
        raise ValidationError({"date": f"Received between {incentive.booked_on:%d %b %Y}, when it was booked, and "
                                       "today."})
    memo = f"Drawback received on SB {incentive.shipping_bill.sb_number}"
    return _clear(incentive, ClearingKind.RECEIVED, amount, bank_account, day, reference, by, memo)


@transaction.atomic
def write_off(incentive, reason="", on_date=None, by=None):
    """What customs never credited, written back off the income it was booked to: the whole of what is outstanding."""
    incentive = _held(incentive)
    if incentive.voided_on:
        raise ValidationError(f"{incentive} is void.")
    if not (reason or "").strip():
        raise ValidationError({"reason": "Say why it is written off."})
    left = incentive.unclaimed()
    if left <= 0:
        raise ValidationError(f"Nothing of {incentive} is outstanding" + (" beyond what draft scrips name." if
                                                                           incentive.outstanding() > 0 else "."))
    day = to_date(on_date) or timezone.localdate()
    if day < incentive.booked_on or day > timezone.localdate():
        raise ValidationError({"date": f"Written off between {incentive.booked_on:%d %b %Y}, when it was booked, "
                                       "and today."})
    memo = f"{incentive.get_scheme_display()} on SB {incentive.shipping_bill.sb_number} not credited: {reason.strip()}"
    return _clear(incentive, ClearingKind.WRITTEN_OFF, left, incentive.income_account, day, "", by, memo)


# -- The RoDTEP duty credit scrip ---------------------------------------------------------------------------------


class ScripStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    CREDITED = "credited", "Credited"
    VOID = "void", "Void"


class IncentiveScrip(AuditModel):
    """A RoDTEP duty credit e-scrip in the customs ledger: the shipping bills it credits, and what became of it."""

    CLOSED_STATES = (ScripStatus.CREDITED, ScripStatus.VOID)

    scrip_number = models.CharField(max_length=24, help_text="The e-scrip's number in the ICEGATE ledger.")
    scrip_date = models.DateField(help_text="The day customs generated it.")
    expires_on = models.DateField(help_text="Its last day of use, as the ledger shows it.")
    status = models.CharField(max_length=8, choices=ScripStatus.choices, default=ScripStatus.DRAFT, editable=False)
    account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                editable=False, help_text="RoDTEP scrips held, as the sales settings named it then.")
    journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+", editable=False)
    voided_on = models.DateField(null=True, blank=True, editable=False)
    void_reason = models.CharField(max_length=255, blank=True, editable=False)
    voided_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)

    class Meta:
        ordering = ["-scrip_date", "-id"]
        verbose_name = "RoDTEP scrip"
        permissions = [("credit_incentivescrip", "Can credit or void a RoDTEP scrip")]
        constraints = [models.UniqueConstraint(fields=["scrip_number"], condition=~Q(status="void"),
                                               name="incentive_scrip_number_standing")]

    def __str__(self):
        return f"Scrip {self.scrip_number}"

    def save(self, *args, **kwargs):
        if not self._state.adding and not kwargs.get("update_fields"):
            stored = IncentiveScrip.objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if stored and stored != ScripStatus.DRAFT:
                raise ValidationError(f"{self} is {stored}; it is not edited.")
        self.scrip_number = (self.scrip_number or "").strip().upper()
        if not self.scrip_number:
            raise ValidationError({"scrip_number": "Give the e-scrip's number."})
        if self.scrip_date and self.expires_on and to_date(self.expires_on) < to_date(self.scrip_date):
            raise ValidationError({"expires_on": "A scrip expires after the day it was made."})
        if self.scrip_date and to_date(self.scrip_date) > timezone.localdate():
            raise ValidationError({"scrip_date": "That day has not come."})
        if self.pk and self.scrip_date:
            # The edit path of the line's own check: no shipping bill it names was booked after it was made.
            later = (ExportIncentive.objects.filter(scrip_lines__scrip=self.pk, booked_on__gt=to_date(self.scrip_date))
                     .order_by("-booked_on").first())
            if later:
                raise ValidationError({"scrip_date": f"{later} was booked on {later.booked_on:%d %b %Y}, after the "
                                                     "scrip's date."})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != ScripStatus.DRAFT:
            raise ValidationError(f"{self} is {self.status}: void it instead.")
        with transaction.atomic():
            self.lines.all().delete()
            return super().delete(*args, **kwargs)

    def face(self):
        return sum((line.amount for line in self.lines.all()), ZERO)

    def used(self):
        return sum((use.face for use in self.uses.all() if use.reversed_entry_id is None), ZERO)

    def balance(self):
        return self.face() - self.used() if self.status == ScripStatus.CREDITED else ZERO

    @transaction.atomic
    @serialised("status")
    def credit(self, by=None):
        """Dr RoDTEP scrips / Cr RoDTEP receivable for each shipping bill it names, on the scrip's own date."""
        if self.status != ScripStatus.DRAFT:
            raise ValidationError(f"{self} is {self.status}.")
        lines = list(self.lines.select_related("incentive__shipping_bill").order_by("pk"))
        if not lines:
            raise ValidationError("Add the shipping bills it credits first: an empty scrip credits nothing.")
        lock_rows(*{line.incentive_id: line.incentive for line in lines}.values())
        day = to_date(self.scrip_date)
        for line in lines:
            incentive = ExportIncentive.objects.get(pk=line.incentive_id)
            if incentive.voided_on:
                raise ValidationError(f"{incentive} is void: take it off the scrip.")
            if day < incentive.booked_on:
                raise ValidationError({"scrip_date": f"{incentive} was booked on {incentive.booked_on:%d %b %Y}, after "
                                                     "the scrip's date."})
            left = incentive.unclaimed(besides=line.pk)
            if line.amount > left:
                raise ValidationError(f"{incentive} has {left} outstanding, less than the {line.amount} the scrip "
                                      "credits it.")
        account = _settings_account("rodtep_scrip", f"{self} cannot be credited")
        memo = f"RoDTEP scrip {self.scrip_number} credited"
        entry = JournalEntry.objects.create(date=day, reference=self.scrip_number[:64], memo=memo)
        JournalLine.objects.create(entry=entry, account=account, debit=sum((line.amount for line in lines), ZERO),
                                   description=memo)
        for line in lines:
            JournalLine.objects.create(entry=entry, account=line.incentive.receivable_account, credit=line.amount,
                                       description=f"{memo}: SB {line.incentive.shipping_bill.sb_number}"[:255])
        entry.post()
        self.status, self.account, self.journal_entry = ScripStatus.CREDITED, account, entry
        super().save(update_fields=["status", "account", "journal_entry", "updated_at"])
        return self

    @transaction.atomic
    @serialised("status")
    @takes_back
    def void(self, reason="", on_date=None):
        """Credited wrong: its entry reversed, dated by correction_date, while nothing has used it."""
        if self.status == ScripStatus.VOID:
            raise ValidationError(f"{self} is void already.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why the scrip is voided."})
        if self.uses.filter(reversed_entry__isnull=True).exists():
            raise ValidationError(f"{self} has been sold or used: reverse that first.")
        day = correction_date(on_date, self.scrip_date, f"{self} is not voided on", "it was made")
        if self.journal_entry_id:
            self.voided_entry = self.journal_entry.create_reversal(entry_date=day,
                                                                   memo=f"Voided: {self.journal_entry.memo}"[:255])
        self.status, self.voided_on, self.void_reason = ScripStatus.VOID, day, reason.strip()[:255]
        super().save(update_fields=["status", "voided_on", "void_reason", "voided_entry", "updated_at"])
        return self


class ScripLine(AuditModel):
    scrip = models.ForeignKey(IncentiveScrip, on_delete=models.CASCADE, related_name="lines")
    incentive = models.ForeignKey(ExportIncentive, on_delete=models.PROTECT, related_name="scrip_lines")
    amount = models.DecimalField(max_digits=18, decimal_places=2, blank=True,
                                 help_text="What the scrip credits on it; blank: all it has outstanding.")

    class Meta:
        ordering = ["scrip", "id"]
        constraints = [
            models.UniqueConstraint(fields=["scrip", "incentive"], name="scrip_line_once"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="scrip_line_positive"),
        ]

    def __str__(self):
        return f"{self.scrip} {self.incentive}"

    def locked_before_it(self):
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "scrip")

    @staticmethod
    def _fixed(scrip):
        return scrip.status != ScripStatus.DRAFT

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "scrip", lambda scrip: f"{scrip} is {scrip.status}: its lines are fixed.",
                               fixed=self._fixed)
        incentive = ExportIncentive.objects.select_related("shipping_bill").get(pk=self.incentive_id)
        lock_rows(incentive)
        if incentive.scheme != Scheme.RODTEP:
            raise ValidationError({"incentive": f"{incentive} is paid into the bank, not credited on a scrip."})
        if incentive.voided_on:
            raise ValidationError({"incentive": f"{incentive} is void."})
        # Asked here, where it is first known, and again at credit(): the scrip's date can be typed again until then.
        scrip_day = to_date(IncentiveScrip.objects.get(pk=self.scrip_id).scrip_date)
        if scrip_day < incentive.booked_on:
            raise ValidationError({"incentive": f"{incentive} was booked on {incentive.booked_on:%d %b %Y}, after "
                                                "the scrip's date."})
        left = incentive.unclaimed(besides=self.pk)
        self.amount = round_money(Decimal(self.amount)) if self.amount not in (None, "") else left
        if self.amount <= 0 or self.amount > left:
            raise ValidationError({"amount": f"{incentive} has {left} outstanding not named on another scrip."})
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "scrip", lambda scrip: f"{scrip} is {scrip.status}: void it instead.",
                               fixed=self._fixed)
        return super().delete(*args, **kwargs)


# -- What became of the scrip -------------------------------------------------------------------------------------


class UseKind(models.TextChoices):
    SOLD = "sold", "Sold"
    LAPSED = "lapsed", "Lapsed"
    DUTY = "duty", "Paid customs duty"


class ScripUse(AuditModel):
    """
    Part of a credited scrip sold, lapsed or spent on basic customs duty: Cr RoDTEP scrips at the face used.
    Reversed, never edited.
    """

    scrip = models.ForeignKey(IncentiveScrip, on_delete=models.PROTECT, related_name="uses", editable=False)
    kind = models.CharField(max_length=8, choices=UseKind.choices, editable=False)
    date = models.DateField(editable=False)
    face = models.DecimalField(max_digits=18, decimal_places=2, editable=False, help_text="Of the scrip used.")
    price = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
                                help_text="Sold: the money received.")
    bank_account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                     editable=False)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False,
                                help_text="Loss on scrips (sold, lapsed) or the duty payable it paid.")
    party = models.ForeignKey("core.Party", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                              editable=False, help_text="Who bought it, or the customs house it paid.")
    reference = models.CharField(max_length=64, blank=True, editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    reversed_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+", editable=False)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "RoDTEP scrip use"
        constraints = [
            models.CheckConstraint(condition=Q(face__gt=0), name="scrip_use_positive"),
            models.CheckConstraint(condition=Q(price__isnull=True) | Q(price__gt=0), name="scrip_use_price_positive"),
        ]

    def __str__(self):
        return f"{self.scrip} {self.get_kind_display().lower()} {self.face}"

    def save(self, *args, **kwargs):
        if not self._state.adding and not kwargs.get("update_fields"):
            raise ValidationError(f"{self} is booked: reverse it.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is booked: reverse it.")

    @transaction.atomic
    @serialised("reversed_entry")
    @takes_back
    def reverse(self, on_date=None):
        """Booked wrong: its entry reversed, dated by correction_date; the scrip holds it again."""
        if self.reversed_entry_id:
            raise ValidationError(f"{self} is reversed already.")
        day = correction_date(on_date, self.date, f"{self} is not reversed on", "it was booked")
        self.reversed_entry = self.journal_entry.create_reversal(entry_date=day,
                                                                 memo=f"Reversed: {self.journal_entry.memo}"[:255])
        super().save(update_fields=["reversed_entry", "updated_at"])
        return self


def _held_scrip(scrip, face, day, kind):
    """The scrip held and read again; `face` against its balance and `day` against its life, or refused in words."""
    lock_rows(scrip)
    scrip = IncentiveScrip.objects.get(pk=scrip.pk)
    if scrip.status != ScripStatus.CREDITED:
        raise ValidationError(f"{scrip} is {scrip.status}: only a credited scrip is sold or used.")
    if day < scrip.scrip_date:
        raise ValidationError({"date": f"{scrip} was made on {scrip.scrip_date:%d %b %Y}."})
    if day > timezone.localdate():
        raise ValidationError({"date": "That day has not come."})
    if kind != UseKind.LAPSED and day > scrip.expires_on:
        raise ValidationError({"date": f"{scrip} expired on {scrip.expires_on:%d %b %Y}: what is left lapses."})
    balance = scrip.balance()
    if face is not None and (face <= 0 or face > balance):
        raise ValidationError({"face": f"{scrip} has {balance} left."})
    return scrip, balance


def _use(scrip, kind, day, face, account, by, memo, lines, **kept):
    entry = JournalEntry.objects.create(date=day, reference=scrip.scrip_number[:64], memo=memo[:255])
    for account_of_line, debit, credit, party in lines:
        JournalLine.objects.create(entry=entry, account=account_of_line, debit=debit, credit=credit, party=party,
                                   description=memo[:255])
    JournalLine.objects.create(entry=entry, account=scrip.account, credit=face, description=memo[:255])
    entry.post()
    return ScripUse.objects.create(scrip=scrip, kind=kind, date=day, face=face, account=account, journal_entry=entry,
                                   created_by=by, updated_by=by, **kept)


@transaction.atomic
def sell(scrip, face, price, bank_account, on_date=None, buyer=None, reference="", by=None):
    """
    Part of the scrip transferred to another importer: Dr bank at the price, the difference from the face to loss on
    scrips (a premium credited there), Cr RoDTEP scrips at the face.
    """
    from apps.accounting.money import refuse_as_money_account

    face, price = round_money(Decimal(face)), round_money(Decimal(price))
    day = to_date(on_date) or timezone.localdate()
    scrip, _ = _held_scrip(scrip, face, day, UseKind.SOLD)
    if price <= 0:
        raise ValidationError({"price": "Say what the buyer paid."})
    refuse_as_money_account(bank_account)
    loss = _settings_account("scrip_loss", f"{scrip} cannot be sold")
    difference = face - price
    lines = [(bank_account, price, ZERO, None)]
    if difference:
        lines.append((loss, max(difference, ZERO), max(-difference, ZERO), None))
    memo = f"RoDTEP scrip {scrip.scrip_number}: {face} sold for {price}" + (f" to {buyer}" if buyer else "")
    return _use(scrip, UseKind.SOLD, day, face, loss, by, memo, lines, price=price, bank_account=bank_account,
                party=buyer, reference=(reference or "")[:64])


@transaction.atomic
def lapse(scrip, on_date=None, by=None):
    """What is left on the scrip after its last day, written off to loss on scrips."""
    day = to_date(on_date) or timezone.localdate()
    scrip, balance = _held_scrip(scrip, None, day, UseKind.LAPSED)
    if day <= scrip.expires_on:
        raise ValidationError({"date": f"{scrip} can be used until {scrip.expires_on:%d %b %Y}."})
    if balance <= 0:
        raise ValidationError(f"Nothing is left on {scrip}.")
    loss = _settings_account("scrip_loss", f"what is left on {scrip} cannot lapse")
    memo = f"RoDTEP scrip {scrip.scrip_number}: {balance} lapsed unused after {scrip.expires_on:%d %b %Y}"
    return _use(scrip, UseKind.LAPSED, day, balance, loss, by, memo, [(loss, balance, ZERO, None)])


def incentives_banked():
    """
    What drawback received and scrips sold moved into a bank, and the reversals that took them back
    (accounting.register_bank_movements): a bank statement line is matched to these, never posted again. Duty paid by
    a scrip and a write-off move no money.
    """
    received = IncentiveClearing.objects.filter(kind=ClearingKind.RECEIVED)
    sold = ScripUse.objects.filter(kind=UseKind.SOLD)
    return JournalEntry.objects.filter(
        Q(pk__in=received.values("journal_entry")) | Q(pk__in=sold.values("journal_entry"))
        | Q(pk__in=received.filter(reversed_entry__isnull=False).values("reversed_entry"))
        | Q(pk__in=sold.filter(reversed_entry__isnull=False).values("reversed_entry")))


def spend_on_duty(scrip, face, on_date, payable_account, party, reference="", by=None):
    """
    Part of the scrip spent on basic customs duty: Dr the duty payable (the customs house's account) / Cr RoDTEP
    scrips. Asked inside a transaction its caller opened, the one that records which duty bill it paid
    (purchasing.licences.pay_duty_with_scrip); refused outside one, and no sales screen or route offers it.
    """
    from apps.core.models import in_a_transaction_it_opened

    if not in_a_transaction_it_opened():
        raise ValidationError("Scrip pays customs duty on a bill of entry's duty bill, from the bill of entry.")
    face = round_money(Decimal(face))
    day = to_date(on_date) or timezone.localdate()
    scrip, _ = _held_scrip(scrip, face, day, UseKind.DUTY)
    memo = f"RoDTEP scrip {scrip.scrip_number}: {face} paid basic customs duty" + (f", {reference}" if reference
                                                                                     else "")
    return _use(scrip, UseKind.DUTY, day, face, payable_account, by, memo, [(payable_account, face, ZERO, party)],
                party=party, reference=(reference or "")[:64])
