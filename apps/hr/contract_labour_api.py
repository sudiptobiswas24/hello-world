"""The contract labour registers through the API, kept by HR."""

from rest_framework import serializers, viewsets

from apps.core.api import ModelSerializer

from apps.core.audit import AuditableViewSetMixin

from .contract_labour import ContractWorker, LabourContractor


class LabourContractorSerializer(ModelSerializer):
    party_name = serializers.CharField(source="party.name", read_only=True)

    class Meta:
        model = LabourContractor
        fields = ["id", "party", "party_name", "licence_number", "licence_valid_to", "work_nature", "max_workers",
                  "is_active"]


class LabourContractorViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = LabourContractor.objects.select_related("party")
    serializer_class = LabourContractorSerializer
    filter_fields = ["is_active"]
    search_fields = ["party__name", "licence_number", "work_nature"]
    # A register is kept, not deleted.
    http_method_names = ["get", "post", "patch", "put", "head", "options"]


class ContractWorkerSerializer(ModelSerializer):
    class Meta:
        model = ContractWorker
        fields = ["id", "contractor", "name", "gender", "designation", "daily_wage", "joined_on", "left_on",
                  "work_state", "scheduled_employment", "wage_zone", "skill"]


class ContractWorkerViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ContractWorker.objects.select_related("contractor__party")
    serializer_class = ContractWorkerSerializer
    filter_fields = ["contractor", "left_on__isnull"]
    search_fields = ["name", "designation"]
    date_field = "joined_on"
    http_method_names = ["get", "post", "patch", "put", "head", "options"]
    # ?below_minimum=true: those working today whose daily wage a minimum wage revision has left short (L33).
    extra_params = ("below_minimum",)

    def filter_queryset(self, queryset):
        from django.utils import timezone

        from apps.core.api import flag

        from .minimum_wages import contract_wages_below

        queryset = super().filter_queryset(queryset)
        if flag(self.request.query_params, "below_minimum", False):
            queryset = queryset.filter(pk__in=[worker.pk for worker, _ in contract_wages_below(timezone.localdate())])
        return queryset
