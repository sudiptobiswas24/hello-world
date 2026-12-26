"""
Before the order: the enquiry that may become a customer, what it may
be worth, and what was said and done on the way. Quote-to-cash begins
at the quotation; this is what comes before it, kept by the rep.

A lead is a company that asked, not yet a party. Converted, it becomes
a customer the rep carries and an opportunity to win; lost, it says why.
An opportunity is one piece of business with a stage, a value and a
chance, quoted from here, ending won (an order) or lost (a reason). An
activity is a call, a visit or a note against one of them, with a
follow-up date the morning checks watch. A campaign is what brought the
leads, and what it brought back.

A rep sees their own, and leads nobody owns, so they can take them.
Converted and lost are closed: what they said then stands.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Count, F, Q, Sum
from django.utils import timezone

from apps.core.models import (
    numbered_in_one_transaction,AuditModel, DocumentSequence, Party, PartyRole, PartyRoleAssignment, lock_rows,
                              correction_date, serialised, to_date)

ZERO = Decimal("0")
PAISA = Decimal("0.01")
NOT_A_REP = "A rep's leads, opportunities and activities are their own: the owner is you."


class LeadSource(models.TextChoices):
    REFERRAL = "referral", "Referral"
    WALK_IN = "walk_in", "Walked in"
    PHONE = "phone", "Phone or WhatsApp"
    WEB = "web", "Website"
    EXHIBITION = "exhibition", "Exhibition"
    CAMPAIGN = "campaign", "Campaign"
    OTHER = "other", "Other"


class LeadStatus(models.TextChoices):
    NEW = "new", "New"
    WORKING = "working", "Being worked"
    CONVERTED = "converted", "Converted"
    LOST = "lost", "Lost"
    MERGED = "merged", "Merged into another"  # one lead entered twice (LeadMerge)


class Channel(models.TextChoices):
    EXHIBITION = "exhibition", "Exhibition"
    PRINT = "print", "Print"
    DIGITAL = "digital", "Digital"
    FIELD = "field", "Field visits"
    REFERRAL = "referral", "Referral drive"
    OTHER = "other", "Other"


class Stage(models.TextChoices):
    NEW = "new", "New"
    QUALIFIED = "qualified", "Qualified"
    QUOTED = "quoted", "Quoted"
    WON = "won", "Won"
    LOST = "lost", "Lost"


# The chance a stage carries unless the rep says otherwise.
CHANCE = {Stage.NEW: 10, Stage.QUALIFIED: 30, Stage.QUOTED: 60, Stage.WON: 100, Stage.LOST: 0}
OPEN_STAGES = (Stage.NEW, Stage.QUALIFIED, Stage.QUOTED)
# Business won: a win whose order was not cancelled (O722). Cancelling an order reopens what it won; this keeps
# a win made before that rule, into an order since cancelled, out of won value too.
WON_BUSINESS = Q(stage=Stage.WON) & ~Q(sales_order__status="cancelled")


class ActivityKind(models.TextChoices):
    CALL = "call", "Call"
    VISIT = "visit", "Visit"
    EMAIL = "email", "Email or message"
    NOTE = "note", "Note"
    FOLLOW_UP = "follow_up", "Follow-up"


# What a lead's score counts as somebody having spoken to them: a call or
# a visit, made. A note, a mail or a follow-up is something done about the
# lead rather than with it; counted, a note that found their website scored
# as a call.
CONTACT_KINDS = (ActivityKind.CALL, ActivityKind.VISIT)


def contacts_made(through=""):
    """Calls and visits done, asked of activities or through `through` ("activities__")."""
    return Q(**{f"{through}done_on__isnull": False, f"{through}kind__in": CONTACT_KINDS})


def _active_rep(party):
    from .models import SalesRep

    return SalesRep.objects.filter(party=party, is_active=True).exists()


def _check_owner(owner):
    if owner is not None and not _active_rep(owner):
        raise ValidationError({"owner": f"{owner} is not an active sales rep."})


class Campaign(AuditModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    channel = models.CharField(max_length=16, choices=Channel.choices, default=Channel.OTHER)
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)
    budget = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, help_text="What it was allowed to cost.")
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-starts_on", "code"]
        constraints = [
            models.CheckConstraint(check=Q(budget__gte=0), name="campaign_budget_not_negative"),
            models.CheckConstraint(check=Q(ends_on__isnull=True) | Q(ends_on__gte=F("starts_on")),
                                   name="campaign_ends_after_it_starts"),
        ]

    def __str__(self):
        return f"{self.code} {self.name}"

    def save(self, *args, **kwargs):
        if self.ends_on is not None and self.ends_on < self.starts_on:
            raise ValidationError({"ends_on": "A campaign ends after it starts."})
        if self.budget < 0:
            raise ValidationError({"budget": "A budget is nothing or more."})
        super().save(*args, **kwargs)

    def results(self):
        """What it brought: leads, how many became customers, the business opened and the business won."""
        leads = self.leads.aggregate(
            leads=Count("id"), converted=Count("id", filter=Q(status=LeadStatus.CONVERTED)))
        business = self.opportunities.aggregate(
            opportunities=Count("id"), won=Count("id", filter=WON_BUSINESS),
            open_value=Sum("value", filter=Q(stage__in=OPEN_STAGES)), won_value=Sum("value", filter=WON_BUSINESS))
        return {
            "leads": leads["leads"],
            "converted": leads["converted"],
            "opportunities": business["opportunities"],
            "open_value": (business["open_value"] or ZERO).quantize(PAISA),
            "won": business["won"],
            "won_value": (business["won_value"] or ZERO).quantize(PAISA),
            "budget": self.budget,
        }


class Lead(AuditModel):
    number = models.CharField(max_length=32, blank=True, editable=False)
    company_name = models.CharField(max_length=255)
    contact_name = models.CharField(max_length=128, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    email = models.CharField(max_length=254, blank=True)
    city = models.CharField(max_length=64, blank=True)
    state = models.CharField(max_length=64, blank=True)
    source = models.CharField(max_length=16, choices=LeadSource.choices, default=LeadSource.OTHER)
    campaign = models.ForeignKey(Campaign, null=True, blank=True, on_delete=models.PROTECT, related_name="leads")
    interest = models.CharField(max_length=255, blank=True,
                                help_text="What they asked for: 50 kg cement sacks, twenty thousand a month.")
    owner = models.ForeignKey(Party, null=True, blank=True, on_delete=models.PROTECT, related_name="leads_owned",
                              help_text="The rep who carries it. Empty, any rep may take it.")
    status = models.CharField(max_length=16, choices=LeadStatus.choices, default=LeadStatus.NEW)
    converted_party = models.ForeignKey(Party, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                        editable=False)
    converted_on = models.DateField(null=True, blank=True, editable=False)
    lost_reason = models.CharField(max_length=255, blank=True, editable=False)
    merged_into = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                    editable=False, help_text="The lead it was entered twice as (LeadMerge).")

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""), name="unique_lead_number"),
        ]

    def __str__(self):
        return f"{self.number} {self.company_name}"

    def is_open(self):
        return self.status in (LeadStatus.NEW, LeadStatus.WORKING)

    @numbered_in_one_transaction
    def save(self, *args, **kwargs):
        if not self.company_name.strip():
            raise ValidationError({"company_name": "Who asked?"})
        _check_owner(self.owner)
        closing = getattr(self, "_closing", False)
        if self._state.adding:
            self.number = DocumentSequence.next_for("sales.lead", timezone.localdate(), name="Leads", prefix="LD-")
        elif not closing:
            before = Lead.objects.get(pk=self.pk)
            if not before.is_open():
                raise ValidationError(f"{self} is {before.get_status_display().lower()}; what it said then stands.")
            # New to being worked is the one step taken by hand (work(), O571); converting and losing close it.
            if before.status != self.status and (before.status, self.status) != (LeadStatus.NEW, LeadStatus.WORKING):
                raise ValidationError({"status": "A new lead is taken up as being worked; it is converted with "
                                                 "convert() and lost with lose(), and never goes back to new."})
        if not closing and not self.is_open():
            raise ValidationError({"status": "A lead is converted with convert() and lost with lose()."})
        super().save(*args, **kwargs)

    def _close(self, status, fields):
        self.status = status
        self.write_past_its_guard([*fields, "status"], flag="_closing")

    def delete(self, *args, **kwargs):
        if not self.is_open():
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; it stays.")
        return super().delete(*args, **kwargs)

    @serialised("status")
    def convert(self, user, code, name=None, on_date=None):
        """Make the customer and the opportunity; the party is the rep's, as one made by hand would be."""
        from apps.core.scoping import created, refuse_create

        if not self.is_open():
            raise ValidationError(f"{self} is {self.get_status_display().lower()}.")
        code = (code or "").strip()
        if not code:
            raise ValidationError({"code": "Give the new customer its code."})
        said = refuse_create(user, PartyRole.CUSTOMER)
        if said:
            raise ValidationError(said)
        if Party.objects.filter(code=code).exists():
            raise ValidationError({"code": f"{code!r} is already a party; give the new customer another code, "
                                           "or make an opportunity on the party there is."})
        party = Party.objects.create(code=code, name=(name or self.company_name).strip(), email=self.email,
                                     phone=self.phone, created_by=user, updated_by=user)
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.CUSTOMER, created_by=user, updated_by=user)
        created(party, PartyRole.CUSTOMER, user)
        # A lead nobody owned is the converting rep's, as the customer just made is: with no
        # owner the opportunity was nobody's, so the rep who made it read 404, and the lead stayed
        # in every rep's list naming the new customer (O119, O144).
        owner = self.owner or owner_for(user, None)
        opportunity = Opportunity.objects.create(
            customer=party, title=self.interest or f"First business with {party.name}", lead=self,
            campaign=self.campaign, owner=owner, created_by=user, updated_by=user)
        self.owner = owner
        self.converted_party = party
        self.converted_on = to_date(on_date) or timezone.localdate()
        self._close(LeadStatus.CONVERTED, ["owner", "converted_party", "converted_on"])
        return party, opportunity

    # How warm a lead is, read from its facts each time and never stored:
    # where it came from, whether it can be reached, whether it said what
    # it wants, what has been done about it, and how long it has sat.
    SOURCE_POINTS = {"referral": 25, "exhibition": 20, "campaign": 15, "web": 10, "walk_in": 10, "phone": 10, "other": 0}

    def score_reasons(self, today=None):
        """[(points, why)], the points adding to the score before it is capped at 0 to 100; nothing once closed."""
        if not self.is_open():
            return []
        today = today or timezone.localdate()
        reasons = [(self.SOURCE_POINTS.get(self.source, 0), f"from {self.get_source_display().lower()}")]
        if self.phone:
            reasons.append((10, "a phone number"))
        if self.email:
            reasons.append((10, "an email address"))
        if self.contact_name:
            reasons.append((5, "a named contact"))
        if self.interest:
            reasons.append((15, "said what they want"))
        if self.campaign_id:
            reasons.append((5, "from a campaign"))
        if self.owner_id:
            reasons.append((5, "a rep on it"))
        # A list annotates `done_count` once for the page; one lead asks.
        done = getattr(self, "done_count", None)
        if done is None:
            done = self.activities.filter(contacts_made()).count() if self.pk else 0
        if done:
            reasons.append((min(done, 4) * 5, f"{done} call{'s' if done != 1 else ''} or visit{'s' if done != 1 else ''} made"))
        age = (today - to_date(self.created_at)).days if self.created_at else 0
        if age <= 14:
            reasons.append((10, "fresh: asked within a fortnight"))
        elif age > 90:
            reasons.append((-15, f"stale: {age} days without becoming a customer"))
        return reasons

    def score(self, today=None):
        return max(0, min(100, sum(points for points, _ in self.score_reasons(today))))

    def score_summary(self, today=None):
        if not self.is_open():
            return f"not scored: {self.get_status_display().lower()}"
        return ", ".join(f"{why} {points:+d}" for points, why in self.score_reasons(today))

    def email_them(self, subject, body, user=None):
        """
        A mail to the lead's address, written in its history and as an
        email activity done today. The activity is written first, so a
        refusal (the lead's rep no longer active) sends nothing, and a
        mail that fails to go takes the activity with it.
        """
        from apps.core.mail import deliver

        if not self.email:
            raise ValidationError({"email": [f"{self} has no email address."]})
        subject = " ".join(subject.split())
        if not subject:
            raise ValidationError({"subject": ["A mail has a subject."]})
        with transaction.atomic():
            Activity.objects.create(kind=ActivityKind.EMAIL, lead=self, summary=subject[:255], notes=body or "",
                                    owner=owner_for(user, self.owner) if user is not None else self.owner,
                                    done_on=timezone.localdate())
            return deliver(self, self.email, subject, body, user=user, what=f"Mail '{subject}'")

    @serialised("status")
    def work(self):
        """
        A new lead taken up by its rep: being worked (O571, decided by the owner on 22 November 2026). Nothing set
        the status before, and the screen's choice was dropped. Only from new: a lead being worked is not new again.
        """
        if self.status != LeadStatus.NEW:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; only a new lead is taken up.")
        self.status = LeadStatus.WORKING
        self.save(update_fields=["status", "updated_at"])

    @serialised("status")
    def lose(self, reason):
        if not self.is_open():
            raise ValidationError(f"{self} is {self.get_status_display().lower()}.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why it was lost; the next rep reads it."})
        self.lost_reason = reason.strip()
        self._close(LeadStatus.LOST, ["lost_reason"])


class Opportunity(AuditModel):
    number = models.CharField(max_length=32, blank=True, editable=False)
    customer = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="opportunities")
    title = models.CharField(max_length=128, help_text="The business, in a line: 20,000 cement sacks a month.")
    lead = models.ForeignKey(Lead, null=True, blank=True, on_delete=models.PROTECT, related_name="opportunities",
                             editable=False)
    campaign = models.ForeignKey(Campaign, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="opportunities")
    owner = models.ForeignKey(Party, null=True, blank=True, on_delete=models.PROTECT,
                              related_name="opportunities_owned", help_text="The rep who carries it.")
    stage = models.CharField(max_length=16, choices=Stage.choices, default=Stage.NEW)
    value = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO,
                                help_text="What the order would be worth, before tax.")
    expected_on = models.DateField(null=True, blank=True, help_text="When the order is expected.")
    probability = models.PositiveSmallIntegerField(null=True, blank=True,
                                                   help_text="Chance in percent; empty takes the stage's own.")
    quotation = models.ForeignKey("sales.Quotation", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="opportunities", editable=False)
    sales_order = models.ForeignKey("sales.SalesOrder", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="opportunities", editable=False)
    lost_reason = models.CharField(max_length=255, blank=True, editable=False)
    closed_on = models.DateField(null=True, blank=True, editable=False)
    # Closed once and open again (O722): by reopen(), saying why, or by its order being cancelled.
    reopened_on = models.DateField(null=True, blank=True, editable=False)
    reopened_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "opportunities"
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""), name="unique_opportunity_number"),
            models.CheckConstraint(check=Q(value__gte=0), name="opportunity_value_not_negative"),
            models.CheckConstraint(check=Q(probability__isnull=True) | Q(probability__lte=100),
                                   name="opportunity_chance_is_a_percent"),
            # One order, one opportunity won into it, in the database too: the lock in win() kept it only
            # for the paths that go through win() (O136).
            models.UniqueConstraint(fields=["sales_order"], condition=Q(sales_order__isnull=False),
                                    name="one_opportunity_won_into_an_order"),
        ]

    def __str__(self):
        return f"{self.number} {self.title}"

    def is_open(self):
        return self.stage in OPEN_STAGES

    def chance(self):
        return self.probability if self.probability is not None else CHANCE[Stage(self.stage)]

    def weighted_value(self):
        return (self.value * self.chance() / 100).quantize(PAISA)

    @numbered_in_one_transaction
    def save(self, *args, **kwargs):
        if not self.title.strip():
            raise ValidationError({"title": "Say what the business is."})
        if self.value < 0:
            raise ValidationError({"value": "An opportunity is worth nothing or more."})
        if self.probability is not None and self.probability > 100:
            raise ValidationError({"probability": "A chance is a percent, up to 100."})
        _check_owner(self.owner)
        if not PartyRoleAssignment.objects.filter(party_id=self.customer_id, role=PartyRole.CUSTOMER).exists():
            raise ValidationError({"customer": f"{self.customer} is not a customer."})
        closing = getattr(self, "_closing", False)
        if self._state.adding:
            self.number = DocumentSequence.next_for("sales.opportunity", timezone.localdate(), name="Opportunities",
                                                    prefix="OP-")
        elif not closing:
            before = Opportunity.objects.get(pk=self.pk)
            if not before.is_open():
                raise ValidationError(f"{self} is {before.get_stage_display().lower()}; what closed it stands.")
        if not closing and self.stage not in OPEN_STAGES:
            raise ValidationError({"stage": "An opportunity is won with win() and lost with lose(), each saying what closed it."})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if not self.is_open():
            raise ValidationError(f"{self} is {self.get_stage_display().lower()}; it stays.")
        if self.reopened_on is not None:
            # What closed it and opened it again is its history: lose it, saying why, rather than delete it.
            raise ValidationError(f"{self} was closed once and opened again; it stays. Lose it, saying why.")
        return super().delete(*args, **kwargs)

    @serialised("stage")
    def quote(self, quotation_date, valid_until=None):
        """A draft quotation for this customer, from this rep; the lines are the rep's to add."""
        from .models import Quotation

        if not self.is_open():
            raise ValidationError(f"{self} is {self.get_stage_display().lower()}.")
        if self.quotation_id:
            raise ValidationError(f"{self} is quoted already, as {self.quotation.number}.")
        quotation_date = to_date(quotation_date)
        quotation = Quotation.objects.create(customer=self.customer, quotation_date=quotation_date,
                                             valid_until=to_date(valid_until) if valid_until else None,
                                             sales_rep=self.owner, reference=self.number)
        self.quotation = quotation
        self.stage = Stage.QUOTED
        self.save(update_fields=["quotation", "stage", "updated_at"])
        return quotation

    def _close(self, stage, on_date, fields):
        self.stage = stage
        self.closed_on = to_date(on_date) or timezone.localdate()
        self.write_past_its_guard(["stage", "closed_on", *fields], flag="_closing")

    @serialised("stage")
    def win(self, sales_order=None, on_date=None):
        if not self.is_open():
            raise ValidationError(f"{self} is {self.get_stage_display().lower()}.")
        if sales_order is not None and sales_order.customer_id != self.customer_id:
            raise ValidationError({"sales_order": f"{sales_order} is {sales_order.customer}'s, not {self.customer}'s."})
        if sales_order is not None:
            # One order is one piece of business won: credited to two
            # opportunities, 250,000 won read as 350,000. Asked with the
            # order held, so two wins naming it at once cannot both find it free.
            lock_rows(sales_order, refresh=False)
            from .models import OrderStatus, SalesOrder

            # Read under its lock: an order cancelled wins nothing, and cancelling one reopens what it won (O722).
            if SalesOrder.objects.filter(pk=sales_order.pk, status=OrderStatus.CANCELLED).exists():
                raise ValidationError({"sales_order": f"{sales_order.number} is cancelled; it wins nothing."})
            won = Opportunity.objects.filter(sales_order=sales_order).exclude(pk=self.pk).first()
            if won is not None:
                raise ValidationError({"sales_order": f"{sales_order.number} already won {won}; one order "
                                                      "wins one opportunity."})
        self.sales_order = sales_order
        self._close(Stage.WON, on_date, ["sales_order"])

    @serialised("stage")
    def lose(self, reason, on_date=None):
        if not self.is_open():
            raise ValidationError(f"{self} is {self.get_stage_display().lower()}.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why it was lost."})
        self.lost_reason = reason.strip()
        self._close(Stage.LOST, on_date, ["lost_reason"])

    @serialised("stage", "sales_order")
    def reopen(self, reason, on_date=None):
        """
        Lost, or won, and open again: the customer came back (O722). A win stands while its order does:
        cancelling the order reopens it. Back to quoted where it has a quotation, else to qualified.
        """
        from .models import OrderStatus, SalesOrder

        if self.is_open():
            raise ValidationError(f"{self} is open already.")
        reason = " ".join((reason or "").split())
        if not reason:
            raise ValidationError({"reason": "Say why it is open again."})
        if self.sales_order_id is not None:
            order = SalesOrder.objects.get(pk=self.sales_order_id)
            lock_rows(order, refresh=False)
            if SalesOrder.objects.filter(pk=order.pk).exclude(status=OrderStatus.CANCELLED).exists():
                raise ValidationError(f"{self} was won with {order.number}, which stands: cancelling the order "
                                      "opens it again.")
        return self.open_again(reason, on_date)

    def open_again(self, reason, on_date=None):
        """
        Open again at the stage it reached: quoted where it has a quotation, else qualified; what closed
        it cleared, why it opened again kept. Said in words. Its caller holds it (reopen(), or
        SalesOrder.cancel through reopen_what_it_closed).
        """
        self.stage = Stage.QUOTED if self.quotation_id else Stage.QUALIFIED
        self.sales_order = None
        self.lost_reason = ""
        self.closed_on = None
        self.reopened_on = to_date(on_date) or timezone.localdate()
        self.reopened_reason = reason[:255]
        self.write_past_its_guard(["stage", "sales_order", "lost_reason", "closed_on", "reopened_on",
                                   "reopened_reason"], flag="_closing")
        return f"{self.number} is open again, {self.get_stage_display().lower()}."


class Activity(AuditModel):
    kind = models.CharField(max_length=16, choices=ActivityKind.choices, default=ActivityKind.CALL)
    lead = models.ForeignKey(Lead, null=True, blank=True, on_delete=models.CASCADE, related_name="activities")
    opportunity = models.ForeignKey(Opportunity, null=True, blank=True, on_delete=models.CASCADE,
                                    related_name="activities")
    party = models.ForeignKey(Party, null=True, blank=True, on_delete=models.CASCADE, related_name="activities",
                              help_text="A customer, where it is about neither a lead nor an opportunity.")
    owner = models.ForeignKey(Party, null=True, blank=True, on_delete=models.PROTECT, related_name="activities_owned",
                              help_text="The rep who did it, or will.")
    summary = models.CharField(max_length=255)
    notes = models.TextField(blank=True)
    due_on = models.DateField(null=True, blank=True, help_text="For a follow-up: the day it is due; the morning checks watch it.")
    done_on = models.DateField(null=True, blank=True)
    plan = models.ForeignKey("sales.ActivityPlan", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="activities", editable=False,
                             help_text="The plan it was planned by: withdrawn, what is not done goes.")

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "activities"
        constraints = [
            models.CheckConstraint(
                check=(Q(lead__isnull=False, opportunity__isnull=True, party__isnull=True)
                       | Q(lead__isnull=True, opportunity__isnull=False, party__isnull=True)
                       | Q(lead__isnull=True, opportunity__isnull=True, party__isnull=False)),
                name="activity_about_one_thing"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.summary}"

    def subject(self):
        return self.lead or self.opportunity or self.party

    def save(self, *args, **kwargs):
        if sum(1 for value in (self.lead_id, self.opportunity_id, self.party_id) if value) != 1:
            raise ValidationError("An activity is about one lead, one opportunity or one customer.")
        if not self.summary.strip():
            raise ValidationError({"summary": "Say what was done, or is to be."})
        _check_owner(self.owner)
        super().save(*args, **kwargs)

    @serialised("done_on")
    def done(self, on_date=None):
        if self.done_on is not None:
            raise ValidationError(f"{self} was done on {self.done_on}.")
        self.done_on = to_date(on_date) or timezone.localdate()
        self.save(update_fields=["done_on", "updated_at"])


# -- who sees what -------------------------------------------------------


def for_rep(queryset, user, unowned_too=False):
    """Rows a login may see: everything, or their own (and the unowned, where asked)."""
    from .scoping import NOBODY, UNLIMITED, rep_limit

    rep = rep_limit(user)
    if rep is UNLIMITED:
        return queryset
    if rep is NOBODY:
        return queryset.none()
    mine = Q(owner=rep)
    if unowned_too:
        mine |= Q(owner__isnull=True)
    return queryset.filter(mine)


def owner_for(user, owner):
    """The owner a login may set: a limited rep sets only themselves, and gets themselves when they say nothing."""
    from .scoping import NOBODY, NOT_LINKED, UNLIMITED, rep_limit

    rep = rep_limit(user)
    if rep is UNLIMITED:
        return owner
    if rep is NOBODY:
        raise ValidationError({"owner": NOT_LINKED})
    if owner is not None and owner.pk != rep.pk:
        raise ValidationError({"owner": NOT_A_REP})
    return rep


def pipeline(user):
    """Each stage's count, value and weighted value, over what the login may see."""
    by_stage = {stage: [] for stage in Stage}
    # A win into an order since cancelled is won value no more (WON_BUSINESS, O722).
    for row in for_rep(Opportunity.objects.exclude(stage=Stage.WON, sales_order__status="cancelled"), user):
        by_stage[Stage(row.stage)].append(row)
    return [{"stage": stage.value, "label": stage.label, "count": len(found),
             "value": sum((row.value for row in found), ZERO).quantize(PAISA),
             "weighted": sum((row.weighted_value() for row in found), ZERO).quantize(PAISA)}
            for stage, found in by_stage.items()]


def follow_ups_due(user, day=None):
    """Activities not done whose day has come, among the login's own."""
    day = day or timezone.localdate()
    return for_rep(Activity.objects.filter(done_on__isnull=True, due_on__lte=day), user).count()


# -- one lead entered twice: merged, and the merge undone (w2-sal, part 2, L13) --------------------------------

# What a merge takes from the lead merged into the survivor where the survivor has nothing.
MERGED_FIELDS = ("contact_name", "phone", "email", "city", "state", "interest")


class LeadMerge(AuditModel):
    """
    One lead entered twice: the second (`merged`) is closed into the first (`survivor`), which takes the second's
    calls and visits, and each of its contact details the survivor had nothing for. Kept, so the merge is undone:
    what the survivor took is given back where it still reads what was taken, and the activities moved go back.
    """

    survivor = models.ForeignKey(Lead, on_delete=models.PROTECT, related_name="merges_taken")
    merged = models.ForeignKey(Lead, on_delete=models.PROTECT, related_name="merges_given")
    merged_on = models.DateField(editable=False)
    status_before = models.CharField(max_length=16, choices=LeadStatus.choices, editable=False)
    taken = models.JSONField(default=dict, editable=False,
                             help_text="{field: [what the survivor read before, what it took]}")
    activities_moved = models.JSONField(default=list, editable=False)
    undone_on = models.DateField(null=True, blank=True, editable=False)
    undo_reason = models.CharField(max_length=255, blank=True, editable=False)

    WRITTEN_AFTER = ("undone_on", "undo_reason")

    class Meta:
        ordering = ["-merged_on", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["merged"], condition=Q(undone_on__isnull=True),
                                    name="a_lead_merged_once_at_a_time"),
        ]

    def __str__(self):
        return f"{self.merged} into {self.survivor}"

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is the record of a merge: undo it, and the record stays.")

    @classmethod
    def merge(cls, survivor, merged, user=None, on_date=None):
        """`merged` closed into `survivor`; both open, both held (lock_rows orders them), asked again once held."""
        with transaction.atomic():
            lock_rows(survivor, merged)
            if survivor.pk == merged.pk:
                raise ValidationError("A lead is not merged into itself.")
            for lead in (survivor, merged):
                if not lead.is_open():
                    raise ValidationError(f"{lead} is {lead.get_status_display().lower()}; only open leads are "
                                          "merged.")
            taken = {}
            for name in MERGED_FIELDS:
                mine, theirs = getattr(survivor, name), getattr(merged, name)
                if not mine and theirs:
                    taken[name] = [mine, theirs]
                    setattr(survivor, name, theirs)
            if survivor.owner_id is None and merged.owner_id is not None:
                taken["owner"] = [None, merged.owner_id]
                survivor.owner_id = merged.owner_id
            if taken:
                survivor.save(update_fields=[*taken, "updated_at"])
            moved = list(merged.activities.order_by("pk").values_list("pk", flat=True))
            Activity.objects.filter(pk__in=moved).update(lead=survivor)
            record = LeadMerge.objects.create(
                survivor=survivor, merged=merged, merged_on=to_date(on_date) or timezone.localdate(),
                status_before=merged.status, taken=taken, activities_moved=moved, created_by=user, updated_by=user)
            merged.merged_into = survivor
            merged._close(LeadStatus.MERGED, ["merged_into"])
            return record

    def locked_before_it(self):
        """Both leads, in key order (apps.core.lock_order), as merge() holds them."""
        return sorted((self.survivor, self.merged), key=lambda lead: lead.pk)

    @serialised("undone_on", held_first=True)
    def undo(self, reason, user=None, on_date=None):
        """
        The two were different people after all: the merged lead open again as it stood, its activities back, and
        each detail the survivor took given back where it still reads what was taken (a detail since edited stays).
        """
        reason = (reason or "").strip()
        if self.undone_on is not None:
            raise ValidationError(f"{self} was undone on {self.undone_on}.")
        if not reason:
            raise ValidationError({"reason": ["Say why the two are not one lead."]})
        survivor, merged = Lead.objects.get(pk=self.survivor_id), Lead.objects.get(pk=self.merged_id)
        if not survivor.is_open():
            raise ValidationError(f"{survivor} is {survivor.get_status_display().lower()}; what it was closed "
                                  "with stands.")
        given_back = []
        for name, (before, took) in self.taken.items():
            attribute = "owner_id" if name == "owner" else name
            if getattr(survivor, attribute) == took:
                setattr(survivor, attribute, before)
                given_back.append(name)
        if given_back:
            survivor.save(update_fields=[*given_back, "updated_at"])
        Activity.objects.filter(pk__in=self.activities_moved, lead=survivor).update(lead=merged)
        merged.status, merged.merged_into = self.status_before, None
        merged.write_past_its_guard(["status", "merged_into"], flag="_closing")
        self.undone_on = correction_date(on_date, self.merged_on, f"{self} is not undone on", "it was merged")
        self.undo_reason = reason[:255]
        super().save(update_fields=["undone_on", "undo_reason", "updated_at"])


# -- planned calls and visits (w2-sal, part 2, L13) -----------------------------------------------------------


class ActivityPlan(AuditModel):
    """
    The calls and visits a kind of lead or opportunity usually takes, each so many days after the plan is started:
    a call the next day, a visit in a week, a call a fortnight on. Started on one, it plans an activity for each
    step, due on its day, which the rep's follow-ups due count as each day comes. Withdrawn, the planned activities
    not yet done go; those done stay, as what was done.
    """

    name = models.CharField(max_length=128, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @staticmethod
    def _about(lead=None, opportunity=None):
        if (lead is None) == (opportunity is None):
            raise ValidationError("A plan is started on one lead or one opportunity.")
        if lead is not None and not lead.is_open():
            raise ValidationError(f"{lead} is {lead.get_status_display().lower()}; nothing is planned on it.")
        if opportunity is not None and opportunity.stage not in OPEN_STAGES:
            raise ValidationError(f"{opportunity} is {opportunity.get_stage_display().lower()}; nothing is planned "
                                  "on it.")
        return {"lead": lead} if lead is not None else {"opportunity": opportunity}

    def start(self, start_on, lead=None, opportunity=None, owner=None, user=None):
        """
        An activity for each step, due so many days after `start_on`, owned by `owner` (else the subject's). The
        lead or opportunity is held first and read again, so a second press finds the plan already started.
        """
        self._about(lead, opportunity)
        subject = lead or opportunity
        with transaction.atomic():
            lock_rows(subject)
            about = self._about(lead, opportunity)
            if not self.is_active:
                raise ValidationError(f"{self} is no longer in use.")
            steps = list(self.steps.order_by("days_after", "pk"))
            if not steps:
                raise ValidationError(f"{self} has no steps to plan.")
            start_on = to_date(start_on) or timezone.localdate()
            if Activity.objects.filter(plan=self, done_on__isnull=True, **about).exists():
                raise ValidationError(f"{self} is already planned on {subject}: withdraw it first.")
            owner = owner or subject.owner
            return [Activity.objects.create(
                kind=step.kind, summary=step.summary, due_on=start_on + datetime.timedelta(days=step.days_after),
                owner=owner, plan=self, created_by=user, updated_by=user, **about) for step in steps]

    def withdraw(self, lead=None, opportunity=None):
        """The planned activities not yet done, gone; the done stay. Returns how many went. Held as start() holds."""
        self._about(lead, opportunity)
        with transaction.atomic():
            lock_rows(lead or opportunity)
            about = self._about(lead, opportunity)
            waiting = Activity.objects.filter(plan=self, done_on__isnull=True, **about)
            count = waiting.count()
            if not count:
                raise ValidationError(f"Nothing of {self} waits to be done on {lead or opportunity}.")
            waiting.delete()
            return count


class ActivityPlanStep(AuditModel):
    plan = models.ForeignKey(ActivityPlan, on_delete=models.CASCADE, related_name="steps")
    kind = models.CharField(max_length=16, choices=ActivityKind.choices, default=ActivityKind.CALL)
    summary = models.CharField(max_length=255)
    days_after = models.PositiveSmallIntegerField(default=0, help_text="Due this many days after the plan starts.")

    class Meta:
        ordering = ["plan", "days_after", "pk"]

    def __str__(self):
        return f"{self.plan}: {self.get_kind_display()} after {self.days_after} days"

    def save(self, *args, **kwargs):
        self.summary = (self.summary or "").strip()
        if not self.summary:
            raise ValidationError({"summary": ["Say what is to be done."]})
        super().save(*args, **kwargs)
