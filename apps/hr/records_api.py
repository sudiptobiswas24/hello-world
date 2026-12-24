"""A person's papers, their training, and the accident reports and register over the API."""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.api import ModelSerializer, takes_only
from apps.core.permissions import RequiredPermission
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import to_date

from .payroll_views import _run
from .people_records import Accident, EmployeeDocument, TrainingRecord, accident_register, papers_due


class EmployeeDocumentSerializer(ModelSerializer):
    employee_number = serializers.CharField(source="employee.employee_number", read_only=True)
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)
    state = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeDocument
        fields = ["id", "employee", "employee_number", "employee_name", "kind", "number", "issued_by", "issued_on",
                  "expires_on", "remind_days", "renewed_by", "note", "state"]

    def get_state(self, obj):
        return obj.status()


class EmployeeDocumentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Renewed, not edited forward: renew makes the new paper; delete takes one entered in error off."""

    queryset = EmployeeDocument.objects.select_related("employee__party")
    serializer_class = EmployeeDocumentSerializer
    filter_fields = ["employee", "kind"]
    search_fields = ["employee__employee_number", "employee__party__name", "number", "note"]
    date_field = "expires_on"
    action_permission_map = {"renew": "hr.add_employeedocument", "due": "hr.view_employeedocument"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)

    @action(detail=True, methods=["post"])
    def renew(self, request, pk=None):
        takes_only(request.data, "issued_on", "expires_on", "number", "issued_by", "note")
        paper = self.get_object()
        data = request.data
        renewal = _run(paper.renew, data.get("issued_on"), data.get("expires_on"), data.get("number", ""),
                       data.get("issued_by", ""), data.get("note", ""))
        return Response(self.get_serializer(renewal).data, status=201)

    @action(detail=False, methods=["get"])
    def due(self, request):
        """Papers and courses lapsing or lapsed, of people in service (the morning check's list)."""
        day = to_date(request.query_params.get("as_of")) or None
        from django.utils import timezone

        rows = []
        for kind, record in papers_due(day or timezone.localdate()):
            person = record.employee
            if kind == "document":
                rows.append({"id": f"document-{record.pk}", "kind": record.get_kind_display(),
                             "employee_number": person.employee_number, "employee_name": person.party.name,
                             "what": record.number, "lapses": record.expires_on, "record": record.pk,
                             "href": f"/payroll/employee-documents/{record.pk}"})
            else:
                rows.append({"id": f"training-{record.pk}", "kind": f"Training: {record.get_kind_display()}",
                             "employee_number": person.employee_number, "employee_name": person.party.name,
                             "what": record.course, "lapses": record.valid_until, "record": record.pk,
                             "href": f"/payroll/training/{record.pk}"})
        return Response(rows)


class TrainingRecordSerializer(ModelSerializer):
    employee_number = serializers.CharField(source="employee.employee_number", read_only=True)
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)

    class Meta:
        model = TrainingRecord
        fields = ["id", "employee", "employee_number", "employee_name", "kind", "course", "trained_on", "hours",
                  "trainer", "valid_until", "note"]


class TrainingRecordViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = TrainingRecord.objects.select_related("employee__party")
    serializer_class = TrainingRecordSerializer
    filter_fields = ["employee", "kind"]
    search_fields = ["employee__employee_number", "employee__party__name", "course", "trainer"]
    date_field = "trained_on"

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)


class AccidentSerializer(ModelSerializer):
    who = serializers.CharField(read_only=True)
    days_lost = serializers.IntegerField(read_only=True)

    class Meta:
        model = Accident
        fields = ["id", "employee", "injured_name", "who", "occurred_on", "occurred_time", "place", "cause", "injury", "fatal",
                  "dangerous_occurrence", "stopped_work_on", "stopped_work_time", "first_aid", "witnesses", "status", "report_due_at",
                  "report_within_hours", "reported_on", "reported_to", "returned_on", "days_lost", "void_reason"]


class AccidentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Drafted, reported (Form 18), the return to work entered, voided with a reason."""

    queryset = Accident.objects.select_related("employee__party")
    serializer_class = AccidentSerializer
    filter_fields = ["employee", "status", "fatal"]
    search_fields = ["injured_name", "employee__party__name", "place", "cause"]
    date_field = "occurred_on"
    action_permission_map = {"report": "hr.report_accident", "returned": "hr.change_accident",
                             "void": "hr.void_accident", "form18": "hr.view_accident"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)

    def _answer(self, accident):
        return Response(self.get_serializer(Accident.objects.get(pk=accident.pk)).data)

    @action(detail=True, methods=["post"])
    def report(self, request, pk=None):
        takes_only(request.data, "reported_on", "reported_to")
        accident = self.get_object()
        _run(accident.report, request.data.get("reported_on"), request.data.get("reported_to", ""))
        return self._answer(accident)

    @action(detail=True, methods=["post"])
    def returned(self, request, pk=None):
        takes_only(request.data, "returned_on")
        accident = self.get_object()
        _run(accident.returned, request.data.get("returned_on"))
        return self._answer(accident)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "reason")
        accident = self.get_object()
        _run(accident.void, request.data.get("reason", ""))
        return self._answer(accident)

    @action(detail=True, methods=["get"])
    def form18(self, request, pk=None):
        return Response(self.get_object().form_18())


class AccidentRegisterView(viewsets.ViewSet):
    """GET ?start=&end=: the register of accidents and dangerous occurrences, read off the reports."""

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_accident"

    def list(self, request):
        start, end = to_date(request.query_params.get("start")), to_date(request.query_params.get("end"))
        if start is None or end is None or end < start:
            raise DRFValidationError({"start": ["Give the span: start and end."]})
        return Response(accident_register(start, end))
