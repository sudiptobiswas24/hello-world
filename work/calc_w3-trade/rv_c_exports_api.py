"""
Export papers over the API (L20): each export invoice with its papers, its shipping bill, the bank's eBRC for money
realised, the FEMA period, the proceeds still owed, and the IGST refund claims with the refunds customs paid.
"""

from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounting.models import Account, Payment
from apps.core.api import ModelSerializer, money_amount, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import to_date
from apps.core.permissions import RequiredPermission

from .exports import (
    EXPORTS, PAPERS_READ, ClaimStatus, ExportIgst, ExportRealisation, IgstRefundClaim, IgstRefundClaimLine,
    IgstRefundReceipt, RealisationPeriod, ShippingBill, claim_back, papers, proceeds,
)
from .exports import realise as apply_and_certify
from .exports import receive as book_refund
from .exports import write_off as write_off_refund
from .models import INVOICE_FIGURES, Invoice
from .scoping import UNLIMITED, CustomerScopedMixin, carried_by, rep_limit


def _day(value, name):
    """A date a request sent, refused beside its field in words (to_date says how to write it)."""
    from django.core.exceptions import ValidationError

    try:
        return to_date(value)
    except ValidationError as exc:
        raise DRFValidationError({name: exc.messages}) from None


# -- Each export invoice with its papers --------------------------------------------------------------------------


class ExportInvoiceSerializer(ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True, default="")
    total = serializers.SerializerMethodField()
    igst = serializers.SerializerMethodField()
    igst_claimed_back = serializers.SerializerMethodField()
    igst_on_buyer = serializers.SerializerMethodField()
    billed = serializers.SerializerMethodField()
    realised = serializers.SerializerMethodField()
    outstanding = serializers.SerializerMethodField()
    shipping_bill = serializers.SerializerMethodField()
    shipping_bill_text = serializers.SerializerMethodField()
    shipped_on = serializers.SerializerMethodField()
    from_the_invoice = serializers.SerializerMethodField()
    due_by = serializers.SerializerMethodField()
    period = serializers.SerializerMethodField()
    period_confirmed = serializers.SerializerMethodField()
    days_overdue = serializers.SerializerMethodField()
    ebrcs = serializers.SerializerMethodField()
    moves_goods = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = ["id", "number", "invoice_date", "customer", "customer_name", "currency_code", "exchange_rate",
                  "total", "igst", "igst_claimed_back", "igst_on_buyer", "billed", "realised", "outstanding",
                  "shipping_bill", "shipping_bill_text", "shipped_on", "from_the_invoice", "due_by", "period",
                  "period_confirmed", "days_overdue", "ebrcs", "moves_goods", "debits"]
        read_only_fields = fields

    def _papers(self, invoice):
        if not hasattr(invoice, "_papers"):
            invoice._papers = papers(invoice)
        return invoice._papers

    def get_total(self, invoice):
        return invoice.total()

    def get_moves_goods(self, invoice):
        return invoice.moves_goods()

    def get_igst(self, invoice):
        return self._papers(invoice)["igst"]

    def get_igst_claimed_back(self, invoice):
        return self._papers(invoice)["igst_claimed_back"]

    def get_igst_on_buyer(self, invoice):
        return self._papers(invoice)["igst_on_buyer"]

    def get_billed(self, invoice):
        return self._papers(invoice)["billed"]

    def get_realised(self, invoice):
        return self._papers(invoice)["realised"]

    def get_outstanding(self, invoice):
        return self._papers(invoice)["outstanding"]

    def get_shipping_bill(self, invoice):
        return self._papers(invoice)["shipping_bill"]

    def get_shipping_bill_text(self, invoice):
        return self._papers(invoice)["shipping_bill_text"]

    def get_shipped_on(self, invoice):
        return self._papers(invoice)["shipped_on"]

    def get_from_the_invoice(self, invoice):
        return self._papers(invoice)["from_the_invoice"]

    def get_due_by(self, invoice):
        return self._papers(invoice)["due_by"]

    def get_period(self, invoice):
        return self._papers(invoice)["period"]

    def get_period_confirmed(self, invoice):
        return self._papers(invoice)["period_confirmed"]

    def get_days_overdue(self, invoice):
        return self._papers(invoice)["days_overdue"]

    def get_ebrcs(self, invoice):
        return self._papers(invoice)["ebrcs"]


class ExportInvoiceViewSet(CustomerScopedMixin, AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """
    Posted invoices to buyers abroad, each with its papers (sales.exports.papers): read where the invoice may be
    read, and its packing list and certificate of origin printed.
    """

    serializer_class = ExportInvoiceSerializer
    queryset = (Invoice.objects.filter(**EXPORTS).select_related("customer", "currency", "shipping_bill")
                .prefetch_related(*INVOICE_FIGURES, *PAPERS_READ))
    filter_fields = ["customer", "currency"]
    search_fields = ["number", "customer__code", "customer__name", "shipping_bill__sb_number"]
    date_field = "invoice_date"
    ordering_fields = ["invoice_date", "number"]
    action_permission_map = {
        "packing_list": "sales.view_invoice",
        "certificate_of_origin": "sales.view_invoice",
    }

    # Named "packing", not "packing-list": a route name ending "-list" reads as a collection to the screens' check.
    @action(detail=True, methods=["get"], url_name="packing")
    def packing_list(self, request, pk=None):
        """What each package of the export holds and weighs, from the deliveries the invoice billed (PDF)."""
        from .exports_pdf import packing_list_pdf

        return packing_list_pdf(self.get_object())

    @action(detail=True, methods=["get"])
    def certificate_of_origin(self, request, pk=None):
        """The exporter's application for a certificate of origin, for the chamber to certify (PDF)."""
        from .exports_pdf import certificate_of_origin_pdf

        return certificate_of_origin_pdf(self.get_object())


class ExportProceedsViewSet(viewsets.ViewSet):
    """
    GET /api/sales/export-proceeds/?as_of=&show=overdue|open&customer=: export proceeds to realisation, the
    earliest due first, as they stood on the day asked (today at the plant by default).
    """

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "sales.view_exportrealisation"

    def list(self, request):
        params = request.query_params
        as_of = _day(params.get("as_of"), "as_of") or timezone.localdate()
        show = params.get("show") or ""
        if show not in ("", "overdue", "open"):
            raise DRFValidationError({"show": ["Show every export, those still owing (open) or those overdue."]})
        customer = params.get("customer") or None
        if customer is not None and not str(customer).isdigit():
            raise DRFValidationError({"customer": ["Give the customer's number."]})
        return Response(proceeds(request.user, as_of=as_of, overdue_only=show == "overdue",
                                 open_only=show == "open", customer=customer))


class ExportIgstSerializer(ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    note_number = serializers.CharField(source="note.number", read_only=True, default="")
    account_name = serializers.StringRelatedField(source="account")

    class Meta:
        model = ExportIgst
        fields = ["id", "invoice", "invoice_number", "note", "note_number", "amount", "base", "date", "account",
                  "account_name", "journal_entry"]
        read_only_fields = fields


class ExportIgstViewSet(CustomerScopedMixin, AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """
    IGST on exports moved off the buyer to the refund customs owe, and given back by credit notes: made as each
    invoice or note posts. `claim` moves what an invoice posted without (no refund account named then).
    """

    customer_path = "invoice__customer"
    serializer_class = ExportIgstSerializer
    queryset = ExportIgst.objects.select_related("invoice__customer", "note", "account")
    filter_fields = ["invoice", "note"]
    search_fields = ["invoice__number", "note__number"]
    date_field = "date"
    ordering_fields = ["date"]
    action_permission_map = {"claim": "sales.add_exportigst"}

    @action(detail=False, methods=["post"])
    def claim(self, request):
        """{invoice, date}: the IGST still on the buyer's account moved to the refund receivable now named."""
        takes_only(request.data, "date", "invoice")
        invoice = record_or_404(Invoice, request.data.get("invoice"), "invoice")
        rep = rep_limit(request.user)
        if rep is not UNLIMITED and not Invoice.objects.filter(carried_by(rep, "customer"), pk=invoice.pk).exists():
            raise DRFValidationError({"invoice": ["Not one of the invoices you can see."]})
        row = claim_back(invoice, on_date=_day(request.data.get("date"), "date"), by=request.user)
        return Response(self.get_serializer(row).data, status=201)


# -- The shipping bill --------------------------------------------------------------------------------------------


class ShippingBillSerializer(ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    invoice_date = serializers.DateField(source="invoice.invoice_date", read_only=True)
    customer_name = serializers.CharField(source="invoice.customer.name", read_only=True)
    currency_code = serializers.CharField(source="invoice.currency.code", read_only=True, default="")
    fob_inr = serializers.SerializerMethodField()

    class Meta:
        model = ShippingBill
        fields = ["id", "invoice", "invoice_number", "invoice_date", "customer_name", "sb_number", "sb_date",
                  "port_code", "fob", "customs_rate", "currency_code", "fob_inr", "filed_under"]

    def get_fob_inr(self, bill):
        """The FOB in rupees at the customs rate: what incentives and licences count (L37)."""
        return bill.fob_inr()


class ShippingBillViewSet(CustomerScopedMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    """Customs' shipping bill on a posted export invoice: typed again or taken off until a return or a claim read it."""

    customer_path = "invoice__customer"
    serializer_class = ShippingBillSerializer
    queryset = ShippingBill.objects.select_related("invoice__customer", "invoice__currency")
    filter_fields = ["invoice", "port_code", "filed_under"]
    search_fields = ["sb_number", "port_code", "invoice__number", "invoice__customer__name"]
    date_field = "sb_date"
    ordering_fields = ["sb_date", "sb_number"]


# -- Realisation: the bank's eBRC ---------------------------------------------------------------------------------


class ExportRealisationSerializer(ModelSerializer):
    invoice = serializers.IntegerField(source="allocation.invoice_id", read_only=True)
    invoice_number = serializers.CharField(source="allocation.invoice.number", read_only=True)
    customer_name = serializers.CharField(source="allocation.invoice.customer.name", read_only=True)
    payment_number = serializers.CharField(source="allocation.payment.number", read_only=True)
    currency_code = serializers.CharField(source="allocation.invoice.currency.code", read_only=True, default="")
    amount = serializers.DecimalField(source="allocation.amount", max_digits=18, decimal_places=2, read_only=True)
    applied_on = serializers.DateField(source="allocation.date", read_only=True)
    document_base = serializers.DecimalField(source="allocation.document_base", max_digits=18, decimal_places=2,
                                             read_only=True)
    payment_base = serializers.DecimalField(source="allocation.payment_base", max_digits=18, decimal_places=2,
                                            read_only=True)
    exchange_difference = serializers.SerializerMethodField()

    class Meta:
        model = ExportRealisation
        fields = ["id", "allocation", "invoice", "invoice_number", "customer_name", "payment_number",
                  "currency_code", "amount", "applied_on", "document_base", "payment_base", "exchange_difference",
                  "ebrc_number", "ebrc_date", "applied_here"]
        read_only_fields = ["applied_here"]

    def get_exchange_difference(self, row):
        """What the bank's rupees came to against what the invoice booked for the part: a gain, or a loss below 0."""
        allocation = row.allocation
        if allocation.payment_base is None or allocation.document_base is None:
            return None
        return allocation.payment_base - allocation.document_base


class ExportRealisationViewSet(CustomerScopedMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    The eBRC for money realised against an export invoice: recorded against a receipt already applied, or with the
    receipt applied here (realise). Withdrawn, what it applied goes with it and its exchange difference is reversed.
    """

    customer_path = "allocation__invoice__customer"
    serializer_class = ExportRealisationSerializer
    queryset = ExportRealisation.objects.select_related(
        "allocation__invoice__customer", "allocation__invoice__currency", "allocation__payment")
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    filter_fields = ["allocation__invoice", "applied_here"]
    search_fields = ["ebrc_number", "allocation__invoice__number", "allocation__payment__number"]
    date_field = "ebrc_date"
    ordering_fields = ["ebrc_date", "ebrc_number"]
    action_permission_map = {"realise": "sales.add_exportrealisation"}

    @action(detail=False, methods=["post"])
    def realise(self, request):
        """
        {invoice, payment, amount, date, ebrc_number, ebrc_date}: the receipt applied to the export invoice (its
        exchange difference booked on `date`) and the eBRC recorded against it.
        """
        takes_only(request.data, "amount", "date", "ebrc_date", "ebrc_number", "invoice", "payment")
        if not request.user.has_perm("sales.add_invoicepayment"):
            raise PermissionDenied("Applying the money takes the right to apply receipts to invoices.")
        data = request.data
        invoice = record_or_404(Invoice, data.get("invoice"), "invoice")
        rep = rep_limit(request.user)
        if rep is not UNLIMITED and not Invoice.objects.filter(carried_by(rep, "customer"), pk=invoice.pk).exists():
            raise DRFValidationError({"invoice": ["Not one of the invoices you can see."]})
        payment = record_or_404(Payment, data.get("payment"), "payment")
        amount = money_amount(data, "amount")
        if amount is None:
            raise DRFValidationError({"amount": ["Say how much of the receipt the bank realised against it."]})
        if not (data.get("ebrc_number") or "").strip():
            raise DRFValidationError({"ebrc_number": ["Give the eBRC number the bank issued."]})
        ebrc_date = _day(data.get("ebrc_date"), "ebrc_date")
        if ebrc_date is None:
            raise DRFValidationError({"ebrc_date": ["Give the eBRC's date."]})
        row = apply_and_certify(invoice, payment, amount, data.get("ebrc_number"), ebrc_date,
                                on_date=_day(data.get("date"), "date"), by=request.user)
        return Response(self.get_serializer(row).data, status=201)


class RealisationPeriodSerializer(ModelSerializer):
    class Meta:
        model = RealisationPeriod
        fields = ["id", "shipped_from", "months", "citation", "confirmed"]


class RealisationPeriodViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The FEMA period for goods shipped from a day, as dated data with its source."""

    serializer_class = RealisationPeriodSerializer
    queryset = RealisationPeriod.objects.all()
    http_method_names = ["get", "post", "patch", "head", "options"]
    search_fields = ["citation"]
    ordering_fields = ["shipped_from"]


# -- The IGST refund claim ----------------------------------------------------------------------------------------


class IgstRefundClaimSerializer(ModelSerializer):
    account_name = serializers.StringRelatedField(source="account")
    total = serializers.SerializerMethodField()
    received = serializers.SerializerMethodField()
    written_off = serializers.SerializerMethodField()
    left = serializers.SerializerMethodField()

    class Meta:
        model = IgstRefundClaim
        fields = ["id", "number", "claim_date", "note", "status", "account", "account_name", "voided_on",
                  "void_reason", "total", "received", "written_off", "left"]
        read_only_fields = ["number", "status", "account", "voided_on", "void_reason"]

    def get_total(self, claim):
        return claim.total()

    def get_received(self, claim):
        return claim.received()

    def get_written_off(self, claim):
        return claim.written_off()

    def get_left(self, claim):
        return claim.left()


class IgstRefundClaimViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Shipping bills whose IGST is claimed back from customs, lodged together; void while no refund stands."""

    serializer_class = IgstRefundClaimSerializer
    queryset = IgstRefundClaim.objects.select_related("account").prefetch_related("lines__receipts")
    filter_fields = ["status"]
    search_fields = ["number", "note", "lines__shipping_bill__sb_number"]
    date_field = "claim_date"
    ordering_fields = ["claim_date", "number"]
    action_permission_map = {"lodge": "sales.lodge_igstrefundclaim", "void": "sales.lodge_igstrefundclaim"}

    def filter_queryset(self, queryset):
        return super().filter_queryset(queryset).distinct()

    @action(detail=True, methods=["post"])
    def lodge(self, request, pk=None):
        takes_only(request.data)
        claim = self.get_object()
        claim.lodge(by=request.user)
        return Response(self.get_serializer(self.get_queryset().get(pk=claim.pk)).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        """{reason, date}: its shipping bills free for another claim."""
        takes_only(request.data, "date", "reason")
        claim = self.get_object()
        claim.void(reason=request.data.get("reason") or "", on_date=_day(request.data.get("date"), "date"))
        return Response(self.get_serializer(self.get_queryset().get(pk=claim.pk)).data)


class IgstRefundClaimLineSerializer(ModelSerializer):
    sb_number = serializers.CharField(source="shipping_bill.sb_number", read_only=True)
    sb_date = serializers.DateField(source="shipping_bill.sb_date", read_only=True)
    port_code = serializers.CharField(source="shipping_bill.port_code", read_only=True)
    invoice = serializers.IntegerField(source="shipping_bill.invoice_id", read_only=True)
    invoice_number = serializers.CharField(source="shipping_bill.invoice.number", read_only=True)
    customer_name = serializers.CharField(source="shipping_bill.invoice.customer.name", read_only=True)
    igst_now = serializers.SerializerMethodField()
    received = serializers.SerializerMethodField()
    written_off = serializers.SerializerMethodField()
    left = serializers.SerializerMethodField()

    class Meta:
        model = IgstRefundClaimLine
        fields = ["id", "claim", "shipping_bill", "sb_number", "sb_date", "port_code", "invoice", "invoice_number",
                  "customer_name", "igst", "igst_now", "received", "written_off", "left"]
        read_only_fields = ["igst"]

    def get_igst_now(self, line):
        """What its invoice has claimed back now: below the claimed IGST where a credit note came after lodging."""
        return line.igst_now() if line.claim.status != ClaimStatus.DRAFT else line.igst

    def get_received(self, line):
        return line.received()

    def get_written_off(self, line):
        return line.written_off()

    def get_left(self, line):
        return line.left()


class IgstRefundClaimLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    serializer_class = IgstRefundClaimLineSerializer
    queryset = IgstRefundClaimLine.objects.select_related(
        "claim", "shipping_bill__invoice__customer").prefetch_related("receipts")
    http_method_names = ["get", "post", "delete", "head", "options"]
    filter_fields = ["claim", "shipping_bill"]
    search_fields = ["shipping_bill__sb_number", "shipping_bill__invoice__number"]
    ordering_fields = ["id"]


class IgstRefundReceiptSerializer(ModelSerializer):
    claim = serializers.IntegerField(source="line.claim_id", read_only=True)
    claim_number = serializers.CharField(source="line.claim.number", read_only=True)
    sb_number = serializers.CharField(source="line.shipping_bill.sb_number", read_only=True)
    bank_account_name = serializers.StringRelatedField(source="bank_account")
    reversed = serializers.SerializerMethodField()

    class Meta:
        model = IgstRefundReceipt
        fields = ["id", "line", "claim", "claim_number", "sb_number", "kind", "amount", "date", "bank_account",
                  "bank_account_name", "reference", "reason", "journal_entry", "reversed_entry", "reversed"]
        read_only_fields = fields

    def get_reversed(self, row):
        return row.reversed_entry_id is not None


class IgstRefundReceiptViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """
    A refund customs paid against a claimed shipping bill, booked to the bank, or what they rejected, written off;
    each reversed when booked wrong.
    """

    serializer_class = IgstRefundReceiptSerializer
    queryset = IgstRefundReceipt.objects.select_related("line__claim", "line__shipping_bill", "bank_account")
    filter_fields = ["line", "line__claim", "kind", "reversed_entry__isnull"]
    search_fields = ["reference", "reason", "line__claim__number", "line__shipping_bill__sb_number"]
    date_field = "date"
    ordering_fields = ["date"]
    # Writing off what customs rejected is the receivables desk's, as booking what they paid is (and as the
    # incentives' write-off shares its receipt's permission).
    action_permission_map = {"receive": "sales.add_igstrefundreceipt", "write_off": "sales.add_igstrefundreceipt",
                             "reverse": "sales.change_igstrefundreceipt"}

    @action(detail=False, methods=["post"])
    def receive(self, request):
        """{line, amount, bank_account, date, reference}: Dr bank / Cr IGST refund receivable."""
        takes_only(request.data, "amount", "bank_account", "date", "line", "reference")
        data = request.data
        line = record_or_404(IgstRefundClaimLine, data.get("line"), "line")
        bank = record_or_404(Account, data.get("bank_account"), "bank_account")
        amount = money_amount(data, "amount")
        if amount is None:
            raise DRFValidationError({"amount": ["Say how much customs refunded."]})
        row = book_refund(line, amount, bank, on_date=_day(data.get("date"), "date"),
                          reference=(data.get("reference") or "").strip()[:64], by=request.user)
        return Response(self.get_serializer(row).data, status=201)

    @action(detail=False, methods=["post"])
    def write_off(self, request):
        """{line, account, amount, date, reason}: what customs rejected, Dr account / Cr IGST refund receivable;
        no amount, all the line has left."""
        takes_only(request.data, "account", "amount", "date", "line", "reason")
        data = request.data
        line = record_or_404(IgstRefundClaimLine, data.get("line"), "line")
        account = record_or_404(Account, data.get("account"), "account")
        row = write_off_refund(line, account, reason=data.get("reason") or "", amount=money_amount(data, "amount"),
                               on_date=_day(data.get("date"), "date"), by=request.user)
        return Response(self.get_serializer(row).data, status=201)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """{date}: booked wrong, a refund or a write-off, its entry reversed; the line owes it again."""
        takes_only(request.data, "date")
        row = self.get_object()
        row.reverse(on_date=_day(request.data.get("date"), "date"))
        return Response(self.get_serializer(row).data)
