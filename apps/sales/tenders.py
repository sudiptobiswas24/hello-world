"""
The tender register (w2-sal, part 2; calc_w2-sal/part2_scenarios.py, TENDER).

A customer's tender (a government board, a cement company's purchase department) is prepared, its earnest money
deposit paid, our bid submitted, the bids opened and ranked (L1 the lowest), and the result recorded: won, it
makes its order or its rate contract; lost, the deposit comes back.

- Lines are our bid (item, quantity, rate): fixed once submitted. Bids are everyone's as opened, with the rank
  the customer read out; ours is the lines' total at the rank entered for us. Fixed once the result is recorded.
- Won needs us at L1, or a reason (L1 declined, matched at the L1 rate); lost needs a reason. Undone while nothing
  has been made from it: the order (a draft deleted frees it) or the rate contract (deleted while nothing is
  ordered on it).
- The EMD is a deposit with the customer, not an expense: paid, Dr EMD deposits (the customer named) / Cr bank;
  refunded, Dr bank / Cr EMD deposits; forfeited, Dr EMD forfeited / Cr EMD deposits. Each movement keeps the
  accounts it booked to (the sales settings name them), and is undone by reversal on a day correction_date
  allows, the latest first: a refund before the payment it returns.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.models import Account, JournalEntry, JournalLine, round_money
from apps.core.models import (AuditModel, DocumentSequence, Party, PartyRole, answer_to_its_document,
                              correction_date, documents_it_answers_to, names_another, numbered_in_one_transaction,
                              require_role, serialised, to_date)

ZERO = Decimal("0")


class TenderStatus(models.TextChoices):
    OPEN = "open", "Being prepared"
    SUBMITTED = "submitted", "Submitted"
    WON = "won", "Won"
    LOST = "lost", "Lost"


class Tender(AuditModel):
    number = models.CharField(max_length=32, blank=True, editable=False)
    customer = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="tenders")
    reference = models.CharField(max_length=64, help_text="The customer's own tender number.")
    title = models.CharField(max_length=200)
    due_on = models.DateField(help_text="The day bids are due.")
    status = models.CharField(max_length=16, choices=TenderStatus.choices, default=TenderStatus.OPEN, editable=False)
    submitted_on = models.DateField(null=True, blank=True, editable=False)
    emd_amount = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO,
                                     help_text="The earnest money deposit the tender asks; nothing if none.")
    our_rank = models.PositiveSmallIntegerField(null=True, blank=True,
                                                help_text="Where our bid ranked as the bids were opened: 1 for L1.")
    result_on = models.DateField(null=True, blank=True, editable=False)
    result_reason = models.CharField(max_length=255, blank=True, editable=False,
                                     help_text="Why it was lost, or why won when we were not L1.")
    sales_order = models.ForeignKey("sales.SalesOrder", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="tenders", editable=False)
    rate_contract = models.ForeignKey("sales.PriceList", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="tenders", editable=False)
    notes = models.TextField(blank=True)

    # Decided, nothing hangs off it changes (shared rule B); our bid's lines close sooner, at submission, and the
    # bids opened close at the result (TenderLine, TenderBid).
    CLOSED_STATES = ("won", "lost")

    class Meta:
        ordering = ["-due_on", "-pk"]
        permissions = [("move_emd", "Can pay, refund, forfeit and undo a tender's earnest money deposit")]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""), name="unique_tender_number"),
            models.CheckConstraint(check=Q(emd_amount__gte=0), name="tender_emd_not_negative"),
            models.CheckConstraint(check=Q(our_rank__isnull=True) | Q(our_rank__gte=1), name="tender_rank_from_one"),
        ]

    def __str__(self):
        return f"{self.number or 'Tender'} {self.reference}"

    # Fixed once submitted: what the customer holds our bid as.
    FIXED_ONCE_SUBMITTED = ("customer_id", "reference", "due_on")

    @numbered_in_one_transaction
    def save(self, *args, **kwargs):
        if names_another(self, "customer"):
            require_role(self.customer, PartyRole.CUSTOMER)
        if self._state.adding:
            self.number = DocumentSequence.next_for("sales.tender", timezone.localdate(), name="Tenders",
                                                    prefix="TN-")
        else:
            stored = Tender.objects.get(pk=self.pk)
            if stored.status != TenderStatus.OPEN:
                moved = [name for name in self.FIXED_ONCE_SUBMITTED
                         if getattr(stored, name) != getattr(self, name) and str(getattr(stored, name)) != str(
                             getattr(self, name))]
                if moved:
                    raise ValidationError(f"{self} has been submitted: its customer, reference and due day stand.")
            if stored.status in (TenderStatus.WON, TenderStatus.LOST) and stored.our_rank != self.our_rank:
                raise ValidationError({"our_rank": [f"{self} is {stored.get_status_display().lower()}; the ranking "
                                                    "it was decided on stands. Undo the result first."]})
            if stored.emd_amount != self.emd_amount and self.emd_standing() is not None:
                raise ValidationError({"emd_amount": ["The deposit has been paid at what it asked; undo the payment "
                                                      "first."]})
        if self.our_rank is not None and self.status == TenderStatus.OPEN:
            raise ValidationError({"our_rank": ["Ranked once the bids are opened: submit it first."]})
        if self.our_rank is not None and self.pk and self.bids.filter(rank=self.our_rank).exists():
            raise ValidationError({"our_rank": [f"Another bidder stands at L{self.our_rank}."]})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != TenderStatus.OPEN or self.emd_movements.exists():
            raise ValidationError(f"{self} has been submitted or its deposit paid: it stays, as the record of it.")
        return super().delete(*args, **kwargs)

    def our_total(self):
        return sum((line.amount() for line in self.lines.all()), ZERO)

    def ranking(self):
        """Every bid as opened, ours among them, lowest rank first; unranked last."""
        rows = [{"bidder": bid.bidder, "amount": bid.amount, "rank": bid.rank, "is_us": False}
                for bid in self.bids.all()]
        rows.append({"bidder": "Our bid", "amount": self.our_total(), "rank": self.our_rank, "is_us": True})
        return sorted(rows, key=lambda row: (row["rank"] is None, row["rank"] or 0, row["amount"]))

    # --- the bid ---------------------------------------------------------------------------------------------

    @serialised("status")
    def submit(self, on_date=None):
        if self.status != TenderStatus.OPEN:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}, not being prepared.")
        lines = list(self.lines.all())
        if not lines or any(line.rate <= 0 or line.quantity <= 0 for line in lines):
            raise ValidationError("Our bid is its lines, each with a quantity and a rate: add them first.")
        self.status, self.submitted_on = TenderStatus.SUBMITTED, to_date(on_date) or timezone.localdate()
        super().save(update_fields=["status", "submitted_on", "updated_at"])

    @serialised("status")
    def reopen(self):
        """Taken back to be prepared again: only before any bid is entered against it."""
        if self.status != TenderStatus.SUBMITTED:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}, not submitted.")
        if self.bids.exists() or self.our_rank is not None:
            raise ValidationError(f"{self}'s bids have been opened and entered: what we bid stands.")
        self.status, self.submitted_on = TenderStatus.OPEN, None
        super().save(update_fields=["status", "submitted_on", "updated_at"])

    @serialised("status", "our_rank")
    def record_result(self, won, reason="", on_date=None):
        reason = (reason or "").strip()
        if self.status != TenderStatus.SUBMITTED:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}: only a submitted tender is won "
                                  "or lost.")
        if won and self.our_rank != 1 and not reason:
            ranked = f"L{self.our_rank}" if self.our_rank else "not ranked"
            raise ValidationError({"reason": [f"We were {ranked}: say why it was won (L1 declined, matched at L1)."]})
        if not won and not reason:
            raise ValidationError({"reason": ["Say why it was lost."]})
        day = to_date(on_date) or timezone.localdate()
        if day < self.submitted_on:
            raise ValidationError({"on_date": [f"{self} was submitted on {self.submitted_on:%d %b %Y}."]})
        self.status = TenderStatus.WON if won else TenderStatus.LOST
        self.result_on, self.result_reason = day, reason[:255]
        super().save(update_fields=["status", "result_on", "result_reason", "updated_at"])

    @serialised("status", "sales_order", "rate_contract")
    def undo_result(self):
        if self.status not in (TenderStatus.WON, TenderStatus.LOST):
            raise ValidationError(f"{self} has no result to undo.")
        made = self.sales_order or self.rate_contract
        if made is not None:
            raise ValidationError(f"{made} was made from {self}: take it back first, while nothing stands on it.")
        self.status, self.result_on, self.result_reason = TenderStatus.SUBMITTED, None, ""
        super().save(update_fields=["status", "result_on", "result_reason", "updated_at"])

    def _refuse_making(self):
        if self.status != TenderStatus.WON:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}: only a won tender makes an "
                                  "order or a rate contract.")
        made = self.sales_order or self.rate_contract
        if made is not None:
            raise ValidationError(f"{self} has made {made} already.")

    @serialised("status", "sales_order", "rate_contract")
    def make_order(self, user=None, on_date=None):
        """A draft order at the rates bid, for the sales side to confirm as any other."""
        from .models import SalesOrder, SalesOrderLine

        self._refuse_making()
        order = SalesOrder.objects.create(customer=self.customer, order_date=to_date(on_date) or timezone.localdate(),
                                          reference=self.reference[:64], created_by=user, updated_by=user)
        for line in self.lines.select_related("item"):
            SalesOrderLine.objects.create(order=order, item=line.item, uom=line.uom or line.item.uom,
                                          description=line.description or line.item.name, quantity=line.quantity,
                                          unit_price=line.rate)
        self.sales_order = order
        super().save(update_fields=["sales_order", "updated_at"])
        return order

    @serialised("status", "sales_order", "rate_contract")
    def make_rate_contract(self, code, valid_from, valid_to, user=None):
        """The customer's rate contract at the rates bid, over the window the tender agreed."""
        from .models import PriceList, PriceListItem

        self._refuse_making()
        code = (code or "").strip()
        if not code:
            raise ValidationError({"code": ["Give the rate contract a code."]})
        lines = list(self.lines.select_related("item"))
        items = [line.item_id for line in lines]
        if len(set(items)) != len(items):
            raise ValidationError("The bid names an item twice; a rate contract holds one rate an item.")
        # A rate contract's price is per the item's stocking unit, as every price list's is (pricing.resolve_price);
        # a bid is per the unit it was made in. 120.00 a dozen is 10.00 an each: written as 120.00, an order of 12
        # each was priced at 1,440.00 (review of w2-sal, probe test_C).
        prices = [(line, self.price_per_stocking_unit(line)) for line in lines]
        contract = PriceList.objects.create(code=code, name=self.title[:128], customer=self.customer,
                                            valid_from=to_date(valid_from), valid_to=to_date(valid_to),
                                            created_by=user, updated_by=user)
        for line, price in prices:
            PriceListItem.objects.create(price_list=contract, item=line.item, unit_price=price)
        self.rate_contract = contract
        super().save(update_fields=["rate_contract", "updated_at"])
        return contract

    @staticmethod
    def price_per_stocking_unit(line):
        """
        A bid line's rate restated per its item's stocking unit, for a rate contract. Refused where that is not a
        price at two places: rounded and multiplied back up, 100.00 a dozen kept as 8.33 an each bills 99.96 for a
        dozen (never round a per-unit figure and multiply it back).
        """
        factor = line.item.unit_factor(line.uom) if line.uom_id else Decimal("1")
        price = line.rate / factor
        if price != price.quantize(Decimal("0.01")):
            per = format(price.quantize(Decimal("0.0001")).normalize(), "f")
            raise ValidationError(f"{line.item} was bid at {line.rate} a {line.uom}: {per} a {line.item.uom}, which a "
                                  f"rate contract (a price for each {line.item.uom}, at two places) cannot hold "
                                  "exactly. Make the order instead, or bid in the item's own unit.")
        return price.quantize(Decimal("0.01"))

    def orders_first(self):
        """The order it made, held before the tender where a step reaches both (take_back_what_it_made): the
        order's cancel holds the order, then frees the tender."""
        return [self.sales_order] if self.sales_order_id else []

    def free_its_order(self, order):
        """
        Its order cancelled (SalesOrder.cancel, which holds both): the tender is still won, and free to make its
        order again or have its result undone (O722, as a quotation and an opportunity open again). Left pointing
        at the cancelled order, nothing could make another or undo the result. Says so, in words.
        """
        self.sales_order = None
        super().save(update_fields=["sales_order", "updated_at"])
        return (f"{self.number} is still won, its order {order.number or order} cancelled: it may make its order "
                "again, or have its result undone.")

    @serialised("status", "sales_order", "rate_contract", held_first="orders_first")
    def take_back_what_it_made(self):
        """
        The reverse of making: the order deleted while it is a draft, the rate contract while nothing is ordered on
        it. The order is held before its lines go, as the lock order has it.
        """
        from apps.core.models import lock_rows

        from .models import OrderStatus

        if self.sales_order is not None:
            order = self.sales_order
            lock_rows(order)
            if order.status != OrderStatus.DRAFT:
                raise ValidationError(f"{order} has been {order.get_status_display().lower()}: cancel it on its own "
                                      "page; it stays the record of what the tender made.")
            order.delete()
        elif self.rate_contract is not None:
            self.rate_contract.delete()
        else:
            raise ValidationError(f"{self} has made nothing to take back.")
        self.sales_order = self.rate_contract = None
        super().save(update_fields=["sales_order", "rate_contract", "updated_at"])

    # --- the earnest money deposit ---------------------------------------------------------------------------

    def emd_standing(self, kind=None):
        rows = self.emd_movements.filter(reversed_entry__isnull=True)
        if kind is not None:
            rows = rows.filter(kind=kind)
        return rows.order_by("-pk").first()

    def _move(self, kind, day, debit, credit, memo, **kept):
        entry = JournalEntry.objects.create(date=day, reference=self.number, memo=memo)
        JournalLine.objects.create(entry=entry, account=debit, party=self.customer, debit=self.emd_amount,
                                   description=memo)
        JournalLine.objects.create(entry=entry, account=credit, party=self.customer, credit=self.emd_amount,
                                   description=memo)
        entry.post()
        return EmdMovement.objects.create(tender=self, kind=kind, date=day, amount=self.emd_amount,
                                          journal_entry=entry, **kept)

    @serialised("status", "emd_amount")
    def pay_emd(self, bank_account, on_date=None):
        from apps.accounting.money import refuse_as_money_account

        from .sales_settings import SalesSettings

        if self.emd_amount <= 0:
            raise ValidationError({"emd_amount": [f"{self} asks no deposit."]})
        if self.emd_standing() is not None:
            raise ValidationError(f"{self}'s deposit has been paid already.")
        if bank_account is None:
            raise ValidationError({"bank_account": ["The bank account it is paid from."]})
        refuse_as_money_account(bank_account)
        deposits = SalesSettings.account("emd_deposit", f"{self}'s deposit of {self.emd_amount} sits somewhere")
        day = to_date(on_date) or timezone.localdate()
        return self._move(EmdKind.PAID, day, deposits, bank_account,
                          f"EMD paid to {self.customer.name}, {self.reference}", bank_account=bank_account,
                          deposit_account=deposits)

    def _paid_and_unsettled(self, day):
        paid = self.emd_standing(EmdKind.PAID)
        if paid is None:
            raise ValidationError(f"{self}'s deposit has not been paid.")
        settled = self.emd_movements.filter(reversed_entry__isnull=True).exclude(kind=EmdKind.PAID).first()
        if settled is not None:
            raise ValidationError(f"{self}'s deposit was {settled.get_kind_display().lower()} on "
                                  f"{settled.date:%d %b %Y}.")
        if day < paid.date:
            raise ValidationError({"on_date": [f"{self}'s deposit was paid on {paid.date:%d %b %Y}."]})
        return paid

    @serialised("status", "emd_amount")
    def refund_emd(self, bank_account, on_date=None):
        from apps.accounting.money import refuse_as_money_account

        day = to_date(on_date) or timezone.localdate()
        paid = self._paid_and_unsettled(day)
        if bank_account is None:
            raise ValidationError({"bank_account": ["The bank account it came back into."]})
        refuse_as_money_account(bank_account)
        return self._move(EmdKind.REFUNDED, day, bank_account, paid.deposit_account,
                          f"EMD refunded by {self.customer.name}, {self.reference}", bank_account=bank_account,
                          deposit_account=paid.deposit_account)

    @serialised("status", "emd_amount")
    def forfeit_emd(self, reason, on_date=None):
        from .sales_settings import SalesSettings

        reason = (reason or "").strip()
        if not reason:
            raise ValidationError({"reason": ["Say why the deposit was forfeited."]})
        day = to_date(on_date) or timezone.localdate()
        paid = self._paid_and_unsettled(day)
        forfeited = SalesSettings.account("emd_forfeit", f"{self}'s forfeited deposit is a loss booked somewhere")
        return self._move(EmdKind.FORFEITED, day, forfeited, paid.deposit_account,
                          f"EMD forfeited by {self.customer.name}, {self.reference}: {reason}"[:255],
                          deposit_account=paid.deposit_account, forfeit_account=forfeited, reason=reason[:255])

    @serialised("status")
    def undo_emd(self, reason, on_date=None):
        """The latest standing movement taken back by reversal: a refund or forfeit before the payment."""
        reason = (reason or "").strip()
        if not reason:
            raise ValidationError({"reason": ["Say why it is undone."]})
        movement = self.emd_standing()
        if movement is None:
            raise ValidationError(f"{self}'s deposit has nothing standing to undo.")
        day = correction_date(on_date, movement.date, f"{self}'s deposit {movement.get_kind_display().lower()} is "
                              "not undone on", f"it was {movement.get_kind_display().lower()}")
        movement.reversed_entry = movement.journal_entry.create_reversal(
            entry_date=day, memo=f"Undone: {movement.journal_entry.memo}")
        movement.reversed_on, movement.undo_reason = day, reason[:255]
        movement.save(update_fields=["reversed_entry", "reversed_on", "undo_reason", "updated_at"])
        return movement


class TenderLine(AuditModel):
    """One item of our bid."""

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="tender_lines")
    description = models.CharField(max_length=255, blank=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    uom = models.ForeignKey("core.UnitOfMeasure", null=True, blank=True, on_delete=models.PROTECT,
                            related_name="+", help_text="Blank: the item's own.")
    rate = models.DecimalField(max_digits=18, decimal_places=2, help_text="Our rate for each unit, as bid.")

    class Meta:
        ordering = ["pk"]
        constraints = [models.CheckConstraint(check=Q(quantity__gt=0) & Q(rate__gte=0), name="tender_line_figures")]

    def __str__(self):
        return f"{self.item} {self.quantity} @ {self.rate}"

    def amount(self):
        return round_money(self.quantity * self.rate)

    @staticmethod
    def _not_open(tender):
        return tender.status != TenderStatus.OPEN

    @staticmethod
    def _refused(tender):
        return f"{tender} has been submitted: what we bid stands."

    def locked_before_it(self):
        """The tenders it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "tender")

    @transaction.atomic
    def save(self, *args, **kwargs):
        answer_to_its_document(self, "tender", self._refused, fixed=self._not_open)
        if self.uom_id is None:
            self.uom = self.item.uom
        if not self.description:
            self.description = self.item.name
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "tender", self._refused, fixed=self._not_open)
        return super().delete(*args, **kwargs)


class TenderBid(AuditModel):
    """Another bidder's bid as opened, with the rank the customer read out."""

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE, related_name="bids")
    bidder = models.CharField(max_length=128)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    rank = models.PositiveSmallIntegerField(null=True, blank=True, help_text="1 for L1, 2 for L2.")
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["rank", "amount", "pk"]
        constraints = [
            models.CheckConstraint(check=Q(amount__gt=0), name="tender_bid_amount_positive"),
            models.CheckConstraint(check=Q(rank__isnull=True) | Q(rank__gte=1), name="tender_bid_rank_from_one"),
            models.UniqueConstraint(fields=["tender", "rank"], condition=Q(rank__isnull=False),
                                    name="one_bidder_a_rank"),
        ]

    def __str__(self):
        return f"{self.bidder} {self.amount}" + (f" (L{self.rank})" if self.rank else "")

    @staticmethod
    def _not_opened(tender):
        return tender.status != TenderStatus.SUBMITTED

    @staticmethod
    def _refused(tender):
        return (f"{tender} is {tender.get_status_display().lower()}: bids are entered as they are opened, after it "
                "is submitted and before its result.")

    def locked_before_it(self):
        """The tenders it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "tender")

    @transaction.atomic
    def save(self, *args, **kwargs):
        answer_to_its_document(self, "tender", self._refused, fixed=self._not_opened)
        tender = Tender.objects.get(pk=self.tender_id)
        if self.rank is not None and self.rank == tender.our_rank:
            raise ValidationError({"rank": [f"Our bid stands at L{self.rank}."]})
        if self.rank is not None and TenderBid.objects.filter(tender=tender, rank=self.rank).exclude(
                pk=self.pk).exists():
            raise ValidationError({"rank": [f"Another bidder stands at L{self.rank}."]})
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "tender", self._refused, fixed=self._not_opened)
        return super().delete(*args, **kwargs)


class EmdKind(models.TextChoices):
    PAID = "paid", "Paid"
    REFUNDED = "refunded", "Refunded"
    FORFEITED = "forfeited", "Forfeited"


class EmdMovement(AuditModel):
    """One movement of a tender's deposit, with the accounts it booked to: undone by reversal, never edited."""

    tender = models.ForeignKey(Tender, on_delete=models.PROTECT, related_name="emd_movements", editable=False)
    kind = models.CharField(max_length=16, choices=EmdKind.choices, editable=False)
    date = models.DateField(editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    bank_account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                     editable=False)
    deposit_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False)
    forfeit_account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                        editable=False)
    reason = models.CharField(max_length=255, blank=True, editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    reversed_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+", editable=False)
    reversed_on = models.DateField(null=True, blank=True, editable=False)
    undo_reason = models.CharField(max_length=255, blank=True, editable=False)

    WRITTEN_AFTER = ("reversed_entry", "reversed_on", "undo_reason")
    CORRECTED_BY = "undone by reversal on the tender, and moved again"

    class Meta:
        ordering = ["date", "pk"]
        constraints = [models.CheckConstraint(check=Q(amount__gt=0), name="emd_movement_amount_positive")]

    def __str__(self):
        return f"EMD {self.get_kind_display().lower()} {self.amount} on {self.tender}"


def emd_banked():
    """
    What Tender.pay_emd and Tender.refund_emd moved through a bank, and the reversals that undid them
    (accounting.register_bank_movements): a statement line is matched to these, never posted again.
    """
    banked = EmdMovement.objects.filter(bank_account__isnull=False)
    return JournalEntry.objects.filter(Q(pk__in=banked.values("journal_entry"))
                                       | Q(pk__in=banked.filter(reversed_entry__isnull=False).values("reversed_entry")))
