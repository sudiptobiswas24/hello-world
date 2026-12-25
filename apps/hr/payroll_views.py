"""
Payroll over the API.

pay-components/ and compensation/ are the set-up: what can appear on a
payslip, and what each person is paid under it from when. pay-runs/ is
the period: POST to open one, {id}/calculate/ {employees?, hours?} to
work out its payslips (again, as often as needed, until posted),
{id}/post/ to put it in the ledger, {id}/void/ {on_date?} to reverse
it. payslips/ reads a run's slips with their lines, and {id}/pay/
{payment} settles one against a payment made.
"""

import copy
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.http import HttpResponse
from rest_framework.generics import get_object_or_404
from rest_framework import serializers, viewsets

from apps.core.api import ModelSerializer, takes_only
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.audit import AuditableViewSetMixin
from apps.core.models import to_date
from apps.core.permissions import RequiredPermission

from .models import Employee
from .payroll import (
    EmployeeCompensation,
    PayComponent,
    PayComponentSlab,
    PayRun,
    PayRunStatus,
    Payslip,
    SLIP_PAYMENT_READS,
    StatutoryRemittance,
    statutory_liabilities,
)


def _run(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.messages)


class PayComponentSerializer(ModelSerializer):
    class Meta:
        model = PayComponent
        fields = ["id", "code", "name", "kind", "basis", "expense_account",
                  "liability_account", "recoverable_account", "measure", "is_taxable", "income_tax",
                  "reduces_for_unpaid_leave",
                  "sequence", "is_active", "base_components", "base_ceiling",
                  "coverage_components", "coverage_ceiling", "coverage_period_months",
                  "rounding", "remit_by_day", "statutory", "is_ordinary_wages", "ceiling_figure"]

    def validate(self, attrs):
        # ModelSerializer does not run model.clean(); save() does, and its
        # ValidationError would otherwise reach the client as a 500.
        if self.instance is not None and "statutory" in attrs and attrs["statutory"] != self.instance.statutory:
            raise DRFValidationError({"statutory": [
                f"Which statutory line {self.instance.code} is ({self.instance.get_statutory_display() or 'none'}) "
                "decides which of the law's figures gate it, and is the Controller's to change: they relink it "
                "under People > Pay components."]})
        instance = copy.copy(self.instance) if self.instance is not None else PayComponent()
        for name, value in attrs.items():
            if name not in ("base_components", "coverage_components"):
                setattr(instance, name, value)
        try:
            instance.clean()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return attrs


class SlabListSerializer(serializers.ListSerializer):
    """
    The slab panel's bands, each band's schedule read once for the whole page, not once a band (O591): every
    band of the page's components, states and days in one query, in the order PayComponentSlab.schedule()
    reads them, kept on each band for get_schedule_bands.
    """

    def to_representation(self, data):
        from collections import defaultdict

        bands = list(data.all() if hasattr(data, "all") else data)
        keys = {(band.component_id, band.state, band.effective_from) for band in bands}
        schedules = defaultdict(list)
        if keys:
            for other in PayComponentSlab.objects.filter(
                    component_id__in={key[0] for key in keys}, state__in={key[1] for key in keys},
                    effective_from__in={key[2] for key in keys}).order_by("for_women", "month", "above", "pk"):
                key = (other.component_id, other.state, other.effective_from)
                if key in keys:
                    schedules[key].append(other)
        for band in bands:
            band.schedule_read = schedules[(band.component_id, band.state, band.effective_from)]
        return super().to_representation(bands)


class SlabSerializer(ModelSerializer):
    # Every band of the schedule this band is of, as this response read them: the screen's Confirm sends them back,
    # so a band changed since is refused (confirm_schedule), and no screen could confirm a schedule before (O468).
    schedule_bands = serializers.SerializerMethodField()
    # Why it may not be deleted, or "": the slab list offers removal only where the server would take it (O570),
    # read from what the list asked of every band at once (with_kept, O586).
    kept_because = serializers.SerializerMethodField()

    class Meta:
        # Method fields that return a list: sent, refused beside the field (apps.core.api, O587).
        read_back_lists = ["schedule_bands"]
        model = PayComponentSlab
        fields = ["id", "component", "above", "up_to", "month", "amount", "state", "effective_from", "for_women",
                  "confirmed_by", "confirmed_on", "schedule_bands", "kept_because"]
        read_only_fields = ["confirmed_by", "confirmed_on"]
        list_serializer_class = SlabListSerializer

    def get_kept_because(self, band) -> str:
        return band.kept_because(run=band.kept_by_run) if hasattr(band, "kept_by_run") else band.kept_because()

    def get_schedule_bands(self, band):
        # As the list read them for its whole page (SlabListSerializer, O591); asked here for one band alone.
        schedule = getattr(band, "schedule_read", None)
        if schedule is None:
            schedule = band.schedule()
        return [{"id": other.pk, **{name: getattr(other, name) for name in PayComponentSlab.BAND_FIGURES}}
                for other in schedule]


class RemittanceSerializer(ModelSerializer):
    payment_number = serializers.CharField(source="payment.number", read_only=True)
    account_name = serializers.CharField(source="liability_account.name", read_only=True)

    class Meta:
        model = StatutoryRemittance
        fields = ["id", "payment", "liability_account", "period", "amount", "bsr_code", "challan_serial",
                  "challan_date", "payment_number", "account_name"]


class CompensationSerializer(ModelSerializer):
    component_name = serializers.CharField(source="component.name", read_only=True)

    class Meta:
        model = EmployeeCompensation
        fields = ["id", "employee", "component", "amount", "effective_from", "effective_to",
                  "note", "component_name"]


class PayRunSerializer(ModelSerializer):
    gross = serializers.SerializerMethodField()
    net = serializers.SerializerMethodField()
    employer_cost = serializers.SerializerMethodField()
    # What the run costs the company: gross and the employer's own contributions.
    total_cost = serializers.SerializerMethodField()
    unpaid_net = serializers.SerializerMethodField()
    # What the run did not pay or take, in words, on the run itself: said only in the toast after "Work it out", so
    # whoever posted the run never saw it (hr4). Worked out from the slips each time it is read: a run's own page
    # and its actions answer it; a list of runs does not (None there, not "nothing").
    overtime_unpaid = serializers.SerializerMethodField()
    not_taken = serializers.SerializerMethodField()

    class Meta:
        model = PayRun
        fields = ["id", "number", "name", "period_start", "period_end", "pay_date", "status",
                  "posted_at", "voided_at", "gross", "net", "employer_cost", "total_cost", "unpaid_net",
                  "overtime_unpaid", "not_taken"]
        read_only_fields = ["number", "status", "posted_at", "voided_at"]

    def _one_run(self):
        view = self.context.get("view")
        return view is None or getattr(view, "action", None) != "list"

    def get_overtime_unpaid(self, obj):
        return obj.overtime_unpaid() if self._one_run() else None

    def get_not_taken(self, obj):
        return obj.levies_not_taken() if self._one_run() else None

    def get_gross(self, obj):
        return str(obj.gross())

    def get_net(self, obj):
        return str(obj.net())

    def get_employer_cost(self, obj):
        return str(obj.employer_cost())

    def get_total_cost(self, obj):
        return str(obj.total_cost())

    def get_unpaid_net(self, obj):
        return str(obj.unpaid_net())


def _slip(slip):
    return {
        "id": slip.pk, "run": slip.run_id, "employee": slip.employee.employee_number,
        # The run it is on, so a slip opened on its own says which month it pays and links back (hr2).
        "run_number": slip.run.number, "run_name": slip.run.name, "run_status": slip.run.status,
        "period_start": slip.run.period_start, "period_end": slip.run.period_end, "pay_date": slip.run.pay_date,
        "name": slip.employee.party.name, "gross": str(slip.gross()),
        "deductions": str(slip.deductions()), "net": str(slip.net()),
        "employer_cost": str(slip.employer_cost()), "paid": slip.is_paid(),
        "lines": [{"component": line.component.code, "kind": line.kind,
                   "description": line.description, "rate": str(line.rate),
                   "quantity": None if line.quantity is None else str(line.quantity),
                   "amount": str(line.amount)}
                  for line in slip.lines.all()],
    }


class PayComponentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = PayComponent.objects.all()
    serializer_class = PayComponentSerializer
    filter_fields = ["kind", "basis", "is_active"]
    search_fields = ["code", "name"]
    action_permission_map = {"relink": "hr.relink_paycomponent"}
    # ?revisable=true: those somebody is paid now, at an open rate. A pay revision revises an open rate, and the
    # form offered the settlement's own components too (LEAVE-ENC, NOTICE-PAY), each then refused (hr10).
    extra_params = ["revisable"]

    def get_queryset(self):
        from apps.core.api import flag

        found = super().get_queryset()
        if self.action == "list" and flag(self.request.query_params, "revisable", False):
            found = found.filter(pk__in=EmployeeCompensation.objects.filter(effective_to__isnull=True).values(
                "component_id"))
        return found

    @action(detail=True, methods=["post"])
    def relink(self, request, pk=None):
        """{statutory}: the Controller changes which statutory line the component is; recorded in its history."""
        from django.db import transaction

        from apps.core.history import EventKind, record
        from apps.core.models import lock_rows

        takes_only(request.data, "statutory")
        component = self.get_object()
        new = request.data.get("statutory", None)
        if new is None or new not in dict(PayComponent._meta.get_field("statutory").choices):
            raise DRFValidationError({"statutory": ["Say which statutory line it is, or \"\" for none."]})
        with transaction.atomic():
            lock_rows(component)
            old = component.statutory
            if new == old:
                raise DRFValidationError({"statutory": [f"{component.code} is that line already."]})
            component.statutory = new
            try:
                component.save()
            except DjangoValidationError as exc:
                raise DRFValidationError(exc.messages)
            record(component, request.user, EventKind.UPDATED, action="relink",
                   summary=f"statutory {old or 'none'} to {new or 'none'}")
        return Response(self.get_serializer(component).data)


class CompensationViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeeCompensation.objects.select_related("employee", "component")
    serializer_class = CompensationSerializer
    filter_fields = ["employee", "component"]
    date_field = "effective_from"


class PayRunViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    search_fields = ["number", "name"]
    filter_fields = ["status"]
    date_field = "period_start"
    ordering_fields = ["period_start", "pay_date", "number"]

    # Each run's totals add up its slips' lines: read once for the page.
    queryset = PayRun.objects.prefetch_related("payslips__lines__component", "payslips__employee__party",
                                               *(f"payslips__{read}" for read in SLIP_PAYMENT_READS))
    serializer_class = PayRunSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    action_permission_map = {
        "calculate": "hr.change_payrun",
        "post": "hr.post_payrun",
        "void": "hr.post_payrun",
        # The files list every member's wages: reading payslips.
        "ecr": "hr.view_payslip",
        "esi": "hr.view_payslip",
    }

    def _file(self, request, pk, build, name, extension, content_type):
        from .statutory_files import period_code

        run = self.get_object()
        text = _run(build, run)
        response = HttpResponse(text, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{name}_{period_code(run)}.{extension}"'
        return response

    @action(detail=True, methods=["get"])
    def ecr(self, request, pk=None):
        """EPFO's ECR text file for this posted run, one line a member."""
        from .statutory_files import ecr_text

        return self._file(request, pk, ecr_text, "ECR", "txt", "text/plain; charset=utf-8")

    @action(detail=True, methods=["get"])
    def esi(self, request, pk=None):
        """ESIC's monthly contribution file for this posted run, one row an insured person."""
        from .statutory_files import esi_csv

        return self._file(request, pk, esi_csv, "ESI", "csv", "text/csv; charset=utf-8")

    @action(detail=True, methods=["post"])
    def calculate(self, request, pk=None):
        """{employees?: [id], hours?: {employee id: hours}} — hours for hourly pay."""
        takes_only(request.data, "employees", "hours")
        run = self.get_object()
        ids = request.data.get("employees")
        people = None
        if ids is not None:
            people = list(Employee.objects.filter(pk__in=ids))
            if len(people) != len(set(ids)):
                raise DRFValidationError(["Some of those employees do not exist."])
        hours = {}
        for key, value in (request.data.get("hours") or {}).items():
            person = get_object_or_404(Employee, pk=key)
            try:
                hours[person] = Decimal(str(value))
            except (InvalidOperation, TypeError, ValueError):
                raise DRFValidationError([f"Hours for {person} are a number."])
            if not hours[person].is_finite() or hours[person] < 0:
                raise DRFValidationError([f"Hours for {person} are a number, not negative."])
        _run(run.calculate, employees=people, hours=hours)
        run = self._fresh(run)
        # Who is employed in the period, was chosen and was left off, by name (O305): no pay set up. Of the
        # people chosen only, where some were (O365): the rest were not asked for, and their pay rows are not why.
        skipped = [{"id": person.pk, "employee_number": person.employee_number, "name": person.party.name}
                   for person in run.skipped(among=people)]
        # The run's own not_taken (a levy with no schedule for the state) and overtime_unpaid (hr4) come with it.
        return Response({**self.get_serializer(run).data,
                         "payslips": [_slip(slip) for slip in run.payslips.all()], "skipped": skipped})

    def _fresh(self, run):
        """The run read again: what was prefetched for it predates the action."""
        return self.get_queryset().get(pk=run.pk)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        run = self.get_object()
        _run(run.post)
        return Response(self.get_serializer(self._fresh(run)).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "on_date")
        run = self.get_object()
        # to_date refuses a date it cannot read; parse_date answered None,
        # and None meant today, so a typo voided the run as of today.
        _run(run.void, on_date=to_date(request.data.get("on_date")))
        return Response(self.get_serializer(self._fresh(run)).data)


class PayslipViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    # Narrowed like every list, and so refusing what it cannot narrow by: read
    # by hand, ?employee= was ignored and one person's slips listed everyone's.
    filter_fields = ["run", "employee"]
    # Found by the person's number or name, or the run's: a picker searched a list that ignored ?search and was
    # handed the oldest run's first eight slips whatever was typed, so a leaver's final slip could not be picked.
    search_fields = ["employee__employee_number", "employee__party__name", "run__number"]
    # ?owed_back=true: final slips whose shortfall a former employee still owes, what Owed back's "Final slip" can
    # settle; asked of shortfalls.owed_back, the rule the settlement itself checks.
    extra_params = ["owed_back"]
    queryset = Payslip.objects.select_related("employee__party", "run", "payment__journal_entry").prefetch_related(
        *SLIP_PAYMENT_READS, "lines__component")
    action_permission_map = {"pay": "hr.post_payrun", "pdf": "hr.view_payslip"}

    def filter_queryset(self, queryset):
        from apps.core.api import flag

        from .shortfalls import owed_back

        queryset = super().filter_queryset(queryset)
        if flag(self.request.query_params, "owed_back", False):
            # Only a final pay leaves a shortfall, so the candidates are few; what each still owes is worked out.
            candidates = queryset.filter(run__status=PayRunStatus.POSTED, recoverable__gt=0).prefetch_related(
                "settlements__payment")
            queryset = queryset.filter(pk__in=[slip.pk for slip in candidates if owed_back(slip) > 0])
        return queryset

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        from .pay_api import _pdf

        return _pdf(self.get_object())

    def list(self, request):
        # Paged like every list: the first 500 and silence about the rest
        # was a pay run of 600 people missing a hundred slips.
        slips = self.paginate_queryset(self.filter_queryset(self.get_queryset())
                                       .order_by("run_id", "employee__employee_number", "pk")
                                       .prefetch_related("lines__component"))
        return self.get_paginated_response([_slip(slip) for slip in slips])

    def retrieve(self, request, pk=None):
        return Response(_slip(self.get_object()))

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        from apps.accounting.models import Payment

        takes_only(request.data, "payment")
        slip = self.get_object()
        payment = get_object_or_404(Payment, pk=request.data.get("payment"))
        _run(slip.pay, payment)
        return Response(_slip(slip))


class SlabViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = PayComponentSlab.objects.select_related("component")
    serializer_class = SlabSerializer
    filter_fields = ["component"]
    action_permission_map = {"confirm": "hr.confirm_statutoryfigure"}

    def get_queryset(self):
        # Which run kept each band, in the list's one query (O586).
        return PayComponentSlab.with_kept(super().get_queryset())

    def perform_create(self, serializer):
        try:
            super().perform_create(serializer)
        except IntegrityError as exc:
            raise DRFValidationError(["Those slab figures do not make a band."]) from exc

    def perform_update(self, serializer):
        try:
            super().perform_update(serializer)
        except IntegrityError as exc:
            raise DRFValidationError(["Those slab figures do not make a band."]) from exc

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        """{bands: [{id, above, up_to, month, amount}]}: the Controller's word that the schedule, as read, is the law's."""
        takes_only(request.data, "bands")
        band = self.get_object()
        try:
            band.confirm_schedule(request.user, request.data)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(band.schedule(), many=True).data)


class RemittanceViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Money paid over to PF, ESI or the tax office, against a month. Not edited."""

    queryset = StatutoryRemittance.objects.select_related("payment", "liability_account")
    serializer_class = RemittanceSerializer
    filter_fields = ["liability_account", "payment"]
    date_field = "period"
    http_method_names = ["get", "post", "delete", "head", "options"]

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)


class StatutoryLiabilitiesView(viewsets.ViewSet):
    """GET ?as_of=: what payroll owes over, by account and month, and when it was due."""

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_statutoryremittance"

    def list(self, request):
        # to_date: parse_date answers None for "tomorrow" but raises on
        # 2026-02-30, which was a 500.
        rows = statutory_liabilities(to_date(request.query_params.get("as_of")))
        return Response([{
            "account": row["account"].pk, "account_code": row["account"].code,
            "account_name": row["account"].name, "period": row["period"].isoformat(),
            "deducted": str(row["deducted"]), "remitted": str(row["remitted"]),
            "outstanding": str(row["outstanding"]),
            "due_date": row["due_date"].isoformat() if row["due_date"] else None,
            "overdue": row["overdue"],
        } for row in rows])


class GratuityView(viewsets.ViewSet):
    """
    GET ?as_of=&components=BASIC,DA&provision=<account>: gratuity owed to each
    employee in service, and the total set against the provision.
    """

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_employeecompensation"

    def list(self, request):
        from apps.accounting.models import Account
        from apps.core.api import record_or_404

        from .gratuity import gratuity_due

        as_of = to_date(request.query_params.get("as_of"))
        codes = [code.strip() for code in (request.query_params.get("components") or "").split(",") if code.strip()]
        if not as_of or not codes:
            raise DRFValidationError({"components": ["Give the day and the wage components gratuity is on, "
                                                     "as codes: BASIC,DA."]})
        components = list(PayComponent.objects.filter(code__in=codes))
        unknown = sorted(set(codes) - {component.code for component in components})
        provision = request.query_params.get("provision")
        provision = record_or_404(Account, provision, "provision", optional=True)
        found = gratuity_due(as_of, components, provision)
        if unknown:
            # A report, not a form: a code the plant does not use counts nothing and says so.
            found["note"] = (f"No pay component {', '.join(unknown)}: nothing is counted for it. Gratuity is on "
                             "the components named here by their codes.")
        return Response(found)
