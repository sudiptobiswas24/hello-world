"""
Approval in stages (L10): a kind of document the plant approves in turn, each stage by a role, each asked from an
amount or on a condition: a Sales Manager for every order of 1,00,000.00 or more, a Director as well from
5,00,000.00. Set up on screen (Settings, Approval stages) by whoever keeps the plant's settings. A stage with no
amount brings nothing into approval by itself: it is asked of a document that needs approval otherwise (its policy,
or a stage from an amount); a stage from 0.00 is asked of every document.

The stages add to a document's own policy (approval_reasons(): a discount past the limit, a vendor on trial) and do
not replace it: a document that needs approval because of its policy, or that a stage applies to, is approved stage
by stage, and counts as approved (approved_at, which every confirm and post already asks) only once the last stage
that applies is. The one rule every approval keeps holds at each stage: nobody approves what they raised or changed
(approvals.check_not_raised_by). And one person approves one stage of a document, or two stages would be one pair of
eyes.

An approval covers the document someone read. Each stage's approval keeps a fingerprint of the document and its
parts (its lines) as approved; a change to either and the stages given before it no longer count, so it is asked
again from the first. The final approval is withdrawn as it always was (withdraw_approval), and takes the stage
approvals with it.

A stage approved under keeps what it asked (the kind, its turn, its role, its amount and conditions): its approvals
were given under those. It is switched off instead, and another made.
"""

import hashlib
import json
import time

from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from .models import AuditModel, Currency
from .rules import SEEN_FOR, TESTING

# The kinds of document some active stage applies to, kept by each process as rules.py keeps the kinds a rule watches:
# every confirm, post and screen asks a document's approval reasons, and a kind with no stage asks nothing more of
# the database for them. A stage saved here clears it at once; another process reads it again within SEEN_FOR
# seconds. A test database starts with none (rules.TESTING).
_STAGED = {"kinds": set() if TESTING else None, "read": 0.0}

# What a fingerprint leaves out: who touched it last and when, and the approval's own fields.
NOT_APPROVED_CONTENT = {"id", "created_at", "updated_at", "created_by", "updated_by", "approved_by", "approved_at",
                        "approval_note", "approved_figures"}


def approve_right(model):
    """The permission that approves `model`'s documents (its Meta's approve_...), or None."""
    for codename, _words in model._meta.permissions:
        if codename.startswith("approve"):
            return f"{model._meta.app_label}.{codename}"
    return None


def approvable_models():
    """Every kind of document approved through ApprovableMixin that names who may approve it."""
    from django.apps import apps

    from .approvals import ApprovableMixin

    return [model for model in apps.get_models()
            if issubclass(model, ApprovableMixin) and approve_right(model) is not None]


class ApprovalStage(AuditModel):
    document = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+",
                                 help_text="The kind of document approved in stages.")
    sequence = models.PositiveSmallIntegerField(help_text="Its turn: stage 1 approves first.")
    name = models.CharField(max_length=80, blank=True)
    role = models.ForeignKey(Group, on_delete=models.PROTECT, related_name="+",
                             help_text="Whoever has this role approves the stage.")
    from_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True,
                                      help_text="Asked of documents of this much or more, in the base currency. "
                                                "Empty: of every one that needs approval.")
    conditions = models.JSONField(default=list, blank=True,
                                  help_text='And only where each holds: [{"field": "...", "op": "is", "value": "..."}].')
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["document", "sequence"]
        constraints = [models.UniqueConstraint(fields=["document", "sequence"], name="one_stage_a_turn")]

    def __str__(self):
        return f"Stage {self.sequence}" + (f", {self.name}" if self.name else "") + (
            f" ({self.role.name})" if self.role_id else "")

    # What a stage approved under keeps: its approvals were given under these.
    KEPT_ONCE_USED = ("document_id", "sequence", "role_id", "from_amount", "conditions")

    def save(self, *args, **kwargs):
        from .rules import refused_conditions

        model = self.document.model_class() if self.document_id else None
        if model is None or model not in approvable_models():
            names = ", ".join(sorted(str(kind._meta.verbose_name) for kind in approvable_models()))
            raise ValidationError({"document": [f"Choose a kind of document that is approved: {names}."]})
        right = approve_right(model)
        app_label, codename = right.split(".")
        if self.role_id and not self.role.permissions.filter(content_type__app_label=app_label,
                                                             codename=codename).exists():
            raise ValidationError({"role": [f"{self.role.name} may not approve a {model._meta.verbose_name}; "
                                            f"choose a role that holds '{right}'."]})
        if self.from_amount is not None and self.from_amount < 0:
            raise ValidationError({"from_amount": ["An amount of nothing or more."]})
        said = refused_conditions(model, self.conditions)
        if said:
            raise ValidationError({"conditions": said})
        if self.pk and StageApproval.objects.filter(stage_id=self.pk).exists():
            kept = ApprovalStage.objects.filter(pk=self.pk).values(*self.KEPT_ONCE_USED).first()
            if kept and any(kept[name] != getattr(self, name) for name in self.KEPT_ONCE_USED):
                raise ValidationError(f"{self} has approved documents as it stands; switch it off and make another "
                                      "rather than change what it asks.")
        super().save(*args, **kwargs)
        forget_staged()

    def delete(self, *args, **kwargs):
        if StageApproval.objects.filter(stage_id=self.pk).exists():
            raise ValidationError(f"{self} has approved documents; switch it off rather than delete it.")
        forget_staged()
        return super().delete(*args, **kwargs)

    def applies_to(self, document, amount):
        """Whether this stage is asked of `document`: from its amount (one not weighed is asked) and its conditions."""
        from .rules import conditions_hold

        if self.from_amount is not None and amount is not None and amount < self.from_amount:
            return False
        return conditions_hold(self.conditions, document)


class StageApproval(models.Model):
    """One stage of one document approved by one person, kept as it was given; withdrawn with the approval."""

    WRITTEN_AFTER = ("withdrawn_at",)
    CORRECTED_BY = "withdrawing the document's approval, or changing the document"
    numbering_exempt = "kept beside the document's own approval, under its lock"

    stage = models.ForeignKey(ApprovalStage, on_delete=models.PROTECT, related_name="approvals", editable=False)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+", editable=False)
    object_id = models.PositiveBigIntegerField(editable=False)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False)
    at = models.DateTimeField(editable=False, default=timezone.now)
    amount = models.DecimalField(editable=False, max_digits=18, decimal_places=2, null=True, blank=True,
                                 help_text="The document's amount in the base currency as approved.")
    fingerprint = models.CharField(editable=False, max_length=64, help_text="The document and its parts as approved.")
    note = models.CharField(editable=False, max_length=255, blank=True)
    withdrawn_at = models.DateTimeField(editable=False, null=True, blank=True)

    class Meta:
        ordering = ["at", "pk"]
        indexes = [models.Index(fields=["content_type", "object_id"], name="stage_approval_of")]

    def __str__(self):
        return f"{self.stage} by {self.by.get_username()}"


def fingerprint(document):
    """What the document and its parts say, as one hash: an approval covers this and no other."""
    def content(row):
        found = {}
        for field in type(row)._meta.concrete_fields:
            if field.name in NOT_APPROVED_CONTENT or not field.editable:
                continue
            found[field.attname] = str(getattr(row, field.attname))
        return found

    parts = {}
    for name in getattr(document, "approval_parts", ()):
        parts[name] = [content(row) for row in getattr(document, name).order_by("pk")]
    text = json.dumps({"document": content(document), "parts": parts}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def staged_kinds():
    """The content type ids of the kinds of document some active stage applies to (see _STAGED)."""
    kinds, read = _STAGED["kinds"], _STAGED["read"]
    if kinds is not None and (SEEN_FOR is None or time.monotonic() - read < SEEN_FOR):
        return kinds
    from django.db import connection

    if ApprovalStage._meta.db_table not in connection.introspection.table_names():
        return set()  # the database is still being built: no stage yet
    _STAGED.update(kinds=set(ApprovalStage.objects.filter(active=True).values_list("document_id", flat=True)),
                   read=time.monotonic())
    return _STAGED["kinds"]


def forget_staged(known=None):
    """
    Read again, at the next ask, which kinds of document have stages: one was saved or deleted. Or, with `known`,
    take that as the answer without asking (a test whose stages were rolled back knows none are left).
    """
    _STAGED.update(kinds=None if known is None else set(known), read=time.monotonic())


def stages_for(document, own=None):
    """
    The active stages that apply to `document` as it stands, in turn. A stage from an amount brings a document of
    that much or more into approval; one with no amount is asked of a document that needs approval otherwise, by its
    own policy (`own`, its own_approval_reasons(), asked here when not given) or by a stage from an amount, as its
    help text says ("Empty: of every one that needs approval"); a stage from 0.00 is asked of every one. Asked of every
    order, a Sales Manager's stage with no amount refused every quotation a Sales Rep accepted, none of them
    breaching anything (review of w2-plat, F3).
    """
    kind = ContentType.objects.get_for_model(type(document))
    staged = staged_kinds()
    if kind.pk not in staged:
        return []
    stages = list(ApprovalStage.objects.filter(document=kind, active=True).select_related("role"))
    if not stages:
        # Staged no longer: switched off in another process, or made in a transaction since rolled back.
        staged.discard(kind.pk)
        return []
    if not document.asks_its_stages():
        return []  # posted, or its own source decides (ApprovableMixin.asks_its_stages)
    amount = document.approval_amount()
    applying = [stage for stage in stages if stage.applies_to(document, amount)]
    if applying and all(stage.from_amount is None for stage in applying):
        if not (own if own is not None else document.own_approval_reasons()):
            return []
    return applying


def standing(document):
    """
    The stage approvals that still count: not withdrawn, and given to the document as it stands now. Once it is
    approved, every one not withdrawn: withdrawing the approval withdraws them (withdraw_stages), and confirming
    changes its number and status, which a fingerprint reads; a confirmed order read "Stage 1 ... awaits approval".
    """
    if document.pk is None:
        return []
    kind = ContentType.objects.get_for_model(type(document))
    given = StageApproval.objects.filter(content_type=kind, object_id=document.pk,
                                         withdrawn_at__isnull=True).select_related("stage", "by")
    if getattr(document, "approved_at", None):
        return list(given)
    now = fingerprint(document)
    return [row for row in given if row.fingerprint == now]


def given_stages(document):
    """The stages given to `document` in an approval not withdrawn, whatever it has become since: what it was approved under."""
    if document.pk is None:
        return set()
    return set(StageApproval.objects.filter(content_type=ContentType.objects.get_for_model(type(document)),
                                            object_id=document.pk, withdrawn_at__isnull=True)
               .values_list("stage_id", flat=True))


def awaiting(document):
    """The stages still to approve `document`, in turn: those that apply and have no standing approval."""
    stages = stages_for(document)
    if not stages:
        return []
    done = {given.stage_id for given in standing(document)}
    return [stage for stage in stages if stage.pk not in done]


def progress(document, own=None):
    """
    Each stage that applies, with who approved it and when, or that it awaits: what the screen shows. Once approval
    is behind the document (confirmed: approval_decided), only the stages it was given: one set up since awaits
    nothing from it, and read "awaits approval" on an order confirmed before it existed (O871).
    """
    stages = stages_for(document, own)
    if not stages:
        return []
    given = {row.stage_id: row for row in standing(document)}
    decided = document.approval_decided()
    rows = []
    for stage in stages:
        row = given.get(stage.pk)
        if decided and row is None:
            continue
        rows.append({"stage": stage.pk, "sequence": stage.sequence, "name": stage.name, "title": str(stage),
                     "role": stage.role.name, "from_amount": stage.from_amount,
                     "approved_by": row.by.get_username() if row else "", "approved_at": row.at if row else None})
    return rows


def approve_a_stage(document, by, note=""):
    """
    Approve the next stage `document` awaits as `by`: in the stage's role, and not one who approved another stage of
    it. True when it was the last stage that applies (the document is then approved), False when more await.
    Called by ApprovableMixin.approve() under the document's lock, after its own checks.
    """
    due = awaiting(document)
    if not due:
        return True
    stage = due[0]
    if by is not None and not by.is_superuser:
        if not by.groups.filter(pk=stage.role_id).exists():
            raise ValidationError(f"{document} awaits {stage}; whoever has the role {stage.role.name} approves it.")
        if any(given.by_id == by.pk for given in standing(document)):
            raise ValidationError(f"{by.get_username()} has approved one stage of {document}; somebody else "
                                  "approves the next.")
    if by is None:
        raise ValidationError(f"{document} awaits {stage}: name who approves it.")
    StageApproval.objects.create(stage=stage, content_type=ContentType.objects.get_for_model(type(document)),
                                 object_id=document.pk, by=by, amount=document.approval_amount(),
                                 fingerprint=fingerprint(document), note=note[:255])
    return len(due) == 1


def withdraw_stages(document):
    """Every standing stage approval of `document` withdrawn: asked again from the first stage."""
    if document.pk is None:
        return
    kind = ContentType.objects.get_for_model(type(document))
    StageApproval.objects.filter(content_type=kind, object_id=document.pk, withdrawn_at__isnull=True).update(
        withdrawn_at=timezone.now())


def stage_reasons(document, own=None):
    """Why `document` needs the stages that apply to it, one line each, naming what each awaits or who gave it."""
    rows = progress(document, own)
    return [f"{_titled(row['title'], row['from_amount'])}: " + (
        f"approved by {row['approved_by']}." if row["approved_by"] else "awaits approval.") for row in rows]


def stage_title(stage):
    """A stage as its lines name it: 'Stage 2, Credit (AR Manager) (from 5,00,000.00 INR)'."""
    return _titled(str(stage), stage.from_amount)


def _titled(title, from_amount):
    if from_amount is None:
        return title
    from .documents import grouped

    base = Currency.objects.filter(is_base=True).values_list("code", flat=True).first() or ""
    return f"{title} (from {grouped(from_amount)} {base})".replace(" )", ")")
