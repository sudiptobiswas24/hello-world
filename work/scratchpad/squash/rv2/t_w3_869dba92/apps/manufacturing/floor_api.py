"""The API for the shop floor's records (L11): the equipment register, the faults the floor reports, photo checks."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from django.utils.dateparse import parse_date

from apps.core.api import ModelSerializer, number, record_or_404, takes_only, whole_number
from apps.core.audit import AuditableViewSetMixin

from .equipment import ENDING_WITHIN_DAYS, Equipment, warranties_ending
from .maintenance_requests import MaintenanceRequest
from .photo_checks import PhotoCheck


def _run(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)


class EquipmentSerializer(ModelSerializer):
    machine_code = serializers.CharField(source="machine.code", read_only=True, default="")
    vendor_name = serializers.CharField(source="vendor.name", read_only=True, default="")
    stands_in = serializers.SerializerMethodField()
    warranty = serializers.SerializerMethodField()
    warranty_label = serializers.SerializerMethodField()
    warranty_days_left = serializers.SerializerMethodField()
    warranty_said = serializers.SerializerMethodField()

    class Meta:
        model = Equipment
        fields = ["id", "code", "name", "machine", "work_centre", "maker", "model_number", "serial_number", "vendor",
                  "bought_on", "installed_on", "warranty_until", "warranty_terms", "is_active", "notes",
                  "machine_code", "vendor_name", "stands_in", "warranty", "warranty_label", "warranty_days_left",
                  "warranty_said"]

    def get_stands_in(self, row) -> str:
        where = row.stands_in()
        return where.code if where else ""

    def get_warranty(self, row) -> str:
        return row.warranty_on()[0].value

    def get_warranty_label(self, row) -> str:
        return row.warranty_on()[0].label

    def get_warranty_days_left(self, row) -> int | None:
        return row.warranty_on()[1]

    def get_warranty_said(self, row) -> str:
        return row.warranty_said()


class EquipmentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    The register: kept by Maintenance, read by the floor. Delete is refused while papers are kept with it
    (Equipment.delete); retire it instead.
    """

    queryset = Equipment.objects.select_related("machine__work_centre", "work_centre", "vendor")
    serializer_class = EquipmentSerializer
    filter_fields = ["machine", "work_centre", "vendor", "is_active"]
    search_fields = ["code", "name", "maker", "model_number", "serial_number", "machine__code", "vendor__name"]
    date_field = "warranty_until"
    ordering_fields = ["code", "warranty_until", "bought_on"]

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)

    @action(detail=False, methods=["get"], url_path="warranties-ending")
    def warranties_ending(self, request):
        """?within=30: active equipment whose warranty ends within so many days of today, soonest first."""
        within = whole_number(request.query_params, "within", default=ENDING_WITHIN_DAYS, least=1)
        return Response(self.get_serializer(warranties_ending(within=within), many=True).data)


def warranty_of(machine):
    """What the register says of a machine's warranty, for whoever decides the repair; "" where it is not listed."""
    equipment = getattr(machine, "equipment", None) if machine is not None else None
    return equipment.warranty_said() if equipment is not None else ""


class MaintenanceRequestSerializer(ModelSerializer):
    machine_code = serializers.CharField(source="machine.code", read_only=True)
    station_code = serializers.CharField(source="station.code", read_only=True, default="")
    raised_by_name = serializers.SerializerMethodField()
    state = serializers.SerializerMethodField()
    state_label = serializers.SerializerMethodField()
    job_due_on = serializers.DateField(source="job.due_on", read_only=True, default=None)
    job_done_on = serializers.DateField(source="job.done_on", read_only=True, default=None)
    warranty = serializers.SerializerMethodField()

    class Meta:
        model = MaintenanceRequest
        fields = ["id", "machine", "station", "raised_by", "raised_at", "fault", "machine_stopped", "job",
                  "declined_at", "declined_reason", "withdrawn_at", "withdrawn_reason", "machine_code",
                  "station_code", "raised_by_name", "state", "state_label", "job_due_on", "job_done_on", "warranty"]

    def get_raised_by_name(self, row) -> str:
        return f"{row.raised_by.employee_number} · {row.raised_by.party.name}"

    def get_state(self, row) -> str:
        return row.state().value

    def get_state_label(self, row) -> str:
        return row.state().label

    def get_warranty(self, row) -> str:
        return warranty_of(row.machine)


class MaintenanceRequestViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    Faults the floor reported (maintenance_requests.py): raised at a station by PIN, or in the office on an
    operator's behalf; taken up as a job or declined by whoever raises jobs; withdrawn by whoever may correct one.
    Never edited or deleted.
    """

    queryset = MaintenanceRequest.objects.select_related(
        "machine__equipment__vendor", "station", "raised_by__party", "job")
    serializer_class = MaintenanceRequestSerializer
    filter_fields = ["machine", "station", "raised_by", "machine_stopped", "job", "withdrawn_at__isnull",
                     "declined_at__isnull", "job__isnull"]
    search_fields = ["fault", "machine__code", "raised_by__employee_number"]
    date_field = "raised_at"
    ordering_fields = ["raised_at"]
    http_method_names = ["get", "post", "head", "options"]
    action_permission_map = {"take_up": "manufacturing.add_maintenancejob",
                             "decline": "manufacturing.add_maintenancejob",
                             "undo_decline": "manufacturing.add_maintenancejob",
                             "withdraw": "manufacturing.change_maintenancerequest"}

    @action(detail=True, methods=["post"], url_path="take-up")
    def take_up(self, request, pk=None):
        """{due_on, planned_minutes, technician}: a job on its machine, with its words as the fault."""
        from apps.hr.models import Employee

        takes_only(request.data, "due_on", "planned_minutes", "technician")
        row = self.get_object()
        due_on = parse_date(str(request.data.get("due_on") or ""))
        if due_on is None:
            raise DRFValidationError({"due_on": ["A date, YYYY-MM-DD."]})
        minutes = number(request.data, "planned_minutes", 2, digits=10)
        technician = record_or_404(Employee, request.data.get("technician"), "technician", optional=True)
        _run(row.take_up, due_on, minutes, technician=technician, by=request.user)
        return Response(self.get_serializer(row).data, status=201)

    @action(detail=True, methods=["post"])
    def decline(self, request, pk=None):
        takes_only(request.data, "reason")
        row = self.get_object()
        _run(row.decline, str(request.data.get("reason") or ""), by=request.user)
        return Response(self.get_serializer(row).data)

    @action(detail=True, methods=["post"], url_path="undo-decline")
    def undo_decline(self, request, pk=None):
        takes_only(request.data)
        row = self.get_object()
        _run(row.undo_decline, by=request.user)
        return Response(self.get_serializer(row).data)

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        takes_only(request.data, "reason")
        row = self.get_object()
        _run(row.withdraw, str(request.data.get("reason") or ""), by=request.user)
        return Response(self.get_serializer(row).data)


class PhotoCheckSerializer(ModelSerializer):
    run = serializers.CharField(source="operation.work_order.number", read_only=True)
    work_order = serializers.IntegerField(source="operation.work_order_id", read_only=True)
    step = serializers.SerializerMethodField()
    taken_by_name = serializers.SerializerMethodField()
    station_code = serializers.CharField(source="station.code", read_only=True, default="")
    machine_code = serializers.CharField(source="machine.code", read_only=True, default="")
    state = serializers.SerializerMethodField()

    class Meta:
        model = PhotoCheck
        fields = ["id", "operation", "check_name", "taken_by", "taken_at", "station", "machine", "voided_at",
                  "void_reason", "voided_by", "run", "work_order", "step", "taken_by_name", "station_code",
                  "machine_code", "state"]
        read_only_fields = fields

    def get_step(self, row):
        return f"{row.operation.sequence} {row.operation.name}"

    def get_taken_by_name(self, row):
        return f"{row.taken_by.employee_number} · {row.taken_by.party.name}"

    def get_state(self, row):
        return row.state()


class PhotoCheckViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """
    The photos taken at the stations (photo_checks.py), read in the office, each one's image, and the checks a run
    asks with what is taken; voided by whoever may correct one, saying why, while the run is open. Taken at a
    station, by PIN; or in the office (take), by whoever may add one, naming who took it (O818, O819). The office way
    exists for a run its station cannot serve, but it asks the right, not the reason: any released run may use it.
    """

    queryset = PhotoCheck.objects.select_related(
        "operation__work_order", "taken_by__party", "station", "machine")
    serializer_class = PhotoCheckSerializer
    filter_fields = ["operation", "operation__work_order", "taken_by", "machine", "voided_at__isnull"]
    search_fields = ["check_name", "operation__work_order__number", "taken_by__employee_number"]
    date_field = "taken_at"
    ordering_fields = ["taken_at"]
    action_permission_map = {"void": "manufacturing.change_photocheck", "take": "manufacturing.add_photocheck"}

    @action(detail=False, methods=["post"])
    def take(self, request):
        """
        One check's photo taken in the office, sent as a form: the step, which check, who took it, the photo, and the
        machine it shows where one is named (O818, O819). The station is where a check is meant to be taken, but a
        run whose station cannot serve it (two runs on one bank with no loom named, so no station can tell which
        run a photo is for; a machine moved or taken off its station after release) would otherwise owe a photo
        nobody could take, and could never be closed. Asked the same as a station's: the run released, the check one
        the step asks and not already standing, the person employed that day, the file a photograph.
        """
        from apps.hr.models import Employee

        from .machines import Machine
        from .orders import WorkOrderOperation
        from .photo_checks import take_photo

        takes_only(request.data, "operation", "check", "taken_by", "photo", "machine")
        operation = record_or_404(WorkOrderOperation, request.data.get("operation"), "operation")
        taken_by = record_or_404(Employee, request.data.get("taken_by"), "taken_by")
        machine = record_or_404(Machine, request.data.get("machine"), "machine", optional=True)
        photo = _run(take_photo, operation, request.data.get("check", ""), request.FILES.get("photo"), taken_by,
                     machine=machine, by=request.user)
        return Response(self.get_serializer(photo).data, status=201)

    @action(detail=True, methods=["get"])
    def photo(self, request, pk=None):
        """The image itself, shown in the page rather than downloaded."""
        from django.http import FileResponse
        from rest_framework.exceptions import NotFound

        row = self.get_object()
        try:
            handle = row.photo.open("rb")
        except FileNotFoundError:
            raise NotFound(f"The photo of {row} is no longer on the server's disk.")
        kind = "image/png" if row.photo.name.lower().endswith(".png") else "image/jpeg"
        return FileResponse(handle, content_type=kind)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "reason")
        row = self.get_object()
        _run(row.void, str(request.data.get("reason") or ""), by=request.user)
        return Response(self.get_serializer(row).data)

    @action(detail=False, methods=["get"])
    def due(self, request):
        """?work_order=: every check its steps ask, in step order, with the standing photo or none."""
        from .orders import WorkOrder
        from .photo_checks import checks_of

        run = record_or_404(WorkOrder, request.query_params.get("work_order"), "work_order")
        return Response([{
            "operation": operation.pk, "step": f"{operation.sequence} {operation.name}", "check": check,
            "photo": photo.pk if photo else None, "taken_at": photo.taken_at if photo else None,
            "taken_by_name": f"{photo.taken_by.employee_number} · {photo.taken_by.party.name}" if photo else "",
            "state": "taken" if photo else "due",
        } for operation, check, photo in checks_of(run)])
