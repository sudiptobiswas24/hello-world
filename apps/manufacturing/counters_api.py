"""The API for machine counters (L25; counters.py says the rules)."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.core.api import ModelSerializer, Serializer, takes_only
from apps.core.audit import AuditableViewSetMixin

from .counters import CounterReading, counted_for, last_readings, post_reading, reset


def _run(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)


class CounterReadingSerializer(ModelSerializer):
    machine_code = serializers.CharField(source="machine.code", read_only=True)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    work_order_number = serializers.CharField(source="work_order.number", read_only=True, default="")

    class Meta:
        model = CounterReading
        fields = ["id", "machine", "kind", "value", "read_at", "taken_at", "key", "is_reset", "reason", "previous",
                  "moved", "work_order", "running", "picks_per_inch", "grams_per_metre", "metres", "kg", "no_run",
                  "voided_at", "voided_reason", "machine_code", "kind_label", "work_order_number"]
        read_only_fields = ["read_at"]


class PostedReadingSerializer(Serializer):
    """
    What a counter bridge posts: the machine by the code painted on it, as the bridge's config names it. post_reading
    words every refusal (no machine, not a number, backwards), so nothing here is required of its own.
    """

    machine = serializers.CharField(default="", allow_blank=True)
    kind = serializers.CharField(default="", allow_blank=True)
    value = serializers.CharField(default="", allow_blank=True)
    key = serializers.CharField(default=None, allow_null=True, allow_blank=True)
    # When the counter showed it, by the bridge's clock (O813): a reading held through an outage is read for then.
    taken_at = serializers.CharField(default=None, allow_null=True, allow_blank=True)

    def create(self, validated_data):
        # Within the history mixin's transaction, stamped with the bridge's login (perform_create passes it).
        return post_reading(validated_data["machine"], validated_data["kind"], validated_data["value"],
                            key=validated_data["key"], by=validated_data.get("created_by"),
                            taken_at=validated_data["taken_at"])

    def to_representation(self, instance):
        return CounterReadingSerializer(instance, context=self.context).data


class CanPostCounterReadings(BasePermission):
    """
    The counter's bridge, and only it. A login that may correct counters (reset, void) is refused even when it
    holds add_counterreading: a reading it typed would be output nobody's machine counted.
    """

    message = ("Counter readings are posted by the machine's counter bridge with its own key. A counter that was "
               "reset or replaced is recorded as a reset.")

    def has_permission(self, request, view):
        user = request.user
        return user.has_perm("manufacturing.add_counterreading") and not user.has_perm(
            "manufacturing.change_counterreading")


class CounterReadingViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    POST {"machine", "kind", "value", "key"}: what a machine's counter reads, from its bridge. Read by whoever may
    see the floor's counters; reset and void are a supervisor's.
    """

    queryset = CounterReading.objects.select_related("machine", "work_order")
    serializer_class = CounterReadingSerializer
    filter_fields = ["machine", "kind", "work_order", "is_reset", "voided_at__isnull"]
    search_fields = ["machine__code", "work_order__number"]
    date_field = "read_at"
    ordering_fields = ["read_at"]
    http_method_names = ["get", "post", "head", "options"]
    action_permission_map = {"reset": "manufacturing.change_counterreading",
                             "void": "manufacturing.change_counterreading"}

    def get_permissions(self):
        if self.action == "create":
            return [IsAuthenticated(), CanPostCounterReadings()]
        return super().get_permissions()

    def get_serializer_class(self):
        return PostedReadingSerializer if self.action == "create" else CounterReadingSerializer

    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        # A key posted before is answered as the first time, with the first reading: nothing new was made.
        if getattr(self, "_kept_again", False):
            response.status_code = 200
        return response

    def perform_create(self, serializer, **extra):
        super().perform_create(serializer, **extra)
        self._kept_again = getattr(serializer.instance, "kept_again", False)

    @action(detail=False, methods=["post"])
    def reset(self, request):
        """{"machine": id, "kind", "value", "reason"}: the counter was reset or replaced and now reads `value`."""
        from .machines import Machine

        takes_only(request.data, "machine", "kind", "value", "reason")
        machine = Machine.objects.filter(pk=request.data.get("machine") or None).first()
        if machine is None:
            raise DRFValidationError({"machine": ["Say which machine."]})
        reading = _run(reset, machine, request.data.get("kind"), request.data.get("value"),
                       request.data.get("reason"), by=request.user)
        return Response(self.get_serializer(reading).data, status=201)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "reason")
        reading = self.get_object()
        _run(reading.void, str(request.data.get("reason", "")), by=request.user)
        return Response(self.get_serializer(reading).data)

    @action(detail=False, methods=["get"])
    def latest(self, request):
        """The last standing reading of every counter."""
        return Response(self.get_serializer(last_readings(), many=True).data)

    @action(detail=False, methods=["get"])
    def counted(self, request):
        """?work_order=id: what the counters say the run made, beside what was weighed and booked."""
        from .orders import WorkOrder

        run = WorkOrder.objects.filter(pk=request.query_params.get("work_order") or None).first()
        if run is None:
            raise DRFValidationError({"work_order": ["Say which run."]})
        return Response(counted_for(run))
