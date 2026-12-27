"""
Rules the plant sets itself (L10), on screens (Settings, Rules), not in code: when something happens to a kind of
record — it is made, it is posted, or a field of it changes (to a value, or at all) — and every condition holds,
then tell a role, set a field, plan a follow-up, or send the record's party a WhatsApp template message
(apps/core/whatsapp.py).

What happened is read off the edit log as it is written (apps.core.history): every change to every edit-logged
record leaves its line, whatever made it — a screen, an import, a command, a QuerySet.update() — so a rule sees each
event once, however it came about. "Posted" is a line that shows the record becoming posted: its status turning to
"posted", its `posted` turning true, or its `posted_at` being set.

When it runs is decided by what it does:
- Setting a field and planning a follow-up are part of the event: inside its transaction, each in a savepoint of its
  own. Rolled back with it, they never happened; refused (a posted record does not change), the refusal is kept on
  the rule's runs and the event stands.
- Telling a role waits for the event to be kept: after commit. A change rolled back tells nobody. So does a WhatsApp
  message: made and handed to the provider once the event is kept, never from inside it, so a change rolled back
  writes to nobody and no row is held while the provider answers.

A change a rule makes does not set off rules (one rule's set, another rule's follow-up), so no two rules can chase
each other and no rule can feed itself: each event runs each rule that matches it once.

A rule sets only a field some list lets a person set on many rows at once (apps/core/settable.py), through the
record's own save(), so what refuses a person's edit refuses the rule's. A rule that has run keeps what it is about
(the kind of record, the event, the action): its runs say what it did, so another rule is made instead; it is
switched off rather than deleted.
"""

import contextvars
import datetime
import sys
import time
from decimal import InvalidOperation

from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from .models import AuditModel

# Set while a rule does its work: what it changes sets off no rule.
_RULING = contextvars.ContextVar("rule_running", default=False)

# The kinds of record some active rule watches, kept by each process so that a save of a kind nobody watches asks
# nothing more of the database. A rule saved here clears it at once; another process (gunicorn's other workers)
# reads it again within SEEN_FOR seconds. Under `manage.py test` it never lapses on the clock, or a test counting
# queries could find the read in whichever save happened to come after the lapse (a test the machine's speed decides):
# there every rule is saved in the same process, which clears it.
TESTING = sys.argv[1:2] == ["test"]
SEEN_FOR = None if TESTING else 15.0
# A test database starts with no rule: nothing is watched until a test saves one (which clears this), so the first
# save of the run asks nothing more than it did before rules existed, whichever test it falls in.
_WATCHED = {"kinds": set() if TESTING else None, "read": 0.0}


class Event(models.TextChoices):
    CREATED = "created", "Is made"
    POSTED = "posted", "Is posted"
    CHANGED = "changed", "Has a field changed"


class Do(models.TextChoices):
    NOTIFY = "notify", "Tell a role"
    SET = "set", "Set a field"
    FOLLOW_UP = "follow_up", "Plan a follow-up"
    WHATSAPP = "whatsapp", "Send a WhatsApp message"


OPS = {
    "is": "is",
    "is_not": "is not",
    "at_least": "is at least",
    "at_most": "is at most",
    "more_than": "is more than",
    "less_than": "is less than",
    "contains": "contains",
    "empty": "is empty",
    "set": "is set",
}
# What a condition may be asked of: a record's own values, not what it points at.
ASKED_OF = (models.CharField, models.TextField, models.DecimalField, models.IntegerField, models.DateField,
            models.BooleanField, models.FloatField)
POSTING_FIELDS = ("status", "posted", "posted_at")
# What every record has and no rule asks of or sets.
STAMPS = {"id", "created_at", "updated_at", "created_by", "updated_by"}


class Rule(AuditModel):
    name = models.CharField(max_length=120)
    active = models.BooleanField(default=True, help_text="Switched off, it does nothing; its runs are kept.")
    model = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+",
                              help_text="The kind of record it watches.")
    event = models.CharField(max_length=16, choices=Event.choices)
    field = models.CharField(max_length=100, blank=True, help_text="For 'Has a field changed': which field.")
    to_value = models.CharField(max_length=255, blank=True,
                                help_text="For 'Has a field changed': only when it changes to this. Empty: any change.")
    conditions = models.JSONField(default=list, blank=True,
                                  help_text='Each must hold: [{"field": "total", "op": "at_least", "value": "100000"}].')
    action = models.CharField(max_length=16, choices=Do.choices)
    notify_role = models.ForeignKey(Group, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                    help_text="For 'Tell a role': each of its people is told.")
    message = models.CharField(max_length=255, blank=True,
                               help_text="What the notification or the follow-up says; the record is named after it.")
    set_field = models.CharField(max_length=100, blank=True)
    set_value = models.CharField(max_length=255, blank=True, help_text="Empty sets nothing (where the field may be empty).")
    follow_up_to = models.CharField(max_length=100, blank=True,
                                    help_text="For a follow-up: the record's own field naming its person (created_by).")
    follow_up_login = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="+", help_text="Or this login, where the record names nobody.")
    follow_up_days = models.PositiveSmallIntegerField(default=0, help_text="Due this many days after the event.")
    follow_up_kind = models.CharField(max_length=16, default="todo")
    whatsapp_template = models.ForeignKey("core.WhatsAppTemplate", null=True, blank=True, on_delete=models.PROTECT,
                                          related_name="rules", help_text="For a WhatsApp message: the template sent.")
    whatsapp_to = models.CharField(max_length=200, blank=True,
                                   help_text="For a WhatsApp message: the record's field naming the party written to "
                                             "(customer, invoice__customer). Each of its contacts who agreed is.")
    whatsapp_params = models.JSONField(default=list, blank=True,
                                       help_text="What fills the template's places, in order: number, total, due_date.")

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name

    # What a rule that has run keeps: what its runs were runs of.
    KEPT_ONCE_RUN = ("model_id", "event", "field", "to_value", "action", "set_field", "whatsapp_template_id",
                     "whatsapp_to", "whatsapp_params")

    def save(self, *args, **kwargs):
        self.name = " ".join(self.name.split())
        if not self.name:
            raise ValidationError({"name": ["Name the rule."]})
        if self.pk and RuleRun.objects.filter(rule_id=self.pk).exists():
            kept = Rule.objects.filter(pk=self.pk).values(*self.KEPT_ONCE_RUN).first()
            moved = [name for name in self.KEPT_ONCE_RUN if kept and kept[name] != getattr(self, name)]
            if moved:
                raise ValidationError(f"{self} has run, and its runs are runs of what it was: switch it off and make "
                                      "another rather than change what it watches or does.")
        check(self)
        super().save(*args, **kwargs)
        forget_watched()

    def delete(self, *args, **kwargs):
        if RuleRun.objects.filter(rule_id=self.pk).exists():
            raise ValidationError(f"{self} has run; switch it off rather than delete it, so what it did stays explained.")
        forget_watched()
        return super().delete(*args, **kwargs)


class RuleRun(models.Model):
    """What a rule did to a record, once: kept as made, the rule's own log."""

    WRITTEN_AFTER = ()
    not_edit_logged = "a rule's own log of what it did"
    numbering_exempt = "written from inside whatever event set the rule off"

    rule = models.ForeignKey(Rule, on_delete=models.PROTECT, related_name="runs", editable=False)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+", editable=False)
    object_id = models.PositiveBigIntegerField(editable=False)
    record = models.CharField(editable=False, max_length=255, help_text="The record as it was named then.")
    at = models.DateTimeField(editable=False, default=timezone.now)
    done = models.BooleanField(editable=False, default=True)
    words = models.CharField(editable=False, max_length=500, help_text="What it did, or why it was refused.")

    class Meta:
        ordering = ["-at", "-pk"]
        indexes = [models.Index(fields=["rule", "-at"], name="rule_run_by_rule")]

    def __str__(self):
        return f"{self.rule}: {self.words[:60]}"


# -- what a rule may name ---------------------------------------------------------------------------------------

def _field(model, name):
    try:
        return model._meta.get_field(name)
    except FieldDoesNotExist:
        return None


def posted_by(model):
    """Which field says `model`'s records are posted, or None: a record that is never posted has no 'posted' event."""
    status = _field(model, "status")
    if status is not None and any(str(key) == "posted" for key, _ in (status.choices or [])):
        return "status"
    for name in ("posted", "posted_at"):
        if _field(model, name) is not None:
            return name
    return None


def askable(model):
    """
    The fields a condition may ask of: `model`'s own values, and which record it points at (by id: is, is not,
    empty, set), not that record's values; never its stamps.
    """
    return [field for field in model._meta.concrete_fields
            if (isinstance(field, ASKED_OF) or field.many_to_one) and field.name not in STAMPS
            and not field.primary_key]


# What a condition asks of a field that points at a record: which one, or whether there is one.
ASKED_OF_A_POINTER = ("is", "is_not", "empty", "set")


def people(model):
    """The fields of `model` naming a login: whom a follow-up may be for."""
    from django.contrib.auth import get_user_model

    User = get_user_model()
    return [field for field in model._meta.concrete_fields
            if field.is_relation and field.related_model is User and field.name != "updated_by"]


def _typed(field, value):
    """`value` (text) as `field` holds it, or a refusal naming the field."""
    if value in (None, ""):
        return None
    if isinstance(field, models.BooleanField) and isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"  # as the screens send it and the edit log keeps it
    if field.is_relation:
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValidationError(f"{field.name}: the id of a record, not {value!r}.") from None
    try:
        return field.to_python(value)
    except ValidationError as exc:
        raise ValidationError(f"{field.name}: {' '.join(exc.messages)}") from None


def watched_kind(model):
    """Whether a rule may watch `model`: a kind a list serves and the edit log keeps, other than the rules' own."""
    from .endpoints import served
    from .history import edit_logged

    return (model._meta.label_lower in served()[1] and edit_logged(model)
            and model._meta.app_label + "." + model._meta.model_name not in ("core.rule", "core.approvalstage"))


def refused_conditions(model, conditions):
    """What is wrong with `conditions` as conditions on `model`'s records, in words: [] where nothing is."""
    asked = {field.name: field for field in askable(model)}
    if not isinstance(conditions, list):
        return ["A list of conditions."]
    said = []
    for condition in conditions:
        if not isinstance(condition, dict) or condition.get("field") not in asked or condition.get("op") not in OPS:
            said.append(f"{condition!r} is not a condition on a field of {_a(model)}: "
                        f"a field ({', '.join(sorted(asked))}), how it compares and a value.")
            continue
        if asked[condition["field"]].is_relation and condition["op"] not in ASKED_OF_A_POINTER:
            said.append(f"{condition['field']}: a record is asked which it is (is, is not) or whether there is one "
                        "(empty, set), not compared as a number.")
            continue
        if condition["op"] not in ("empty", "set"):
            try:
                if _typed(asked[condition["field"]], condition.get("value")) is None:
                    said.append(f"{condition['field']}: say what it is compared with.")
            except ValidationError as exc:
                said += exc.messages
    return said


def _a(model):
    """'a lead', 'an invoice': a kind of record named in a sentence."""
    noun = str(model._meta.verbose_name)
    return f"{'an' if noun[:1].lower() in 'aeiou' else 'a'} {noun}"


def check(rule):
    """Refuse, in words beside the box, a rule that could not do what it says."""
    from .settable import settable_on

    model = rule.model.model_class() if rule.model_id else None
    if model is None or not watched_kind(model):
        raise ValidationError({"model": ["Choose the kind of record the rule watches: one a list shows and the "
                                         "edit log keeps."]})
    errors = {}
    if rule.event == Event.POSTED and posted_by(model) is None:
        named = _a(model)
        errors["event"] = [f"{named[:1].upper()}{named[1:]} is never posted; choose another event."]
    if rule.event == Event.CHANGED:
        watched = _field(model, rule.field) if rule.field else None
        if watched is None or not getattr(watched, "concrete", False) or watched.name in STAMPS:
            errors["field"] = ["Say which field's change sets the rule off."]
        elif rule.to_value:
            try:
                _typed(watched, rule.to_value)
            except ValidationError as exc:
                errors["to_value"] = exc.messages
    elif rule.field or rule.to_value:
        errors["field"] = ["Only 'Has a field changed' watches a field."]
    said = refused_conditions(model, rule.conditions)
    if said:
        errors["conditions"] = said
    if rule.action == Do.NOTIFY:
        if rule.notify_role_id is None:
            errors["notify_role"] = ["Choose the role to tell."]
    elif rule.action == Do.SET:
        offered = settable_on(model)
        if rule.set_field not in offered:
            errors["set_field"] = [f"A rule sets only what a list sets on many rows at once: "
                                   f"{', '.join(offered) or 'nothing'} on {_a(model)}."]
        else:
            target = model._meta.get_field(rule.set_field)
            try:
                value = _typed(target, rule.set_value)
            except ValidationError as exc:
                errors["set_value"] = exc.messages
            else:
                # A record that is not there would be refused only when the change commits, taking the person's
                # own change with it: asked here instead.
                if target.is_relation and value is not None and not target.related_model._base_manager.filter(
                        pk=value).exists():
                    errors["set_value"] = [f"No {target.related_model._meta.verbose_name} has the id {value}."]
    elif rule.action == Do.FOLLOW_UP:
        from .chatter import FollowUpKind

        if rule.follow_up_to and rule.follow_up_to not in {field.name for field in people(model)}:
            errors["follow_up_to"] = [f"{rule.follow_up_to} does not name a login on {_a(model)}."]
        if not rule.follow_up_to and rule.follow_up_login_id is None:
            errors["follow_up_to"] = ["Say whom the follow-up is for: the record's own person or a login."]
        if rule.follow_up_kind not in FollowUpKind.values:
            errors["follow_up_kind"] = ["Choose the kind of follow-up."]
        if not rule.message.strip():
            errors["message"] = ["Say what is to be done."]
    elif rule.action == Do.WHATSAPP:
        from .whatsapp import refused_for_a_rule

        errors.update(refused_for_a_rule(rule, model))
    else:
        errors["action"] = ["Choose what the rule does."]
    for name, said in refused_for_its_people(rule, model).items():
        errors.setdefault(name, []).extend(said)
    if errors:
        raise ValidationError(errors)


def maker_holds(who, perm):
    """
    Whether `who` holds `perm` through its roles and its own rights, whether or not it still signs in. A rule acts for
    whoever set it up on these: one who left keeps their rules working until someone takes them over (maker_out_of_reach
    tells the keepers of rules), and a right taken away stops them (O868). Django's has_perm is False for any login
    switched off, so every rule of someone who left stopped on its next event, its run saying they "may not read" what
    their roles still let them read, and nobody heard (review of w3-portal).
    """
    if who.is_active:
        return who.has_perm(perm)
    if who.is_superuser:
        return True
    from django.contrib.auth.models import Permission
    from django.db.models import Q

    app, codename = perm.split(".", 1)
    return Permission.objects.filter(content_type__app_label=app, codename=codename).filter(
        Q(user=who) | Q(group__user=who)).exists()


def refused_for_its_people(rule, model):
    """
    What the people a rule acts for may not do, beside the box it is about. Whoever sets it up (the login saving it)
    reads the kind it watches: its runs name each record, and which records it ran on tells what its conditions found
    in them. Where it sets a field, they may change the kind: a rule does what its maker may, no more. A role it tells
    reads the kind: each of its people is told the record and sent to it. A follow-up's person is asked as the
    follow-up is made (FollowUp.save). Holding core.add_rule was enough to set every new lead's owner, and to read
    the leads in the rule's runs, for a Controller who could not open one (review of w2-plat, F4). A rule saved with
    nobody named (a command, the demo) is a superuser's.
    """
    said = {}
    app, name = model._meta.app_label, model._meta.model_name
    plural = str(model._meta.verbose_name_plural)
    who = rule.updated_by or rule.created_by
    if who is not None and not who.is_superuser:
        if not maker_holds(who, f"{app}.view_{name}"):
            said["model"] = [f"{who.get_username()} may not read {plural}; a rule tells whoever sets it up which of "
                             "them it ran on, and so what its conditions found in them."]
        elif rule.action == Do.SET and not maker_holds(who, f"{app}.change_{name}"):
            said["set_field"] = [f"{who.get_username()} may not change {plural}; a rule sets only what whoever sets "
                                 "it up may."]
        if rule.action == Do.WHATSAPP:
            # Whoever sets it up sends what they may read, no more: each kind its places and its party are read from.
            from .whatsapp import kinds_read

            unread = sorted(str(kind._meta.verbose_name_plural) for kind in kinds_read(rule, model)
                            if not maker_holds(who, f"{kind._meta.app_label}.view_{kind._meta.model_name}"))
            if unread:
                said["whatsapp_params"] = [f"{who.get_username()} may not read {', '.join(unread)}; a rule sends only "
                                           "what whoever sets it up may read."]
    if rule.action == Do.NOTIFY and rule.notify_role_id and not rule.notify_role.permissions.filter(
            content_type=ContentType.objects.get_for_model(model), codename=f"view_{name}").exists():
        said["notify_role"] = [f"{rule.notify_role.name} may not read {plural}; each of its people would be told of "
                               "one and sent to it. Choose a role that may."]
    if rule.action == Do.FOLLOW_UP and rule.follow_up_login_id:
        # The login a follow-up falls to where the record names nobody: FollowUp.save refuses one who cannot open
        # the record, so a rule naming such a login was refused on every run, and nobody heard of it (O866).
        login = rule.follow_up_login
        if not login.is_active:
            said["follow_up_login"] = [f"{login.get_username()} no longer signs in; a follow-up for them would sit "
                                       "where nobody reads it."]
        elif not login.has_perm(f"{app}.view_{name}"):
            said["follow_up_login"] = [f"{login.get_username()} may not read {plural}, so cannot open one to follow "
                                       "it up. Choose a login that may."]
    return said


def refused_now(rule, model):
    """
    What its people may no longer do, asked as the rule runs, in one sentence; "" where nothing. What was asked when
    it was saved is asked again each time: a rule that set a lead's owner went on setting it after its maker lost
    sales.change_lead, a rule doing what nobody who keeps it may (O868).
    """
    said = refused_for_its_people(rule, model)
    return " ".join(line for lines in said.values() for line in lines)


# -- when -------------------------------------------------------------------------------------------------------

def _changed_to_posted(changes):
    status = changes.get("status")
    if isinstance(status, dict) and status.get("to") == "posted" and status.get("from") != "posted":
        return True
    posted = changes.get("posted")
    if isinstance(posted, dict) and posted.get("to") is True and posted.get("from") is not True:
        return True
    moment = changes.get("posted_at")
    return isinstance(moment, dict) and moment.get("from") in (None, "") and moment.get("to") not in (None, "")


def _as_text(value):
    if isinstance(value, dict):
        return str(value.get("id", ""))
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def matches(rule, event):
    """Whether a line of the edit log is the event `rule` watches."""
    from .history import EventKind

    changes = event.changes or {}
    if rule.event == Event.CREATED:
        return event.kind == EventKind.CREATED
    if rule.event == Event.POSTED:
        return event.kind in (EventKind.CREATED, EventKind.UPDATED) and _changed_to_posted(changes)
    if rule.event == Event.CHANGED and event.kind == EventKind.UPDATED and rule.field in changes:
        if not rule.to_value:
            return True
        to = _as_text(changes[rule.field].get("to") if isinstance(changes[rule.field], dict) else None)
        if to.lower() in ("true", "false"):
            return to == rule.to_value.strip().lower()
        field = rule.model.model_class()._meta.get_field(rule.field)
        try:
            return _typed(field, to) == _typed(field, rule.to_value)
        except ValidationError:
            return to == rule.to_value
    return False


def holds(rule, record):
    """Whether every condition of `rule` holds of `record` as it stands."""
    return conditions_hold(rule.conditions, record)


def conditions_hold(conditions, record):
    """Whether every one of `conditions` holds of `record` as it stands: a rule's, or an approval stage's."""
    model = type(record)
    for condition in conditions or []:
        field = model._meta.get_field(condition["field"])
        value, op = getattr(record, field.attname), condition["op"]
        if op == "empty":
            if value not in (None, ""):
                return False
            continue
        if op == "set":
            if value in (None, ""):
                return False
            continue
        wanted = _typed(field, condition.get("value"))
        if value is None:
            return op == "is_not" and wanted is not None
        try:
            if op == "contains":
                ok = str(wanted).lower() in str(value).lower()
            else:
                ok = {"is": value == wanted, "is_not": value != wanted, "at_least": value >= wanted,
                      "at_most": value <= wanted, "more_than": value > wanted, "less_than": value < wanted}[op]
        except (TypeError, InvalidOperation):
            ok = False
        if not ok:
            return False
    return True


# -- doing ------------------------------------------------------------------------------------------------------

def _record_link(record):
    """
    Where the record opens in the office application: /open/<kind>/<id>, which the application's route of that name
    sends on to the page of the screen for its kind (frontend/src/app/registry.ts, recordUrl), or says is not there.
    The server knows the kinds, not the screens: built from the API's path it gave /sales/sales-orders/1, which no
    screen is at, for every kind but invoices and leads (review of w2-plat, F5). Never another site.
    """
    return f"/open/{record._meta.label_lower}/{record.pk}"


def _kept(rule, record, done, words):
    RuleRun.objects.create(rule=rule, content_type=ContentType.objects.get_for_model(type(record)),
                           object_id=record.pk, record=str(record)[:255], done=done, words=words[:500])


def _set(rule, record, instance):
    field = type(record)._meta.get_field(rule.set_field)
    value = _typed(field, rule.set_value)
    target = instance if instance is not None and instance.pk == record.pk else record
    was = getattr(target, field.attname)
    if was == value:
        return None  # already so: nothing to do, nothing kept
    setattr(target, field.attname, value)
    fields = [field.name] + (["updated_at"] if _field(type(target), "updated_at") else [])
    try:
        target.save(update_fields=fields)
    except Exception:
        # Refused: the record in the caller's hands goes on as it was, or its next save would carry the value.
        setattr(target, field.attname, was)
        raise
    return f"Set {field.verbose_name} to {rule.set_value or 'nothing'}."


def _follow_up(rule, record):
    from .chatter import FollowUp

    person = getattr(record, rule.follow_up_to, None) if rule.follow_up_to else None
    person = person or rule.follow_up_login
    if person is None:
        raise ValidationError(f"{record} names nobody in {rule.follow_up_to}, and the rule names no login.")
    due = timezone.localdate() + datetime.timedelta(days=rule.follow_up_days)
    made = FollowUp.objects.create(
        content_type=ContentType.objects.get_for_model(type(record)), object_id=record.pk, kind=rule.follow_up_kind,
        summary=f"{rule.message} ({record})"[:255], due_on=due, assigned_to=person, link=_record_link(record),
        raised_by_a_rule=True, created_by=rule.updated_by or rule.created_by, updated_by=rule.updated_by or rule.created_by)
    return f"Planned '{made.summary}' for {person.get_username()}, due {due:%d %b %Y}."


def _notify_later(rule, record):
    from .notifications import notify

    text = f"{rule.message or rule.name}: {record}"
    link = _record_link(record)
    role_id, rule_id, kind, pk, named = rule.notify_role_id, rule.pk, type(record), record.pk, str(record)

    def tell():
        token = _RULING.set(True)
        try:
            role = Group.objects.filter(pk=role_id).first()
            told = notify(role, text, link) if role else []
            RuleRun.objects.create(rule_id=rule_id, content_type=ContentType.objects.get_for_model(kind),
                                   object_id=pk, record=named[:255], done=True,
                                   words=f"Told {len(told)} in {role.name if role else 'a role no longer there'}: {text}"[:500])
        finally:
            _RULING.reset(token)

    transaction.on_commit(tell)


def _whatsapp_later(rule, record):
    """Once the event is kept: the message made for each contact who agreed and handed over, what came of it kept."""
    rule_id, kind, pk = rule.pk, type(record), record.pk

    def send():
        from .whatsapp import send_for_a_rule

        token = _RULING.set(True)
        try:
            rule = Rule.objects.select_related("whatsapp_template").filter(pk=rule_id).first()
            record = kind._base_manager.filter(pk=pk).first()
            if rule is None or record is None:
                return
            try:
                done, words = send_for_a_rule(rule, record)
            except Exception as wrong:  # noqa: BLE001 - kept on the rule's runs: robust=True below would swallow it
                done, words = False, f"Not sent: {type(wrong).__name__}: {wrong}"
            _kept(rule, record, done, words)
        finally:
            _RULING.reset(token)

    # robust: whatever the provider does, the request whose event set it off has committed and answers as it did.
    transaction.on_commit(send, robust=True)


def maker_out_of_reach(setter):
    """
    `setter` left or lost a right (roles.lapse_with_the_setter). The rules it set up act for it (refused_for_its_people,
    on what maker_holds() finds): left, they go on working on the rights its roles still give; a right lost, the rules that
    needed it are refused at each run. Either way every remaining keeper of rules (core.change_rule) is given one to-do
    a rule, to take it over (save it as their own) or switch it off, as api_keys.issuer_out_of_reach tells of keys.
    Unsaid, the rules of someone who left stopped on their next event and nobody heard (review of w3-portal).
    """
    from django.contrib.auth.models import Permission, User
    from django.db.models import Q

    from .chatter import FollowUp

    setter = User.objects.get(pk=setter.pk)
    made = list(Rule.objects.filter(active=True).filter(Q(updated_by=setter) | Q(updated_by__isnull=True, created_by=setter))
                .select_related("model", "notify_role", "follow_up_login", "whatsapp_template").order_by("pk"))
    if not made:
        return
    stopped = {rule.pk: refused_now(rule, rule.model.model_class()) if rule.model.model_class() else ""
               for rule in made}
    told = [rule for rule in made if stopped[rule.pk] or not setter.is_active]
    if not told:
        return
    right = Permission.objects.filter(content_type__app_label="core", codename="change_rule")
    keepers = list(User.objects.filter(is_active=True).exclude(pk=setter.pk)
                   .filter(Q(is_superuser=True) | Q(groups__permissions__in=right) | Q(user_permissions__in=right))
                   .distinct().order_by("pk"))
    kind = ContentType.objects.get_for_model(Rule)
    login = setter.get_username()
    for rule in told:
        summary = f"Rule '{rule.name}' set up by {login}: take it over or switch it off"[:255]
        note = (f"It no longer acts: {stopped[rule.pk]}" if stopped[rule.pk] else
                f"{login} no longer signs in. The rule still acts, on the rights {login}'s roles give; save it as your "
                "own to take it over, or switch it off.")
        for keeper in keepers:
            if FollowUp.objects.filter(content_type=kind, object_id=rule.pk, assigned_to=keeper, summary=summary,
                                       done_on__isnull=True).exists():
                continue
            try:
                with transaction.atomic():
                    FollowUp.objects.create(content_type=kind, object_id=rule.pk, summary=summary, note=note,
                                            due_on=timezone.localdate(), assigned_to=keeper, link=_record_link(rule),
                                            created_by=None, updated_by=None, raised_by_a_rule=True)
            except ValidationError:
                continue  # a keeper who cannot open the rule is not given a to-do about it


def carry_out(rule, record, instance=None):
    """
    Do what `rule` says to `record`: in a savepoint of its own; a refusal is kept and the event stands. Its people are
    asked again first (refused_now): what they may no longer do, it does not do for them, and says so in its run.
    """
    no_longer = refused_now(rule, type(record))
    if no_longer:
        _kept(rule, record, False, "Refused: " + no_longer)
        return
    if rule.action == Do.NOTIFY:
        _notify_later(rule, record)
        return
    if rule.action == Do.WHATSAPP:
        _whatsapp_later(rule, record)
        return
    from .history import acting_as

    token = _RULING.set(True)
    try:
        try:
            # The rule's change is the rule's, not the person's whose save set it off: its line names the rule, and
            # nobody is its author (approvals.authors), so it makes nobody a raiser of what they then approve.
            with transaction.atomic(), acting_as(through=f"rule: {rule.name}"[:64]):
                words = _set(rule, record, instance) if rule.action == Do.SET else _follow_up(rule, record)
        except ValidationError as exc:
            _kept(rule, record, False, "Refused: " + " ".join(exc.messages))
            return
        except IntegrityError as exc:
            # Its savepoint is rolled back; the event that set it off stands, as for any refusal.
            _kept(rule, record, False, f"Refused by the database: {exc}"[:500])
            return
        if words:
            _kept(rule, record, True, words)
    finally:
        _RULING.reset(token)


def forget_watched(known=None):
    """
    Read again, at the next save, which kinds of record are watched: a rule was saved or deleted. Or, with `known`,
    take that as the answer without asking (a test whose rules were rolled back knows none are left).
    """
    _WATCHED.update(kinds=None if known is None else set(known), read=time.monotonic())


def _watched():
    kinds, read = _WATCHED["kinds"], _WATCHED["read"]
    if kinds is not None and (SEEN_FOR is None or time.monotonic() - read < SEEN_FOR):
        return kinds
    from django.db import connection

    if Rule._meta.db_table not in connection.introspection.table_names():
        return set()  # the database is still being built: no rule yet
    _WATCHED.update(kinds=set(Rule.objects.filter(active=True).values_list("model_id", flat=True)),
                    read=time.monotonic())
    return _WATCHED["kinds"]


def heard(events, instance=None):
    """
    The edit log's new lines (history._write): each rule that watches one of them, and whose conditions hold of the
    record as it stands, runs once. Nothing while a rule is at work.
    """
    if _RULING.get() or not events:
        return
    watched = _watched()
    kinds = {event.content_type_id for event in events} & watched
    if not kinds:
        return
    rules = list(Rule.objects.filter(active=True, model_id__in=kinds).select_related("model"))
    if not rules:
        # Watched no longer: a rule switched off elsewhere, or made in a transaction since rolled back.
        watched -= kinds
        return
    for event in events:
        for rule in rules:
            if rule.model_id != event.content_type_id or not matches(rule, event):
                continue
            model = rule.model.model_class()
            record = model._base_manager.filter(pk=event.object_id).first() if model else None
            if record is None or not holds(rule, record):
                continue
            carry_out(rule, record, instance)


def ruling():
    """Whether a rule is at work now: what it changes is written through 'rule'."""
    return _RULING.get()

