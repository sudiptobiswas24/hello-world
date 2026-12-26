"""
Rules and approval stages through the API, set up on screens (Settings, Rules; Settings, Approval stages):

- /api/core/rules/: the plant's rules; kinds/ says, for each kind of record a rule may watch, its events, the
  fields a condition may ask of, whom a follow-up may be for and what a rule may set.
- /api/core/rule-runs/?rule=7: what a rule did, record by record, read-only.
- /api/core/approval-stages/: the stages; kinds/ says which kinds of document are approved, and what a condition
  may ask of them. Where a document stands in its stages is in its own approval reasons, on its own screen.
"""

from django.contrib.contenttypes.models import ContentType
from django.db.models import Count
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .api import ModelSerializer
from .approval_stages import ApprovalStage, approvable_models, approve_right
from .audit import AuditableViewSetMixin
from .chatter import FollowUpKind
from .endpoints import may_read_kind, model_named, served
from .rules import OPS, Do, Event, Rule, RuleRun, askable, people, posted_by, watched_kind
from .settable import settable_on
from .whatsapp import fillers, parties


def _label(field):
    words = str(field.verbose_name)
    return words[:1].upper() + words[1:]


def _described(field):
    entry = {"key": field.name, "label": _label(field), "kind": "text"}
    if field.choices:
        entry.update(kind="choice", choices=[[str(key), str(words)] for key, words in field.choices])
    elif field.get_internal_type() == "BooleanField":
        entry["kind"] = "bool"
    elif field.get_internal_type() == "DateField":
        entry["kind"] = "date"
    elif field.get_internal_type() in ("DecimalField", "IntegerField", "PositiveIntegerField",
                                       "PositiveSmallIntegerField", "FloatField", "BigIntegerField"):
        entry["kind"] = "number"
    elif field.is_relation:
        entry["kind"] = "ref"
    return entry


def _kind(model, events=True):
    kind = ContentType.objects.get_for_model(model)
    found = {"id": kind.pk, "label": f"{str(model._meta.verbose_name).capitalize()} ({model._meta.app_label})",
             "model": model._meta.label_lower, "asked": [_described(field) for field in askable(model)]}
    if events:
        found.update(
            events=[[key, str(words)] for key, words in Event.choices
                    if key != Event.POSTED or posted_by(model) is not None],
            changes=[_described(field) for field in model._meta.concrete_fields
                     if field.name not in ("id", "created_at", "updated_at", "created_by", "updated_by")],
            people=[{"key": field.name, "label": _label(field)} for field in people(model)],
            settable=[_described(model._meta.get_field(name)) for name in settable_on(model)],
            # For a WhatsApp message: whose people are written to, and what may fill a template's places.
            parties=[{"key": path, "label": label[:1].upper() + label[1:]} for path, label in parties(model)],
            fills=[{"key": key, "label": label[:1].upper() + label[1:]} for key, label in fillers(model)])
    return found


def watchable():
    """The kinds of record a rule may watch: those a list serves and the edit log keeps."""
    found = [model_named(label) for label in served()[1]]
    return sorted((model for model in found if model is not None and watched_kind(model)),
                  key=lambda model: str(model._meta.verbose_name))


class FillsField(serializers.Field):
    """What fills a template's places, in order: sent as a list or as words with commas, read back as words."""

    def to_internal_value(self, data):
        if isinstance(data, str):
            data = [part.strip() for part in data.split(",")] if data.strip() else []
        if not isinstance(data, list) or not all(isinstance(part, str) for part in data):
            raise serializers.ValidationError("What fills each place, in order: number, total, due_date.")
        return [part.strip() for part in data]

    def to_representation(self, value):
        return ", ".join(value or [])


def counted(row, annotation, related):
    """A row's count of its `related` rows: the list's annotation where the row came from it, else asked once."""
    found = getattr(row, annotation, None)
    return found if found is not None else getattr(row, related).count()


class RuleSerializer(ModelSerializer):
    model_label = serializers.SerializerMethodField()
    event_label = serializers.CharField(source="get_event_display", read_only=True)
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    notify_role_name = serializers.CharField(source="notify_role.name", read_only=True, default="")
    runs = serializers.SerializerMethodField()
    whatsapp_params = FillsField(required=False)
    whatsapp_template_name = serializers.CharField(source="whatsapp_template.purpose", read_only=True, default="")

    class Meta:
        model = Rule
        fields = ["id", "name", "active", "model", "model_label", "event", "event_label", "field", "to_value",
                  "conditions", "action", "action_label", "notify_role", "notify_role_name", "message", "set_field",
                  "set_value", "follow_up_to", "follow_up_login", "follow_up_days", "follow_up_kind",
                  "whatsapp_template", "whatsapp_template_name", "whatsapp_to", "whatsapp_params", "runs"]

    def get_model_label(self, rule):
        model = rule.model.model_class()
        return str(model._meta.verbose_name).capitalize() if model else ""

    def get_runs(self, rule) -> int:
        return counted(rule, "runs_counted", "runs")


def readable_kinds(user, kinds):
    """The content type ids among `kinds` whose records `user` may read: what a rule's or a run's reader is shown."""
    found = ContentType.objects.filter(pk__in=kinds)
    return [kind.pk for kind in found if kind.model_class() is not None and may_read_kind(user, kind.model_class())]


class RuleViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Rule.objects.select_related("model", "notify_role", "whatsapp_template").annotate(
        runs_counted=Count("runs"))
    serializer_class = RuleSerializer
    filter_fields = ["active", "event", "action", "model"]
    search_fields = ["name", "message"]
    ordering_fields = ["name"]
    action_permission_map = {"kinds": "core.view_rule"}

    def get_queryset(self):
        """
        The rules on kinds of record the reader may read: a rule's conditions name what it looks for in them
        ("total at least 1,00,000.00"), as its runs name each record (O869). Its runs were filtered so; it was not.
        """
        rules = super().get_queryset()
        user = self.request.user
        if user.is_superuser:
            return rules
        return rules.filter(model__in=readable_kinds(user, Rule.objects.values("model").distinct()))

    @action(detail=False, methods=["get"])
    def kinds(self, request):
        """What a rule may watch, ask, plan for and set, kind by kind; and how a condition compares."""
        return Response({"kinds": [_kind(model) for model in watchable()],
                         "ops": [[key, words] for key, words in OPS.items()],
                         "actions": [[key, str(words)] for key, words in Do.choices],
                         "follow_up_kinds": [[key, str(words)] for key, words in FollowUpKind.choices]})


class RuleRunSerializer(ModelSerializer):
    rule_name = serializers.CharField(source="rule.name", read_only=True)

    class Meta:
        model = RuleRun
        fields = ["id", "rule", "rule_name", "content_type", "object_id", "record", "at", "done", "words"]


class RuleRunViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = RuleRun.objects.select_related("rule")
    serializer_class = RuleRunSerializer
    filter_fields = ["rule", "done"]
    search_fields = ["record", "words"]
    date_field = "at"
    ordering_fields = ["at"]

    def get_queryset(self):
        """The runs on records of the kinds the reader may read: each names its record (review of w2-plat, F4)."""
        runs = super().get_queryset()
        user = self.request.user
        if user.is_superuser:
            return runs
        return runs.filter(content_type__in=readable_kinds(user, RuleRun.objects.values("content_type").distinct()))


class ApprovalStageSerializer(ModelSerializer):
    document_label = serializers.SerializerMethodField()
    role_name = serializers.CharField(source="role.name", read_only=True)
    approvals = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalStage
        fields = ["id", "document", "document_label", "sequence", "name", "role", "role_name", "from_amount",
                  "conditions", "active", "approvals"]

    def get_document_label(self, stage):
        model = stage.document.model_class()
        return str(model._meta.verbose_name).capitalize() if model else ""

    def get_approvals(self, stage) -> int:
        # Counted in the list's own query (O864): read per row, the stages list ran one query a stage.
        return counted(stage, "approvals_counted", "approvals")


class ApprovalStageViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ApprovalStage.objects.select_related("document", "role").annotate(approvals_counted=Count("approvals"))
    serializer_class = ApprovalStageSerializer
    filter_fields = ["document", "role", "active"]
    search_fields = ["name", "role__name"]
    ordering_fields = ["sequence"]
    action_permission_map = {"kinds": "core.view_approvalstage"}

    @action(detail=False, methods=["get"])
    def kinds(self, request):
        return Response({"kinds": [{**_kind(model, events=False), "approved_with": approve_right(model)}
                                   for model in approvable_models()],
                         "ops": [[key, words] for key, words in OPS.items()]})
