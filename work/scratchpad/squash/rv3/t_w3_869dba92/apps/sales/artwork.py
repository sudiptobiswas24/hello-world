"""
Artwork approval (w2-sal, part 2).

A printed bag carries the customer's artwork: their brand, the grade, the BIS mark, the batch box. Each change is
a new version, sent to the customer and approved (or rejected) by them, saying who approved it and when. Only the
latest version counts: a bag with artwork on record is made only to its latest version, approved.

refuse_unapproved_artwork(item, customer) is the gate, for whatever releases a production order for a printed bag
(manufacturing's WorkOrder.release; wiring it there is left to its owner: the w2-sal report). Asked at release,
when the answer can first matter: an order may be taken before the artwork is settled, a loom may not run on it.

Reverse paths: a version sent is withdrawn back to draft; an approval or a rejection is withdrawn, saying why
(the customer took it back), which closes the gate again; a draft version is deleted, a sent one never is. An
artwork retired closes the customer's gate until another is approved in its place; it never opens it.
"""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.core.models import AuditModel, Party, PartyRole, lock_rows, names_another, require_role, serialised, to_date


class Artwork(AuditModel):
    customer = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="artworks")
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="artworks",
                             help_text="The printed bag it is for.")
    title = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True, help_text="Off when the bag is no longer printed so.")

    class Meta:
        ordering = ["customer", "item", "pk"]
        constraints = [models.UniqueConstraint(fields=["customer", "item"], condition=Q(is_active=True),
                                               name="one_active_artwork_a_bag")]

    def __str__(self):
        return f"{self.title} ({self.item})"

    def save(self, *args, **kwargs):
        if names_another(self, "customer"):
            require_role(self.customer, PartyRole.CUSTOMER)
        if not self._state.adding:
            stored = Artwork.objects.get(pk=self.pk)
            if (stored.customer_id, stored.item_id) != (self.customer_id, self.item_id) and self.versions.exists():
                raise ValidationError("Its versions were drawn for this customer's bag: make a new artwork for "
                                      "another.")
        super().save(*args, **kwargs)

    def latest(self):
        return self.versions.order_by("-number").first()

    def latest_shown(self):
        """The latest version the customer has been sent: what the gate asks about (a draft changes nothing)."""
        return self.versions.exclude(status=VersionStatus.DRAFT).order_by("-number").first()


class VersionStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SENT = "sent", "Sent to the customer"
    APPROVED = "approved", "Approved by the customer"
    REJECTED = "rejected", "Rejected by the customer"


class ArtworkVersion(AuditModel):
    artwork = models.ForeignKey(Artwork, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveIntegerField(editable=False)
    changes = models.TextField(help_text="What this version changes: the grade printed, a new BIS licence number.")
    file_reference = models.CharField(max_length=255, blank=True,
                                      help_text="Where the drawing is kept: its file name or the mail it went in.")
    status = models.CharField(max_length=16, choices=VersionStatus.choices, default=VersionStatus.DRAFT,
                              editable=False)
    sent_on = models.DateField(null=True, blank=True, editable=False)
    decided_on = models.DateField(null=True, blank=True, editable=False)
    decided_by = models.CharField(max_length=128, blank=True, editable=False,
                                  help_text="The customer's person who approved or rejected it.")
    decision_note = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["artwork", "-number"]
        constraints = [models.UniqueConstraint(fields=["artwork", "number"], name="one_number_a_version")]
        permissions = [("decide_artworkversion", "Can record the customer's answer on a version of artwork")]

    def __str__(self):
        return f"{self.artwork.title} v{self.number}"

    @transaction.atomic
    def save(self, *args, **kwargs):
        artwork = Artwork.objects.get(pk=self.artwork_id)
        lock_rows(artwork)
        if self._state.adding:
            latest = artwork.latest()
            if latest is not None and latest.status in (VersionStatus.DRAFT, VersionStatus.SENT):
                raise ValidationError(f"v{latest.number} is still {latest.get_status_display().lower()}: decide "
                                      "it, or change it, before drawing another.")
            self.number = (artwork.versions.aggregate(top=Max("number"))["top"] or 0) + 1
        else:
            stored = ArtworkVersion.objects.get(pk=self.pk)
            if stored.status != VersionStatus.DRAFT and (stored.changes, stored.file_reference, stored.artwork_id) != (
                    self.changes, self.file_reference, self.artwork_id):
                raise ValidationError(f"{self} has gone to the customer as it is: draw a new version.")
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        lock_rows(self, refresh=True)
        if self.status != VersionStatus.DRAFT:
            raise ValidationError(f"{self} has gone to the customer: it stays, as the record of what they saw.")
        return super().delete(*args, **kwargs)

    def _latest_only(self):
        if self.artwork.latest().pk != self.pk:
            raise ValidationError(f"{self} has been followed by a later version; only the latest is decided.")

    @serialised("status")
    def send(self, on_date=None):
        if self.status != VersionStatus.DRAFT:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}, not a draft.")
        self._latest_only()
        self.status, self.sent_on = VersionStatus.SENT, to_date(on_date) or timezone.localdate()
        super().save(update_fields=["status", "sent_on", "updated_at"])

    @serialised("status")
    def unsend(self):
        """Sent by mistake, or before it was ready: back to a draft, before the customer has answered."""
        if self.status != VersionStatus.SENT:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}, not waiting on the customer.")
        self.status, self.sent_on = VersionStatus.DRAFT, None
        super().save(update_fields=["status", "sent_on", "updated_at"])

    @serialised("status")
    def decide(self, approved, by, note="", on_date=None):
        """The customer's answer: who gave it, and when. A rejection says why."""
        by, note = (by or "").strip(), (note or "").strip()
        if self.status != VersionStatus.SENT:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}: only a version sent to the "
                                  "customer is approved or rejected.")
        self._latest_only()
        if not by:
            raise ValidationError({"by": ["Who at the customer gave the answer."]})
        if not approved and not note:
            raise ValidationError({"note": ["Say what the customer asked to change."]})
        day = to_date(on_date) or timezone.localdate()
        if day < self.sent_on:
            raise ValidationError({"on_date": [f"{self} was sent on {self.sent_on:%d %b %Y}."]})
        self.status = VersionStatus.APPROVED if approved else VersionStatus.REJECTED
        self.decided_on, self.decided_by, self.decision_note = day, by[:128], note[:255]
        super().save(update_fields=["status", "decided_on", "decided_by", "decision_note", "updated_at"])

    @serialised("status")
    def withdraw_decision(self, note):
        """The customer took their answer back: it waits on them again, and the gate closes."""
        note = (note or "").strip()
        if self.status not in (VersionStatus.APPROVED, VersionStatus.REJECTED):
            raise ValidationError(f"{self} has no answer to withdraw.")
        if not note:
            raise ValidationError({"note": ["Say why the answer is withdrawn."]})
        self._latest_only()
        self.status, self.decided_on, self.decided_by = VersionStatus.SENT, None, ""
        self.decision_note = f"Answer withdrawn: {note}"[:255]
        super().save(update_fields=["status", "decided_on", "decided_by", "decision_note", "updated_at"])


def artwork_for(item, customer=None):
    rows = Artwork.objects.filter(item=item, is_active=True)
    if customer is not None:
        rows = rows.filter(customer=customer)
    return list(rows)


def refuse_unapproved_artwork(item, customer=None):
    """
    The gate before a production order for a printed bag is released: every active artwork on record for the bag
    (the customer's, where the order names one) has its latest version approved. A bag with no artwork on record
    passes: it is not printed, or not yet recorded as printed.

    A customer's bag whose artwork was retired and none stands in its place does not pass: switched off while
    its v2 waited on the customer, it opened the gate to print what they never approved (review of w2-sal). The
    artwork it prints now is recorded and approved first. A stock run names no customer, and asks only the
    standing artworks.
    """
    standing = artwork_for(item, customer)
    if customer is not None and not standing:
        retired = Artwork.objects.filter(item=item, customer=customer, is_active=False).order_by("-pk").first()
        if retired is not None:
            raise ValidationError(f"{retired} was retired, and no artwork stands for {customer}'s bag in its place: "
                                  "record the artwork it prints now and have the customer approve it.")
    for artwork in standing:
        shown = artwork.latest_shown()
        if shown is None:
            raise ValidationError(f"{artwork} has no version sent to the customer: they have approved nothing to "
                                  "print.")
        if shown.status != VersionStatus.APPROVED:
            raise ValidationError(f"{artwork}: v{shown.number} is {shown.get_status_display().lower()}, not "
                                  "approved by the customer. A printed bag is made only to approved artwork.")
