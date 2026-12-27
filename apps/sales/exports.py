"""
Export papers (L20): what an export of goods needs beside its tax invoice.

**The shipping bill.** Customs give each export a shipping bill: its number, its date and the port's six-character
code. Recorded on the posted export invoice it covers, once customs give it (an invoice is made before the goods
reach the port, so the bill is never known when it posts). GSTR-1 table 6A reports each export with its shipping
bill (apps/gst/returns.py), and the bill's date starts the FEMA period. One shipping bill may cover several
invoices: the same number, date and port recorded on each. It is typed again freely until something has read it:
a GSTR-1 recorded filed for the invoice's month (a wrong one is amended there, in table 9A), or a refund claim
standing on it.

**IGST on an export made on payment of it.** The buyer abroad pays the price, never Indian IGST: the plant pays it
(out of its credit) and customs refund it (CGST Rules, rule 96: the shipping bill is the refund claim). So the IGST
the invoice charged is moved off the buyer's account as it posts, to the IGST refund receivable the sales settings
name: Dr IGST refund receivable / Cr receivable, at the base the invoice booked it (ExportIgst). The buyer then owes
the price alone, settled as a customer's TDS settles an invoice, and in its own currency. A credit note gives its
share back first (Dr receivable / Cr IGST refund receivable), so it never owes the buyer IGST they never paid. With
no refund account named when the invoice posts, it posts as it always did and the export lists say so;
claim_back() moves it once the account is named. A supplementary debit note's IGST is never moved: no shipping bill
covers a note, so no claim here could carry it; it stays on the buyer's account, shown so.

**Export proceeds to realisation.** What the buyer owes in the invoice's currency is realised as money is applied
to it (InvoicePayment: the existing settlement path books the exchange difference on the day applied). The bank's
certificate of what it realised, the eBRC, is kept against that allocation (ExportRealisation). The FEMA period
runs from the shipping bill's date (else the invoice's): nine months (RealisationPeriod, dated data with its
source). An export still owing past it is overdue (proceeds()).

**The IGST refund claim.** The shipping bills whose IGST is claimed, each with the IGST its invoice still has
claimed back (net of credit notes), lodged together; the refund customs pay is booked against a line as it comes:
Dr bank / Cr IGST refund receivable. What customs reject or sanction short is written off the line (write_off): Dr
the account it is charged to / Cr IGST refund receivable, the incentives' write-off for the refund (one ClearingKind
for both). A receipt or write-off booked wrong is reversed, never edited.
"""

import calendar
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.models import Account, JournalEntry, JournalLine, round_money
from apps.accounting.money import hold_money_account, refuse_as_money_account
from apps.accounting.restatement import AsksTheRestatement
from apps.accounting.settlement import standing_allocations
from apps.core.models import (
    AuditModel, DocumentSequence, correction_date, lock_rows, numbering_first, serialised, takes_back, to_date,
)

from .incentives import ClearingKind

ZERO = Decimal("0")


def add_months(day, months):
    """`day` and `months` later, on the same day of the month, or that month's last where it has fewer days."""
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


def is_export(invoice):
    """A posted invoice (or supplementary debit note) to a buyer abroad, as the registration it posted under says."""
    return (invoice.party_registration == "overseas" and not invoice.credits_id and not invoice.is_down_payment)


# -- The FEMA period, as dated data -------------------------------------------------------------------------------


# The period loaded with the tables (sales' carried migration 0002_squashed_2026_special, which keeps its own frozen
# copy): the full value of goods exported realised and brought home within nine months of the date of export.
# Unconfirmed until the accountant confirms it.
FEMA_NINE_MONTHS = {
    "shipped_from": datetime.date(2016, 1, 12), "months": 9, "confirmed": False,
    "citation": ("Foreign Exchange Management (Export of Goods & Services) Regulations, 2015 (FEMA 23(R)/2015-RB), "
                 "regulation 9(1): nine months from the date of export, in force from 12 January 2016"),
}


class RealisationPeriod(AuditModel):
    """
    How long the full value of goods exported may take to be realised and brought home, for goods shipped from a
    day. Dated data with its source: a period the Reserve Bank changes is a row, not a code change.
    """

    shipped_from = models.DateField(unique=True, help_text="Goods shipped on or after this day.")
    months = models.PositiveSmallIntegerField(help_text="From the day of shipment.")
    citation = models.CharField(max_length=255)
    confirmed = models.BooleanField(default=False, help_text="Confirmed by the accountant or the bank.")

    class Meta:
        ordering = ["-shipped_from"]
        constraints = [models.CheckConstraint(condition=Q(months__gt=0), name="realisation_period_months_positive")]

    def __str__(self):
        return f"{self.months} months for goods shipped from {self.shipped_from:%d %b %Y}"

    def save(self, *args, **kwargs):
        if not self.months or self.months <= 0:
            raise ValidationError({"months": "A period of some months."})
        if not (self.citation or "").strip():
            raise ValidationError({"citation": "Say where the period comes from."})
        super().save(*args, **kwargs)

    @classmethod
    def on(cls, shipped):
        """The row covering goods shipped on `shipped`, or None."""
        return cls.objects.filter(shipped_from__lte=to_date(shipped)).order_by("-shipped_from").first()


# -- The shipping bill --------------------------------------------------------------------------------------------


FILED_UNDER = [("", "No licence"), ("advance", "Advance Authorisation"), ("epcg", "EPCG")]


class ShippingBill(AuditModel):
    invoice = models.OneToOneField("sales.Invoice", on_delete=models.PROTECT, related_name="shipping_bill",
                                   help_text="The posted export invoice it covers.")
    sb_number = models.CharField(max_length=7, help_text="The shipping bill's number, as customs gave it: 3 to 7 "
                                                         "digits (GSTR-1 table 6A's sbnum).")
    sb_date = models.DateField(help_text="Its date: the FEMA period runs from it.")
    port_code = models.CharField(max_length=6, help_text="The customs port code, six characters (INNSA1).")
    # What the export incentives and the licences' export obligations are reckoned on (L37), as customs assessed it.
    fob = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True,
                              help_text="The free-on-board value, in the invoice's currency, as the bill states it.")
    customs_rate = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True,
                                       help_text="CBIC's exchange rate for exports on the day, as the bill states it.")
    filed_under = models.CharField(max_length=8, blank=True, choices=FILED_UNDER,
                                   help_text="The licence the bill was filed under, if any.")

    class Meta:
        ordering = ["-sb_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(fob__isnull=True) | Q(fob__gt=0), name="shipping_bill_fob_positive"),
            models.CheckConstraint(condition=Q(customs_rate__isnull=True) | Q(customs_rate__gt=0),
                                   name="shipping_bill_rate_positive"),
        ]

    def __str__(self):
        return f"SB {self.sb_number} of {self.sb_date:%d.%m.%Y} at {self.port_code}"

    def fob_inr(self):
        """The FOB in rupees at the customs rate, to the paisa: what incentives and obligations count; None untyped."""
        if self.fob is None or self.customs_rate is None:
            return None
        return round_money(self.fob * self.customs_rate)

    def save(self, *args, **kwargs):
        from .models import Invoice

        self.port_code = (self.port_code or "").strip().upper()
        if len(self.port_code) != 6 or not self.port_code.isalnum():
            raise ValidationError({"port_code": "A customs port code is six letters and digits, INNSA1."})
        self.sb_number = (self.sb_number or "").strip()
        if not self.sb_number.isdigit() or not 3 <= len(self.sb_number) <= 7:
            raise ValidationError({"sb_number": "A shipping bill number is its 3 to 7 digits, as customs gave it."})
        self.sb_date = to_date(self.sb_date)
        with transaction.atomic():
            invoice = Invoice.objects.get(pk=self.invoice_id)
            lock_rows(invoice)
            name = invoice.number or "This invoice"
            if not self._state.adding:
                # Held before it is asked: an incentive booked or an export recorded meanwhile holds it too (L37).
                stored = ShippingBill.objects.get(pk=self.pk)
                lock_rows(stored)
                if stored.invoice_id != self.invoice_id:
                    raise ValidationError({"invoice": "A shipping bill stays on its invoice; delete it and record "
                                                      "the right one there."})
                stored.refuse_once_read("changed")
            if not invoice.posted:
                raise ValidationError({"invoice": f"{name} is a draft: post it, then record its shipping bill."})
            if invoice.credits_id or invoice.debits_id:
                raise ValidationError({"invoice": f"{name} is a note: the shipping bill goes on the invoice."})
            if not is_export(invoice) or not invoice.moves_goods():
                raise ValidationError({"invoice": f"{name} is not an export of goods: no shipping bill covers it."})
            if self.sb_date < to_date(invoice.invoice_date):
                raise ValidationError({"sb_date": f"{name} is dated {to_date(invoice.invoice_date):%d %b %Y}; its "
                                                  "shipping bill is not dated before it."})
            if self.sb_date > timezone.localdate():
                raise ValidationError({"sb_date": "That day has not come."})
            if (self.fob is None) != (self.customs_rate is None):
                raise ValidationError({"fob" if self.fob is None else "customs_rate": "Type the FOB value and the "
                                       "customs exchange rate together, as the bill states them."})
            billed = invoice.total() - igst_booked(invoice)[0]
            if self.fob is not None and self.fob > billed:
                raise ValidationError({"fob": f"{name} billed {billed} in its currency; the FOB is not more."})
            twin = ShippingBill.objects.filter(port_code=self.port_code, sb_number=self.sb_number).exclude(
                sb_date=self.sb_date).exclude(pk=self.pk).first()
            if twin is not None:
                raise ValidationError({"sb_number": f"SB {self.sb_number} at {self.port_code} is entered already, "
                                                    f"dated {twin.sb_date:%d %b %Y}, on {twin.invoice.number}."})
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            lock_rows(self)
            self.refuse_once_read("deleted")
            return super().delete(*args, **kwargs)

    def refuse_once_read(self, doing):
        """One check for the edit and the delete: once a filed return or a standing claim read it, it stands."""
        from apps.accounting.gst import GstReturnFiled

        invoice = self.invoice
        if invoice.reported_in and GstReturnFiled.objects.filter(return_name="gstr1",
                                                                 period=invoice.reported_in).exists():
            raise ValidationError(f"GSTR-1 for {invoice.reported_in} is filed with {self} on {invoice.number}: it is "
                                  f"not {doing}. A wrong shipping bill is amended in table 9A of a later GSTR-1.")
        standing = self.refund_lines.exclude(claim__status=ClaimStatus.VOID).select_related("claim").first()
        if standing is not None:
            raise ValidationError(f"{self} is on refund claim {standing.claim}: it is not {doing} while the claim "
                                  "stands.")
        # An incentive booked on it, a licence's export obligation discharged by it (L37): each kept what it read
        # of the bill. Asked of whatever points here and says what of it stands, so sales names no module that
        # depends on it (purchasing's licences).
        for relation in type(self)._meta.related_objects:
            asks = getattr(relation.related_model, "stands_on_the_shipping_bill", None)
            row = asks(self) if asks else None
            if row is not None:
                raise ValidationError(f"{row} stands on {self}: it is not {doing}. Void or remove that first.")


# -- IGST paid on an export and claimed back ----------------------------------------------------------------------


def igst_booked(document):
    """
    (amount, base): the IGST a posted invoice or note bore, in its own currency and at the base its own entry put
    on the IGST accounts. Read off the entry, not worked again: what it booked is the fact (mistake 4).
    """
    from .models import InvoiceLineTax

    rows = list(InvoiceLineTax.objects.filter(line__invoice=document, gst_head="igst").select_related("tax"))
    amount = sum((row.amount for row in rows), ZERO)
    if not amount or not document.journal_entry_id:
        return ZERO, ZERO
    accounts = {row.tax.account_for(is_sale=True).pk for row in rows}
    lines = JournalLine.objects.filter(entry_id=document.journal_entry_id, account_id__in=accounts)
    booked = sum((line.credit - line.debit for line in lines), ZERO)
    return amount, abs(booked)


class ExportIgst(AsksTheRestatement, AuditModel):
    """
    IGST an export invoice charged that the plant pays and customs refund, moved off the buyer's account: as the
    invoice posts (or later, by claim_back), and given back to it by each credit note (`note`), so the buyer owes
    the price alone. Never edited or deleted: a credit note gives it back.
    """

    RESTATES = ("invoice",)

    invoice = models.ForeignKey("sales.Invoice", on_delete=models.PROTECT, related_name="export_igst", editable=False)
    note = models.ForeignKey("sales.Invoice", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                             editable=False, help_text="The credit note that gave this much back to the buyer's "
                                                       "account; blank where it was claimed back.")
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                 help_text="In the invoice's currency: what it took off the buyer's account, a "
                                           "give-back negative (so the open-invoice query sums it as it stands).")
    base = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                               help_text="At the base the invoice (or the note) booked it, signed as the amount.")
    date = models.DateField(editable=False)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False,
                                help_text="The IGST refund receivable, as the sales settings named it then.")
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)

    class Meta:
        ordering = ["invoice", "id"]
        verbose_name = "export IGST claimed back"
        verbose_name_plural = "export IGST claimed back"
        constraints = [
            models.CheckConstraint(condition=(Q(note__isnull=True) & Q(amount__gt=0) & Q(base__gte=0))
                                   | (Q(note__isnull=False) & Q(amount__lt=0) & Q(base__lte=0)),
                                   name="export_igst_signed"),
            models.UniqueConstraint(fields=["invoice"], condition=Q(note__isnull=True), name="export_igst_once"),
            models.UniqueConstraint(fields=["invoice", "note"], condition=Q(note__isnull=False),
                                    name="export_igst_given_back_once"),
        ]

    def __str__(self):
        return (f"IGST {-self.amount} given back by {self.note.number}" if self.note_id
                else f"IGST {self.amount} on {self.invoice.number} claimed back")

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("IGST claimed back is a fact of the books; a credit note gives it back.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("IGST claimed back stays; a credit note gives it back.")


def standing_claim(invoice):
    """(amount, base) of IGST still claimed back on `invoice`: its claim less what its notes gave back."""
    rows = list(invoice.export_igst.all())
    return sum((row.amount for row in rows), ZERO), sum((row.base for row in rows), ZERO)


def igst_on_the_buyer(invoice):
    """IGST a posted export charged that is still on the buyer's account: nothing claimed it back (no account)."""
    if not invoice.posted or not is_export(invoice) or invoice.is_opening_balance:
        return ZERO
    if any(row.note_id is None for row in invoice.export_igst.all()):
        return ZERO
    amount, _ = igst_booked(invoice)
    for note in invoice.credit_notes.filter(posted=True):
        amount -= igst_booked(note)[0]
    return max(amount, ZERO)


def _refund_account():
    from .sales_settings import SalesSettings

    settings = SalesSettings.objects.first()
    return settings.export_igst_refund_account if settings is not None else None


# A supplementary debit note's IGST is not claimed here. Rule 96(1) makes the shipping bill the refund claim, and no
# shipping bill covers a note (ShippingBill refuses one), so no claim line could carry it: moved to the refund
# receivable, it sat there for good, asked of neither the buyer nor customs. It stays on the buyer's account, where
# the export lists show it, until the route for it is settled (the question is with the tax adviser).
_NOTE_STAYS = ("{name} is a supplementary debit note: no shipping bill covers it, and customs refund on the shipping "
               "bill alone (CGST rule 96), so its IGST is not claimed back here. It stays on {customer}'s account.")


@transaction.atomic
def claim_back(invoice, on_date=None, by=None):
    """
    Move the IGST a posted export charged off the buyer's account, once the refund receivable is named: what it
    did not do as it posted. Dated `on_date` by correction_date, never before the invoice.
    """
    lock_rows(invoice)
    name = invoice.number or "This invoice"
    if not invoice.posted:
        raise ValidationError(f"{name} is a draft: its IGST is claimed back as it posts.")
    if invoice.credits_id:
        raise ValidationError(f"{name} is a credit note: it gives IGST back, it does not claim it.")
    if invoice.debits_id:
        raise ValidationError(_NOTE_STAYS.format(name=name, customer=invoice.customer))
    if not is_export(invoice) or invoice.is_opening_balance:
        raise ValidationError(f"{name} is not an export: its buyer owes the IGST it charged.")
    if invoice.export_igst.filter(note__isnull=True).exists():
        raise ValidationError(f"{name}'s IGST is claimed back already.")
    day = correction_date(on_date, invoice.invoice_date, f"The IGST on {name} is not claimed back on",
                          "it was invoiced")
    return _claim(invoice, day, by)


def _claim(invoice, day, by=None):
    """
    Dr IGST refund receivable / Cr receivable, at the base the invoice booked its IGST, less what credit notes
    posted since gave back already (each at the base it booked). The invoice is held by the caller.
    """
    from .sales_settings import SalesSettings

    name = invoice.number or "This invoice"
    amount, base = igst_booked(invoice)
    for note in invoice.credit_notes.filter(posted=True).order_by("pk"):
        given, given_base = igst_booked(note)
        amount, base = amount - given, base - given_base
    if amount <= 0:
        raise ValidationError(f"{name} bore no IGST to claim back: made under the LUT, or its credit notes took all "
                              "of it back.")
    due = invoice.amount_due()
    if due < amount:
        raise ValidationError(f"{name} owes {due}, less than the IGST of {amount}: the buyer has paid the IGST. "
                              "Refund them their part first, or leave it on their account.")
    account = SalesSettings.account("export_igst_refund", f"the IGST on {name} cannot be claimed back")
    memo = f"IGST on export {name} paid by us and claimed back from customs (CGST rule 96)"
    entry = JournalEntry.objects.create(date=day, reference=invoice.number, memo=memo)
    JournalLine.objects.create(entry=entry, account=account, party=invoice.customer, debit=base,
                               description=memo[:255])
    JournalLine.objects.create(entry=entry, account=invoice.receivable_account, party=invoice.customer, credit=base,
                               description=memo[:255])
    entry.post()
    return ExportIgst.objects.create(invoice=invoice, amount=amount, base=base, date=day, account=account,
                                     journal_entry=entry, created_by=by, updated_by=by)


def claim_as_it_posts(invoice):
    """
    Asked by Invoice.post() (which holds the invoice): an export on payment of IGST claims it back the day it is
    invoiced, when the refund receivable is named. Without one it posts as it always did, the IGST on the buyer,
    and the export lists say so until claim_back() moves it. A supplementary debit note claims nothing (_NOTE_STAYS).
    """
    if not is_export(invoice) or invoice.is_opening_balance or _refund_account() is None or invoice.debits_id:
        return None
    if not igst_booked(invoice)[0]:
        return None
    return _claim(invoice, to_date(invoice.invoice_date))


@takes_back
def give_back_on_the_note(note):
    """
    Asked by Invoice.post() for a credit note, before it reckons what it owes back: the IGST it takes back goes
    back on the buyer's account from the refund receivable, so the note clears the price and never refunds IGST
    the buyer never paid. Dr receivable / Cr IGST refund receivable, at the base the note booked it.
    """
    invoice = note.credits  # held before the note by its post() (Invoice.locked_before_it)
    claimed = invoice.export_igst.filter(note__isnull=True).first()
    if claimed is None:
        return None
    amount, base = igst_booked(note)
    if not amount:
        return None
    standing_amount, standing_base = standing_claim(invoice)
    if amount >= standing_amount:
        amount, base = standing_amount, standing_base
    if amount <= 0:
        return None
    memo = f"IGST {note.number} takes back on export {invoice.number}: no longer claimed from customs"
    entry = JournalEntry.objects.create(date=note.invoice_date, reference=note.number, memo=memo)
    JournalLine.objects.create(entry=entry, account=invoice.receivable_account, party=invoice.customer, debit=base,
                               description=memo[:255])
    JournalLine.objects.create(entry=entry, account=claimed.account, party=invoice.customer, credit=base,
                               description=memo[:255])
    entry.post(correcting=True)
    return ExportIgst.objects.create(invoice=invoice, note=note, amount=-amount, base=-base,
                                     date=note.invoice_date, account=claimed.account, journal_entry=entry)


# -- Proceeds realised: the eBRC ----------------------------------------------------------------------------------


class ExportRealisation(AuditModel):
    """
    The bank's certificate (eBRC) of money from abroad realised against an export invoice: kept on the allocation
    that applied the money, whose exchange difference the settlement path booked. Withdrawn, the allocation it
    made goes with it (its difference reversed by that path); one it was recorded against stays.
    """

    allocation = models.OneToOneField("sales.InvoicePayment", on_delete=models.PROTECT,
                                      related_name="export_realisation",
                                      help_text="The receipt applied to the export invoice.")
    ebrc_number = models.CharField(max_length=32, help_text="The eBRC number, as the bank issued it.")
    ebrc_date = models.DateField()
    applied_here = models.BooleanField(default=False, editable=False,
                                       help_text="Recorded with the money it applied: withdrawn, that goes too.")

    class Meta:
        ordering = ["-ebrc_date", "-id"]
        verbose_name = "export realisation"
        constraints = [models.UniqueConstraint(fields=["ebrc_number"], name="ebrc_number_once")]

    def __str__(self):
        return f"eBRC {self.ebrc_number}"

    def save(self, *args, **kwargs):
        from .models import InvoicePayment

        self.ebrc_number = (self.ebrc_number or "").strip().upper()
        if not self.ebrc_number:
            raise ValidationError({"ebrc_number": "Give the eBRC number the bank issued."})
        self.ebrc_date = to_date(self.ebrc_date)
        if not self._state.adding:
            stored = ExportRealisation.objects.get(pk=self.pk)
            if stored.allocation_id != self.allocation_id:
                raise ValidationError({"allocation": "An eBRC stays on the money it certifies; withdraw it and "
                                                     "record it again."})
        allocation = InvoicePayment.objects.select_related("invoice", "payment").get(pk=self.allocation_id)
        invoice = allocation.invoice
        if not is_export(invoice):
            raise ValidationError({"allocation": f"{invoice.number} is not an export invoice: no eBRC certifies "
                                                 "money for it."})
        if allocation.payment.is_voided():
            raise ValidationError({"allocation": f"{allocation.payment.number} was returned: nothing was realised."})
        if self.ebrc_date < to_date(allocation.date):
            raise ValidationError({"ebrc_date": f"The money was applied on {to_date(allocation.date):%d %b %Y}; the "
                                                "bank certifies it after."})
        if self.ebrc_date > timezone.localdate():
            raise ValidationError({"ebrc_date": "That day has not come."})
        twin = ExportRealisation.objects.filter(ebrc_number=self.ebrc_number).exclude(pk=self.pk).first()
        if twin is not None:
            raise ValidationError({"ebrc_number": f"eBRC {self.ebrc_number} is recorded already, on "
                                                  f"{twin.allocation.invoice.number}."})
        super().save(*args, **kwargs)

    @transaction.atomic
    def withdraw(self):
        """Take the eBRC back; the money it applied goes with it (its own delete reverses its exchange difference)."""
        lock_rows(self)
        allocation = self.allocation
        made_it = self.applied_here
        super().delete()
        if made_it:
            allocation.delete()

    def delete(self, *args, **kwargs):
        self.withdraw()


@transaction.atomic
def realise(invoice, payment, amount, ebrc_number, ebrc_date, on_date=None, by=None):
    """
    Money from abroad realised against an export invoice: the receipt applied to it (the settlement path books the
    exchange difference on the day applied) and the bank's eBRC recorded against what it applied.
    """
    from .models import InvoicePayment

    if not invoice.posted or not is_export(invoice):
        raise ValidationError({"invoice": f"{invoice} is not a posted export invoice."})
    allocation = InvoicePayment.objects.create(invoice=invoice, payment=payment, amount=amount, date=on_date,
                                               created_by=by, updated_by=by)
    return ExportRealisation.objects.create(allocation=allocation, ebrc_number=ebrc_number, ebrc_date=ebrc_date,
                                            applied_here=True, created_by=by, updated_by=by)


def shipped_on(invoice):
    """(day, the shipping bill or None): the shipping bill's date, else the invoice's own."""
    try:
        bill = invoice.shipping_bill  # read with the invoice where a list asked for it (select_related)
    except ShippingBill.DoesNotExist:
        bill = None
    if bill is not None:
        return bill.sb_date, bill
    return to_date(invoice.invoice_date), None


EXPORTS = dict(posted=True, party_registration="overseas", credits__isnull=True, is_down_payment=False)
PAPERS_READ = ("export_igst__note", "payment_allocations__export_realisation", "lines__recorded_taxes__tax")


def papers(invoice, as_of=None):
    """
    One posted export invoice's papers: its shipping bill, what it billed the buyer in its own currency (the price,
    without the IGST the plant pays), what was realised against it with each eBRC, what is still owed, and by when
    the FEMA period has it home. What is realised and owed is as it stands now (amount_due takes no day); only the
    days overdue are counted to `as_of` (today at the plant by default), so a past day's list shows today's money.
    """
    as_of = to_date(as_of) or timezone.localdate()
    day, bill = shipped_on(invoice)
    period = RealisationPeriod.on(day)
    due_by = add_months(day, period.months) if period else None
    igst = igst_booked(invoice)[0]
    outstanding = invoice.amount_due()
    standing = standing_allocations(invoice)
    late = (as_of - due_by).days if due_by and outstanding > 0 and as_of > due_by else 0
    return {
        "igst": igst,
        "igst_claimed_back": invoice.amount_claimed_back(),
        "igst_on_buyer": igst_on_the_buyer(invoice),
        "billed": invoice.total() - igst,
        "realised": sum((row.amount for row in standing), ZERO),
        "outstanding": outstanding,
        "shipping_bill": bill.pk if bill else None,
        "shipping_bill_text": f"{bill.sb_number} of {bill.sb_date:%d.%m.%Y} at {bill.port_code}" if bill else "",
        "shipped_on": day, "from_the_invoice": bill is None,
        "due_by": due_by, "period": str(period) if period else "",
        "period_confirmed": bool(period and period.confirmed),
        "days_overdue": late,
        # In the order the money was applied (the allocations read newest first).
        "ebrcs": ", ".join(row.export_realisation.ebrc_number
                           for row in sorted(standing, key=lambda row: (row.date, row.pk))
                           if hasattr(row, "export_realisation")),
    }


def proceeds(user, as_of=None, overdue_only=False, open_only=False, customer=None):
    """
    Every posted export invoice `user` may read, invoiced by `as_of`, with its papers (papers()): the earliest due
    first. `overdue_only`: those still owing past the FEMA period on `as_of`; `open_only`: those still owing.
    """
    from apps.core.scoping import scoped

    from .models import INVOICE_FIGURES, Invoice

    as_of = to_date(as_of) or timezone.localdate()
    invoices = (scoped(Invoice.objects.filter(**EXPORTS, invoice_date__lte=as_of), user, path="customer")
                .select_related("customer", "currency", "shipping_bill")
                .prefetch_related(*INVOICE_FIGURES, *PAPERS_READ))
    if customer:
        invoices = invoices.filter(customer_id=customer)
    rows = []
    for invoice in invoices.order_by("invoice_date", "pk"):
        row = papers(invoice, as_of)
        if open_only and row["outstanding"] <= 0:
            continue
        if overdue_only and not row["days_overdue"]:
            continue
        rows.append(row | {
            "id": invoice.pk, "invoice": invoice.pk, "number": invoice.number,
            "invoice_date": to_date(invoice.invoice_date),
            "customer": invoice.customer_id, "customer_name": invoice.customer.name,
            "currency": invoice.currency.code if invoice.currency_id else "",
        })
    rows.sort(key=lambda row: (row["due_by"] or row["shipped_on"], row["number"] or "", row["id"]))
    return rows


# -- The IGST refund claim ----------------------------------------------------------------------------------------


class ClaimStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    LODGED = "lodged", "Lodged"
    VOID = "void", "Void"


class IgstRefundClaim(AuditModel):
    # Its lines (a shipping bill each) are added and taken off while it is a draft, and fixed after.
    CLOSED_STATES = (ClaimStatus.LODGED, ClaimStatus.VOID)

    number = models.CharField(max_length=32, blank=True, editable=False)
    claim_date = models.DateField(help_text="The day it is lodged.")
    note = models.CharField(max_length=255, blank=True, help_text="The port's or ICEGATE's reference, if any.")
    status = models.CharField(max_length=8, choices=ClaimStatus.choices, default=ClaimStatus.DRAFT, editable=False)
    account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                editable=False, help_text="The IGST refund receivable, as it stood when lodged.")
    voided_on = models.DateField(null=True, blank=True, editable=False)
    void_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-claim_date", "-id"]
        verbose_name = "IGST refund claim"
        permissions = [("lodge_igstrefundclaim", "Can lodge or void an IGST refund claim")]
        constraints = [models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                               name="igst_refund_claim_number_unique")]

    def __str__(self):
        return self.number or f"Refund claim draft {self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            stored = IgstRefundClaim.objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if stored and stored != ClaimStatus.DRAFT:
                raise ValidationError(f"{self} is {stored}; it is not edited.")
        if self.claim_date and to_date(self.claim_date) > timezone.localdate():
            raise ValidationError({"claim_date": "That day has not come."})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != ClaimStatus.DRAFT:
            raise ValidationError(f"{self} is {self.status}: void it instead.")
        with transaction.atomic():
            self.lines.all().delete()
            return super().delete(*args, **kwargs)

    def total(self):
        return sum((line.igst for line in self.lines.all()), ZERO)

    def received(self):
        return sum((line.received() for line in self.lines.all()), ZERO)

    def written_off(self):
        return sum((line.written_off() for line in self.lines.all()), ZERO)

    def left(self):
        return sum((line.left() for line in self.lines.all()), ZERO)

    @serialised("status")
    def lodge(self, by=None):
        """Numbered and fixed: each line's IGST read again as it stands, the receivable kept."""
        if self.status != ClaimStatus.DRAFT:
            raise ValidationError(f"{self} is {self.status}.")
        numbering_first()
        lines = list(self.lines.select_related("shipping_bill__invoice").order_by("pk"))
        if not lines:
            raise ValidationError("Add the shipping bills it claims first: an empty claim claims nothing.")
        # Held together, in the lock order's key order: a credit note posting now would move what each claims.
        lock_rows(*{line.shipping_bill.invoice_id: line.shipping_bill.invoice for line in lines}.values())
        account = None
        for line in lines:
            invoice = line.shipping_bill.invoice
            amount, base = standing_claim(invoice)
            if base <= 0:
                raise ValidationError(f"{invoice.number} has no IGST left claimed back: its credit notes took it "
                                      f"all back. Take {line.shipping_bill} off the claim.")
            claimed = invoice.export_igst.filter(note__isnull=True).first()
            if account is not None and claimed.account_id != account.pk:
                raise ValidationError("Its shipping bills' IGST sits on two refund accounts: claim each apart.")
            account = claimed.account
            line.igst = base
            super(IgstRefundClaimLine, line).save(update_fields=["igst", "updated_at"])
        if to_date(self.claim_date) < max(to_date(line.shipping_bill.sb_date) for line in lines):
            raise ValidationError({"claim_date": "A shipping bill on it is dated after the claim."})
        self.number = DocumentSequence.next_for("sales.igst_refund_claim", self.claim_date,
                                                name="IGST refund claims", prefix="IRC-")
        self.status, self.account = ClaimStatus.LODGED, account
        super().save(update_fields=["number", "status", "account", "updated_at"])
        return self

    @serialised("status")
    def void(self, reason="", on_date=None):
        """Its shipping bills freed for another claim; refused while a refund booked against it stands."""
        if self.status == ClaimStatus.VOID:
            raise ValidationError(f"{self} is void already.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why the claim is voided."})
        if IgstRefundReceipt.objects.filter(line__claim=self, reversed_entry__isnull=True).exists():
            raise ValidationError(f"Refunds received or written off are booked against {self}: reverse them first.")
        self.voided_on = correction_date(on_date, self.claim_date, f"{self} is not voided on", "it was made")
        self.status, self.void_reason = ClaimStatus.VOID, reason.strip()[:255]
        super().save(update_fields=["status", "voided_on", "void_reason", "updated_at"])
        return self


class IgstRefundClaimLine(AuditModel):
    claim = models.ForeignKey(IgstRefundClaim, on_delete=models.CASCADE, related_name="lines")
    shipping_bill = models.ForeignKey(ShippingBill, on_delete=models.PROTECT, related_name="refund_lines")
    igst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False,
                               help_text="The IGST claimed back on its invoice, in rupees: read again as it lodges.")

    class Meta:
        ordering = ["claim", "id"]
        constraints = [
            models.UniqueConstraint(fields=["claim", "shipping_bill"], name="igst_refund_line_once"),
            models.CheckConstraint(condition=Q(igst__gte=0), name="igst_refund_line_not_negative"),
        ]

    def __str__(self):
        return f"{self.claim} {self.shipping_bill}"

    def locked_before_it(self):
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "claim")

    @staticmethod
    def _fixed(claim):
        return claim.status != ClaimStatus.DRAFT

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "claim", lambda claim: f"{claim} is {claim.status}: its lines are fixed.",
                               fixed=self._fixed)
        if self._state.adding:
            bill = ShippingBill.objects.select_related("invoice").get(pk=self.shipping_bill_id)
            lock_rows(bill)  # its edit and delete ask whether a claim stands on it
            invoice = bill.invoice
            if not igst_booked(invoice)[0]:
                raise ValidationError({"shipping_bill": f"{invoice.number} bore no IGST: made under the LUT, there "
                                                        "is nothing to claim back."})
            if not invoice.export_igst.filter(note__isnull=True).exists():
                raise ValidationError({"shipping_bill": f"The IGST on {invoice.number} is still on "
                                                        f"{invoice.customer}'s account: claim it back on the invoice "
                                                        "first (name the refund account in the sales settings)."})
            amount, base = standing_claim(invoice)
            if base <= 0:
                raise ValidationError({"shipping_bill": f"{invoice.number}'s credit notes took all its IGST back."})
            other = IgstRefundClaimLine.objects.filter(shipping_bill=bill).exclude(
                claim__status=ClaimStatus.VOID).exclude(claim_id=self.claim_id).select_related("claim").first()
            if other is not None:
                raise ValidationError({"shipping_bill": f"{bill} is on {other.claim} already."})
            self.igst = base
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "claim", lambda claim: f"{claim} is {claim.status}: void it instead.",
                               fixed=self._fixed)
        return super().delete(*args, **kwargs)

    def _standing(self, kind):
        return sum((row.amount for row in self.receipts.all() if row.reversed_entry_id is None and row.kind == kind),
                   ZERO)

    def received(self):
        """What customs refunded into the bank against it, less receipts reversed."""
        return self._standing(ClearingKind.RECEIVED)

    def written_off(self):
        """What customs rejected or sanctioned short, written off it (write_off), less write-offs reversed."""
        return self._standing(ClearingKind.WRITTEN_OFF)

    def left(self):
        return self.igst - self.received() - self.written_off()

    def igst_now(self):
        """What its invoice has claimed back now: less than claimed where a credit note came after lodging."""
        return standing_claim(self.shipping_bill.invoice)[1]


class IgstRefundReceipt(AuditModel):
    """
    The refund customs paid against a claimed shipping bill (Dr bank / Cr IGST refund receivable), or what they
    rejected or sanctioned short, written off it (Dr the account it is charged to / Cr IGST refund receivable): the
    incentives' clearing shape, one kind each, reversed never edited.
    """

    line = models.ForeignKey(IgstRefundClaimLine, on_delete=models.PROTECT, related_name="receipts")
    kind = models.CharField(max_length=12, choices=ClearingKind.choices, default=ClearingKind.RECEIVED,
                            editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    date = models.DateField()
    bank_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+",
                                     help_text="The bank account customs paid it into; written off, the account "
                                               "what customs rejected is charged to.")
    reference = models.CharField(max_length=64, blank=True, help_text="The refund scroll or the bank's reference.")
    reason = models.CharField(max_length=255, blank=True, editable=False,
                              help_text="Written off: why customs did not refund it.")
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    reversed_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+", editable=False)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "IGST refund received"
        verbose_name_plural = "IGST refunds received"
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="igst_refund_receipt_positive")]

    def __str__(self):
        return f"{'Written off' if self.kind == ClearingKind.WRITTEN_OFF else 'Refund'} {self.amount} on {self.line}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            stored = IgstRefundReceipt.objects.filter(pk=self.pk).values_list(
                "amount", "date", "bank_account_id", "line_id", "kind", "reason").first()
            if stored != (self.amount, to_date(self.date), self.bank_account_id, self.line_id, self.kind,
                          self.reason):
                raise ValidationError("A refund booked is a fact of the books: reverse it and book it again.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A refund booked stays: reverse it.")

    @serialised("reversed_entry")
    @takes_back
    def reverse(self, on_date=None):
        """Booked wrong, a refund or a write-off: its entry reversed, dated by correction_date; the line owes it
        again."""
        if self.reversed_entry_id:
            raise ValidationError(f"{self} is reversed already.")
        day = correction_date(on_date, self.date, f"{self} is not reversed on", "it was booked")
        self.reversed_entry = self.journal_entry.create_reversal(entry_date=day,
                                                                 memo=f"Reversed: {self.journal_entry.memo}"[:255])
        super().save(update_fields=["reversed_entry", "updated_at"])
        return self


def igst_refunds_banked():
    """
    What IGST refunds received moved into a bank, and the reversals that took them back
    (accounting.register_bank_movements): a bank statement line is matched to these, never posted again.
    """
    received = IgstRefundReceipt.objects.filter(kind=ClearingKind.RECEIVED)  # a write-off moves no money
    return JournalEntry.objects.filter(
        Q(pk__in=received.values("journal_entry"))
        | Q(pk__in=received.filter(reversed_entry__isnull=False).values("reversed_entry")))


@transaction.atomic
def receive(line, amount, bank_account, on_date=None, reference="", by=None):
    """Book the refund customs paid against `line`: no more than it has left to receive, never before it was lodged."""
    claim = line.claim
    lock_rows(claim, line)
    line.refresh_from_db()
    claim.refresh_from_db()
    amount = round_money(Decimal(amount))
    if claim.status != ClaimStatus.LODGED:
        raise ValidationError(f"{claim} is {claim.status}: a refund is booked against a lodged claim.")
    if amount <= 0:
        raise ValidationError({"amount": "Say how much customs refunded."})
    # Read as held, inside this transaction, as the incentives' receive_drawback asks it: read as loaded, an account
    # unmarked as money at the same moment took the refund all the same (O926).
    refuse_as_money_account(bank_account)
    left = line.left()
    if amount > left:
        raise ValidationError({"amount": f"{line.shipping_bill} has {left} left to receive of {line.igst} claimed."})
    day = correction_date(on_date, claim.claim_date, f"A refund on {claim} is not booked on", "it was lodged")
    invoice = line.shipping_bill.invoice
    memo = f"IGST refund on {line.shipping_bill} ({invoice.number}), {claim.number}"[:255]
    entry = JournalEntry.objects.create(date=day, reference=(reference or claim.number)[:64], memo=memo)
    JournalLine.objects.create(entry=entry, account=bank_account, debit=amount, description=memo)
    JournalLine.objects.create(entry=entry, account=claim.account, party=invoice.customer, credit=amount,
                               description=memo)
    entry.post()
    return IgstRefundReceipt.objects.create(line=line, amount=amount, date=day, bank_account=bank_account,
                                            reference=reference or "", journal_entry=entry, created_by=by,
                                            updated_by=by)


@transaction.atomic
def write_off(line, account, reason="", amount=None, on_date=None, by=None):
    """
    What customs rejected or sanctioned short on `line`, written off to `account` (a loss, or another receivable it
    is pursued as): Dr account / Cr IGST refund receivable, `amount` of what it has left, or all of it. The
    incentives' write-off for the refund; reversed as a refund booked wrong is (IgstRefundReceipt.reverse).
    """
    claim = line.claim
    lock_rows(claim, line)
    line.refresh_from_db()
    claim.refresh_from_db()
    if claim.status != ClaimStatus.LODGED:
        raise ValidationError(f"{claim} is {claim.status}: what customs rejected is written off a lodged claim.")
    if not (reason or "").strip():
        raise ValidationError({"reason": "Say why customs did not refund it."})
    # Read as held, as receive() reads its bank: read as loaded, an account marked as money at the same moment took
    # the write-off, and money stood written off on a bank (O926).
    hold_money_account(account)
    if account.holds_money:
        raise ValidationError({"account": f"{account} holds money, and a write-off moves none: book what customs "
                                          "paid as a refund received."})
    if account.pk == claim.account_id:
        raise ValidationError({"account": f"{account} is the refund receivable itself: name the account what customs "
                                          "rejected is charged to."})
    left = line.left()
    if left <= 0:
        raise ValidationError(f"{line.shipping_bill} has nothing left to receive on {claim}.")
    amount = left if amount in (None, "") else round_money(Decimal(amount))
    if amount <= 0:
        raise ValidationError({"amount": "Say how much customs rejected, or leave it blank for all that is left."})
    if amount > left:
        raise ValidationError({"amount": f"{line.shipping_bill} has {left} left to receive of {line.igst} claimed."})
    day = correction_date(on_date, claim.claim_date, f"What customs rejected on {claim} is not written off on",
                          "it was lodged")
    invoice = line.shipping_bill.invoice
    memo = f"IGST refund on {line.shipping_bill} ({invoice.number}), {claim.number}, not refunded: {reason.strip()}"
    entry = JournalEntry.objects.create(date=day, reference=claim.number[:64], memo=memo[:255])
    JournalLine.objects.create(entry=entry, account=account, debit=amount, description=memo[:255])
    JournalLine.objects.create(entry=entry, account=claim.account, party=invoice.customer, credit=amount,
                               description=memo[:255])
    entry.post()
    return IgstRefundReceipt.objects.create(line=line, kind=ClearingKind.WRITTEN_OFF, amount=amount, date=day,
                                            bank_account=account, reason=reason.strip()[:255], journal_entry=entry,
                                            created_by=by, updated_by=by)
