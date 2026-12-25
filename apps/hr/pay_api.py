"""
Payroll's go-live outputs over the API.

pay-details/            an employee's bank account, PAN and date of birth (payroll's roles only)
statutory-figures/      the dated figures the law sets (wage ceilings, the overtime multiple)
statutory-registers/    ?kind=pt|lwf&month=YYYY-MM: the month's register, from the kept figures
salary-advances/        advances and loans; {id}/void/ {on_date?}
salary-files/           a run's bank file: POST {run} writes it; {id}/csv/; {id}/mark_paid/ {payment};
                        {id}/return_transfer/ {row, receipt}; DELETE while unpaid
payslips/{id}/pdf/      the payslip on paper (pay roles)
my-payslips/            the signed-in employee's own posted payslips, and {id}/pdf/
payments/               read only: the payments a pay-side form may pick, narrowed by the record it settles
"""

from django.http import HttpResponse
from rest_framework.generics import get_object_or_404
from rest_framework import serializers, viewsets

from apps.core.api import ModelSerializer, takes_only
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounting.views import PaymentViewSet
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import to_date
from apps.core.permissions import RequiredPermission

from .advances import SalaryAdvance
from .bonus import BonusDeclaration, BonusDeclarationLine, bonus_statement, year_name
from .shortfalls import SettlementKind, ShortfallSettlement, owed_back
from .bank_file import SalaryTransfer, SalaryTransferFile
from .pay_details import EmployeePayDetails
from .payroll import SLIP_PAYMENT_READS, PayRunStatus, Payslip
from .payroll_views import _run, _slip
from .salary_tax import EmployeeTaxYear, SalaryTaxSchedule
from .statutory import MinimumWage, StatutoryFigure


class PayDetailsSerializer(ModelSerializer):
    employee_number = serializers.CharField(source="employee.employee_number", read_only=True)
    confirmed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeePayDetails
        fields = ["id", "employee", "employee_number", "account_holder", "account_number", "ifsc", "pan",
                  "date_of_birth", "scheduled_employment", "wage_zone", "skill", "confirmed_by", "confirmed_by_name",
                  "confirmed_at"]
        read_only_fields = ["confirmed_by", "confirmed_at"]

    def get_confirmed_by_name(self, details):
        return details.confirmed_by.get_username() if details.confirmed_by_id else ""


class PayDetailsViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeePayDetails.objects.select_related("employee", "confirmed_by")
    serializer_class = PayDetailsSerializer
    filter_fields = ["employee"]
    search_fields = ["employee__employee_number", "account_holder"]
    action_permission_map = {"confirm": "hr.confirm_employeepaydetails"}

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        """A second person's word that the pay goes to the person's own account (ConfirmedBySomeoneElse)."""
        takes_only(request.data)
        details = self.get_object()
        _run(details.confirm, request.user)
        return Response(self.get_serializer(details).data)

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)


class FigureSerializer(ModelSerializer):
    # Why it may not be deleted, or "": the screen offers Delete only where the server would take it (O567), read
    # from what the list asked of every row at once (with_kept, O586).
    kept_because = serializers.SerializerMethodField()

    def get_kept_because(self, row) -> str:
        return row.kept_because(run=row.kept_by_run) if hasattr(row, "kept_by_run") else row.kept_because()

    class Meta:
        model = StatutoryFigure
        fields = ["id", "kind", "state", "effective_from", "value", "source", "confirmed_by", "confirmed_on",
                  "kept_because"]
        read_only_fields = ["confirmed_by", "confirmed_on"]


class ConfirmAction:
    """confirm/: the Controller's word that the figures read (the request's, as the screen showed them) are the law's."""

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from rest_framework.exceptions import ValidationError as DRFValidationError

        row = self.get_object()
        # The figures it confirms, each by its name or its name less _id, are the keys it takes (O579).
        takes_only(request.data, *sorted({key for name in row.FIGURES for key in (name, name.removesuffix("_id"))}))
        seen = {name: request.data.get(name.removesuffix("_id"), request.data.get(name)) for name in row.FIGURES}
        try:
            row.confirm(request.user, seen=seen)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(type(row).objects.get(pk=row.pk)).data)


class FigureViewSet(ConfirmAction, AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StatutoryFigure.objects.all()
    serializer_class = FigureSerializer
    filter_fields = ["kind", "state"]
    date_field = "effective_from"
    action_permission_map = {"confirm": "hr.confirm_statutoryfigure"}

    def get_queryset(self):
        # Which run kept each row, in the list's one query (O586).
        return StatutoryFigure.with_kept(super().get_queryset())

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)


class MinimumWageSerializer(ModelSerializer):
    monthly = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    # Why it may not be deleted, or "": the screen offers Delete only where the server would take it (O567), read
    # from what the list asked of every row at once (with_kept, O586).
    kept_because = serializers.SerializerMethodField()

    def get_kept_because(self, row) -> str:
        return row.kept_because(run=row.kept_by_run) if hasattr(row, "kept_by_run") else row.kept_because()

    class Meta:
        model = MinimumWage
        fields = ["id", "state", "employment", "zone", "skill", "effective_from", "basic", "vda", "monthly",
                  "source", "confirmed_by", "confirmed_on", "kept_because"]
        read_only_fields = ["confirmed_by", "confirmed_on"]


class MinimumWageViewSet(ConfirmAction, AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = MinimumWage.objects.all()
    serializer_class = MinimumWageSerializer
    filter_fields = ["state", "skill"]
    search_fields = ["employment", "zone"]
    date_field = "effective_from"
    action_permission_map = {"confirm": "hr.confirm_minimumwage"}

    def get_queryset(self):
        # Which run kept each row, in the list's one query (O586).
        return MinimumWage.with_kept(super().get_queryset())

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)


class SalaryTaxScheduleSerializer(ModelSerializer):
    # Why it may not be deleted, or "" (O567), as the minimum wages' list reads it (O586).
    kept_because = serializers.SerializerMethodField()

    def get_kept_because(self, row) -> str:
        return row.kept_because(run=row.kept_by_run) if hasattr(row, "kept_by_run") else row.kept_because()

    class Meta:
        model = SalaryTaxSchedule
        fields = ["id", "regime", "effective_from", "slabs", "surcharge", "standard_deduction",
                  "rebate_income_limit", "rebate_max", "rebate_marginal_relief", "cess_percent", "no_pan_percent",
                  "source", "confirmed_by", "confirmed_on", "kept_because"]
        read_only_fields = ["confirmed_by", "confirmed_on"]


class SalaryTaxScheduleViewSet(ConfirmAction, AuditableViewSetMixin, viewsets.ModelViewSet):
    """Each regime's income-tax schedule for salary, a tax year's (O716): loaded, typed, confirmed."""

    queryset = SalaryTaxSchedule.objects.all()
    serializer_class = SalaryTaxScheduleSerializer
    filter_fields = ["regime"]
    search_fields = ["source"]
    date_field = "effective_from"
    action_permission_map = {"confirm": "hr.confirm_salarytaxschedule"}

    def get_queryset(self):
        return SalaryTaxSchedule.with_kept(super().get_queryset())


class EmployeeTaxYearSerializer(ModelSerializer):
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)

    class Meta:
        model = EmployeeTaxYear
        fields = ["id", "employee", "employee_name", "year_start", "regime", "previous_salary", "previous_tax",
                  "brought_salary", "brought_tax", "deductions", "note"]


class EmployeeTaxYearViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """What a person's tax on salary rests on beyond this payroll, a tax year's (O716)."""

    queryset = EmployeeTaxYear.objects.select_related("employee__party")
    serializer_class = EmployeeTaxYearSerializer
    filter_fields = ["employee", "regime"]
    search_fields = ["employee__employee_number", "employee__party__name"]
    date_field = "year_start"


class RegisterView(viewsets.ViewSet):
    """GET ?kind=pt|lwf&month=YYYY-MM."""

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_payslip"

    def list(self, request):
        from .statutory_files import lwf_register, pt_register

        build = {"pt": pt_register, "lwf": lwf_register}.get(request.query_params.get("kind"))
        if build is None:
            raise DRFValidationError({"kind": ["pt or lwf."]})
        month = to_date(f"{request.query_params.get('month', '')}-01")
        if month is None:
            raise DRFValidationError({"month": ["A month, as YYYY-MM."]})
        return Response({"kind": request.query_params["kind"], "month": f"{month:%Y-%m}", "rows": build(month)})


class SalaryTaxReturnView(viewsets.ViewSet):
    """
    GET ?from=&to= (a quarter's first and last days): the quarter's statement of tax on salary, Annexure I, under
    the TAN and named for the period (O717); with the year's Annexure II when the quarter ends on 31 March.
    """

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_payslip"

    def list(self, request):
        from apps.accounting.challans import company_tan
        from apps.accounting.statutory_names import name_on

        from .salary_tax import salary_tax_year, salary_tds_return, tax_year_start

        start, end = to_date(request.query_params.get("from")), to_date(request.query_params.get("to"))
        if not start or not end:
            raise DRFValidationError({"from": ["Give the quarter's first and last days."]})
        data = {"tan": company_tan("a statement of tax on salary"), "act": name_on("act", end),
                "form": name_on("salary_tds_return", end), "challan_form": name_on("tds_challan", end),
                "from": start, "to": end, "rows": salary_tds_return(start, end)}
        if (end.month, end.day) == (3, 31):
            data["year"] = salary_tax_year(tax_year_start(end))
        return Response(data)


class SalaryTaxYearView(viewsets.ViewSet):
    """GET ?year=YYYY, the tax year from 1 April YYYY: each person's year as their certificate's Part B (O717)."""

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_payslip"

    def list(self, request):
        import datetime

        from apps.accounting.statutory_names import name_on

        from .salary_tax import salary_tax_year

        try:
            start = datetime.date(int(request.query_params.get("year", "")), 4, 1)
        except ValueError:
            raise DRFValidationError({"year": ["The year the tax year starts in: 2026 for 2026-27."]}) from None
        end = start.replace(year=start.year + 1) - datetime.timedelta(days=1)
        return Response({"certificate": name_on("salary_tds_certificate", end), "act": name_on("act", end),
                         "year": f"{start.year}-{(start.year + 1) % 100:02d}", "starts": start.year,
                         "rows": salary_tax_year(start)})

    @action(detail=False, methods=["get"])
    def certificate(self, request):
        """?year=YYYY&employee=<id>: that person's certificate, Part B, as a PDF (O718)."""
        from .models import Employee

        return _tax_year_pdf(get_object_or_404(Employee, pk=request.query_params.get("employee") or 0),
                             _tax_year_asked(request))


def _tax_year_asked(request):
    import datetime

    try:
        return datetime.date(int(request.query_params.get("year", "")), 4, 1)
    except ValueError:
        raise DRFValidationError({"year": ["The year the tax year starts in: 2026 for 2026-27."]}) from None


def _tax_year_pdf(employee, year_start):
    from .salary_tax_print import tax_year_pdf

    response = HttpResponse(tax_year_pdf(employee, year_start), content_type="application/pdf")
    response["Content-Disposition"] = (f'inline; filename="tax_year_{year_start.year}_'
                                       f'{employee.employee_number}.pdf"')
    return response


class MyTaxYearView(viewsets.GenericViewSet):
    """The signed-in employee's own tax year (O718): their row, and their certificate's Part B; never another's."""

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_own_payslip"
    queryset = Payslip.objects.none()

    def list(self, request):
        from .salary_tax import salary_tax_year

        employee = getattr(request.user, "employee", None)
        year = _tax_year_asked(request)
        # A login that is nobody's on the payroll has no tax year: nothing, not a refusal (as MyPayslipsView).
        return Response({"starts": year.year, "year": f"{year.year}-{(year.year + 1) % 100:02d}",
                         "rows": salary_tax_year(year, employee=employee) if employee is not None else []})

    @action(detail=False, methods=["get"])
    def pdf(self, request):
        employee = getattr(request.user, "employee", None)
        if employee is None:
            raise DRFValidationError({"year": ["This login is nobody's on the payroll."]})
        return _tax_year_pdf(employee, _tax_year_asked(request))


class AdvanceSerializer(ModelSerializer):
    # The list read employee "9" and kind "advance": the person by number and name, the kind as it is said (hr5).
    employee_number = serializers.CharField(source="employee.employee_number", read_only=True)
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    recovered = serializers.SerializerMethodField()
    balance = serializers.SerializerMethodField()
    voided = serializers.SerializerMethodField()

    class Meta:
        model = SalaryAdvance
        fields = ["id", "employee", "employee_number", "employee_name", "kind", "kind_label", "payment", "component",
                  "amount", "instalment", "recover_from", "note", "voided_at", "voided", "recovered", "balance"]

    def get_recovered(self, obj):
        return obj.recovered()

    def get_balance(self, obj):
        return obj.balance()

    def get_voided(self, obj):
        return obj.voided_at is not None


class AdvanceViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = SalaryAdvance.objects.select_related("employee__party", "payment", "component")
    serializer_class = AdvanceSerializer
    filter_fields = ["employee", "kind"]
    date_field = "recover_from"
    action_permission_map = {"void": "hr.void_salaryadvance"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "on_date")
        advance = self.get_object()
        _run(advance.void, on_date=to_date(request.data.get("on_date")))
        return Response(self.get_serializer(SalaryAdvance.objects.get(pk=advance.pk)).data)


class ShortfallSettlementSerializer(ModelSerializer):
    employee = serializers.SerializerMethodField()
    stands = serializers.SerializerMethodField()
    owed_back = serializers.SerializerMethodField()

    class Meta:
        model = ShortfallSettlement
        fields = ["id", "payslip", "employee", "advance", "kind", "amount", "payment", "date", "reason", "posted_account",
                  "journal_entry", "voided_at", "voided_entry", "stands", "owed_back"]

    def get_stands(self, obj):
        return obj.stands()

    def get_employee(self, obj):
        # The slip's person, or for a leaver no run paid, the advance's (O262).
        return obj.person().employee_number

    def get_owed_back(self, obj):
        # What is still owed of what it settles: the advance's rest (O262), or the slip's shortfall.
        return obj.advance.balance() if obj.advance_id is not None else owed_back(obj.payslip)


class ShortfallSettlementViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    What a former employee paid back or the Controller wrote off, against a final slip's shortfall (O215).
    Posted as made: voided, never changed or deleted.
    """

    queryset = ShortfallSettlement.objects.select_related("payslip__employee", "advance__employee", "payment")
    serializer_class = ShortfallSettlementSerializer
    filter_fields = ["payslip", "kind"]
    date_field = "date"
    http_method_names = ["get", "post", "head", "options"]
    action_permission_map = {"void": "hr.void_shortfallsettlement"}

    def perform_create(self, serializer):
        if (serializer.validated_data.get("kind") == SettlementKind.WRITE_OFF
                and not self.request.user.has_perm("hr.write_off_shortfall")):
            raise PermissionDenied("Writing off what a former employee owes is the Controller's decision.")
        _run(super().perform_create, serializer)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "on_date")
        settlement = self.get_object()
        _run(settlement.void, on_date=to_date(request.data.get("on_date")))
        return Response(self.get_serializer(ShortfallSettlement.objects.get(pk=settlement.pk)).data)


class TransferSerializer(ModelSerializer):
    employee = serializers.CharField(source="payslip.employee.employee_number", read_only=True)
    returned = serializers.SerializerMethodField()

    class Meta:
        model = SalaryTransfer
        fields = ["id", "payslip", "employee", "holder", "account_number", "ifsc", "amount", "returned_by",
                  "returned"]

    def get_returned(self, obj):
        return obj.is_returned()


class TransferFileSerializer(ModelSerializer):
    rows = TransferSerializer(many=True, read_only=True)
    # Its real state (review RP6): a payment voided pays nobody, though the file still names it.
    paid = serializers.SerializerMethodField()
    payment_voided = serializers.SerializerMethodField()

    class Meta:
        model = SalaryTransferFile
        fields = ["id", "run", "number", "narration", "total", "payment", "paid_at", "paid", "payment_voided", "rows"]
        read_only_fields = ["number", "narration", "total", "payment", "paid_at"]

    def get_paid(self, obj):
        return obj.payment_id is not None and not obj.payment.is_voided()

    def get_payment_voided(self, obj):
        return obj.payment_id is not None and obj.payment.is_voided()

    def create(self, validated_data):
        # Written by prepare(), never from a client's figures: the rows are the run's slips still owed.
        return SalaryTransferFile.prepare(validated_data.pop("run"), **validated_data)


class TransferFileViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = SalaryTransferFile.objects.select_related("run", "payment").prefetch_related(
        "payment__journal_entry__reversed_by", "rows__payslip__employee", "rows__returned_by")
    serializer_class = TransferFileSerializer
    filter_fields = ["run"]
    http_method_names = ["get", "post", "delete", "head", "options"]
    action_permission_map = {"mark_paid": "hr.post_payrun", "return_transfer": "hr.post_payrun"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)

    @action(detail=True, methods=["get"])
    def csv(self, request, pk=None):
        made = self.get_object()
        response = HttpResponse(made.text, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{made.number}.csv"'
        response["X-Total-Amount"] = f"{made.total:.2f}"
        return response

    @action(detail=True, methods=["post"])
    def mark_paid(self, request, pk=None):
        from apps.accounting.models import Payment

        takes_only(request.data, "payment")
        made = self.get_object()
        _run(made.mark_paid, get_object_or_404(Payment, pk=request.data.get("payment")))
        return Response(self.get_serializer(self.get_queryset().get(pk=made.pk)).data)

    @action(detail=True, methods=["post"])
    def return_transfer(self, request, pk=None):
        from apps.accounting.models import Payment

        takes_only(request.data, "receipt", "row")
        made = self.get_object()
        row = get_object_or_404(SalaryTransfer, pk=request.data.get("row"), file=made)
        _run(row.return_transfer, get_object_or_404(Payment, pk=request.data.get("receipt")))
        return Response(self.get_serializer(self.get_queryset().get(pk=made.pk)).data)


def _pdf(slip):
    from .payslip_print import payslip_pdf

    response = HttpResponse(payslip_pdf(slip), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="payslip_{slip.run.number}_{slip.employee.employee_number}.pdf"'
    return response


class MyPayslipsView(viewsets.GenericViewSet):
    """The signed-in employee's own payslips from posted runs: theirs, never another's."""

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_own_payslip"
    queryset = Payslip.objects.none()

    def _mine(self, request):
        employee = getattr(request.user, "employee", None)
        if employee is None:
            # A login that is nobody's on the payroll has no payslips: an empty list, not a refusal of
            # a screen its role offers (the browser sweep opens every offered screen as each role).
            return Payslip.objects.none()
        return Payslip.objects.filter(employee=employee, run__status=PayRunStatus.POSTED).select_related(
            "employee__party", "run", "payment__journal_entry").prefetch_related(
            "lines__component", *SLIP_PAYMENT_READS).order_by(
            "-run__period_end", "-pk")

    def list(self, request):
        slips = self.paginate_queryset(self._mine(request))
        return self.get_paginated_response([
            {**_slip(slip), "period_start": slip.run.period_start, "period_end": slip.run.period_end,
             "pay_date": slip.run.pay_date, "run_number": slip.run.number} for slip in slips])

    def retrieve(self, request, pk=None):
        return Response(_slip(get_object_or_404(self._mine(request), pk=pk)))

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        return _pdf(get_object_or_404(self._mine(request), pk=pk))


class BonusLineSerializer(ModelSerializer):
    number = serializers.CharField(source="employee.employee_number", read_only=True)
    name = serializers.CharField(source="employee.party.name", read_only=True)
    paid = serializers.SerializerMethodField()
    on_pay_from = serializers.DateField(source="payout.effective_from", read_only=True, default=None)

    class Meta:
        model = BonusDeclarationLine
        fields = ["id", "employee", "number", "name", "days_worked", "wages_counted", "owed", "accrued",
                  "difference", "expense_account", "payable_account", "payout", "on_pay_from", "paid"]

    def get_paid(self, obj):
        return obj.paid()


class BonusDeclarationSerializer(ModelSerializer):
    lines = BonusLineSerializer(many=True, read_only=True)
    name = serializers.SerializerMethodField()
    # Declared here so the model answers a second declaration of a year in its own words (save()): the field
    # DRF builds from the constraint says only that one "already exists", a voided one aside or not.
    year = serializers.IntegerField(min_value=1966, max_value=9000)

    class Meta:
        model = BonusDeclaration
        fields = ["id", "year", "name", "percent", "date", "memo", "kept_terms", "journal_entry", "voided_at",
                  "voided_entry", "lines"]

    def get_name(self, obj):
        return year_name(obj.year)


class BonusDeclarationViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    The bonus declared for an accounting year (known limit 19). POST {year, percent, date?} declares it and
    books owed less accrued; {id}/put_on_pay/ {month} puts what is owed on that month's pay,
    {id}/take_off_pay/ takes back what no run has paid, {id}/void/ {on_date?}. Posted as made: voided,
    never changed or deleted.
    """

    queryset = BonusDeclaration.objects.prefetch_related("lines__employee__party", "lines__payout")
    serializer_class = BonusDeclarationSerializer
    filter_fields = ["year"]
    date_field = "date"
    http_method_names = ["get", "post", "head", "options"]
    action_permission_map = {"void": "hr.void_bonusdeclaration", "put_on_pay": "hr.add_employeecompensation",
                             "take_off_pay": "hr.delete_employeecompensation"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def _answer(self, declaration):
        return Response(self.get_serializer(self.get_queryset().get(pk=declaration.pk)).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "on_date")
        declaration = self.get_object()
        _run(declaration.void, on_date=to_date(request.data.get("on_date")))
        return self._answer(declaration)

    @action(detail=True, methods=["post"])
    def put_on_pay(self, request, pk=None):
        takes_only(request.data, "month")
        declaration = self.get_object()
        _run(declaration.put_on_pay, request.data.get("month"))
        return self._answer(declaration)

    @action(detail=True, methods=["post"])
    def take_off_pay(self, request, pk=None):
        declaration = self.get_object()
        _run(declaration.take_off_pay)
        return self._answer(declaration)


class BonusStatementView(viewsets.ViewSet):
    """
    GET ?year=2025&percent=: the bonus statement of the accounting year that starts on 1 April of `year`: each
    person paid in it, days worked, wages counted, bonus owed, accrued so far, the difference and what has
    been paid. At the standing declaration's per cent, or the dated least, unless one is given.
    """

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "hr.view_employeecompensation"

    def list(self, request):
        from apps.core.api import number

        try:
            year = int(request.query_params.get("year") or "")
        except ValueError:
            raise DRFValidationError({"year": ["Say the accounting year by the year it starts in: 2025 for "
                                               "1 April 2025 to 31 March 2026."]})
        if not 1966 <= year <= 9000:
            raise DRFValidationError({"year": ["That is not an accounting year."]})
        percent = number(request.query_params, "percent", field=BonusDeclaration._meta.get_field("percent"),
                         default=None)
        found = _run(bonus_statement, year, percent)
        for row in found["rows"]:
            row.pop("expense"), row.pop("payable")
        return Response(found)


class GratuityPayoutSerializer(ModelSerializer):
    number = serializers.CharField(source="employee.employee_number", read_only=True)
    stands = serializers.SerializerMethodField()
    # The ceiling it was capped at, as kept (O551): blank before the ceiling was dated.
    ceiling = serializers.DecimalField(source="ceiling_figure.value", max_digits=18, decimal_places=2,
                                       read_only=True, default=None)

    class Meta:
        from .gratuity import GratuityPayout

        model = GratuityPayout
        fields = ["id", "employee", "number", "reason", "payment", "left_on", "years", "wages", "amount",
                  "provision_account", "ceiling_figure", "ceiling", "voided_at", "stands"]

    def get_stands(self, obj):
        return obj.stands()


class GratuityPayoutViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Gratuity paid to a leaver, against the provision (known limit 19). Posted as made: voided, never changed."""

    from .gratuity import GratuityPayout

    queryset = GratuityPayout.objects.select_related("employee", "payment", "ceiling_figure")
    serializer_class = GratuityPayoutSerializer
    filter_fields = ["employee"]
    date_field = "left_on"
    http_method_names = ["get", "post", "head", "options"]
    action_permission_map = {"void": "hr.void_gratuitypayout"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "on_date")
        payout = self.get_object()
        _run(payout.void, on_date=to_date(request.data.get("on_date")))
        return Response(self.get_serializer(type(payout).objects.get(pk=payout.pk)).data)


class PayingPaymentViewSet(PaymentViewSet):
    """
    payments/: the payments a pay-side form may pick, narrowed by the record it would settle, so a picker offers what
    the record's own check would take and nothing else (review2 of hr0: Owed back's Paid back by, an advance's Paid
    by and a bank file's Paid by and Received back by offered every payment in the company, drafts, the wrong way
    round, other people's and ones a document had taken, refused only after the pick).

    The payments list's own filters (?direction, ?unapplied, ?net_pay, ?party, ?counterpart_account) apply, and
    the list is the base currency's alone, as every pay-side check asks. Besides, each naming the hr record:
      ?employee=       paid to or received from that person;
      ?recovered_by=   booked against the account that deduction recovers into (an advance's component);
      ?owed_back_on=   from the payslip's person, against the account its run left their shortfall in;
      ?paying=         of that bank file's total, while nothing has paid it;
      ?returning=      from someone whose transfer on that bank file was paid and has not come back, of its amount.
    One named and left empty, or naming what owes nothing, offers nothing: a form asks before its record is chosen.
    Read only, the list and the one a picker shows by name; a payment is made, posted and voided on Money paid
    and Money received.
    """

    http_method_names = ["get", "head", "options"]
    extra_params = PaymentViewSet.extra_params + ("employee", "recovered_by", "owed_back_on", "paying", "returning")

    @classmethod
    def get_extra_actions(cls):
        # The payment's own actions (its PDF, email, void) stay on the payments list: this one is a picker's.
        return []

    def filter_queryset(self, queryset):
        from django.db.models import Exists, OuterRef, Q

        from apps.core.models import Company

        from .models import Employee
        from .payroll import PayComponent
        from .shortfalls import owed_back_line

        queryset = super().filter_queryset(queryset)
        if self.action != "list":
            return queryset
        params = self.request.query_params
        base = Company.get().base_currency_id
        queryset = queryset.filter(Q(currency__isnull=True) | Q(currency_id=base))
        if "employee" in params:
            person = _named(params, "employee", Employee)
            queryset = queryset.filter(party_id=person.party_id) if person and person.party_id else queryset.none()
        if "recovered_by" in params:
            component = _named(params, "recovered_by", PayComponent)
            account = component.liability_account_id if component else None
            queryset = queryset.filter(counterpart_account_id=account) if account else queryset.none()
        if "owed_back_on" in params:
            slip = _named(params, "owed_back_on", Payslip)
            line = owed_back_line(slip) if slip else None
            queryset = (queryset.filter(party_id=slip.employee.party_id, counterpart_account_id=line.account_id)
                        if line else queryset.none())
        if "paying" in params:
            file = _named(params, "paying", SalaryTransferFile)
            queryset = queryset.filter(amount=file.total) if file and not file.payment_id else queryset.none()
        if "returning" in params:
            file = _named(params, "returning", SalaryTransferFile)
            standing = (SalaryTransfer.objects.filter(file=file, file__payment__isnull=False)
                        .filter(Q(returned_by__isnull=True) | Q(returned_by__voided_entry__isnull=False))
                        .filter(payslip__employee__party_id=OuterRef("party_id"), amount=OuterRef("amount")))
            queryset = queryset.filter(Exists(standing)) if file else queryset.none()
        return queryset


def _named(params, key, model):
    """The `model` row ?key= names, or None for one left empty or not found; an id that is not a number is refused."""
    value = str(params.get(key, "")).strip()
    if not value:
        return None
    try:
        return model.objects.filter(pk=int(value)).first()
    except ValueError:
        raise DRFValidationError({key: [f"{value!r} is not the id of a {model._meta.verbose_name}."]}) from None
