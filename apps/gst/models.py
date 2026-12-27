"""
What GST returns need that no other module holds.

A return is compiled, on request, from what each document recorded when
it posted (see returns.py), until it is filed. A filed return is then a
fact (O386): its figures are kept as they stood when the filing was
recorded (FiledReturnFigures), and a later void or note moves the books,
not what was filed.
"""

from decimal import Decimal

from django.db import models

from apps.core.models import AuditModel, UnitOfMeasure

# Unit quantity codes as the GST network lists them — the unit an HSN
# summary reports quantity in. The common ones; OTH for the rest.
UQC_CHOICES = [
    ("BAG", "Bags"), ("BAL", "Bale"), ("BDL", "Bundles"), ("BOX", "Box"),
    ("BTL", "Bottles"), ("CTN", "Cartons"), ("DOZ", "Dozens"),
    ("GMS", "Grammes"), ("KGS", "Kilograms"), ("KLR", "Kilolitre"),
    ("LTR", "Litres"), ("MTR", "Metres"), ("MTS", "Metric ton"),
    ("NOS", "Numbers"), ("PAC", "Packs"), ("PCS", "Pieces"),
    ("QTL", "Quintal"), ("ROL", "Rolls"), ("SQF", "Square feet"),
    ("SQM", "Square metres"), ("TON", "Tonnes"), ("UNT", "Units"),
    ("OTH", "Others"),
]


class UnitQuantityCode(AuditModel):
    """
    The GST code for one of the company's units.

    Here, not on the unit: the unit is the kernel's and knows nothing of
    any country's returns. A unit with no code reports as OTH, and the
    return says which ones did.
    """

    uom = models.OneToOneField(UnitOfMeasure, on_delete=models.CASCADE, related_name="gst_uqc")
    code = models.CharField(max_length=3, choices=UQC_CHOICES)

    class Meta:
        permissions = [("compile_returns", "Can compile GST returns")]

    def __str__(self):
        return f"{self.uom.code} → {self.code}"


from .einvoice import EInvoice  # noqa: E402,F401
from .ewaybill import EwayBill  # noqa: E402,F401
from .itc import CreditClaim  # noqa: E402,F401
from .gstr2b import Gstr2bLine, Gstr2bStatement  # noqa: E402,F401
from .reverse_charge import (  # noqa: E402,F401
    GstCashPayment, GstCashPaymentRow, PaymentVoucher, ReverseChargeCredit, SelfInvoice)


class FiledReturnFigures(AuditModel):
    """
    What a filed GSTR-1 or GSTR-3B reported, kept when its filing is recorded (O386, mistake 4): the
    return as compiled then, every Decimal and date kept exactly (returns.kept / revived). Read back
    in place of compiling the month again. A filing recorded when the return could not be compiled
    keeps nothing and says why; that month then reads as the books stand, said so.
    """

    filing = models.OneToOneField("accounting.GstReturnFiled", on_delete=models.PROTECT, related_name="figures",
                                  editable=False)
    figures = models.JSONField(null=True, editable=False)
    not_kept = models.TextField(blank=True, editable=False)

    def __str__(self):
        return f"{self.filing} as filed"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            from django.core.exceptions import ValidationError

            raise ValidationError("What a filed return reported is kept as it was; amend it in a later return.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError("What a filed return reported is kept as it was; amend it in a later return.")


class GstLedgers(AuditModel):
    """
    The accounts the credit ledger's own entries post to: the input and output tax account of each head
    (as the taxes book them), the account standing for the electronic cash ledger, and where credit
    reversed, blocked or lapsed goes, and interest and late fee. Read when an entry is made; the entry and
    the record it makes keep what they used (mistake 4), so an edit here moves nothing already booked.

    The opening balance is the electronic credit ledger as the portal held it at the end of the month
    before the first set-off made here; each set-off carries its own balance forward after that.
    """

    BANDS = [("1.5", "Up to 1.5 crore"), ("5", "Up to 5 crore"), ("above", "Above 5 crore")]

    input_igst = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    input_cgst = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    input_sgst = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    input_cess = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+")
    output_igst = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    output_cgst = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    output_sgst = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    output_cess = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    cash_ledger = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+",
                                    help_text="An asset account standing for the electronic cash ledger.")
    credit_on_hold = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+",
        help_text="An asset account: credit reversed under Rule 37 until the supplier is paid and it is reclaimed.")
    blocked_credit = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+",
                                       help_text="An expense account: tax on what s.17(5) gives no credit for.")
    lapsed_credit = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+",
                                      help_text="An expense account: credit not taken within the time s.16(4) allows.")
    interest = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+",
                                 help_text="An expense account: interest on tax paid late (s.50).")
    late_fee = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+",
                                 help_text="An expense account: late fee on a return filed late (s.47).")
    turnover_band = models.CharField(
        max_length=5, choices=BANDS, default="above",
        help_text="Aggregate turnover of the year before: the late fee's ceiling (notification 19/2021-CT).")
    opening_igst = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    opening_cgst = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    opening_sgst = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    opening_cess = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))

    class Meta:
        verbose_name = "GST ledger accounts"
        verbose_name_plural = "GST ledger accounts"

    def __str__(self):
        return "GST ledger accounts"

    @classmethod
    def get(cls):
        found = cls.objects.order_by("pk").first()
        if found is None:
            from django.core.exceptions import ValidationError

            raise ValidationError("Set up the GST ledger accounts first: the input and output tax account of each "
                                  "head, the cash ledger, and where reversed, blocked and lapsed credit goes.")
        return found

    def opening(self):
        return {head: getattr(self, f"opening_{head}") for head in ("igst", "cgst", "sgst", "cess")}

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        from apps.accounting.models import AccountType, Tax

        if self._state.adding and GstLedgers.objects.exists():
            raise ValidationError("The GST ledger accounts are set up once; change them there.")
        problems = {}
        for head in ("igst", "cgst", "sgst", "cess"):
            for side, field in (("paid_account", f"input_{head}"), ("collected_account", f"output_{head}")):
                account_id = getattr(self, f"{field}_id")
                if account_id and not Tax.objects.filter(gst_head=head, **{side: account_id}).exists():
                    problems[field] = (f"No {head.upper()} tax books its {'input credit' if side == 'paid_account' else 'output tax'} "
                                       "to this account.")
        for field in ("cash_ledger", "credit_on_hold"):
            account = getattr(self, field)
            if account is not None and account.account_type != AccountType.ASSET:
                problems[field] = "An asset account."
        for field in ("blocked_credit", "lapsed_credit", "interest", "late_fee"):
            account = getattr(self, field)
            if account is not None and account.account_type != AccountType.EXPENSE:
                problems[field] = "An expense account."
        if any(getattr(self, f"opening_{head}") < 0 for head in ("igst", "cgst", "sgst", "cess")):
            problems["opening_igst"] = "A credit ledger holds no negative balance."
        if problems:
            raise ValidationError(problems)
        super().save(*args, **kwargs)


from .reversals import BlockedCredit, CreditReversal  # noqa: E402,F401
from .setoff import GstSetOff  # noqa: E402,F401
from .figures import GstFigure  # noqa: E402,F401
from .rates import GstRate  # noqa: E402,F401
from .ewaybill import EwayBillUpdate  # noqa: E402,F401
from .portal import PortalExchange  # noqa: E402,F401
from .annual import AnnualReturnFiled  # noqa: E402,F401
from .form26as import DeductorTan, Form26AS, Form26ASEntry, Form26ASMatch  # noqa: E402,F401
