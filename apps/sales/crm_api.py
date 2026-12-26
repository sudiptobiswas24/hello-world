"""
Leads, opportunities, activities and campaigns through the API, as the
rep who keeps them and the manager who reads them all. A limited rep
reads their own (and leads nobody owns), writes only as themselves, and
opens an opportunity only on a customer they carry.
"""

from django.db.models import Count, OuterRef, Subquery
from rest_framework import serializers, viewsets

from apps.core.api import ModelSerializer, takes_only
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api import record_or_404
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Party
from apps.core.scoping import scoped

from .crm import (Activity, Campaign, Lead, LeadMerge, Opportunity, contacts_made, follow_ups_due, for_rep, owner_for,
                  pipeline)


class OwnedMixin:
    """Rows the login may see, and the owner it may set."""

    unowned_too = False

    def get_queryset(self):
        return for_rep(super().get_queryset(), self.request.user, unowned_too=self.unowned_too)

    def _owner(self, serializer, current=None):
        given = serializer.validated_data.get("owner", current)
        return owner_for(self.request.user, given)

    def perform_create(self, serializer):
        super().perform_create(serializer, owner=self._owner(serializer))

    def perform_update(self, serializer):
        super().perform_update(serializer, owner=self._owner(serializer, serializer.instance.owner))


class CampaignSerializer(ModelSerializer):
    class Meta:
        model = Campaign
        fields = ["id", "code", "name", "channel", "starts_on", "ends_on", "budget", "note"]


class CampaignViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Campaign.objects.all()
    serializer_class = CampaignSerializer
    filter_fields = ["channel"]
    search_fields = ["code", "name"]
    date_field = "starts_on"
    ordering_fields = ["starts_on", "code"]
    action_permission_map = {"results": "sales.view_campaign"}

    @action(detail=True, methods=["get"])
    def results(self, request, pk=None):
        return Response(self.get_object().results())


class LeadSerializer(ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True, default="")
    campaign_name = serializers.CharField(source="campaign.name", read_only=True, default="")
    converted_party_name = serializers.CharField(source="converted_party.name", read_only=True, default="")
    score = serializers.SerializerMethodField()
    score_summary = serializers.SerializerMethodField()

    class Meta:
        model = Lead
        fields = ["id", "number", "company_name", "contact_name", "phone", "email", "city", "state", "source",
                  "campaign", "campaign_name", "interest", "owner", "owner_name", "status", "converted_party",
                  "converted_party_name", "converted_on", "lost_reason", "score", "score_summary", "merged_into",
                  "merged_into_label", "standing_merge"]
        read_only_fields = ["number", "status", "converted_party", "converted_on", "lost_reason", "merged_into"]

    merged_into_label = serializers.StringRelatedField(source="merged_into", read_only=True)
    # The merge that closed it, while it stands: what Undo the merge undoes. LeadViewSet's queryset annotates it; a
    # lead read any other way (one just made) reads None, which for a new lead is the truth.
    standing_merge = serializers.IntegerField(source="standing_merge_id", read_only=True, default=None)

    def get_score(self, lead):
        return lead.score()

    def get_score_summary(self, lead):
        return lead.score_summary()


class LeadViewSet(OwnedMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    # The calls and visits made, counted once for the page: the score reads it.
    # And the merge that closed it, while it stands (L13): asked in the same query, not once a lead.
    queryset = Lead.objects.select_related("owner", "campaign", "converted_party", "merged_into").annotate(
        done_count=Count("activities", filter=contacts_made("activities__")),
        standing_merge_id=Subquery(LeadMerge.objects.filter(merged=OuterRef("pk"), undone_on__isnull=True)
                                   .values("pk")[:1]))
    serializer_class = LeadSerializer
    unowned_too = True
    filter_fields = ["status", "owner", "campaign", "source"]
    search_fields = ["number", "company_name", "contact_name", "phone", "email", "city"]
    ordering_fields = ["created_at", "company_name"]
    action_permission_map = {"convert": "sales.add_opportunity", "lose": "sales.change_lead", "send": "sales.change_lead",
                             "take": "sales.change_lead", "work": "sales.change_lead"}

    @action(detail=True, methods=["post"])
    def convert(self, request, pk=None):
        """{code, name?}: the customer and its first opportunity."""
        takes_only(request.data, "code", "name", "on_date")
        if not request.user.has_perm("core.add_party"):
            raise PermissionDenied("Converting a lead makes a customer, which you may not.")
        lead = self.get_object()
        party, opportunity = lead.convert(request.user, request.data.get("code"), request.data.get("name"),
                                  request.data.get("on_date"))
        return Response({"party": party.pk, "party_code": party.code, "opportunity": opportunity.pk,
                         "opportunity_number": opportunity.number, "lead": self.get_serializer(lead).data})

    @action(detail=True, methods=["post"])
    def work(self, request, pk=None):
        """New to being worked (O571)."""
        takes_only(request.data)
        lead = self.get_object()
        lead.work()
        return Response(self.get_serializer(lead).data)

    @action(detail=True, methods=["post"])
    def lose(self, request, pk=None):
        takes_only(request.data, "reason")
        lead = self.get_object()
        lead.lose(request.data.get("reason", ""))
        return Response(self.get_serializer(lead).data)

    # ?min_score=60: the warm ones. Read from each lead's facts, so it is
    # filtered here rather than in the database.
    extra_params = ("min_score",)

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        floor = self.request.query_params.get("min_score")
        if floor not in (None, ""):
            try:
                floor = int(floor)
            except ValueError:
                raise DRFValidationError({"min_score": ["A score is a whole number."]})
            queryset = queryset.filter(pk__in=[lead.pk for lead in queryset if lead.score() >= floor])
        return queryset

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        """{subject, body}: a mail to the lead's address, in its history and as an activity done today."""
        takes_only(request.data, "body", "subject")
        lead = self.get_object()
        sent_to = lead.email_them(str(request.data.get("subject", "")), str(request.data.get("body", "")), user=request.user)
        return Response({"sent_to": sent_to})

    @action(detail=True, methods=["post"])
    def take(self, request, pk=None):
        """A lead nobody owns becomes this rep's."""
        lead = self.get_object()
        if lead.owner_id is not None:
            raise DRFValidationError([f"{lead} is {lead.owner.name}'s already."])
        rep = owner_for(request.user, None)
        if rep is None:
            raise DRFValidationError(["You see every lead; a lead is taken by the rep who will carry it, or given an owner."])
        lead.owner = rep
        lead.save(update_fields=["owner", "updated_at"])
        return Response(self.get_serializer(lead).data)


class OpportunitySerializer(ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    owner_name = serializers.CharField(source="owner.name", read_only=True, default="")
    campaign_name = serializers.CharField(source="campaign.name", read_only=True, default="")
    lead_number = serializers.CharField(source="lead.number", read_only=True, default="")
    quotation_number = serializers.CharField(source="quotation.number", read_only=True, default="")
    sales_order_number = serializers.CharField(source="sales_order.number", read_only=True, default="")
    chance = serializers.SerializerMethodField()
    weighted_value = serializers.SerializerMethodField()

    class Meta:
        model = Opportunity
        fields = ["id", "number", "customer", "customer_name", "title", "lead", "lead_number", "campaign",
                  "campaign_name", "owner", "owner_name", "stage", "value", "expected_on", "probability", "chance",
                  "weighted_value", "quotation", "quotation_number", "sales_order", "sales_order_number",
                  "lost_reason", "closed_on", "reopened_on", "reopened_reason"]
        read_only_fields = ["number", "lead", "quotation", "sales_order", "lost_reason", "closed_on", "reopened_on",
                            "reopened_reason"]

    def get_chance(self, obj):
        return obj.chance()

    def get_weighted_value(self, obj):
        return obj.weighted_value()


class OpportunityViewSet(OwnedMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Opportunity.objects.select_related("customer", "owner", "campaign", "lead", "quotation", "sales_order")
    serializer_class = OpportunitySerializer
    filter_fields = ["stage", "customer", "owner", "campaign"]
    search_fields = ["number", "title", "customer__name"]
    date_field = "expected_on"
    ordering_fields = ["expected_on", "value", "created_at"]
    action_permission_map = {"quote": "sales.add_quotation", "win": "sales.change_opportunity",
                             "lose": "sales.change_opportunity", "reopen": "sales.change_opportunity",
                             "pipeline": "sales.view_opportunity"}

    def _check_customer(self, serializer):
        customer = serializer.validated_data.get("customer")
        if customer is not None and not scoped(Party.objects.filter(pk=customer.pk), self.request.user).exists():
            raise DRFValidationError({"customer": ["Not a customer you carry."]})

    def perform_create(self, serializer):
        self._check_customer(serializer)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self._check_customer(serializer)
        super().perform_update(serializer)

    @action(detail=True, methods=["post"])
    def quote(self, request, pk=None):
        takes_only(request.data, "quotation_date", "valid_until")
        opportunity = self.get_object()
        quotation = opportunity.quote(request.data.get("quotation_date"), request.data.get("valid_until"))
        return Response({"quotation": quotation.pk, "quotation_number": quotation.number,
                         "opportunity": self.get_serializer(opportunity).data}, status=201)

    @action(detail=True, methods=["post"])
    def win(self, request, pk=None):
        from .models import SalesOrder

        takes_only(request.data, "on_date", "sales_order")
        opportunity = self.get_object()
        given = request.data.get("sales_order")
        order = record_or_404(SalesOrder, given, "sales_order", optional=True)
        opportunity.win(order, request.data.get("on_date"))
        return Response(self.get_serializer(opportunity).data)

    @action(detail=True, methods=["post"])
    def lose(self, request, pk=None):
        takes_only(request.data, "on_date", "reason")
        opportunity = self.get_object()
        opportunity.lose(request.data.get("reason", ""), request.data.get("on_date"))
        return Response(self.get_serializer(opportunity).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """Lost or won, and open again (O722): {reason, on_date}. A win stands while its order does."""
        takes_only(request.data, "on_date", "reason")
        opportunity = self.get_object()
        opportunity.reopen(request.data.get("reason", ""), request.data.get("on_date"))
        return Response(self.get_serializer(opportunity).data)

    @action(detail=False, methods=["get"])
    def board(self, request):
        """The open opportunities as columns by stage, each card what a rep needs to pick the next call."""
        from .crm import OPEN_STAGES, Stage

        columns = {stage: [] for stage in OPEN_STAGES}
        rows = self.filter_queryset(self.get_queryset()).filter(stage__in=OPEN_STAGES).select_related(
            "customer", "owner").order_by("expected_on", "id")
        for row in rows:
            columns[Stage(row.stage)].append({
                "id": row.pk, "number": row.number, "customer": row.customer.name, "title": row.title,
                "value": row.value, "chance": row.chance(), "weighted": row.weighted_value(),
                "expected_on": row.expected_on, "owner": row.owner.name if row.owner_id else "",
                "quotation": row.quotation_id,
            })
        return Response([{"stage": stage.value, "label": stage.label, "cards": cards} for stage, cards in columns.items()])

    @action(detail=False, methods=["get"])
    def pipeline(self, request):
        return Response(pipeline(request.user))


class ActivitySerializer(ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True, default="")
    about = serializers.SerializerMethodField()

    class Meta:
        model = Activity
        fields = ["id", "kind", "lead", "opportunity", "party", "about", "owner", "owner_name", "summary", "notes",
                  "due_on", "done_on", "plan", "plan_name"]
        read_only_fields = ["done_on", "plan"]

    plan_name = serializers.CharField(source="plan.name", read_only=True, default="")

    def get_about(self, obj):
        return str(obj.subject())


class ActivityViewSet(OwnedMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Activity.objects.select_related("lead", "opportunity", "party", "owner")
    serializer_class = ActivitySerializer
    filter_fields = ["kind", "lead", "opportunity", "party", "owner", "done_on__isnull", "plan", "plan__isnull"]
    search_fields = ["summary", "notes"]
    date_field = "due_on"
    ordering_fields = ["due_on", "created_at"]
    action_permission_map = {"done": "sales.change_activity", "due": "sales.view_activity"}

    def _check_subject(self, serializer):
        """
        What it is about is something the login may read: a rep logged calls
        on another rep's lead (raising its score) and on their customer,
        and read back its name.
        """
        user, data, current = self.request.user, serializer.validated_data, serializer.instance
        lead = data.get("lead", getattr(current, "lead", None))
        if lead is not None and not for_rep(Lead.objects.filter(pk=lead.pk), user, unowned_too=True).exists():
            raise DRFValidationError({"lead": ["Not a lead of yours."]})
        opportunity = data.get("opportunity", getattr(current, "opportunity", None))
        if opportunity is not None and not for_rep(Opportunity.objects.filter(pk=opportunity.pk), user).exists():
            raise DRFValidationError({"opportunity": ["Not an opportunity of yours."]})
        party = data.get("party", getattr(current, "party", None))
        if party is not None and not scoped(Party.objects.filter(pk=party.pk), user).exists():
            raise DRFValidationError({"party": ["Not a customer you carry."]})

    def perform_create(self, serializer):
        self._check_subject(serializer)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self._check_subject(serializer)
        super().perform_update(serializer)

    @action(detail=True, methods=["post"])
    def done(self, request, pk=None):
        takes_only(request.data, "on_date")
        activity = self.get_object()
        activity.done(request.data.get("on_date"))
        return Response(self.get_serializer(activity).data)

    @action(detail=False, methods=["get"])
    def due(self, request):
        """How many of the login's follow-ups have fallen due."""
        return Response({"due": follow_ups_due(request.user)})
