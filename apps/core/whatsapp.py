"""
WhatsApp, a channel of the notification centre (w3-portal, part 2; calc_w3-portal/whatsapp_scenarios.py).

What is sent, and when, is set up on screens, not coded into sales: a rule (apps/core/rules.py, Settings > Rules)
watches a kind of record and, when its event comes and its conditions hold, sends a template message to the people
at the party the record names. "Invoice sent" is a rule on invoices that are posted; "order confirmed" one on orders
whose status changes to confirmed; "payment reminder" one on the reminder notices the morning's dunning raises;
"dispatched" one on e-way bills whose number is recorded.

**Templates.** WhatsApp lets a business start a conversation only with a template its provider has approved: a name,
a language and a body with numbered places, {{1}} to {{n}}. WhatsAppTemplate keeps each as approved (Settings >
WhatsApp templates). The rule says what fills each place: a field of the record ("number", "due_date"), a field one
or two steps away ("delivery__number"), or a figure the record's module offers (register_figure: an invoice's total,
which is worked out, not stored). What a message said is kept on it as it was sent, never worked out again.

**Opt-in.** Nothing goes to a contact who has not agreed: WhatsAppOptIn keeps, per contact, the number they agreed
on, the day and how (a signed form, a call, a mail, a message from them), and where the proof is. Withdrawn (their
word, on a day), it stands no longer; a new agreement is a new row. An opt-in is never edited or deleted: it is the
contact's word as given. A contact who writes STOP is withdrawn by the provider's webhook.

**Messages.** Each one is kept on its record (WhatsAppMessage: the record, the contact, the number, the template, what
it said) with its delivery status: queued, sending, accepted by the provider, sent, delivered, read, or failed with
the provider's words. The provider's webhook moves it on (signature checked; each receipt heard once, so a replay
changes nothing; a status never goes back). A failed message is listed and may be sent again once, by someone who
may, never twice: the second try is the last (audit shape 5, double processing).

**Providers.** Provider-neutral, in the shape of Meta's WhatsApp Cloud API: settings.WHATSAPP_PROVIDER names one
("meta", or "fake" under tests and DEBUG), and its credentials come from the settings only (WHATSAPP_TOKEN,
WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_APP_SECRET, WHATSAPP_VERIFY_TOKEN), never from a screen. Without one, a message is
kept as failed, saying so: never as sent.
"""

import datetime
import hashlib
import hmac
import json
import re
import urllib.error
import urllib.request
from decimal import Decimal

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from .models import AuditModel, Contact, Party, correction_date, day_that_has_come, lock_rows, serialised, to_date

# -- templates ----------------------------------------------------------------------------------------------------

PLACE = re.compile(r"\{\{\s*(\d+)\s*\}\}")
TEMPLATE_NAME = re.compile(r"^[a-z0-9_]{1,512}$")
LANGUAGE = re.compile(r"^[a-z]{2,3}(_[A-Z]{2})?$")
# Meta's limit on a template's body.
MOST_BODY = 1024


def places_in(body):
    """How many numbered places `body` has, refused unless they run {{1}} to {{n}} with none missing."""
    found = {int(number) for number in PLACE.findall(body or "")}
    if found and found != set(range(1, max(found) + 1)):
        raise ValidationError({"body": [f"The places run {{{{1}}}} to {{{{n}}}} with none missing; this body has "
                                        f"{', '.join('{{%d}}' % n for n in sorted(found))}."]})
    return len(found)


class WhatsAppTemplate(AuditModel):
    name = models.CharField(max_length=512, help_text="As approved by WhatsApp: lower-case letters, digits and _.")
    language = models.CharField(max_length=8, default="en", help_text="As approved: en, en_US, hi.")
    purpose = models.CharField(max_length=120, help_text="What it is for, as people here say it: Invoice sent.")
    body = models.TextField(max_length=MOST_BODY, help_text="As approved, with its places {{1}} to {{n}}.")
    active = models.BooleanField(default=True, help_text="Switched off, no rule sends it and nothing is sent again.")

    # What a message sent with it said: kept once one was sent, as a rule that has run keeps what it does.
    KEPT_ONCE_SENT = ("name", "language", "body")

    class Meta:
        verbose_name = "WhatsApp template"
        ordering = ["purpose", "pk"]
        constraints = [models.UniqueConstraint(fields=["name", "language"], name="one_whatsapp_template_a_language")]

    def __str__(self):
        return f"{self.purpose} ({self.name}, {self.language})"

    def places(self):
        return places_in(self.body)

    def sent(self):
        return self.pk is not None and WhatsAppMessage.objects.filter(template_id=self.pk).exists()

    def save(self, *args, **kwargs):
        self.name, self.language = self.name.strip(), self.language.strip()
        self.purpose = " ".join(self.purpose.split())
        errors = {}
        if not TEMPLATE_NAME.match(self.name):
            errors["name"] = ["The template's name as WhatsApp approved it: lower-case letters, digits and _."]
        if not LANGUAGE.match(self.language):
            errors["language"] = ["The language WhatsApp approved it in, as its code: en, en_US, hi."]
        if not self.purpose:
            errors["purpose"] = ["Say what it is for: Invoice sent."]
        if not self.body.strip():
            errors["body"] = ["The body as WhatsApp approved it."]
        elif len(self.body) > MOST_BODY:
            errors["body"] = [f"WhatsApp takes a body of at most {MOST_BODY} characters."]
        if errors:
            raise ValidationError(errors)
        places_in(self.body)
        if self.pk and self.sent():
            kept = WhatsAppTemplate.objects.filter(pk=self.pk).values(*self.KEPT_ONCE_SENT).first()
            if kept and any(kept[name] != getattr(self, name) for name in self.KEPT_ONCE_SENT):
                raise ValidationError(f"{self} has been sent, and its messages said what it said: switch it off and "
                                      "make another rather than change its name, language or body.")
        if self.pk:
            # A rule fills as many places as the template had when it was set up: given one more, every message the
            # rule made failed to fill, outside any request, and nothing was kept or told (review of w3-portal).
            from .rules import Rule

            kept = WhatsAppTemplate.objects.filter(pk=self.pk).values_list("body", flat=True).first()
            rules = list(Rule.objects.filter(whatsapp_template_id=self.pk).order_by("pk").values_list("name", flat=True))
            if kept is not None and rules and places_in(kept) != places_in(self.body):
                raise ValidationError({"body": [
                    f"{', '.join(rules)} fill{'s' if len(rules) == 1 else ''} {places_in(kept)} places of {self}; "
                    f"a body with {places_in(self.body)} would leave {'it' if len(rules) == 1 else 'them'} sending "
                    "nothing. Point the rule at another template first, or delete it."]})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.sent():
            raise ValidationError(f"{self} has been sent; switch it off rather than delete it.")
        from .rules import Rule

        if Rule.objects.filter(whatsapp_template_id=self.pk).exists():
            raise ValidationError(f"A rule sends {self}; change or delete the rule first.")
        return super().delete(*args, **kwargs)


# -- numbers and opt-in -------------------------------------------------------------------------------------------

def normal_number(given):
    """
    A number as WhatsApp takes it: the country's code and the number, digits only (E.164 without its +).
    "+91 98765 43210", "98765-43210" and "098765 43210" are all 919876543210: a ten-digit mobile number with no
    country's code is taken as India's, where the plant is. Refused unless 8 to 15 digits are left.
    """
    text = str(given or "").strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("00"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        digits = "91" + digits
    if not 8 <= len(digits) <= 15:
        raise ValidationError({"mobile": [f"{text or 'Nothing'} is not a number WhatsApp can reach: the country's "
                                          "code and the number, 8 to 15 digits (+91 98765 43210)."]})
    return digits


class How(models.TextChoices):
    FORM = "form", "Signed a form"
    MESSAGE = "message", "Wrote to us on WhatsApp"
    CALL = "call", "On a call"
    EMAIL = "email", "By email"
    IN_PERSON = "in_person", "In person"
    STOP = "stop", "Wrote STOP"


class WhatsAppOptIn(AuditModel):
    """One contact's agreement to WhatsApp messages on one number: when, how and where the proof is."""

    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="whatsapp_opt_ins")
    mobile = models.CharField(max_length=15, help_text="The number they agreed on, with its country's code.")
    given_on = models.DateField(help_text="The day they agreed.")
    how = models.CharField(max_length=16, choices=How.choices)
    evidence = models.CharField(max_length=255, blank=True,
                                help_text="Where the proof is kept: the form in the customer file, the mail of 3 March.")
    withdrawn_on = models.DateField(null=True, blank=True, editable=False)
    withdrawn_how = models.CharField(max_length=16, choices=How.choices, blank=True, editable=False)
    withdrawn_note = models.CharField(max_length=255, blank=True, editable=False)
    withdrawn_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    withdrawn_through = models.CharField(max_length=128, blank=True, editable=False,
                                         help_text="The provider's id of the message that said STOP.")

    # The contact's word as given: never edited; withdrawn, and another recorded.
    KEPT = ("contact_id", "mobile", "given_on", "how", "evidence")

    class Meta:
        verbose_name = "WhatsApp opt-in"
        ordering = ["-given_on", "-pk"]
        constraints = [models.UniqueConstraint(fields=["contact"], condition=models.Q(withdrawn_on__isnull=True),
                                               name="one_standing_whatsapp_opt_in_a_contact")]
        permissions = [("withdraw_whatsappoptin", "Can record that a contact withdrew their WhatsApp opt-in")]

    def __str__(self):
        return f"{self.contact.full_name()} on {self.mobile}"

    def standing(self):
        return self.withdrawn_on is None

    def save(self, *args, **kwargs):
        withdrawing = getattr(self, "_withdrawing", False)
        if self.pk is not None:
            kept = WhatsAppOptIn.objects.filter(pk=self.pk).values(*self.KEPT).first()
            if kept and any(kept[name] != getattr(self, name) for name in self.KEPT):
                raise ValidationError("An opt-in is the contact's word as they gave it: withdraw it and record "
                                      "another rather than change it.")
            if not withdrawing:
                raise ValidationError("An opt-in changes only by being withdrawn.")
            return super().save(*args, **kwargs)
        self.mobile = normal_number(self.mobile)
        self.evidence = " ".join(self.evidence.split())
        if self.given_on is None:
            raise ValidationError({"given_on": ["Say the day they agreed."]})
        day_that_has_come(self.given_on, "An opt-in is not given on")
        with transaction.atomic():
            contact = Contact.objects.filter(pk=self.contact_id).first() if self.contact_id else None
            if contact is None:
                raise ValidationError({"contact": ["Choose the contact who agreed."]})
            # Held, so two opt-ins recorded at once for one contact are asked one after the other.
            lock_rows(contact)
            if not contact.is_active:
                raise ValidationError({"contact": [f"{contact.full_name()} is no longer a contact of "
                                                   f"{contact.party.name}."]})
            standing = WhatsAppOptIn.objects.filter(contact_id=contact.pk, withdrawn_on__isnull=True).first()
            if standing is not None:
                raise ValidationError({"contact": [f"{contact.full_name()} already agreed, on {standing.mobile} on "
                                                   f"{standing.given_on:%d %b %Y}: withdraw that first."]})
            return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("An opt-in is kept as the contact's word; withdraw it instead.")

    def withdraw(self, how, on=None, note="", by=None, through=""):
        """The contact's word that they want no more: from that day it stands no longer. Never undone; agreed again,
        a new opt-in is recorded."""
        return serialised("withdrawn_on")(WhatsAppOptIn._withdrawn)(self, how, on, note, by, through)

    def _withdrawn(self, how, on, note, by, through):
        if self.withdrawn_on is not None:
            raise ValidationError(f"{self} was already withdrawn, on {self.withdrawn_on:%d %b %Y}.")
        if how not in How.values:
            raise ValidationError({"how": ["Say how they withdrew it."]})
        self.withdrawn_on = correction_date(on, self.given_on, "The opt-in is not withdrawn on", "it was given")
        self.withdrawn_how, self.withdrawn_note = how, " ".join(str(note or "").split())[:255]
        self.withdrawn_by, self.withdrawn_through = by, through
        self.updated_by = by or self.updated_by
        self.write_past_its_guard(["withdrawn_on", "withdrawn_how", "withdrawn_note", "withdrawn_by",
                                   "withdrawn_through", "updated_by"], flag="_withdrawing")
        return self


def standing_opt_ins(party):
    """The standing opt-ins of `party`'s active contacts, a contact at a time."""
    return list(WhatsAppOptIn.objects.filter(contact__party=party, contact__is_active=True, withdrawn_on__isnull=True)
                .select_related("contact").order_by("contact_id"))


# -- what fills a template's places -------------------------------------------------------------------------------

MOST_STEPS = 3
STAMPS = {"id", "created_at", "updated_at", "created_by", "updated_by"}
_FIGURES = {}


def register_figure(kind, key, label, worked_out):
    """
    A figure of `kind` ("sales.invoice") a template's place may be filled with, worked out from the record as it
    stands when the message is made: an invoice's total is no field. Called by the module that knows the kind.
    """
    _FIGURES.setdefault(kind, {})[key] = (label, worked_out)


def figures(model):
    return _FIGURES.get(model._meta.label_lower, {})


def walk(model, path):
    """
    The fields `path` ("invoice__customer") walks from `model`, each but the last pointing at one record, at most
    MOST_STEPS of them; or None where it walks off the kind. Never a record's stamps or a field kept secret.
    """
    parts = str(path or "").strip().split("__")
    if not parts[0] or len(parts) > MOST_STEPS:
        return None
    fields, current = [], model
    for step, name in enumerate(parts):
        try:
            field = current._meta.get_field(name)
        except FieldDoesNotExist:
            return None
        if not getattr(field, "concrete", False) or name in STAMPS or "secret" in type(field).__name__.lower():
            return None
        fields.append(field)
        if step < len(parts) - 1:
            if not field.many_to_one:
                return None
            current = field.related_model
    return fields


def parties(model):
    """
    The paths from `model` to a party, as a rule offers them: its own fields naming one, and its pointers' up to
    MOST_STEPS (an e-way bill's invoice's customer; a delivery's order's customer). Worked out once a kind.
    """
    label = model._meta.label_lower
    if label not in _PARTIES:
        _PARTIES[label] = _paths_to_a_party(model, [], [])
    return _PARTIES[label]


_PARTIES = {}


def _paths_to_a_party(model, names, words):
    found = []
    for field in model._meta.concrete_fields:
        if not field.many_to_one or field.name in STAMPS or field.related_model is model:
            continue
        path, said = [*names, field.name], [*words, str(field.verbose_name)]
        if field.related_model is Party:
            found.append(("__".join(path), "'s ".join(said)))
        elif len(path) < MOST_STEPS and field.related_model._meta.app_label not in ("auth", "contenttypes"):
            found += _paths_to_a_party(field.related_model, path, said)
    return found


def fillers(model):
    """What may fill a place on `model`'s records, as the screen offers it: its figures and its own fields."""
    offered = [(key, f"{label} (worked out)") for key, (label, _) in figures(model).items()]
    offered += [(field.name, str(field.verbose_name)) for field in model._meta.concrete_fields
                if field.name not in STAMPS and not field.primary_key and walk(model, field.name)]
    return offered


def said_of(value, field=None):
    """A value as a place of a message shows it: lakhs for an amount, 01 Apr 2026 for a day, never empty."""
    if field is not None and field.choices and value not in (None, ""):
        value = dict(field.flatchoices).get(value, value)
    if value is None or value == "":
        text = "-"
    elif isinstance(value, bool):
        text = "Yes" if value else "No"
    elif isinstance(value, Decimal):
        from .documents import grouped

        places = getattr(field, "decimal_places", 2) if field is not None else 2
        text = grouped(value, places=min(places, 2) if places is not None else 2)
    elif isinstance(value, datetime.datetime):
        text = f"{timezone.localtime(value) if timezone.is_aware(value) else value:%d %b %Y %H:%M}"
    elif isinstance(value, datetime.date):
        text = f"{value:%d %b %Y}"
    else:
        text = str(value)
    # WhatsApp refuses a place with a new line, a tab or four spaces running.
    return " ".join(text.split())[:MOST_BODY] or "-"


def fill(record, filler):
    """What `filler` (a figure, or a field's path) says of `record` now."""
    worked_out = figures(type(record)).get(filler)
    if worked_out is not None:
        return said_of(worked_out[1](record))
    fields = walk(type(record), filler)
    if fields is None:
        raise ValidationError(f"{filler} is not a field of {record._meta.verbose_name}.")
    value = record
    for field in fields[:-1]:
        value = getattr(value, field.name)
        if value is None:
            return "-"
    last = fields[-1]
    return said_of(getattr(value, last.name), last)


def value_at(record, path):
    """The record `path` reaches from `record`, or None."""
    value = record
    for field in walk(type(record), path) or []:
        if value is None:
            return None
        value = getattr(value, field.name)
    return value


def filled(body, values):
    return PLACE.sub(lambda match: values[int(match.group(1)) - 1], body)


def refused_for_a_rule(rule, model):
    """What is wrong with `rule`, which sends a WhatsApp message about `model`'s records, beside each box."""
    errors = {}
    template = rule.whatsapp_template
    if template is None:
        errors["whatsapp_template"] = ["Choose the template to send."]
    elif not template.active:
        errors["whatsapp_template"] = [f"{template} is switched off."]
    fields = walk(model, rule.whatsapp_to)
    if fields is None or not fields[-1].many_to_one or fields[-1].related_model is not Party:
        offered = ", ".join(path for path, _ in parties(model)) or "none"
        errors["whatsapp_to"] = [f"{rule.whatsapp_to or 'Nothing'} names no party on {_a(model)}: say whose people "
                                 f"are written to ({offered})."]
    params = rule.whatsapp_params
    if not isinstance(params, list) or not all(isinstance(one, str) for one in params):
        errors["whatsapp_params"] = ["What fills each place, in order: number, total, due_date."]
    elif template is not None:
        wanted = template.places()
        if len(params) != wanted:
            errors["whatsapp_params"] = [f"{template.name} fills {wanted} place{'s' if wanted != 1 else ''}; say what "
                                         f"fills each, in order ({len(params)} given)."]
        else:
            wrong = [one for one in params if one not in figures(model) and walk(model, one) is None]
            if wrong:
                errors["whatsapp_params"] = [f"{', '.join(wrong)}: not a field of {_a(model)} nor a figure it offers "
                                             f"({', '.join(figures(model)) or 'none'})."]
    return errors


def kinds_read(rule, model):
    """
    The kinds of record a rule that sends a template reads, beyond `model` itself: each its places and its party are
    read through. Whoever sets it up must read each (rules.refused_for_its_people), asked as it is saved and again
    each time it runs: asked only at save, a rule went on sending an order's reference after its maker lost
    sales.view_salesorder (review of w3-portal).
    """
    params = rule.whatsapp_params if isinstance(rule.whatsapp_params, list) else []
    offered = figures(model)
    kinds = set()
    for path in [rule.whatsapp_to, *[one for one in params if isinstance(one, str) and one not in offered]]:
        for field in (walk(model, path) or [])[:-1]:
            kinds.add(field.related_model)
    return kinds


def _a(model):
    noun = str(model._meta.verbose_name)
    return f"{'an' if noun[:1].lower() in 'aeiou' else 'a'} {noun}"


# -- messages -----------------------------------------------------------------------------------------------------

class Status(models.TextChoices):
    QUEUED = "queued", "Queued"
    SENDING = "sending", "Sending"
    ACCEPTED = "accepted", "Accepted by the provider"
    SENT = "sent", "Sent"
    DELIVERED = "delivered", "Delivered"
    READ = "read", "Read"
    FAILED = "failed", "Failed"


# How far a message has gone: a status heard later than one further on changes nothing but its own moment.
RANK = {Status.QUEUED: 0, Status.SENDING: 1, Status.ACCEPTED: 2, Status.SENT: 3, Status.DELIVERED: 4,
        Status.READ: 5}
MOMENT = {Status.ACCEPTED: "accepted_at", Status.SENT: "sent_at", Status.DELIVERED: "delivered_at",
          Status.READ: "read_at", Status.FAILED: "failed_at"}
NOT_SET_UP = ("WhatsApp is not set up on this server (WHATSAPP_PROVIDER and its keys, in the settings): nothing "
              "was sent.")


class WhatsAppMessage(models.Model):
    """One template message to one contact about one record, as sent, with how far it got."""

    numbering_exempt = "a message, written by a rule's event or a resend, never a business document"
    not_edit_logged = "its own log of delivery: the provider's receipts (WhatsAppReceipt) and its moments"

    template = models.ForeignKey(WhatsAppTemplate, on_delete=models.PROTECT, related_name="messages", editable=False)
    rule = models.ForeignKey("core.Rule", null=True, blank=True, on_delete=models.PROTECT, related_name="messages",
                             editable=False)
    opt_in = models.ForeignKey(WhatsAppOptIn, on_delete=models.PROTECT, related_name="messages", editable=False)
    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="whatsapp_messages", editable=False)
    to_number = models.CharField(max_length=15, editable=False)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+", editable=False)
    object_id = models.PositiveBigIntegerField(editable=False)
    record = models.CharField(max_length=255, editable=False, help_text="The record as it was named then.")
    parameters = models.JSONField(default=list, editable=False, help_text="What filled each place, in order.")
    said = models.TextField(editable=False, help_text="The body as it was filled.")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED, editable=False)
    provider = models.CharField(max_length=16, blank=True, editable=False)
    provider_id = models.CharField(max_length=128, blank=True, editable=False)
    failure = models.CharField(max_length=500, blank=True, editable=False)
    made_at = models.DateTimeField(default=timezone.now, editable=False)
    made_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="+", editable=False, help_text="Who sent it again; nobody for a rule.")
    accepted_at = models.DateTimeField(null=True, blank=True, editable=False)
    sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    delivered_at = models.DateTimeField(null=True, blank=True, editable=False)
    read_at = models.DateTimeField(null=True, blank=True, editable=False)
    failed_at = models.DateTimeField(null=True, blank=True, editable=False)
    resend_of = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="resent_as", editable=False,
                                     help_text="The failed message this one sends again: one try more, never two.")

    class Meta:
        verbose_name = "WhatsApp message"
        ordering = ["-made_at", "-pk"]
        default_permissions = ("view",)
        permissions = [("resend_whatsappmessage", "Can send a failed WhatsApp message again, once")]
        constraints = [models.UniqueConstraint(fields=["provider", "provider_id"], condition=~models.Q(provider_id=""),
                                               name="one_whatsapp_message_a_provider_id")]
        indexes = [models.Index(fields=["content_type", "object_id"], name="whatsapp_message_record"),
                   models.Index(fields=["status", "-made_at"], name="whatsapp_message_status")]

    def __str__(self):
        return f"{self.template.purpose} to {self.contact.full_name()} ({self.record})"

    def save(self, *args, **kwargs):
        if self.pk is None and not self.opt_in.standing():
            raise ValidationError(f"{self.opt_in} was withdrawn on {self.opt_in.withdrawn_on:%d %b %Y}: nothing is "
                                  "sent to it.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A message is kept as it was sent.")

    # -- what the provider says ------------------------------------------------------------------------------

    def heard(self, receipt):
        """A receipt from the provider, once: its moment kept, and the status moved on if it is further."""
        return serialised("status", "failure", *MOMENT.values())(WhatsAppMessage._heard)(self, receipt)

    def _heard(self, receipt):
        WhatsAppReceipt.objects.filter(pk=receipt.pk).update(message=self)
        fields = []
        moment = MOMENT.get(receipt.status)
        if moment and getattr(self, moment) is None:
            setattr(self, moment, receipt.at)
            fields.append(moment)
        if receipt.status == Status.FAILED:
            moved = self.status in (Status.QUEUED, Status.SENDING, Status.ACCEPTED, Status.SENT)
            if moved:
                self.status, self.failure = Status.FAILED, receipt.errors or "The provider could not deliver it."
                fields += ["status", "failure"]
                tell_of_a_failure(self.pk)
        else:
            moved = self.status != Status.FAILED and RANK[receipt.status] > RANK[self.status]
            if moved:
                self.status = receipt.status
                fields.append("status")
        if fields:
            self.save(update_fields=fields)
        return "applied" if moved else "stale"

    # -- sending again, once -----------------------------------------------------------------------------------

    def resend(self, by):
        """
        A failed message sent again, once: the same words to the same number, under the opt-in it was sent under,
        which must still stand. Never a second time, whoever asks and however fast: the second try's row names this
        one (resend_of, unique), and the try is made holding this row.
        """
        again = serialised("status")(WhatsAppMessage._resend)(self, by)
        transaction.on_commit(lambda: deliver(again.pk), robust=True)
        return again

    def refused_resending(self, fresh=False):
        """
        Why this message is not sent again, in words, or "". The same questions a rule asks before it writes to anyone
        (standing_opt_ins): the opt-in still stands, the contact is still one of the customer's, the template is on.
        Asked by resend, holding the row and its opt-in (`fresh`), and by the screen's Send again (may_resend), so it
        offers only what resend takes: a contact marked as gone was sent the invoice again (review of w3-portal).
        """
        if self.status != Status.FAILED:
            return f"Only a failed message is sent again; this one is {self.get_status_display().lower()}."
        if self.resend_of_id is not None:
            return ("This was itself the second try of a failed message: it is not sent a third time. "
                    "Look at why it failed (the number, the template) before anything more is sent.")
        again = (WhatsAppMessage.objects.filter(resend_of=self).first() if fresh
                 else getattr(self, "resent_as", None))
        if again is not None:
            return (f"It was sent again already, on {timezone.localtime(again.made_at):%d %b %Y %H:%M}; "
                    "a failed message is sent again once, never twice.")
        opt_in = self.opt_in
        if not opt_in.standing():
            return f"{opt_in} was withdrawn on {opt_in.withdrawn_on:%d %b %Y}: it is not sent again."
        if not self.contact.is_active:
            return (f"{self.contact.full_name()} is no longer an active contact of {self.contact.party.name}: "
                    "it is not sent again.")
        if not self.template.active:
            return f"{self.template} is switched off: it is not sent again."
        return ""

    def _resend(self, by):
        if by is None or not by.has_perm("core.resend_whatsappmessage"):
            raise ValidationError("Sending a WhatsApp message again is for someone who may.")
        opt_in = self.opt_in
        lock_rows(opt_in)
        self.contact.refresh_from_db(fields=["is_active"])
        self.template.refresh_from_db(fields=["active"])
        refused = self.refused_resending(fresh=True)
        if refused:
            raise ValidationError(refused)
        return WhatsAppMessage.objects.create(
            template=self.template, rule=self.rule, opt_in=opt_in, contact=self.contact, to_number=self.to_number,
            content_type=self.content_type, object_id=self.object_id, record=self.record,
            parameters=list(self.parameters), said=self.said, made_by=by, resend_of=self)


class WhatsAppReceipt(models.Model):
    """What the provider said of a message, each status once: a second hearing of one is a replay, refused."""

    numbering_exempt = "written by the provider's webhook"
    not_edit_logged = "itself the log of what the provider said"

    provider = models.CharField(max_length=16, editable=False)
    provider_id = models.CharField(max_length=128, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, editable=False)
    at = models.DateTimeField(editable=False, help_text="When the provider says it happened.")
    errors = models.CharField(max_length=500, blank=True, editable=False)
    heard_at = models.DateTimeField(default=timezone.now, editable=False)
    message = models.ForeignKey(WhatsAppMessage, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="receipts", editable=False,
                                help_text="Empty while no message has the id: heard before the provider's answer was kept.")

    class Meta:
        verbose_name = "WhatsApp receipt"
        ordering = ["at", "pk"]
        default_permissions = ()
        constraints = [models.UniqueConstraint(fields=["provider", "provider_id", "status"],
                                               name="one_whatsapp_receipt_a_status")]

    def __str__(self):
        return f"{self.provider_id} {self.status}"


# -- providers ----------------------------------------------------------------------------------------------------

class Refused(Exception):
    """The provider would not take the message, in its words."""


def _setting(name, default=""):
    return getattr(settings, name, default) or default


class MetaCloud:
    """Meta's WhatsApp Cloud API: a template message by POST, receipts and replies by a signed webhook."""

    key = "meta"
    TIMEOUT = 10

    def missing(self):
        """What the settings lack for sending, in words, or ""."""
        lacking = [name for name in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID") if not _setting(name)]
        return f"WhatsApp is not set up: {' and '.join(lacking)} not in the settings. Nothing was sent." if lacking else ""

    @staticmethod
    def payload(to, template, language, parameters):
        message = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "template",
                   "template": {"name": template, "language": {"code": language}}}
        if parameters:
            message["template"]["components"] = [
                {"type": "body", "parameters": [{"type": "text", "text": text} for text in parameters]}]
        return message

    def send(self, to, template, language, parameters):
        """The provider's id for the message it took, or Refused in its words."""
        lacking = self.missing()
        if lacking:
            raise Refused(lacking)
        url = (f"{_setting('WHATSAPP_API_BASE', 'https://graph.facebook.com').rstrip('/')}/"
               f"{_setting('WHATSAPP_API_VERSION', 'v21.0')}/{_setting('WHATSAPP_PHONE_NUMBER_ID')}/messages")
        asked = urllib.request.Request(url, method="POST", data=json.dumps(self.payload(
            to, template, language, parameters)).encode(), headers={
            "Authorization": f"Bearer {_setting('WHATSAPP_TOKEN')}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(asked, timeout=self.TIMEOUT) as answer:
                said = json.loads(answer.read() or b"{}")
        except urllib.error.HTTPError as refused:
            raise Refused(self.refusal(refused.code, refused.read())) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as lost:
            raise Refused(f"WhatsApp could not be reached: {getattr(lost, 'reason', lost)}.") from None
        return self.taken(said)

    @staticmethod
    def taken(said):
        ids = [one.get("id") for one in (said.get("messages") or []) if isinstance(one, dict)]
        if not ids or not ids[0]:
            raise Refused("WhatsApp answered without the message's id: not known to be sent.")
        return str(ids[0])

    @staticmethod
    def refusal(code, body):
        try:
            error = json.loads(body or b"{}").get("error") or {}
        except (ValueError, AttributeError):
            error = {}
        details = (error.get("error_data") or {}).get("details", "") if isinstance(error, dict) else ""
        words = " ".join(part for part in [error.get("message", "") if isinstance(error, dict) else "", details] if part)
        number = error.get("code", code) if isinstance(error, dict) else code
        return f"Refused by WhatsApp ({number}): {words or 'no reason given'}."[:500]

    # -- the webhook ------------------------------------------------------------------------------------------

    def signed(self, raw, headers):
        """Whether `raw` came from the provider: its X-Hub-Signature-256, the app secret's HMAC-SHA256 of the body."""
        secret = _setting("WHATSAPP_APP_SECRET")
        given = str(headers.get("X-Hub-Signature-256", ""))
        if not secret or not given.startswith("sha256="):
            return False
        expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, given[len("sha256="):])

    def challenge(self, query):
        """The subscription's handshake: the challenge echoed only for the verify token the settings hold."""
        token = _setting("WHATSAPP_VERIFY_TOKEN")
        if (token and query.get("hub.mode") == "subscribe"
                and hmac.compare_digest(str(query.get("hub.verify_token", "")), token)):
            return str(query.get("hub.challenge", ""))
        return None

    def heard(self, said):
        """What the webhook's body says, provider-neutral: ("status", id, status, at, errors) and
        ("inbound", id, from, text, at)."""
        events = []

        def rows(value, key):
            # Only what has the shape the provider documents: anything else in a signed body is passed over, not a 500.
            return [one for one in (value.get(key) or []) if isinstance(one, dict)] if isinstance(value, dict) else []

        for entry in rows(said, "entry"):
            for change in rows(entry, "changes"):
                value = change.get("value")
                for status in rows(value, "statuses"):
                    moment = _moment(status.get("timestamp"))
                    # Without its id a receipt is about no message: never matched to one kept without an id (a send
                    # the provider refused).
                    if not status.get("id"):
                        continue
                    if status.get("status") in MOMENT and status.get("status") != Status.ACCEPTED and moment:
                        errors = "; ".join(" ".join(str(part) for part in [
                            f"({one.get('code')})" if one.get("code") else "", one.get("title", ""),
                            (one.get("error_data") or {}).get("details", "")] if part)
                            for one in status.get("errors") or [] if isinstance(one, dict))
                        events.append(("status", str(status.get("id", "")), status["status"], moment, errors[:500]))
                for inbound in rows(value, "messages"):
                    moment = _moment(inbound.get("timestamp"))
                    words = inbound.get("text") if inbound.get("type") == "text" else None
                    text = str(words.get("body", "")) if isinstance(words, dict) else ""
                    if moment and inbound.get("from"):
                        events.append(("inbound", str(inbound.get("id", "")), str(inbound["from"]), text, moment))
        return events


def _moment(stamp):
    try:
        return datetime.datetime.fromtimestamp(int(str(stamp)), tz=datetime.timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


class Fake(MetaCloud):
    """For tests (and DEBUG): Meta's shape without the network. What it took is in `outbox`; `refuse_next` words
    refuse the next sends, one each."""

    key = "fake"
    outbox = []
    refuse_next = []

    def missing(self):
        return ""

    def send(self, to, template, language, parameters):
        if Fake.refuse_next:
            raise Refused(Fake.refuse_next.pop(0))
        provider_id = f"wamid.fake.{len(Fake.outbox) + 1}"
        Fake.outbox.append({"to": to, "template": template, "language": language, "parameters": list(parameters),
                            "id": provider_id, "payload": self.payload(to, template, language, parameters)})
        return provider_id

    @classmethod
    def reset(cls):
        cls.outbox.clear()
        cls.refuse_next.clear()


PROVIDERS = {MetaCloud.key: MetaCloud, Fake.key: Fake}


def current():
    """The provider the settings name, or None: not set up. The fake one only under tests or DEBUG, where nothing it
    "sends" can be taken as sent."""
    from .rules import TESTING

    key = _setting("WHATSAPP_PROVIDER")
    if key == Fake.key and not (TESTING or settings.DEBUG):
        return None
    chosen = PROVIDERS.get(key)
    return chosen() if chosen else None


# -- sending ------------------------------------------------------------------------------------------------------

def deliver(message_id):
    """
    Hand a queued message to the provider, outside any transaction (the provider is slow, and no row is held while
    it answers). Taken from queued to sending first, by one statement, so two callers cannot both send it.
    Whatever goes wrong is kept on the message as failed, in words: never raised into the request that set it off.
    """
    if not WhatsAppMessage.objects.filter(pk=message_id, status=Status.QUEUED).update(status=Status.SENDING):
        return None
    message = WhatsAppMessage.objects.select_related("template").get(pk=message_id)
    provider = current()
    if provider is None:
        return _failed(message, NOT_SET_UP)
    try:
        provider_id = provider.send(message.to_number, message.template.name, message.template.language,
                                    message.parameters)
    except Refused as refused:
        return _failed(message, str(refused), provider.key)
    except Exception as lost:  # noqa: BLE001 - kept on the message, never lost into a 500 after the event committed
        return _failed(message, f"WhatsApp could not be reached: {type(lost).__name__}: {lost}", provider.key)
    return _accepted(message, provider.key, provider_id)


def _failed(message, words, provider=""):
    now = timezone.now()
    if WhatsAppMessage.objects.filter(pk=message.pk, status=Status.SENDING).update(
            status=Status.FAILED, failure=words[:500], failed_at=now, provider=provider):
        tell_of_a_failure(message.pk)
    message.refresh_from_db()
    return message


def _accepted(message, provider, provider_id):
    """The provider's id kept, and any receipt it sent before its answer was kept applied now."""
    with transaction.atomic():
        lock_rows(message)
        message.provider, message.provider_id = provider, provider_id
        message.status, message.accepted_at = Status.ACCEPTED, timezone.now()
        message.save(update_fields=["provider", "provider_id", "status", "accepted_at"])
    # Asked once the id is committed, not before: a receipt the webhook kept while this was open found no message
    # with the id, and its row was committed before that look, so it is seen here. One applied twice (the webhook
    # found the message too) changes nothing the second time: a moment is kept once and a status only moves on.
    early = list(WhatsAppReceipt.objects.filter(provider=provider, provider_id=provider_id, message__isnull=True)
                 .order_by("at", "pk"))
    for receipt in early:
        message.heard(receipt)
    message.refresh_from_db()
    return message


def waiting_to_be_sent_again():
    """The failed messages that may still be sent again: failed, not a second try, and not sent again yet."""
    return WhatsAppMessage.objects.filter(status=Status.FAILED, resend_of__isnull=True, resent_as__isnull=True)


def tell_of_a_failure(message_id):
    """
    The notification centre's part (apps/core/notifications.py): once a message is kept as failed, whoever may send
    one again is told, with how many wait. One notification each under one key, replaced while unread, so the bell
    counts what is to look at rather than each failure.
    """
    def tell():
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Permission
        from django.db.models import Q

        from .notifications import notify

        message = WhatsAppMessage.objects.select_related("template", "contact").filter(pk=message_id).first()
        right = Permission.objects.filter(content_type__app_label="core", codename="resend_whatsappmessage").first()
        if message is None or right is None:
            return
        people = list(get_user_model().objects.filter(Q(groups__permissions=right) | Q(user_permissions=right),
                                                      is_active=True).distinct().order_by("pk"))
        waiting = waiting_to_be_sent_again().count()
        notify(people, f"A WhatsApp message failed: {message.template.purpose} to {message.contact.full_name()} "
                       f"({message.record}). Failed and not sent again: {waiting}.",
               f"/open/core.whatsappmessage/{message.pk}", key="whatsapp-failed")

    transaction.on_commit(tell, robust=True)


def queue(template, opt_in, record, parameters, rule=None):
    """A message made, queued, under the opt-in held: one withdrawn as it is made sends nothing."""
    with transaction.atomic():
        lock_rows(opt_in)
        if not opt_in.standing():
            return None
        return WhatsAppMessage.objects.create(
            template=template, rule=rule, opt_in=opt_in, contact=opt_in.contact, to_number=opt_in.mobile,
            content_type=ContentType.objects.get_for_model(type(record)), object_id=record.pk,
            record=str(record)[:255], parameters=parameters, said=filled(template.body, parameters))


def send_for_a_rule(rule, record):
    """
    What a rule that sends a template does once its event is kept: a message to each contact of the record's party
    who has agreed, each kept and handed to the provider; what it did, or why nothing went, kept on the rule's runs.
    """
    template = rule.whatsapp_template
    party = value_at(record, rule.whatsapp_to)
    if party is None:
        return False, f"Not sent: {record} names no party in {rule.whatsapp_to}."
    if template is None or not template.active:
        return False, f"Not sent: the template {template or ''} is switched off."
    wanted = places_in(template.body)
    if len(rule.whatsapp_params or []) != wanted:
        return False, (f"Not sent: {template.name} has {wanted} place{'s' if wanted != 1 else ''} and the rule fills "
                       f"{len(rule.whatsapp_params or [])}; say what fills each in the rule.")
    agreed = standing_opt_ins(party)
    if not agreed:
        return False, f"Not sent: nobody at {party.name} has agreed to WhatsApp messages."
    try:
        parameters = [fill(record, filler) for filler in rule.whatsapp_params]
    except (ValidationError, AttributeError, TypeError) as wrong:
        return False, f"Not sent: what fills the template could not be read ({wrong})."
    made = [one for one in (queue(template, opt_in, record, parameters, rule) for opt_in in agreed) if one]
    told = [deliver(one.pk) or one for one in made]
    if not told:
        return False, f"Not sent: nobody at {party.name} has agreed to WhatsApp messages."
    words = "; ".join(f"{one.contact.full_name()} on {one.to_number}: {one.get_status_display().lower()}"
                      + (f" ({one.failure})" if one.failure else "") for one in told)
    return any(one.status != Status.FAILED for one in told), f"Sent {template.purpose} to {party.name}. {words}"


# -- what the webhook hears ---------------------------------------------------------------------------------------

STOP_WORDS = {"STOP", "UNSUBSCRIBE", "STOP ALL"}


def hear_status(provider, provider_id, status, at, errors=""):
    """A receipt: kept once (a second is a replay, and changes nothing), and applied to its message if one has the id
    yet. Returns applied, stale, replayed or unknown."""
    try:
        with transaction.atomic():
            receipt = WhatsAppReceipt.objects.create(provider=provider, provider_id=provider_id, status=status, at=at,
                                                     errors=errors)
    except IntegrityError:
        return "replayed"
    message = WhatsAppMessage.objects.filter(provider=provider, provider_id=provider_id).first()
    if message is None:
        return "unknown"
    return message.heard(receipt)


def hear_inbound(provider_id, from_number, text, at):
    """A contact's message: STOP withdraws every standing opt-in on that number from that day. A STOP from before an
    opt-in was given (a replay, or one crossing a new agreement) withdraws nothing. Returns withdrawn, replayed or
    ignored."""
    if " ".join(str(text or "").split()).upper() not in STOP_WORDS:
        return "ignored"
    if provider_id and WhatsAppOptIn.objects.filter(withdrawn_through=provider_id).exists():
        return "replayed"
    try:
        number = normal_number(from_number)
    except ValidationError:
        return "ignored"
    day = to_date(at)
    withdrew = 0
    for opt_in in WhatsAppOptIn.objects.filter(mobile=number, withdrawn_on__isnull=True).order_by("pk"):
        if day < opt_in.given_on:
            continue
        try:
            opt_in.withdraw(How.STOP, on=day, note=f"They wrote {text.strip()!r} on WhatsApp.", through=provider_id)
        except ValidationError:
            continue
        withdrew += 1
    return "withdrawn" if withdrew else "ignored"


def hear(provider, said):
    """Every event of a webhook's body, each heard once: the counts of what came of them."""
    counts = {}
    for event in provider.heard(said):
        if event[0] == "status":
            outcome = hear_status(provider.key, event[1], event[2], event[3], event[4])
        else:
            outcome = hear_inbound(event[1], event[2], event[3], event[4])
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
