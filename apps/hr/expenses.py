"""
Expense claims: money a person spent for the company and asks back.

A claim is lines (what, when, how much, against which expense account)
that the person submits, their manager approves or rejects with a
reason, and accounts pays: the payment is one journal, each line's
account debited and the cash or bank account credited, recorded on the
claim and never recomputed. Paid wrongly, it is reversed by a second
journal and the claim stands approved again. A claim is never deleted
once submitted; a draft the person changes their mind about is.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import (
    AuditModel, DocumentSequence, answer_to_its_document, correction_date, documents_it_answers_to, serialised,
    to_date,
)

from .models import Employee

ZERO = Decimal("0")


class ClaimStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SUBMITTED = "submitted", "Submitted"
    APPROVED = "approved", "Approved"
    PAID = "paid", "Paid"
    REJECTED = "rejected", "Rejected"


def _text(value):
    return " ".join((value or "").split())


class ExpenseClaim(AuditModel):
    # The states in which its lines take no change (audit_invariants, O442): what is submitted is what is decided.
    CLOSED_STATES = ("submitted", "approved", "paid", "rejected")
    # journal_entry and voided_entry name the payment standing and its reversal; every earlier pair stays in
    # bank_entries. A claim unpaid and paid again clears voided_entry, or it read as reversed (O151).
    CORRECTIONS_TAKEN_BACK = {"voided_entry": "pay(): a claim paid again names its new payment, reversed by nothing"}

    number = models.CharField(max_length=32, blank=True, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="expense_claims")
    claim_date = models.DateField()
    purpose = models.CharField(max_length=255)
    status = models.CharField(max_length=12, choices=ClaimStatus.choices, default=ClaimStatus.DRAFT)
    decided_by = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                   editable=False)
    decided_at = models.DateTimeField(null=True, blank=True, editable=False)
    decision_note = models.CharField(max_length=255, blank=True, editable=False)
    paid_on = models.DateField(null=True, blank=True, editable=False)
    paid_from = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+", editable=False, help_text="The cash or bank account it was paid from.")
    journal_entry = models.ForeignKey("accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+", editable=False)
    voided_entry = models.ForeignKey("accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    bank_entries = models.ManyToManyField(
        "accounting.JournalEntry", blank=True, editable=False, related_name="+",
        help_text="Every entry a payment of this claim, or a reversal of one, posted: the bank's record of it.")

    class Meta:
        ordering = ["-claim_date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""), name="unique_expense_claim_number"),
        ]
        permissions = [
            ("decide_expenseclaim", "Can approve or reject an expense claim of a report"),
            ("decide_any_expenseclaim", "Can approve or reject anyone's expense claim"),
            ("view_every_expenseclaim", "Can read everyone's expense claims"),
            ("pay_expenseclaim", "Can pay an approved expense claim"),
        ]

    def __str__(self):
        return self.number or f"Claim by {self.employee}"

    def is_open(self):
        return self.status in (ClaimStatus.DRAFT, ClaimStatus.SUBMITTED)

    def total(self):
        # At the paisa on either database: SQLite sums to whatever places the figures had.
        return (self.lines.aggregate(total=models.Sum("amount"))["total"] or ZERO).quantize(Decimal("0.01"))

    LINES_FIXED = "its lines change while it is a draft; what is submitted is what is decided."

    def save(self, *args, **kwargs):
        if self.pk and not getattr(self, "_moving", False):
            stored = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if stored != ClaimStatus.DRAFT:
                raise ValidationError(f"{self} is {stored}; a claim is changed while it is a draft.")
        self.purpose = _text(self.purpose)
        if not self.purpose:
            raise ValidationError({"purpose": ["Say what the money was spent on."]})
        self.claim_date = to_date(self.claim_date) or timezone.localdate()
        super().save(*args, **kwargs)

    @serialised("status")
    def delete(self, *args, **kwargs):
        if self.status != ClaimStatus.DRAFT:
            raise ValidationError(f"{self} was submitted; it is rejected, not deleted.")
        return super().delete(*args, **kwargs)

    def _move(self, fields):
        self.write_past_its_guard(fields, flag="_moving")

    def check_accounts(self):
        """Every line charged to an active expense account, as the accounts stand now (O303, O360)."""
        for line in self.lines.select_related("expense_account"):
            line.check_account()

    @serialised("status")
    def submit(self):
        if self.status != ClaimStatus.DRAFT:
            raise ValidationError(f"{self} is already {self.get_status_display().lower()}.")
        if not self.lines.exists():
            raise ValidationError("A claim with no lines claims nothing.")
        if self.total() <= 0:
            raise ValidationError("A claim comes to more than nothing.")
        self.check_accounts()
        if not self.number:
            self.number = DocumentSequence.next_for("hr.expense_claim", self.claim_date, name="Expense claims", prefix="EXP-")
        self.status = ClaimStatus.SUBMITTED
        self._move(["number", "status"])

    def _check_decider(self, by, as_hr):
        from .models import check_still_working

        check_still_working(by)
        if by is not None and by.pk == self.employee_id:
            raise ValidationError("Nobody decides their own claim.")
        if not as_hr and (by is None or self.employee.manager_id != by.pk and self.employee_id not in by.reports()):
            raise ValidationError(f"{by} does not manage {self.employee}; their manager or HR decides.")

    @serialised("status")
    def approve(self, by, note="", as_hr=False):
        if self.status != ClaimStatus.SUBMITTED:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; only a submitted claim is decided.")
        self._check_decider(by, as_hr)
        self.status, self.decided_by, self.decided_at, self.decision_note = ClaimStatus.APPROVED, by, timezone.now(), _text(note)[:255]
        self._move(["status", "decided_by", "decided_at", "decision_note"])

    @serialised("status")
    def reject(self, by, note, as_hr=False):
        if self.status != ClaimStatus.SUBMITTED:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; only a submitted claim is decided.")
        self._check_decider(by, as_hr)
        note = _text(note)
        if not note:
            raise ValidationError("Say why, or the same claim comes back unchanged.")
        self.status, self.decided_by, self.decided_at, self.decision_note = ClaimStatus.REJECTED, by, timezone.now(), note[:255]
        self._move(["status", "decided_by", "decided_at", "decision_note"])

    @serialised("status")
    def pay(self, paid_from, on_date=None, memo=""):
        """One journal: each line's account debited, the cash or bank account credited; the entry recorded here."""
        from apps.accounting.models import JournalEntry, JournalLine

        if self.status != ClaimStatus.APPROVED:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; only an approved claim is paid.")
        if paid_from is None:
            raise ValidationError({"paid_from": ["Say which cash or bank account it is paid from."]})
        from apps.accounting.money import refuse_as_money_account

        refuse_as_money_account(paid_from, "paid_from")
        # Not before it was claimed (O163), and not on a day still to come, the plant's day being
        # today (O176): nothing is posted for a day that has not come, a claim dated ahead included.
        on_date = correction_date(on_date, self.claim_date, f"{self} is not paid on", "it was claimed")
        if on_date > timezone.localdate():
            raise ValidationError(f"{self} is not paid on {on_date}: that day has not come.")
        # Asked again as it is posted (O360): an account still unposted to can be re-typed after the line
        # named it, and a claim line of 2,000 for a drill charged to an expense account re-typed as an asset
        # was debited to the asset on payment.
        self.check_accounts()
        by_account = defaultdict(lambda: ZERO)
        for line in self.lines.select_related("expense_account"):
            by_account[line.expense_account] += line.amount
        with transaction.atomic():
            entry = JournalEntry.objects.create(date=on_date, memo=memo or f"Expense claim {self.number} paid to {self.employee}")
            for account, amount in by_account.items():
                JournalLine.objects.create(entry=entry, account=account, debit=amount)
            JournalLine.objects.create(entry=entry, account=paid_from, credit=self.total())
            entry.post()
            # journal_entry and voided_entry name this payment and its reversal; every
            # earlier pair stays recorded on the claim (bank_entries, claims_paid). Left
            # standing, a claim paid again named the first payment's reversal as its own:
            # paid, and read as reversed (O151).
            self.status, self.paid_on, self.paid_from, self.journal_entry = ClaimStatus.PAID, on_date, paid_from, entry
            self.voided_entry = None
            self._move(["status", "paid_on", "paid_from", "journal_entry", "voided_entry"])
            self.bank_entries.add(entry)

    @serialised("status")
    def unpay(self, reason, on_date=None):
        """The payment reversed by a second journal, the claim approved again: a claim paid to the wrong account or twice."""
        if self.status != ClaimStatus.PAID:
            raise ValidationError(f"{self} is not paid.")
        reason = _text(reason)
        if not reason:
            raise ValidationError("Say why the payment is reversed.")
        on_date = correction_date(on_date, self.paid_on, f"{self} is not unpaid on", "it was paid")
        with transaction.atomic():
            self.voided_entry = self.journal_entry.create_reversal(entry_date=on_date)
            # The payment no longer stands, so neither does when and from where it was made: left,
            # an approved claim read "paid on 3 June from petty cash". Its entry and the reversal
            # stay recorded.
            self.status, self.paid_on, self.paid_from = ClaimStatus.APPROVED, None, None
            self.decision_note = f"Payment reversed: {reason}"[:255]
            self._move(["status", "paid_on", "paid_from", "voided_entry", "decision_note"])
            self.bank_entries.add(self.voided_entry)


def claims_paid():
    """
    The entries claims were paid by, and those that reversed them: money out
    of a cash or bank account that no Payment carries
    (accounting.register_bank_movements). Every one a claim posted is kept
    on it as it is posted (bank_entries): read back from the claim's current
    entry and last reversal, a claim paid and unpaid twice lost its first
    pair, and a bank line for it could not be matched (O164).
    """
    from apps.accounting.models import JournalEntry

    return JournalEntry.objects.filter(pk__in=ExpenseClaim.bank_entries.through.objects.values("journalentry_id"))


class ExpenseLine(AuditModel):
    claim = models.ForeignKey(ExpenseClaim, on_delete=models.CASCADE, related_name="lines")
    spent_on = models.DateField()
    expense_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    receipt_reference = models.CharField(max_length=64, blank=True, help_text="The bill or ticket number, if there is one.")

    class Meta:
        ordering = ["spent_on", "id"]
        constraints = [models.CheckConstraint(check=Q(amount__gt=0), name="expense_line_amount_positive")]

    def __str__(self):
        return f"{self.description}: {self.amount}"

    def locked_before_it(self):
        """The claims it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "claim")

    def check_account(self):
        """
        What a claim is charged to is an active expense account, never a bank or a control account (O303):
        a self-service taxi line of 500 charged to Net pay payable was debited to it on payment, and the
        account stopped footing to the slips it holds. Nor an asset (O360, decided): a tool bought on a
        claim and capitalised is capitalised by the books, not by the claimant. Asked on save, and again
        as the claim is submitted and paid (ExpenseClaim.check_accounts), the account read as it stands.
        """
        from apps.accounting.models import AccountType

        account = self.expense_account
        if account.account_type != AccountType.EXPENSE or account.holds_money or not account.is_active:
            raise ValidationError({"expense_account": [
                f"{account.code} {account.name} is not an active expense account; a claim is charged to what "
                "was spent on, not to a bank, a liability or an asset."]})

    @transaction.atomic
    def save(self, *args, **kwargs):
        # Shared rule B: the claim it leaves and the one it joins, both held and both drafts (its
        # CLOSED_STATES). Asked of the one it joined alone, a line was moved off an approved claim onto a draft.
        answer_to_its_document(self, "claim", lambda claim: f"{claim}: {ExpenseClaim.LINES_FIXED}")
        self.description = _text(self.description)
        if not self.description:
            raise ValidationError({"description": ["Say what was bought."]})
        if self.amount is None or self.amount <= 0:
            raise ValidationError({"amount": ["An expense is more than nothing."]})
        self.check_account()
        self.spent_on = to_date(self.spent_on) or timezone.localdate()
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "claim", lambda claim: f"{claim}: {ExpenseClaim.LINES_FIXED}")
        return super().delete(*args, **kwargs)
