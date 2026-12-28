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
    # Broker commission (brokers.py): accrued as an invoice posts, billed by the broker with 194H deducted.
    brokerage_expense_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Debited with the commission each invoice accrues for its order's broker.")
    brokerage_accrued_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Credited as commission accrues; cleared as the broker bills it.")
    broker_payable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="What a broker's bill owes them, after the tax deducted; paid by a payment against it.")
    # Tenders (tenders.py): the earnest money deposit sits with the customer until refunded or forfeited.
    emd_deposit_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An asset: the deposits paid with tenders, until each is refunded or forfeited.")
    emd_forfeit_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An expense: a deposit the customer kept.")
    # Sample orders (samples.py): what their goods cost, moved here off cost of sales as they ship.
    samples_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An expense: what samples sent cost, moved off cost of sales as each ships.")
    # Exports on payment of IGST (exports.py): the IGST customs refund, moved off the foreign buyer as it posts.
    export_igst_refund_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An asset: IGST paid on exports, claimed back from customs (CGST rule 96) until refunded. "
                  "Named, an export invoice on payment of IGST moves its IGST here off the buyer as it posts.")
    # Export incentives (incentives.py, L37): each booked on its shipping bill, kept on the incentive as booked.
    rodtep_receivable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An asset: RoDTEP earned on shipping bills until customs credit it on a scrip.")
    drawback_receivable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An asset: duty drawback earned on shipping bills until customs pay it into the bank.")
    export_incentive_income_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Income: export incentives earned (other operating revenue).")
    rodtep_scrip_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An asset: RoDTEP duty credit scrips held, until sold, spent on duty or lapsed.")
    scrip_loss_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An expense: what a scrip sold for below its face, or what lapsed unused (a premium credited).")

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

    NAMES = {"brokerage_expense": "brokerage expense", "brokerage_accrued": "brokerage accrued",
             "broker_payable": "broker payable", "emd_deposit": "EMD deposits", "emd_forfeit": "EMD forfeited",
             "samples": "Samples", "export_igst_refund": "IGST refund receivable",
             "rodtep_receivable": "RoDTEP receivable", "drawback_receivable": "duty drawback receivable",
             "export_incentive_income": "export incentive income", "rodtep_scrip": "RoDTEP scrips held",
             "scrip_loss": "loss on scrips"}

    @classmethod
    def account(cls, name, why):
        """The account `name` names, refused in words where none is set: `why` says what waits on it."""
        account = getattr(cls.get(), f"{name}_account")
        if account is None:
            raise ValidationError(f"The sales settings name no {cls.NAMES[name]} account, and {why}.")
        return account
