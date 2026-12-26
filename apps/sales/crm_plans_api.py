"""
L13 over the API (w2-sal, part 2): merged leads, activity plans, quotation templates and their wording.

    /api/sales/lead-merges/                 read; merge/ {survivor, merged, on_date}; {id}/undo/ {reason, on_date}
    /api/sales/activity-plans/              the plans; start/ {plan, lead | opportunity, start_on, owner};
                                            withdraw/ {plan, lead | opportunity}
    /api/sales/activity-plan-steps/         their steps
    /api/sales/quotation-templates/         the templates; their rows at /api/sales/quotation-template-lines/
    /api/sales/quotation-texts/             a draft quotation's section headings and notes
    (applying a template is /api/sales/quotations/{id}/apply_template/ {template})
"""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api import ModelSerializer, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Party

from .crm import ActivityPlan, ActivityPlanStep, Lead, LeadMerge, Opportunity, for_rep, owner_for
from .quotation_templates import QuotationTemplate, QuotationTemplateLine, QuotationText
from .views import AgreedWithMixin


class LeadMergeSerializer(ModelSerializer):
    survivor_label = serializers.StringRelatedField(source="survivor", read_only=True)
    merged_label = serializers.StringRelatedField(source="merged", read_only=True)

    class Meta:
        model = LeadMerge
        fields = ["id", "survivor", "survivor_label", "merged", "merged_label", "merged_on", "status_before",
                  "taken", "activities_moved", "undone_on", "undo_reason"]
        read_only_fields = ["survivor", "merged"]


class LeadMergeViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Merges of leads the login may see; a merge needs both leads in sight."""

    queryset = LeadMerge.objects.select_related("survivor", "merged")
    serializer_class = LeadMergeSerializer
    filter_fields = ["survivor", "merged"]
    ordering_fields = ["merged_on"]
    action_permission_map = {"merge": "sales.add_leadmerge", "undo": "sales.change_leadmerge"}

    def get_queryset(self):
        return super().get_queryset().filter(
            survivor__in=for_rep(Lead.objects.all(), self.request.user, unowned_too=True))

    def _lead(self, data, field):
        lead = record_or_404(Lead, data.get(field), field)
        if not for_rep(Lead.objects.filter(pk=lead.pk), self.request.user, unowned_too=True).exists():
            raise DRFValidationError({field: ["Not a lead of yours."]})
        return lead

    @action(detail=False, methods=["post"])
    def merge(self, request):
        takes_only(request.data, "survivor", "merged", "on_date")
        survivor, merged = self._lead(request.data, "survivor"), self._lead(request.data, "merged")
        record = LeadMerge.merge(survivor, merged, user=request.user, on_date=request.data.get("on_date"))
        return Response(self.get_serializer(record).data, status=201)

    @action(detail=True, methods=["post"])
    def undo(self, request, pk=None):
        takes_only(request.data, "reason", "on_date")
        record = self.get_object()
        record.undo(str(request.data.get("reason", "")), user=request.user, on_date=request.data.get("on_date"))
        record.refresh_from_db()
        return Response(self.get_serializer(record).data)


class ActivityPlanSerializer(ModelSerializer):
    class Meta:
        model = ActivityPlan
        fields = ["id", "name", "is_active"]


class ActivityPlanViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ActivityPlan.objects.all()
    serializer_class = ActivityPlanSerializer
    filter_fields = ["is_active"]
    search_fields = ["name"]
    ordering_fields = ["name"]
    action_permission_map = {"start": "sales.add_activity", "withdraw": "sales.delete_activity"}

    def _subject(self, data):
        """The lead or the opportunity named, among what the login may see."""
        user = self.request.user
        if data.get("lead") not in (None, ""):
            lead = record_or_404(Lead, data.get("lead"), "lead")
            if not for_rep(Lead.objects.filter(pk=lead.pk), user, unowned_too=True).exists():
                raise DRFValidationError({"lead": ["Not a lead of yours."]})
            return {"lead": lead}
        opportunity = record_or_404(Opportunity, data.get("opportunity"), "opportunity")
        if not for_rep(Opportunity.objects.filter(pk=opportunity.pk), user).exists():
            raise DRFValidationError({"opportunity": ["Not an opportunity of yours."]})
        return {"opportunity": opportunity}

    @action(detail=False, methods=["post"])
    def start(self, request):
        takes_only(request.data, "plan", "lead", "opportunity", "start_on", "owner")
        plan = record_or_404(ActivityPlan, request.data.get("plan"), "plan")
        about = self._subject(request.data)
        owner = owner_for(request.user, record_or_404(Party, request.data.get("owner"), "owner", optional=True))
        made = plan.start(request.data.get("start_on"), owner=owner, user=request.user, **about)
        return Response({"planned": len(made), "due": [activity.due_on for activity in made]}, status=201)

    @action(detail=False, methods=["post"])
    def withdraw(self, request):
        takes_only(request.data, "plan", "lead", "opportunity")
        plan = record_or_404(ActivityPlan, request.data.get("plan"), "plan")
        return Response({"withdrawn": plan.withdraw(**self._subject(request.data))})


class ActivityPlanStepSerializer(ModelSerializer):
    class Meta:
        model = ActivityPlanStep
        fields = ["id", "plan", "kind", "summary", "days_after"]


class ActivityPlanStepViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ActivityPlanStep.objects.all()
    serializer_class = ActivityPlanStepSerializer
    filter_fields = ["plan"]
    ordering_fields = ["days_after"]


class QuotationTemplateSerializer(ModelSerializer):
    class Meta:
        model = QuotationTemplate
        fields = ["id", "name", "is_active", "notes"]


class QuotationTemplateViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = QuotationTemplate.objects.all()
    serializer_class = QuotationTemplateSerializer
    filter_fields = ["is_active"]
    search_fields = ["name"]
    ordering_fields = ["name"]


class QuotationTemplateLineSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()

    class Meta:
        model = QuotationTemplateLine
        fields = ["id", "template", "position", "kind", "item", "item_label", "quantity", "unit_price", "text"]

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}" if row.item_id else ""


class QuotationTemplateLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = QuotationTemplateLine.objects.select_related("item")
    serializer_class = QuotationTemplateLineSerializer
    filter_fields = ["template"]
    ordering_fields = ["position"]


class QuotationTextSerializer(ModelSerializer):
    class Meta:
        model = QuotationText
        fields = ["id", "quotation", "kind", "text", "position"]


class QuotationTextViewSet(AgreedWithMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    """Read and written as the quotation's customer, as its lines are."""

    customer_path = "quotation__customer"
    queryset = QuotationText.objects.select_related("quotation")
    serializer_class = QuotationTextSerializer
    filter_fields = ["quotation", "kind"]
    ordering_fields = ["position"]
