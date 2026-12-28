"""
Bank reconciliation rules: what a statement line's narration and amount say it probably is.

Every month the same lines come back: "CHRGS" for 59.00, "INT CR" for the quarter's interest, "NEFT-HOOGHLY JUTE" for
part of an invoice. A rule names the text to look for in the narration, the amount range, the direction, and what such
a line is: posted to an account (a bank charge, interest), or money from or to a party (a receipt in part, a payment).

**Proposed, never posted.** `proposals(statement)` reads each unexplained line against the active rules in order
(priority, then the oldest first) and says what the first that fits would do; nothing changes. A person accepts one
(`accept`), and only then is it done, through the line's own doors: `post_to` for an account, `match` for a payment,
each with every check it asks of a person doing it by hand. A party's line is matched to the one posted payment of
that party through that bank, of that amount, that no line has yet; where there is none, accepting records the receipt
or payment for the line's amount and day (partial: what it settles is applied afterwards on the payment, as any money
on account) and matches it.

**What the money settles** is the rule's account, as Money paid's and Money received's Settles box says it: empty,
what customers or vendors owe or are owed (the company's receivable or payable, as Payment.save fills it in). One of
the staff is owed nothing there, so a rule for them names it (net pay payable, staff advances), and the payment it
records is asked what any payment is (accounting.money.refuse_what_a_payment_may_not_settle): as the rule is kept,
what nobody may; as it is accepted, what the person accepting may. A rule for a salary refund recorded it against
trade receivables under the employee's name.

**Reverse.** What an accepted proposal did is undone where it would be undone by hand: a posting by the line's
reverse_posting, a match by unmatch, and a payment it recorded is voided like any other. A rule is a setting, not a
fact: changed or deleted, it changes what is proposed from then on and nothing already done.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q

from apps.core.models import AuditModel, lock_rows

from .money import refuse_what_a_payment_may_not_settle


class RuleAction(models.TextChoices):
    POST = "post", "Post to an account"
    PARTY = "party", "Money from or to a party"


class RuleDirection(models.TextChoices):
    EITHER = "", "In or out"
    IN = "in", "Money in"
    OUT = "out", "Money out"


class BankRule(AuditModel):
    name = models.CharField(max_length=64)
    bank_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="bank_rules",
        help_text="The bank it reads the statements of. Blank: every bank.")
    narration_contains = models.CharField(
        max_length=64, blank=True, help_text="Text the line's narration holds, any case. Blank: any narration.")
    amount_from = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True,
                                      help_text="The least amount, either way. Blank: no least.")
    amount_to = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True,
                                    help_text="The most, either way. Blank: no most.")
    direction = models.CharField(max_length=4, choices=RuleDirection.choices, blank=True, default="")
    action = models.CharField(max_length=8, choices=RuleAction.choices, default=RuleAction.POST)
    # On money from or to a party, what it settles; blank, what customers or vendors owe or are owed (the module's
    # docstring). The help text is left as it was: a change to it is a migration, made with the next one here.
    account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="+", help_text="Posting: the account the line goes to.")
    party = models.ForeignKey("core.Party", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                              help_text="The party: on a posting, named on it; on money, whose it is.")
    priority = models.PositiveSmallIntegerField(default=100, help_text="Lower is asked first.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["priority", "pk"]
        constraints = [
            models.CheckConstraint(condition=Q(amount_from__isnull=True) | Q(amount_from__gte=0),
                                   name="bank_rule_amount_from_not_negative"),
            models.CheckConstraint(condition=Q(amount_to__isnull=True) | Q(amount_to__gte=0),
                                   name="bank_rule_amount_to_not_negative"),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self._check()
        super().save(*args, **kwargs)

    def _check(self):
        if (self.amount_from is not None and self.amount_to is not None
                and Decimal(self.amount_from) > Decimal(self.amount_to)):
            raise ValidationError({"amount_to": ["The most is not less than the least."]})
        if not (self.narration_contains or "").strip() and self.amount_from is None and self.amount_to is None:
            raise ValidationError({"narration_contains": [
                "Say the narration's text or an amount range: a rule for every line proposes nothing worth having."]})
        if self.action == RuleAction.POST:
            if not self.account_id:
                raise ValidationError({"account": ["A posting names the account the line goes to."]})
            if self.account.holds_money:
                raise ValidationError({"account": [f"{self.account} is a bank or cash account: money between two of "
                                                   "them is a transfer, matched to its entry, not posted by a rule."]})
        else:
            if not self.party_id:
                raise ValidationError({"party": ["Money from or to a party names the party."]})
            try:
                refuse_what_a_payment_may_not_settle(None, self.party, self.account)
            except ValidationError as refused:
                raise ValidationError({"account": refused.messages}) from refused
        if self.bank_account_id and not self.bank_account.holds_money:
            raise ValidationError({"bank_account": [f"{self.bank_account} is not a bank account."]})

    def fits(self, line, bank_account_id):
        if not self.is_active or (self.bank_account_id and self.bank_account_id != bank_account_id):
            return False
        amount = Decimal(line.amount)
        if self.direction == RuleDirection.IN and amount <= 0 or self.direction == RuleDirection.OUT and amount >= 0:
            return False
        size = abs(amount)
        if self.amount_from is not None and size < self.amount_from:
            return False
        if self.amount_to is not None and size > self.amount_to:
            return False
        text = (self.narration_contains or "").strip().lower()
        return not text or text in f"{line.description} {line.reference}".lower()


def _payment_for(rule, line, bank_account_id):
    """The one posted payment of the rule's party through the bank, of the line's amount, no line holds yet."""
    from .models import Payment, PaymentDirection

    direction = PaymentDirection.RECEIPT if line.amount > 0 else PaymentDirection.DISBURSEMENT
    payments = Payment.objects.filter(
        party=rule.party, bank_account_id=bank_account_id, direction=direction, posted=True,
        voided_entry__isnull=True, statement_lines__isnull=True)
    if rule.account_id:  # what the rule says such money settles
        payments = payments.filter(counterpart_account_id=rule.account_id)
    found = [payment for payment in payments.order_by("payment_date", "pk")
             if payment.signed_base_amount() == line.amount]
    return found[0] if len(found) == 1 else None


def proposal(line, rule, bank_account_id):
    """What accepting `rule` for `line` would do, as words and the record it would use; nothing is changed."""
    amount = abs(line.amount)
    if rule.action == RuleAction.POST:
        # A line the books already carry (a returned cheque's charges, booked when it was returned) is matched to that
        # entry: posting it is refused (BankStatementLine.post_to), and a proposal that can never be accepted stayed
        # on the panel.
        booked = line.already_booked()
        if booked is not None:
            return {"does": "match_entry", "entry": booked.pk, "party": rule.party_id,
                    "says": f"Match JE-{booked.pk} ({booked.reference or booked.memo}), which already moved {amount} "
                            "through the bank"}
        return {"does": "post", "account": rule.account_id, "party": rule.party_id,
                "says": f"Post {amount} to {rule.account}"}
    payment = _payment_for(rule, line, bank_account_id)
    if payment is not None:
        return {"does": "match", "payment": payment.pk, "party": rule.party_id,
                "says": f"Match {payment.number} from {rule.party}"}
    what = "receipt from" if line.amount > 0 else "payment to"
    against = f" against {rule.account}" if rule.account_id else ""
    return {"does": "record", "party": rule.party_id,
            "says": f"Record a {what} {rule.party} of {amount}{against} and match it"}


def proposals(statement):
    """[(line, rule, proposal)] for each unexplained line a rule fits: the first rule by priority."""
    rules = list(BankRule.objects.filter(is_active=True).select_related("account", "party", "bank_account"))
    found = []
    for line in statement.lines.order_by("date", "pk"):
        if line.is_resolved():
            continue
        rule = next((rule for rule in rules if rule.fits(line, statement.bank_account_id)), None)
        if rule is not None:
            found.append((line, rule, proposal(line, rule, statement.bank_account_id)))
    return found


def accept(line, rule, user=None):
    """
    Do what `rule` proposes for `line`, now that a person has said so, through the line's own doors; the line.
    Refused where the rule no longer fits the line, or the person may not do what it would do (`user`, when given).
    """
    from .models import BankStatementLine, JournalEntry, Payment, PaymentDirection

    with transaction.atomic():
        lock_rows(line)
        line = BankStatementLine.objects.select_related("statement").get(pk=line.pk)
        bank_account_id = line.statement.bank_account_id
        if line.is_resolved():
            raise ValidationError("This line is already explained.")
        if not rule.fits(line, bank_account_id):
            raise ValidationError(f"The rule {rule} does not fit this line.")
        said = proposal(line, rule, bank_account_id)
        needs = {"post": "accounting.post_journalentry", "match": "accounting.change_bankstatementline",
                 "match_entry": "accounting.change_bankstatementline", "record": "accounting.post_payment"}[said["does"]]
        if user is not None and not user.has_perm(needs):
            raise ValidationError(f"Accepting this would {said['says'][0].lower()}{said['says'][1:]}, which is "
                                  "not yours to do.")
        if said["does"] == "post":
            line.post_to(rule.account, party=rule.party, memo=f"{line.description} (rule: {rule.name})")
            return line
        if said["does"] == "match":
            line.match(Payment.objects.get(pk=said["payment"]))
            return line
        if said["does"] == "match_entry":
            line.match_entry(JournalEntry.objects.get(pk=said["entry"]))
            return line
        receiving = line.amount > 0
        # Against what the rule says it settles; empty, the company's receivable or payable, as a payment keyed by
        # hand takes it (Payment.save). Asked as one keyed by hand is, of the person accepting it: a rule kept before
        # this was asked, or for a party who has since become one of the staff, is refused here.
        try:
            refuse_what_a_payment_may_not_settle(user, rule.party, rule.account)
        except ValidationError as refused:
            raise ValidationError(f"The rule {rule} records no payment: {' '.join(refused.messages)}") from refused
        payment = Payment.objects.create(
            party=rule.party, direction=PaymentDirection.RECEIPT if receiving else PaymentDirection.DISBURSEMENT,
            payment_date=line.date, amount=abs(line.amount), bank_account_id=bank_account_id,
            counterpart_account=rule.account, reference=(line.reference or "")[:64],
            memo=f"{line.description} (rule: {rule.name})")
        payment.post()
        line.match(payment)
        return line
