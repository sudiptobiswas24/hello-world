"""
The statutory side the returns and TDS share (w3-gst part 2): the days the law sets for paying and filing
(accounting.dated_rates.DueDateRule), the figures it charges for TDS paid or filed late (accounting.tds.TdsFigure),
the quarterly TDS statements as filed (TdsStatement), and the interest and fees booked on them and paid by challan
(purchasing.tds.TdsCharge). Here, beside the calendar that reads all of them, rather than in three urls files.

The dated rows take the one dated-rate screen and rules TDS, TCS and the GST figures share (accounting.tds_api):
one confirm, one "kept because" (mistake 5).
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.accounting.dated_rates import DueDateRule
from apps.accounting.models import Account, TdsSection
from apps.accounting.tds import (
    STATEMENT_CHOICES, TdsFigure, TdsStatement, quarter_of, statement_choices, statement_label, statement_words)
from apps.accounting.tds_api import KeptBecauseMixin, TcsRateViewSet
from apps.core.api import ModelSerializer, money_amount, record_or_404, required, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import to_date
from apps.purchasing.tds import (
    ChargeKind, TdsChallan, TdsCharge, TdsDeduction, book_fee, book_interest, charges_owed, fee_owed)
from apps.purchasing.tds_api import TdsChallanSerializer


class DueDateRuleSerializer(KeptBecauseMixin, ModelSerializer):
    obligation_label = serializers.CharField(source="get_obligation_display", read_only=True)

    class Meta:
        model = DueDateRule
        fields = ["id", "obligation", "obligation_label", "region", "applies_from", "period_end_month",
                  "months_after", "day", "portion_percent", "authority", "confirmed_by", "confirmed_on",
                  "kept_because"]
        read_only_fields = ["confirmed_by", "confirmed_on"]


class DueDateRuleViewSet(TcsRateViewSet):
    """The day the law sets for paying or filing an obligation, for periods from a day; confirmed as every rate is."""

    queryset = DueDateRule.objects.all()
    serializer_class = DueDateRuleSerializer
    filter_fields = ["obligation", "region"]
    search_fields = ["obligation", "authority"]
    action_permission_map = {"confirm": "accounting.confirm_duedaterule"}
    READ_AS = {}

    def list(self, request, *args, **kwargs):
        # The statutory file's rows are carried in on first read, as the calendar carries them: a list read before
        # any due was asked would otherwise show nothing to confirm.
        from apps.accounting.dated_rates import Obligation, due_date_rows

        for obligation in Obligation.values:
            due_date_rows(obligation)
        return super().list(request, *args, **kwargs)

    @action(detail=False, methods=["get"])
    def obligations(self, request):
        """What a due date may be kept for, by key, with what each is: a screen's choices, never a form's number."""
        from apps.accounting.dated_rates import Obligation

        return Response([{"obligation": value, "label": label} for value, label in Obligation.choices])


class TdsFigureSerializer(KeptBecauseMixin, ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = TdsFigure
        fields = ["id", "kind", "kind_label", "applies_from", "value", "authority", "confirmed_by", "confirmed_on",
                  "kept_because"]
        read_only_fields = ["confirmed_by", "confirmed_on"]


class TdsFigureViewSet(TcsRateViewSet):
    """Interest on TDS deducted or deposited late (s.201(1A)) and the s.234E fee a day, from the day each applies."""

    queryset = TdsFigure.objects.all()
    serializer_class = TdsFigureSerializer
    filter_fields = ["kind"]
    search_fields = ["kind", "authority"]
    action_permission_map = {"confirm": "accounting.confirm_tdsfigure"}
    READ_AS = {}

    def list(self, request, *args, **kwargs):
        from apps.accounting.tds import TdsFigureKind, tds_figure_rows

        for kind in TdsFigureKind.values:
            tds_figure_rows(kind)
        return super().list(request, *args, **kwargs)


class TdsStatementSerializer(ModelSerializer):
    form_label = serializers.SerializerMethodField()
    quarter_end = serializers.SerializerMethodField()
    due_on = serializers.SerializerMethodField()
    late_days = serializers.SerializerMethodField()

    class Meta:
        model = TdsStatement
        fields = ["id", "form", "form_label", "quarter_start", "quarter_end", "filed_on", "receipt", "due_on",
                  "late_days"]

    def get_form_label(self, row) -> str:
        """The statement as the law names it for its quarter: Form 140 from April 2026, not 26Q (O967)."""
        return statement_label(row.form, row.quarter_start)

    def get_quarter_end(self, row):
        return quarter_of(row.quarter_start)[1]

    def get_due_on(self, row):
        try:
            return row.due()
        except DjangoValidationError:
            return None

    def get_late_days(self, row) -> int:
        due = self.get_due_on(row)
        return max((row.filed_on - due).days, 0) if due else 0


class TdsStatementViewSet(AuditableViewSetMixin, mixins.CreateModelMixin, mixins.ListModelMixin,
                          mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """A quarterly statement as filed: recorded once, never edited or deleted (a correction statement is the portal's)."""

    queryset = TdsStatement.objects.all()
    serializer_class = TdsStatementSerializer
    filter_fields = ["form", "quarter_start"]
    search_fields = ["receipt", "form"]
    date_field = "filed_on"

    @action(detail=False, methods=["get"])
    def forms(self, request):
        """The statements kept here, by key, with what each reports: the form's name is its quarter's (O967)."""
        return Response(statement_choices())


class TdsChargeSerializer(ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    section_code = serializers.CharField(source="section.code", read_only=True)
    on = serializers.SerializerMethodField()
    challan_label = serializers.SerializerMethodField()
    reversed = serializers.SerializerMethodField()

    class Meta:
        model = TdsCharge
        fields = ["id", "kind", "kind_label", "section", "section_code", "deduction", "broker_bill", "form",
                  "quarter_start", "on",
                  "worked_from", "worked_to", "due_on", "due_rule", "months", "days", "figure", "rate", "base",
                  "worked", "amount", "date", "expense_account", "posted_account", "journal_entry", "reversed_entry",
                  "reversed_on", "reversed", "challan", "challan_label"]
        read_only_fields = fields

    def get_on(self, row) -> str:
        if row.kind == ChargeKind.LATE_FILING:
            end = quarter_of(row.quarter_start)[1]
            words = statement_words(row.form, row.quarter_start)
            return f"{words[0].upper()}{words[1:]}, {row.quarter_start:%b %Y} to {end:%b %Y}"
        if row.broker_bill_id:
            return f"{row.broker_bill.number}, {row.broker_bill.broker.name}"
        return f"{row.deduction.bill.number}, {row.deduction.bill.vendor.name}"

    def get_challan_label(self, row) -> str:
        return str(row.challan) if row.is_paid_over() else ""

    def get_reversed(self, row) -> bool:
        return row.reversed_on is not None


class TdsChargeViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Interest and fees the law charges for TDS deducted, deposited or filed late: owed/ works them out to a day, book/
    books what is owed and not booked, reverse takes one back while unpaid, pay/ pays what is booked by challan.
    """

    queryset = TdsCharge.objects.select_related("section", "deduction__bill__vendor", "broker_bill__broker", "challan")
    serializer_class = TdsChargeSerializer
    filter_fields = ["kind", "section", "deduction", "broker_bill", "form", "challan", "reversed_on__isnull"]
    search_fields = ["form", "deduction__bill__number", "deduction__bill__vendor__name", "broker_bill__number",
                     "broker_bill__broker__name"]
    date_field = "date"
    # Booked and paid by whoever pays TDS over; taken back by whoever may take a deduction back (O128).
    action_permission_map = {"owed": "purchasing.view_tdscharge", "book": "purchasing.add_tdscharge",
                             "reverse": "purchasing.post_bill", "pay": "purchasing.add_tdschallan",
                             "fee": "purchasing.view_tdscharge", "forms": "purchasing.view_tdscharge"}

    @action(detail=False, methods=["get"])
    def forms(self, request):
        """The statements a fee may be on, as the statements' own forms/ gives them, to whoever books fees (O967)."""
        return Response(statement_choices())

    @action(detail=False, methods=["get"])
    def owed(self, request):
        """?as_of=: every interest and fee the TDS kept here comes to by the day, with what is booked of it."""
        return Response(charges_owed(to_date(request.query_params.get("as_of")) or None))

    @action(detail=False, methods=["post"])
    def book(self, request):
        """
        {kind, expense_account, date} and, for interest, {deduction} or {broker_bill} (its 194H); for the s.234E
        fee, {form, quarter_start, section}: what is owed to the day and not booked yet, booked.
        """
        takes_only(request.data, "kind", "expense_account", "date", "deduction", "broker_bill", "form",
                   "quarter_start", "section")
        data = request.data
        required(data, "kind", "expense_account")
        kind = data["kind"]
        if kind not in ChargeKind.values:
            raise DRFValidationError({"kind": [f"{kind!r} is not interest or a fee kept here."]})
        account = record_or_404(Account, data.get("expense_account"), "expense_account")
        day = to_date(data.get("date")) or None
        if kind == ChargeKind.LATE_FILING:
            required(data, "form", "quarter_start", "section")
            if data["form"] not in dict(STATEMENT_CHOICES):
                raise DRFValidationError({"form": [f"{data['form']!r} is not a statement kept here."]})
            section = record_or_404(TdsSection, data.get("section"), "section")
            start = to_date(data["quarter_start"])
            if start is None:
                raise DRFValidationError({"quarter_start": ["Give the quarter's first day."]})
            charge = book_fee(data["form"], start, section, account, on_date=day)
        else:
            if bool(data.get("deduction")) == bool(data.get("broker_bill")):
                raise DRFValidationError({"deduction": ["Interest is worked on one deduction or one broker's bill: "
                                                        "name one of them."]})
            if data.get("broker_bill"):
                from apps.sales.brokers import BrokerBill

                on = record_or_404(BrokerBill, data.get("broker_bill"), "broker_bill")
            else:
                on = record_or_404(TdsDeduction, data.get("deduction"), "deduction")
            charge = book_interest(on, kind, account, on_date=day)
        return Response(self.get_serializer(charge).data, status=201)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        takes_only(request.data, "date")
        charge = self.get_object()
        charge.reverse(on_date=request.data.get("date") or None)
        return Response(self.get_serializer(TdsCharge.objects.get(pk=charge.pk)).data)

    @action(detail=False, methods=["post"])
    def pay(self, request):
        """
        {section, date, bank_account, challan_number, bsr_code, amount}: the interest and fees booked under the
        section and not paid, over by one challan, the amount as the counterfoil shows it (challans.pay_over).
        """
        takes_only(request.data, "section", "date", "bank_account", "challan_number", "bsr_code", "amount")
        data = request.data
        section = record_or_404(TdsSection, data.get("section"), "section")
        bank = record_or_404(Account, data.get("bank_account"), "bank_account")
        required(data, "date", "challan_number", "bsr_code", "amount")
        challan = TdsChallan.pay_charges(section, data["date"], bank, str(data["challan_number"]).strip(),
                                         str(data["bsr_code"]).strip(), amount=money_amount(data, "amount"))
        return Response(TdsChallanSerializer(challan, context=self.get_serializer_context()).data, status=201)

    @action(detail=False, methods=["get"])
    def fee(self, request):
        """?form=&quarter_start=&as_of=: the s.234E fee one statement comes to, filed or not."""
        form, start = request.query_params.get("form"), to_date(request.query_params.get("quarter_start"))
        if form not in dict(STATEMENT_CHOICES) or start is None:
            raise DRFValidationError({"form": ["Give the form and the quarter's first day."]})
        return Response(fee_owed(form, start, to_date(request.query_params.get("as_of")) or None))
