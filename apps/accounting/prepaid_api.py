"""Prepaid expenses and deferred income released monthly, over the API (accounting.prepaid)."""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import ModelSerializer, takes_only
from apps.core.audit import AuditableViewSetMixin

from .prepaid import PrepaidRelease, PrepaidSchedule


class PrepaidReleaseSerializer(ModelSerializer):
    class Meta:
        model = PrepaidRelease
        fields = ["id", "month_end", "amount", "entry", "voided_entry"]
        read_only_fields = fields


class PrepaidScheduleSerializer(ModelSerializer):
    releases = PrepaidReleaseSerializer(many=True, read_only=True)
    released = serializers.SerializerMethodField()
    held_in_name = serializers.CharField(source="held_in.__str__", read_only=True)
    release_account_name = serializers.CharField(source="release_account.__str__", read_only=True)

    class Meta:
        model = PrepaidSchedule
        fields = ["id", "code", "description", "kind", "held_in", "held_in_name", "release_account", "release_account_name",
                  "cost_centre", "amount", "first_month", "months", "status", "started_at", "voided_on",
                  "void_memo", "released", "releases"]
        read_only_fields = ["status", "started_at", "voided_on", "void_memo"]

    def get_released(self, schedule):
        """Released and standing, read from the releases."""
        return schedule.released()


class PrepaidScheduleViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    Prepaid and deferred schedules. Drawn as a draft; `start/` writes the monthly plan and posts the months already
    past; `void/` {"date", "memo"} takes back every release posted and makes none of the rest.
    """

    search_fields = ["code", "description"]
    filter_fields = ["kind", "status", "held_in", "release_account"]
    date_field = "first_month"
    ordering_fields = ["first_month", "code"]
    queryset = PrepaidSchedule.objects.select_related("held_in", "release_account").prefetch_related("releases")
    serializer_class = PrepaidScheduleSerializer
    action_permission_map = {
        "start": "accounting.post_journalentry",
        "void": "accounting.post_journalentry",
    }

    def answer(self, schedule):
        return Response(self.get_serializer(self.get_queryset().get(pk=schedule.pk)).data)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        takes_only(request.data)
        schedule = self.get_object()
        schedule.start()
        return self.answer(schedule)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "date", "memo")
        schedule = self.get_object()
        schedule.void(on_date=request.data.get("date") or None, memo=str(request.data.get("memo") or ""))
        return self.answer(schedule)
