from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api import takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.inventory.models import Lot

from .models import (
    Characteristic,
    Inspection,
    InspectionPlan,
    PlanLine,
    Reading,
)
from .calibration import Calibration, Instrument, due
from .certificates import SupplierCertificate, SupplierCertificateLine
from .release import latest_inspection, release_status
from .serializers import (
    CalibrationSerializer,
    InstrumentSerializer,
    CharacteristicSerializer,
    InspectionPlanSerializer,
    InspectionSerializer,
    PlanLineSerializer,
    ReadingSerializer,
    SupplierCertificateLineSerializer,
    SupplierCertificateSerializer,
)


def _run(callable_, *args, **kwargs):
    """Let a model's refusal reach the caller as the sentence it wrote."""
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.messages)


class CharacteristicViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Characteristic.objects.select_related("uom")
    serializer_class = CharacteristicSerializer
    filter_fields = ["is_active", "kind"]
    search_fields = ["code", "name"]
    ordering_fields = ["code"]


class InspectionPlanViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = InspectionPlan.objects.select_related("item").prefetch_related("lines__characteristic",
        "lines"
    )
    serializer_class = InspectionPlanSerializer
    filter_fields = ["is_active", "item", "is_mandatory"]
    search_fields = ["name", "item__sku", "item__name"]
    ordering_fields = ["name"]


class PlanLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = PlanLine.objects.select_related("plan", "characteristic")
    serializer_class = PlanLineSerializer
    filter_fields = ["plan"]


class InspectionViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Inspection.objects.select_related(
        "lot", "lot__item", "plan", "inspected_by", "decided_by"
    ).prefetch_related("readings__plan_line__characteristic")
    serializer_class = InspectionSerializer
    filter_fields = ["posted", "result", "lot", "plan", "disposition"]
    search_fields = ["number", "lot__code", "lot__item__sku", "lot__item__name"]
    date_field = "inspected_on"
    ordering_fields = ["inspected_on", "number"]
    def get_queryset(self):
        found = super().get_queryset()
        # "Awaiting" asked of the list is what still waits: a voided one keeps
        # the disposition it was posted with, and waits for nobody (review V01).
        if self.request.query_params.get("disposition") == "awaiting":
            found = found.filter(posted=True, voided_at__isnull=True)
        return found

    action_permission_map = {
        "post": "quality.change_inspection",
        # Voiding one that waits for the Quality Manager, or that they decided,
        # also needs quality.decide_inspection: Inspection.void asks it.
        "void": "quality.change_inspection",
        # The Quality Manager's: an Inspector who may post and void may not decide.
        "decide": "quality.decide_inspection",
        "awaiting": "quality.decide_inspection",
    }

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        inspection = self.get_object()
        # The login posting a concession is who took the batch (decided_by), not a name typed in.
        _run(inspection.post, by=request.user)
        data = self.get_serializer(inspection).data
        telling = getattr(inspection, "telling", None)
        if telling is not None:
            # The stronger warning, in the answer the inspector reads: held,
            # until whom, who was told, and every mail that did not go.
            data["warning"] = telling.warning
            data["told"] = {"to_decide": telling.deciders.told, "for_information": telling.informed.told}
            data["not_mailed"] = {**telling.deciders.not_mailed, **telling.informed.not_mailed}
            data["not_told"] = {**telling.deciders.not_told, **telling.informed.not_told}
        return Response(data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "reason")
        inspection = self.get_object()
        _run(inspection.void, reason=request.data.get("reason", ""), by=request.user)
        return Response(self.get_serializer(inspection).data)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        """{"disposition": "concession" | "rework" | "reject", "note": "..."}: the first decision stands."""
        takes_only(request.data, "disposition", "note")
        inspection = self.get_object()
        _run(inspection.decide, request.user, request.data.get("disposition", ""),
             request.data.get("note", ""))
        return Response(self.get_serializer(inspection).data)

    @action(detail=False, methods=["get"])
    def awaiting(self, request):
        """What waits for the Quality Manager, oldest first, each saying whether it is overdue."""
        from django.utils import timezone

        from .models import Disposition

        today = timezone.localdate()
        rows = self.get_queryset().filter(
            posted=True, voided_at__isnull=True, disposition=Disposition.AWAITING,
        ).order_by("posted_at", "pk")
        found = []
        for inspection in rows:
            due = inspection.decision_due_on()
            found.append({
                "id": inspection.pk, "number": inspection.number, "lot_code": inspection.lot.code,
                "item_label": f"{inspection.lot.item.sku} · {inspection.lot.item.name}",
                "inspected_on": inspection.inspected_on,
                "posted_at": inspection.posted_at,
                "failed": ", ".join(str(row["characteristic"]) for row in inspection.failed_lines()),
                "due_on": due, "overdue": today > due, "escalated_on": inspection.escalated_on,
            })
        return Response(found)


class SupplierCertificateViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    A supplier's certificate of analysis for a batch bought in (L28): quality
    records and posts it; purchasing reads it. Posted, it is voided, never edited.
    """

    queryset = SupplierCertificate.objects.select_related(
        "lot", "lot__item", "vendor", "plan").prefetch_related("lines__characteristic")
    serializer_class = SupplierCertificateSerializer
    filter_fields = ["lot", "vendor", "posted", "result"]
    search_fields = ["number", "supplier_number", "lot__code", "vendor__name", "lot__item__sku"]
    date_field = "recorded_on"
    ordering_fields = ["recorded_on", "number"]
    extra_params = ("lots",)
    action_permission_map = {
        "post": "quality.change_suppliercertificate",
        "void": "quality.change_suppliercertificate",
    }

    def get_queryset(self):
        found = super().get_queryset()
        # The batches of one document at once: a goods receipt's panel names its lots.
        lots = self.request.query_params.get("lots")
        if lots:
            found = found.filter(lot__in=[int(pk) for pk in lots.split(",") if pk.strip().isdigit()])
        return found

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        certificate = self.get_object()
        _run(certificate.post, by=request.user)
        return Response(self.get_serializer(certificate).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "date", "reason")
        certificate = self.get_object()
        _run(certificate.void, reason=request.data.get("reason", ""), on_date=request.data.get("date") or None,
             by=request.user)
        return Response(self.get_serializer(certificate).data)


class SupplierCertificateLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = SupplierCertificateLine.objects.select_related("certificate", "characteristic")
    serializer_class = SupplierCertificateLineSerializer
    filter_fields = ["certificate"]


class ReadingViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Reading.objects.select_related("inspection", "plan_line")
    serializer_class = ReadingSerializer
    filter_fields = ["inspection", "plan_line"]


class LotStatusViewSet(viewsets.ViewSet):
    """
    Where a batch stands, and what said so.

    The question a picker asks before putting a roll on a lorry, and the
    one a planner asks before drawing it into a run.
    """

    queryset = Inspection.objects.none()

    def retrieve(self, request, pk=None):
        lot = Lot.objects.filter(pk=pk).select_related("item").first()
        if lot is None:
            raise DRFValidationError([f"No batch with id {pk}."])
        from .release import RELEASING, open_recall, still_held_words

        latest = latest_inspection(lot)
        status = release_status(lot)
        # Held by what is inside it while its own pass stands: the row is the recall that holds it
        # (or none), never the pass beside "held" (review F5).
        if status == "held" and latest is not None and latest.disposition in RELEASING:
            latest = open_recall(lot)
        return Response({
            "lot": lot.code,
            "item": lot.item.sku,
            "status": status,
            "inspection": latest.number if latest else None,
            "inspected_on": latest.inspected_on if latest else None,
            "result": latest.result if latest else None,
            "disposition": latest.disposition if latest else None,
            "held_because": still_held_words(lot),
        })


class InstrumentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Scales and testers. GET due/?within=30: what needs calibrating."""

    queryset = Instrument.objects.prefetch_related("measures")
    serializer_class = InstrumentSerializer
    filter_fields = ["is_active", "is_weighbridge"]
    search_fields = ["code", "name", "serial_number"]
    ordering_fields = ["code"]
    action_permission_map = {"weighbridge": "quality.set_weighbridge"}

    @action(detail=True, methods=["post"])
    def weighbridge(self, request, pk=None):
        """{is_weighbridge: true|false}: whether this scale weighs vehicles at the gate."""
        from apps.core.api import flag

        takes_only(request.data, "is_weighbridge")
        instrument = self.get_object()
        instrument.is_weighbridge = flag(request.data, "is_weighbridge", True)
        instrument.save(update_fields=["is_weighbridge", "updated_at"])
        return Response(self.get_serializer(instrument).data)

    @action(detail=False, methods=["get"])
    def due(self, request):
        try:
            within = int(request.query_params.get("within", 30))
        except ValueError:
            raise DRFValidationError(["within is a number of days."])
        return Response([{
            "instrument": row["instrument"].code, "status": row["status"],
            "due_on": str(row["due_on"]) if row["due_on"] else None,
        } for row in due(within, request.query_params.get("on"))])


class CalibrationViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Drafted, then posted; a posted one is voided, never edited."""

    queryset = Calibration.objects.select_related("instrument")
    serializer_class = CalibrationSerializer
    filter_fields = ["instrument", "posted", "result"]
    search_fields = ["number", "instrument__code", "instrument__name"]
    date_field = "calibrated_on"
    ordering_fields = ["calibrated_on", "number"]
    # Posting decides which inspections are now in doubt; voiding takes that
    # back. The Inspector records one; the manager decides it (as the screen
    # has always shown it).
    action_permission_map = {"post": "quality.change_calibration", "void": "quality.change_calibration"}

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        calibration = self.get_object()
        _run(calibration.post)
        return Response(self.get_serializer(calibration).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "reason")
        calibration = self.get_object()
        _run(calibration.void, request.data.get("reason", ""))
        return Response(self.get_serializer(calibration).data)

    @action(detail=True, methods=["get"])
    def suspects(self, request, pk=None):
        """Inspections nobody can now vouch for, where this found it out of tolerance."""
        calibration = self.get_object()
        return Response([{
            "inspection": inspection.number, "lot": inspection.lot.code,
            "inspected_on": str(inspection.inspected_on),
        } for inspection in calibration.suspect_inspections()])


class ControlChartViewSet(viewsets.ViewSet):
    """GET spc/?item=&characteristic=CODE&start=&end=&baseline_end=: X-bar and R (or
    individuals) for one characteristic of one item, with signals and capability."""

    queryset = Inspection.objects.none()

    def list(self, request):
        from rest_framework.generics import get_object_or_404

        from apps.inventory.models import Item

        from .spc import chart

        params = request.query_params
        item = get_object_or_404(Item, pk=params.get("item"))
        characteristic = get_object_or_404(Characteristic, code=params.get("characteristic"))
        found = _run(chart, item, characteristic, params.get("start"), params.get("end"),
                     params.get("baseline_end"))

        def text(value):
            return None if value is None else format(round(float(value), 4), ".4f")

        capability = found["capability"]
        return Response({
            **found, "centre": text(found["centre"]), "sigma": text(found["sigma"]),
            "subgroup_sizes": {str(k): v for k, v in found["subgroup_sizes"].items()},
            "points": [{
                **point, "inspected_on": str(point["inspected_on"]),
                **{key: text(point.get(key)) for key in (
                    "mean", "range", "ucl", "lcl", "r_ucl", "r_lcl", "moving_range")
                   if key in point},
            } for point in found["points"]],
            "capability": None if capability is None else {
                key: text(value) for key, value in capability.items()},
        })


class SamplingPlanViewSet(viewsets.ViewSet):
    """GET sampling/?lot_size=&level=II&aql=2.5: how many to pull and how many may fail."""

    queryset = Inspection.objects.none()

    def list(self, request):
        from .sampling import sampling_plan

        params = request.query_params
        try:
            lot_size = int(params.get("lot_size", ""))
        except ValueError:
            raise DRFValidationError(["lot_size is a whole number of units."])
        return Response(_run(sampling_plan, lot_size, params.get("level", "II"),
                             params.get("aql", "")))


# -- L29: the BIS licence, its scheme of testing and the ISI marking register ----------------------------------

from django.utils import timezone as _timezone  # noqa: E402
from django.utils.dateparse import parse_date as _parse_date  # noqa: E402

from . import bis as _bis  # noqa: E402
from .serializers import BisLicenceSerializer, BisTestSerializer, IsiMarkingSerializer  # noqa: E402


def _day(request, key, default=None):
    raw = request.query_params.get(key)
    if not raw:
        if default is not None:
            return default
        raise DRFValidationError({key: ["A date, YYYY-MM-DD."]})
    try:
        day = _parse_date(raw)
    except ValueError:
        day = None
    if day is None:
        raise DRFValidationError({key: ["A date, YYYY-MM-DD."]})
    return day


class BisLicenceViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The plant's BIS licences (L29): the products each covers and the days it is valid."""

    queryset = _bis.BisLicence.objects.prefetch_related("items")
    serializer_class = BisLicenceSerializer
    search_fields = ["number", "standard", "product"]
    date_field = "valid_to"
    ordering_fields = ["number", "valid_to"]

    @action(detail=False, methods=["get"])
    def due(self, request):
        """?on=YYYY-MM-DD (today), ?licence=id: each test of the scheme, due, overdue or failed (L29)."""
        day = _day(request, "on", _timezone.localdate())
        licence = None
        if request.query_params.get("licence"):
            licence = self.get_queryset().filter(pk=request.query_params["licence"]).first()
            if licence is None:
                raise DRFValidationError({"licence": ["No such licence."]})
        rows = _bis.due(day, licence)
        for n, row in enumerate(rows):
            row["id"] = f"{row['licence']}-{row['test']}-{row['item']}"
            row["lot_codes"] = ", ".join(lot["code"] for lot in row["lots"])
        return Response(rows)

    @action(detail=True, methods=["get"])
    def records(self, request, pk=None):
        """?start&end[&download=xlsx]: the marking register and its tests, as a BIS inspection reads them."""
        licence = self.get_object()
        start, end = _day(request, "start"), _day(request, "end")
        report = _run(_bis.records, licence, start, end)
        if request.query_params.get("download") == "xlsx":
            return _bis.records_workbook(report)
        return Response(report)


class BisTestViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The scheme of testing (L29): edited and deleted freely, since each marking keeps what it was checked against."""

    queryset = _bis.BisTest.objects.select_related("licence", "item", "characteristic")
    serializer_class = BisTestSerializer
    filter_fields = ["licence", "item", "characteristic", "frequency", "is_active", "before_marking"]
    search_fields = ["characteristic__code", "characteristic__name", "clause", "licence__number"]
    ordering_fields = ["characteristic__code"]


class IsiMarkingViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The ISI marking register (L29): a marking is recorded and voided, never edited or deleted."""

    queryset = _bis.IsiMarking.objects.select_related("licence", "lot", "lot__item", "marked_by")
    serializer_class = IsiMarkingSerializer
    filter_fields = ["licence", "lot", "voided_at__isnull"]
    search_fields = ["lot__code", "lot__item__sku", "licence__number"]
    date_field = "marked_on"
    ordering_fields = ["marked_on"]
    http_method_names = ["get", "post", "head", "options"]
    action_permission_map = {"void": "quality.change_isimarking"}

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "reason")
        marking = self.get_object()
        _run(marking.void, str(request.data.get("reason", "")))
        return Response(self.get_serializer(marking).data)
