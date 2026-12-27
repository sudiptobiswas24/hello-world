"""
Duty-free imports against an export obligation (L37): Advance Authorisation and EPCG licences.

**The licence.** DGFT issues it with a number (ten digits), a date and a port of registration. Goods imported under it
clear without basic customs duty or the surcharge on it, and without IGST where the licence's exemption covers it:
each bill of entry under the licence keeps what was foregone, line by line (imports.BillOfEntry.compute). In return
the plant must export:

- an Advance Authorisation: its export product, so much of it (the quantity) and worth so much free on board (the
  value), within the period from its issue; the inputs it may bring in duty-free are capped by CIF value and
  quantity, and a bill of entry past either is refused as it posts;
- an EPCG licence (capital goods): so many times the duties, taxes and cess saved, within the period, at least a
  share of it within the first block of years. The duty saved is what the bills of entry under it foregone; until
  one posts, what the licence states it authorised.

The period, the multiple and the block are dated data (ObligationRule), read on the day the licence was issued and
kept on it; the licence's own end, as the authorisation or an extension states it, wins.

**What discharges it.** Each export is a shipping bill filed under the licence's scheme (sales.ShippingBill
filed_under), recorded against the licence with the FOB in rupees and, for an Advance Authorisation, the quantity
it counts (LicenceExport). A shipping bill's FOB is not counted twice across licences. A licence near the end of
its period, or an EPCG licence near the end of its first block, still short, is listed (obligations()).

**Redeemed.** Once the obligation is met, the export obligation discharge certificate (EODC) DGFT issues redeems it;
a redeemed licence takes no imports or exports, and is reopened (the EODC withdrawn) to correct one.

**Scrip paying duty.** A RoDTEP scrip (sales.incentives) pays basic customs duty on a bill of entry's duty bill:
pay_duty_with_scrip books the scrip's use and keeps which bill it paid (BillScripPayment), which the bill counts as
settled; reversed, the bill owes it again.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.models import round_money
from apps.accounting.restatement import AsksTheRestatement, refuse_behind_a_restatement
from apps.core.models import AuditModel, lock_rows, serialised, to_date

ZERO = Decimal("0")
HUNDRED = Decimal("100")


def add_months(day, months):
    from apps.sales.exports import add_months as later

    return later(day, months)


class LicenceKind(models.TextChoices):
    ADVANCE = "advance", "Advance Authorisation"
    EPCG = "epcg", "EPCG"


# -- The period and the multiple, as dated data -------------------------------------------------------------------


# The rules loaded with the tables (purchasing 0002_squashed_2026_special keeps its own frozen copy); unconfirmed
# until the accountant or the DGFT consultant confirms each.
RULES = [
    {"kind": "advance", "valid_from": "2023-04-01", "months": 18, "multiple": None, "first_block_months": None,
     "first_block_percent": None, "confirmed": False,
     "citation": "Foreign Trade Policy 2023, chapter 4 and its Handbook of Procedures: an Advance Authorisation's "
                 "export obligation fulfilled within 18 months from its date of issue (paragraph to be confirmed)"},
    {"kind": "epcg", "valid_from": "2023-04-01", "months": 72, "multiple": "6", "first_block_months": 48,
     "first_block_percent": "50", "confirmed": False,
     "citation": "Foreign Trade Policy 2023, para 5.01(c): six times the duties, taxes and cess saved, within six "
                 "years from the date of issue; block-wise, at least half in years one to four (Handbook of "
                 "Procedures, paragraph to be confirmed)"},
]


class ObligationRule(AuditModel):
    """How long a licence of a kind issued from a day has to export, and (EPCG) how many times the duty saved."""

    kind = models.CharField(max_length=8, choices=LicenceKind.choices)
    valid_from = models.DateField(help_text="Licences issued on or after this day.")
    months = models.PositiveSmallIntegerField(help_text="From the date of issue.")
    multiple = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True,
                                   help_text="EPCG: the obligation is this many times the duty saved.")
    first_block_months = models.PositiveSmallIntegerField(null=True, blank=True,
                                                          help_text="EPCG: the first block of the period.")
    first_block_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                              help_text="EPCG: the share of the obligation due by its end.")
    citation = models.CharField(max_length=255)
    confirmed = models.BooleanField(default=False, help_text="Confirmed by the accountant or the DGFT consultant.")

    class Meta:
        ordering = ["kind", "-valid_from"]
        constraints = [
            models.UniqueConstraint(fields=["kind", "valid_from"], name="obligation_rule_once_a_day"),
            models.CheckConstraint(condition=Q(months__gt=0), name="obligation_rule_months_positive"),
        ]

    def __str__(self):
        times = f"{self.multiple.normalize():f} times the duty saved in " if self.multiple else ""
        return f"{self.get_kind_display()}: {times}{self.months} months, issued from {self.valid_from:%d %b %Y}"

    def save(self, *args, **kwargs):
        if not self.months or self.months <= 0:
            raise ValidationError({"months": "A period of some months."})
        if not (self.citation or "").strip():
            raise ValidationError({"citation": "Say where the rule comes from."})
        if self.kind == LicenceKind.EPCG and not self.multiple:
            raise ValidationError({"multiple": "An EPCG obligation is a multiple of the duty saved."})
        if (self.first_block_months is None) != (self.first_block_percent is None):
            raise ValidationError({"first_block_percent": "A first block has its months and its share together."})
        if not self._state.adding:
            self.refuse_once_read("changed")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.refuse_once_read("deleted")
        return super().delete(*args, **kwargs)

    def refuse_once_read(self, doing):
        licence = self.licences.first()
        if licence is not None:
            raise ValidationError(f"{licence} was issued under this rule: it is not {doing}. A new rule is a row from "
                                  "the day it applies.")

    @classmethod
    def on(cls, kind, day):
        return cls.objects.filter(kind=kind, valid_from__lte=to_date(day)).order_by("-valid_from").first()


# -- The licence --------------------------------------------------------------------------------------------------


class LicenceStatus(models.TextChoices):
    OPEN = "open", "Open"
    REDEEMED = "redeemed", "Redeemed"


class Licence(AuditModel):
    kind = models.CharField(max_length=8, choices=LicenceKind.choices)
    number = models.CharField(max_length=10, unique=True, help_text="The authorisation's ten-digit number.")
    issued_on = models.DateField()
    applied_on = models.DateField(null=True, blank=True,
                                  help_text="The day the application was filed: exports from it count.")
    port_code = models.CharField(max_length=6, help_text="The port of registration, six characters (INNSA1).")
    imports_until = models.DateField(null=True, blank=True,
                                     help_text="The last day goods may be imported under it, as it states.")
    exempts_igst = models.BooleanField(default=True, help_text="Its exemption covers IGST on the imports as well as "
                                                               "basic customs duty.")
    export_product = models.CharField(max_length=255, blank=True)
    eo_value = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True,
                                   help_text="Advance Authorisation: the FOB value to export, in rupees.")
    eo_quantity = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True,
                                      help_text="Advance Authorisation: the quantity of the product to export.")
    eo_unit = models.ForeignKey("core.UnitOfMeasure", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="+")
    import_cif = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True,
                                     help_text="Advance Authorisation: the CIF value of inputs allowed, in rupees.")
    import_quantity = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True,
                                          help_text="Advance Authorisation: the quantity of inputs allowed.")
    import_unit = models.ForeignKey("core.UnitOfMeasure", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    duty_saved_authorised = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True,
                                                help_text="EPCG: the duty saved the licence states, in rupees.")
    eo_ends = models.DateField(blank=True, help_text="The obligation's last day; blank: as the rule in force on "
                                                     "the day of issue has it.")
    extension_reference = models.CharField(max_length=64, blank=True,
                                           help_text="The DGFT letter that extended the period, if one did.")
    rule = models.ForeignKey(ObligationRule, null=True, blank=True, on_delete=models.PROTECT,
                             related_name="licences", editable=False)
    multiple = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, editable=False)
    first_block_ends = models.DateField(null=True, blank=True, editable=False)
    first_block_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, editable=False)
    status = models.CharField(max_length=8, choices=LicenceStatus.choices, default=LicenceStatus.OPEN,
                              editable=False)
    eodc_number = models.CharField(max_length=32, blank=True, editable=False)
    redeemed_on = models.DateField(null=True, blank=True, editable=False)
    reopened_because = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["eo_ends", "id"]
        verbose_name = "export licence"
        permissions = [("redeem_licence", "Can redeem or reopen an export licence")]
        constraints = [
            models.CheckConstraint(condition=Q(eo_value__isnull=True) | Q(eo_value__gt=0), name="licence_eo_positive"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.number}"

    # -- the document ---------------------------------------------------
    def save(self, *args, **kwargs):
        self.number = (self.number or "").strip()
        if not self.number.isdigit() or len(self.number) != 10:
            raise ValidationError({"number": "An authorisation number is its ten digits."})
        self.port_code = (self.port_code or "").strip().upper()
        if len(self.port_code) != 6 or not self.port_code.isalnum():
            raise ValidationError({"port_code": "A port code is six letters and digits, INNSA1."})
        self.issued_on = to_date(self.issued_on)
        if self.issued_on > timezone.localdate():
            raise ValidationError({"issued_on": "That day has not come."})
        if self.applied_on and to_date(self.applied_on) > self.issued_on:
            raise ValidationError({"applied_on": "Applied for before it was issued."})
        if self.imports_until and to_date(self.imports_until) < self.issued_on:
            raise ValidationError({"imports_until": "Imports end after it was issued."})
        if self.kind == LicenceKind.ADVANCE:
            if not self.eo_value:
                raise ValidationError({"eo_value": "Give the FOB value the authorisation has to export."})
            if self.duty_saved_authorised is not None:
                raise ValidationError({"duty_saved_authorised": "An Advance Authorisation's obligation is its value "
                                                                "and quantity, not a multiple of duty."})
        else:
            if not self.duty_saved_authorised or self.duty_saved_authorised <= 0:
                raise ValidationError({"duty_saved_authorised": "Give the duty saved the EPCG licence states."})
            if self.eo_value or self.eo_quantity or self.import_cif or self.import_quantity:
                raise ValidationError({"eo_value": "An EPCG obligation is a multiple of the duty saved: it names no "
                                                   "value, quantity or inputs of its own."})
        for amount, unit in (("eo_quantity", "eo_unit"), ("import_quantity", "import_unit")):
            if getattr(self, amount) is not None and not getattr(self, f"{unit}_id"):
                raise ValidationError({unit: "Say what the quantity is in."})
            if getattr(self, amount) is not None and getattr(self, amount) <= 0:
                raise ValidationError({amount: "A quantity above nothing."})
        with transaction.atomic():
            stored = None
            if not self._state.adding:
                stored = Licence.objects.get(pk=self.pk)
                lock_rows(stored)
                if stored.status != LicenceStatus.OPEN:
                    raise ValidationError(f"{self} is redeemed: reopen it to change it.")
                if (stored.kind, stored.issued_on) != (self.kind, self.issued_on) and self.recorded_under():
                    raise ValidationError({"issued_on": f"Imports or exports are recorded under {self}: its kind and "
                                                        "date of issue stand."})
                self._refuse_under_what_is_recorded(stored)
            if stored is None or (stored.kind, stored.issued_on) != (self.kind, self.issued_on) or not self.eo_ends:
                rule = ObligationRule.on(self.kind, self.issued_on)
                if rule is None:
                    raise ValidationError({"issued_on": f"No rule says how long an {self.get_kind_display()} issued "
                                                        f"on {self.issued_on:%d %b %Y} has to export: enter it."})
                self.rule, self.multiple = rule, rule.multiple
                self.first_block_percent = rule.first_block_percent
                self.first_block_ends = (add_months(self.issued_on, rule.first_block_months)
                                         if rule.first_block_months else None)
                if not self.eo_ends or (stored is not None and stored.eo_ends == self.eo_ends):
                    self.eo_ends = add_months(self.issued_on, rule.months)
            self.eo_ends = to_date(self.eo_ends)
            if self.eo_ends <= self.issued_on:
                raise ValidationError({"eo_ends": "The obligation ends after the licence was issued."})
            if stored is not None and self.eo_ends < max(
                    (row.shipping_bill.sb_date for row in self.exports.select_related("shipping_bill")),
                    default=self.eo_ends):
                raise ValidationError({"eo_ends": "An export recorded under it is dated after that day."})
            super().save(*args, **kwargs)

    def recorded_under(self):
        return self.entries.exists() or self.exports.exists()

    def _refuse_under_what_is_recorded(self, stored):
        """
        The edit holds what the paths under it hold. Quantities already counted in its units are not read in others;
        exports recorded with (or without) a quantity keep an obligation that counts one (or none), as LicenceExport
        asks of each; and the caps on inputs are not set below what bills of entry cleared, the check a bill of entry
        is refused by as it posts (refuse_past_its_inputs). The obligation's value and quantity may fall below what is
        discharged: an export past the obligation is allowed as it is recorded, so the edit allows it too.
        """
        if not self.recorded_under():
            return
        for unit in ("import_unit", "eo_unit"):
            if getattr(stored, f"{unit}_id") != getattr(self, f"{unit}_id"):
                raise ValidationError({unit: f"Imports or exports are recorded under {self}, counted in its units: "
                                             "they stand."})
        if (stored.eo_quantity is None) != (self.eo_quantity is None) and self.exports.exists():
            raise ValidationError({"eo_quantity": f"Exports are recorded under {self} "
                                                  f"{'with' if stored.eo_quantity is not None else 'without'} a "
                                                  "quantity: whether its obligation counts one stands."})
        if (stored.import_cif, stored.import_quantity) != (self.import_cif, self.import_quantity):
            self.refuse_past_its_inputs()

    def delete(self, *args, **kwargs):
        if self.recorded_under():
            raise ValidationError(f"Imports or exports are recorded under {self}: it is not deleted.")
        return super().delete(*args, **kwargs)

    # -- figures --------------------------------------------------------
    def imported_lines(self, replacing=None):
        """The posted bills of entry's lines under it; less those of the entry `replacing` names (a re-assessment
        being posted supersedes it, so it is not counted beside the one that replaces it)."""
        from .imports import BillOfEntryLine, EntryStatus

        lines = BillOfEntryLine.objects.filter(entry__licence=self, entry__status=EntryStatus.POSTED)
        return lines.exclude(entry_id=replacing) if replacing else lines

    def imported(self, replacing=None):
        """{cif, quantity, duty_saved} over the posted bills of entry under it (less the one `replacing` names)."""
        rows = list(self.imported_lines(replacing))
        return {
            "cif": sum((row.assessable_value for row in rows), ZERO),
            "quantity": sum((row.quantity for row in rows), ZERO),
            "duty_saved": sum((row.bcd_foregone + row.sws_foregone + row.igst_foregone for row in rows), ZERO),
            "entries": len({row.entry_id for row in rows}),
        }

    def refuse_past_its_inputs(self, lines=(), cif=ZERO, replacing=None):
        """
        The one check of an Advance Authorisation's inputs against its caps (CIF value, and quantity in its unit),
        asked by a bill of entry as it posts (its `lines` and their `cif`; the entry it re-assesses, `replacing`, not
        counted beside it) and by the licence itself as its caps are edited (nothing added: what is cleared under
        it already, against the caps as they now read). The licence is held by the caller.
        """
        counted = self.imported_lines(replacing)
        if self.import_quantity is not None:
            for line in lines:
                if line.receipt_line.order_line.uom_id != self.import_unit_id:
                    raise ValidationError(f"{line} is in {line.receipt_line.order_line.uom.code}; {self} counts "
                                          f"its inputs in {self.import_unit.code}.")
            stray = counted.exclude(receipt_line__order_line__uom_id=self.import_unit_id).select_related(
                "entry", "receipt_line__order_line__uom").first()
            if stray is not None:
                raise ValidationError({"import_quantity": f"{stray.entry} cleared goods under {self} in "
                                                          f"{stray.receipt_line.order_line.uom.code}: its inputs are "
                                                          f"not counted in {self.import_unit.code}."})
        before = self.imported(replacing)
        quantity = sum((line.quantity for line in lines), ZERO)
        if self.import_cif is not None and before["cif"] + cif > self.import_cif:
            if lines:
                raise ValidationError(f"{self} allows inputs of {self.import_cif} CIF; {before['cif']} is cleared "
                                      f"under it, and this bill of entry's {cif} would take it past.")
            raise ValidationError({"import_cif": f"{before['cif']} CIF is cleared under {self} already: its cap is "
                                                 "not set below it."})
        if self.import_quantity is not None and before["quantity"] + quantity > self.import_quantity:
            if lines:
                raise ValidationError(f"{self} allows {self.import_quantity.normalize():f} {self.import_unit.code} "
                                      f"of inputs; {before['quantity'].normalize():f} is cleared under it, and this "
                                      f"bill of entry's {quantity.normalize():f} would take it past.")
            raise ValidationError({"import_quantity": f"{before['quantity'].normalize():f} "
                                                      f"{self.import_unit.code} of inputs is cleared under {self} "
                                                      "already: its cap is not set below it."})

    def obligation_value(self, imported=None):
        """In rupees FOB: an Advance Authorisation's value; EPCG's multiple of the duty its imports saved."""
        if self.kind == LicenceKind.ADVANCE:
            return self.eo_value
        imported = imported or self.imported()
        saved = imported["duty_saved"] if imported["entries"] else self.duty_saved_authorised
        return round_money(saved * (self.multiple or ZERO))

    def discharged(self, by=None):
        """{value, quantity} the exports recorded under it count, those shipped by `by` where it is given."""
        rows = [row for row in self.exports.select_related("shipping_bill")
                if by is None or row.shipping_bill.sb_date <= by]
        return {"value": sum((row.fob_inr for row in rows), ZERO),
                "quantity": sum((row.quantity or ZERO for row in rows), ZERO)}

    def position(self, as_of=None):
        """Everything the screens and the list near the end read: the obligation, what discharged it, what is left."""
        as_of = to_date(as_of) or timezone.localdate()
        imported = self.imported()
        obligation = self.obligation_value(imported)
        done = self.discharged()
        value_left = max(obligation - done["value"], ZERO)
        quantity_left = max(self.eo_quantity - done["quantity"], ZERO) if self.eo_quantity is not None else None
        block_due = block_short = None
        if self.first_block_ends and self.first_block_percent is not None:
            block_due = round_money(obligation * self.first_block_percent / HUNDRED)
            block_short = max(block_due - self.discharged(by=self.first_block_ends)["value"], ZERO)
        addition = None
        if self.kind == LicenceKind.ADVANCE and imported["cif"]:
            addition = ((done["value"] - imported["cif"]) * HUNDRED / imported["cif"]).quantize(Decimal("0.01"))
        return {
            "imported_cif": imported["cif"], "imported_quantity": imported["quantity"],
            "duty_saved": imported["duty_saved"], "obligation_value": obligation,
            "discharged_value": done["value"], "discharged_quantity": done["quantity"],
            "value_left": value_left, "quantity_left": quantity_left,
            "first_block_due": block_due, "first_block_short": block_short,
            "value_addition": addition, "days_left": (self.eo_ends - as_of).days,
            "met": value_left == 0 and not quantity_left,
        }

    # -- redeemed and reopened -------------------------------------------
    @transaction.atomic
    @serialised("status")
    def redeem(self, eodc_number="", on_date=None):
        """The obligation met and DGFT's discharge certificate in hand: closed to further imports and exports."""
        if self.status != LicenceStatus.OPEN:
            raise ValidationError(f"{self} is redeemed already.")
        eodc = (eodc_number or "").strip()
        if not eodc:
            raise ValidationError({"eodc_number": "Give the number of the discharge certificate DGFT issued."})
        day = to_date(on_date) or timezone.localdate()
        if day < self.issued_on or day > timezone.localdate():
            raise ValidationError({"date": f"Redeemed between {self.issued_on:%d %b %Y}, its issue, and today."})
        position = self.position()
        if not position["met"]:
            short = f"{position['value_left']} FOB in rupees"
            if position["quantity_left"]:
                short += f" and {position['quantity_left'].normalize():f} {self.eo_unit.code}"
            raise ValidationError(f"{self} is {short} short of its obligation: it is not redeemed.")
        self.status, self.eodc_number, self.redeemed_on = LicenceStatus.REDEEMED, eodc[:32], day
        super().save(update_fields=["status", "eodc_number", "redeemed_on", "updated_at"])
        return self

    @transaction.atomic
    @serialised("status")
    def reopen(self, reason=""):
        """Redeemed in error, or the certificate withdrawn: open again, for an import or an export to be corrected."""
        if self.status != LicenceStatus.REDEEMED:
            raise ValidationError(f"{self} is open.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why it is reopened."})
        self.status, self.eodc_number, self.redeemed_on = LicenceStatus.OPEN, "", None
        self.reopened_because = reason.strip()[:255]
        super().save(update_fields=["status", "eodc_number", "redeemed_on", "reopened_because", "updated_at"])
        return self


def refuse_unless_open(licence, doing):
    """One check for every import and export path under a licence, forward and back."""
    if licence is not None and licence.status != LicenceStatus.OPEN:
        raise ValidationError(f"{licence} is redeemed: {doing}. Reopen it first.")


# -- The exports that discharge it --------------------------------------------------------------------------------


class LicenceExport(AuditModel):
    licence = models.ForeignKey(Licence, on_delete=models.PROTECT, related_name="exports")
    shipping_bill = models.ForeignKey("sales.ShippingBill", on_delete=models.PROTECT, related_name="licence_exports")
    fob_inr = models.DecimalField(max_digits=18, decimal_places=2, blank=True,
                                  help_text="The FOB in rupees it counts; blank: what the shipping bill has left.")
    quantity = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True,
                                   help_text="Advance Authorisation: how much of the product, in its unit.")

    class Meta:
        ordering = ["licence", "id"]
        verbose_name = "export under a licence"
        constraints = [
            models.UniqueConstraint(fields=["licence", "shipping_bill"], name="licence_export_once"),
            models.CheckConstraint(condition=Q(fob_inr__gt=0), name="licence_export_fob_positive"),
        ]

    def __str__(self):
        return f"{self.shipping_bill} under {self.licence}"

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.sales.exports import ShippingBill

        if not self._state.adding:
            stored = LicenceExport.objects.get(pk=self.pk)
            if (stored.licence_id, stored.shipping_bill_id) != (self.licence_id, self.shipping_bill_id):
                raise ValidationError({"shipping_bill": "An export stays on its licence and shipping bill: remove it "
                                                        "and record it again."})
        licence = Licence.objects.get(pk=self.licence_id)
        bill = ShippingBill.objects.select_related("invoice").get(pk=self.shipping_bill_id)
        lock_rows(licence, bill)
        refuse_unless_open(licence, "no export is recorded under it")
        name = f"SB {bill.sb_number}"
        if bill.filed_under != licence.kind:
            raise ValidationError({"shipping_bill": f"{name} was not filed under an {licence.get_kind_display()}: "
                                                    "only a bill filed under it discharges it."})
        whole = bill.fob_inr()
        if whole is None:
            raise ValidationError({"shipping_bill": f"Type the FOB value and the customs rate on {name} first."})
        start = licence.applied_on or licence.issued_on
        if bill.sb_date < start:
            raise ValidationError({"shipping_bill": f"{name} is dated {bill.sb_date:%d %b %Y}, before {licence} was "
                                                    f"{'applied for' if licence.applied_on else 'issued'}."})
        if bill.sb_date > licence.eo_ends:
            raise ValidationError({"shipping_bill": f"{name} is dated after {licence}'s obligation ended on "
                                                    f"{licence.eo_ends:%d %b %Y}."})
        others = sum((row.fob_inr for row in LicenceExport.objects.filter(shipping_bill=bill).exclude(pk=self.pk)),
                     ZERO)
        left = whole - others
        self.fob_inr = round_money(Decimal(self.fob_inr)) if self.fob_inr not in (None, "") else left
        if self.fob_inr <= 0 or self.fob_inr > left:
            raise ValidationError({"fob_inr": f"{name} is worth {whole} FOB in rupees, {left} of it not counted "
                                              "under another licence."})
        if licence.eo_quantity is not None and (self.quantity is None or Decimal(self.quantity) <= 0):
            raise ValidationError({"quantity": f"Say how many {licence.eo_unit.code} of {licence}'s product {name} "
                                               "shipped."})
        if licence.eo_quantity is None and self.quantity is not None:
            raise ValidationError({"quantity": f"{licence}'s obligation counts value alone."})
        if self.quantity is not None:
            # Where the goods are invoiced in the obligation's own unit, no more is counted than the bill shipped.
            lines = [line for line in bill.invoice.lines.select_related("item")
                     if line.item_id and line.item.uom_id == licence.eo_unit_id]
            if lines:
                shipped = sum((line.quantity for line in lines), ZERO)
                counted = sum((row.quantity or ZERO for row in LicenceExport.objects.filter(
                    shipping_bill=bill, licence__eo_unit=licence.eo_unit_id).exclude(pk=self.pk)), ZERO)
                if counted + Decimal(self.quantity) > shipped:
                    raise ValidationError({"quantity": f"{name} shipped {shipped.normalize():f} {licence.eo_unit.code}; "
                                                       f"{counted.normalize():f} of it is counted under another "
                                                       "licence."})
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        lock_rows(self.licence)
        refuse_unless_open(Licence.objects.get(pk=self.licence_id), "its exports stand")
        return super().delete(*args, **kwargs)

    @classmethod
    def stands_on_the_shipping_bill(cls, bill):
        """What freezes the shipping bill it counts (sales.ShippingBill.refuse_once_read)."""
        return cls.objects.filter(shipping_bill=bill).select_related("licence").first()


def obligations(as_of=None, within_days=90):
    """
    Open licences still short whose obligation ends within `within_days` of `as_of` (or has ended), or whose first
    block does: the nearer due first.
    """
    as_of = to_date(as_of) or timezone.localdate()
    rows = []
    for licence in Licence.objects.filter(status=LicenceStatus.OPEN).select_related("eo_unit").order_by("pk"):
        position = licence.position(as_of)
        due = []
        if (position["value_left"] or position["quantity_left"]) and position["days_left"] <= within_days:
            due.append((licence.eo_ends, "obligation"))
        if position["first_block_short"] and (licence.first_block_ends - as_of).days <= within_days \
                and as_of <= licence.eo_ends:
            due.append((licence.first_block_ends, "first block"))
        if not due:
            continue
        day, what = min(due)
        rows.append(position | {
            "id": licence.pk, "licence": licence.pk, "number": licence.number, "kind": licence.kind,
            "kind_label": licence.get_kind_display(), "issued_on": licence.issued_on, "eo_ends": licence.eo_ends,
            "first_block_ends": licence.first_block_ends, "eo_quantity": licence.eo_quantity,
            "eo_unit": licence.eo_unit.code if licence.eo_unit_id else "", "due": day, "what": what,
            "days_to_due": (day - as_of).days,
        })
    rows.sort(key=lambda row: (row["due"], row["number"]))
    return rows


# -- A RoDTEP scrip paying basic customs duty ---------------------------------------------------------------------


class BillScripPayment(AsksTheRestatement, AuditModel):
    """
    Which duty bill a scrip's use paid: the bill counts it settled while the use stands.

    It changes what the bill has open on its day, so it asks the restatement as every settlement does (O881): made,
    on its date (AsksTheRestatement), and taken back, on the day its use is reversed (reverse()). A duty bill is
    raised in rupees (O966), and neither ask refuses one raised since; both refuse for a duty bill raised before that
    in a customs party's foreign default currency, which stays as posted.
    """

    RESTATES = ("bill",)

    bill = models.ForeignKey("purchasing.Bill", on_delete=models.PROTECT, related_name="scrip_payments",
                             editable=False)
    use = models.OneToOneField("sales.ScripUse", on_delete=models.PROTECT, related_name="bill_payment",
                               editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    date = models.DateField(editable=False)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "duty paid by scrip"
        verbose_name_plural = "duty paid by scrip"
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="bill_scrip_payment_positive")]

    def __str__(self):
        return f"{self.amount} of {self.bill} paid by {self.use.scrip}"

    def standing(self):
        return self.use.reversed_entry_id is None

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(f"{self} is booked: reverse it.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is booked: reverse it.")

    @transaction.atomic
    def reverse(self, on_date=None):
        """
        Booked wrong: the scrip's use reversed (dated by correction_date there); the bill owes it again from the
        reversal's day, which asks the restatement as the payment did (O881). Asked once that day is known, inside
        this transaction: refused, nothing is reversed.
        """
        lock_rows(self.bill)
        use = self.use.reverse(on_date=on_date)
        taken_back_on = use.reversed_entry.date
        refuse_behind_a_restatement([self.bill], taken_back_on,
                                    f"{self._words()} is not taken back on {taken_back_on}")
        return use


@transaction.atomic
def pay_duty_with_scrip(bill, scrip, amount, on_date=None, by=None):
    """
    Basic customs duty on a bill of entry's duty bill paid from a RoDTEP scrip: no more than the bill owes, nor than
    its basic customs duty less scrip already on it (the scrip pays that duty alone).
    """
    from apps.sales.incentives import spend_on_duty

    from .imports import BillOfEntry, EntryStatus

    lock_rows(bill)
    entry = BillOfEntry.objects.filter(duty_bill=bill).first()
    if entry is None:
        raise ValidationError({"bill": f"{bill} is not a bill of entry's duty bill: a scrip pays customs duty alone."})
    if entry.status != EntryStatus.POSTED:
        raise ValidationError({"bill": f"{entry} is {entry.status}."})
    amount = round_money(Decimal(amount))
    if amount <= 0:
        raise ValidationError({"amount": "Say how much of the scrip pays the duty."})
    due = bill.amount_due()
    if amount > due:
        raise ValidationError({"amount": f"{bill} owes {due}."})
    bcd = entry.totals()["bcd"]
    already = sum((row.amount for row in bill.scrip_payments.select_related("use") if row.standing()), ZERO)
    if amount > bcd - already:
        raise ValidationError({"amount": f"{entry} assessed basic customs duty of {bcd}, {bcd - already} of it not "
                                         "yet paid by scrip: a scrip pays that duty alone."})
    day = to_date(on_date) or timezone.localdate()
    if day < to_date(bill.bill_date):
        raise ValidationError({"date": f"{entry} was assessed on {to_date(bill.bill_date):%d %b %Y}."})
    use = spend_on_duty(scrip, amount, day, bill.payable_account, bill.vendor,
                        reference=f"BE {entry.be_number} ({entry.number})", by=by)
    return BillScripPayment.objects.create(bill=bill, use=use, amount=amount, date=day, created_by=by, updated_by=by)
