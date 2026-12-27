import datetime
import re
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.generics import get_object_or_404
from django.http import HttpResponse
from django.http.response import HttpResponseBase
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from django.db.models import Count

from apps.core.api import flag, takes_only

from . import einvoice, ewaybill
from .gstr2b import Gstr2bStatement, keep, reconcile
from .serializers import (
    BlockedCreditSerializer, CreditReversalSerializer, EInvoiceSerializer, GstSetOffSerializer, EwayBillSerializer, GstLedgersSerializer,
    Gstr2bStatementSerializer)

from .models import GstLedgers
from .reversals import BlockedCredit, CreditReversal
from .setoff import GstSetOff
from .returns import gstr1_json, gstr1_json_text, month, reported
from apps.core.audit import AuditableViewSetMixin, RowHeldViewSetMixin


class CanCompileReturns(BasePermission):
    """A return shows every customer's and vendor's figures for a month:
    its own permission, not whoever can read an invoice."""

    def has_permission(self, request, view):
        return request.user.has_perm("gst.compile_returns")


class ReturnView(APIView):
    """GET ?period=YYYY-MM. Compiled on each request from the posted
    documents until the month's filing is recorded; then as filed
    (returns.reported, O386). Nothing is filed from here."""

    permission_classes = [IsAuthenticated, CanCompileReturns]
    name = None

    def compile(self, period):
        return reported(self.name, period)

    def get(self, request):
        period = request.query_params.get("period")
        if not period:
            raise DRFValidationError(["Give a period as YYYY-MM."])
        try:
            month(period)
            result = self.compile(period)
            return result if isinstance(result, HttpResponseBase) else Response(result)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)


class Gstr1View(ReturnView):
    name = "gstr1"


class Gstr1JsonView(ReturnView):
    """The offline tool's shape — validate it there before uploading."""

    name = "gstr1"

    def compile(self, period):
        # Written here, not by the API's renderer: that sends a Decimal as a string, and the tool reads numbers;
        # json would send a float. Each amount goes out as the exact number it is (O728).
        # And only a file in the tool's shape (gstr1_schema, O535): one the tool would refuse is said here, where
        # the month can still be corrected, not at the portal.
        from .gstr1_schema import problems

        payload = gstr1_json(reported(self.name, period))
        found = problems(payload)
        if found:
            raise DjangoValidationError(["The file would leave the offline tool's shape:", *found[:20]])
        return HttpResponse(gstr1_json_text(payload), content_type="application/json")


class Gstr3bView(ReturnView):
    name = "gstr3b"


class CreditLedgerView(APIView):
    """GET ?from=YYYY-MM&to=YYYY-MM: the input credit each filed GSTR-3B of those months claimed, by month (itc.py)."""

    permission_classes = [IsAuthenticated, CanCompileReturns]

    def get(self, request):
        from .itc import ledger

        asked = {key: request.query_params.get(key) for key in ("from", "to")}
        try:
            for value in asked.values():
                if not re.fullmatch(r"\d{4}-\d{2}", value or ""):
                    raise DjangoValidationError(value)
                month(value)
        except DjangoValidationError:
            raise DRFValidationError({"from": ["Give from and to as YYYY-MM."]})
        return Response(ledger(asked["from"], asked["to"]))


class Itc04View(APIView):
    """GET ?start=YYYY-MM-DD&end=YYYY-MM-DD: the half-year or year asked for."""

    permission_classes = [IsAuthenticated, CanCompileReturns]

    def get(self, request):
        from .itc04 import itc04

        try:
            start = datetime.date.fromisoformat(request.query_params.get("start", ""))
            end = datetime.date.fromisoformat(request.query_params.get("end", ""))
        except ValueError:
            raise DRFValidationError(["Give start and end as YYYY-MM-DD."])
        try:
            return Response(itc04(start, end))
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)


class Gstr2bStatementViewSet(RowHeldViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin,
                             viewsets.GenericViewSet):
    """
    The months' GSTR-2B files as kept. `upload` keeps one (POST text,
    period, replace); a kept month is deleted to be taken again. The
    returns' permission throughout: a 2B names every supplier's figures.
    """

    queryset = Gstr2bStatement.objects.select_related("created_by").annotate(line_count=Count("lines"))
    serializer_class = Gstr2bStatementSerializer
    permission_classes = [IsAuthenticated, CanCompileReturns]
    filter_fields = ["period"]
    ordering_fields = ["period"]

    @action(detail=False, methods=["post"])
    def upload(self, request):
        takes_only(request.data, "period", "replace", "text")
        text = request.data.get("text") or ""
        if not text.strip():
            raise DRFValidationError({"text": ["Give the file's text."]})
        statement, skipped = keep(str(request.data.get("period") or ""), text, user=request.user,
                                  replace=flag(request.data, "replace", False))
        data = self.get_serializer(self.get_queryset().get(pk=statement.pk)).data
        data["skipped"] = skipped
        return Response(data, status=201)


class Gstr2bMatchView(APIView):
    """GET ?period=YYYY-MM: the month's 2B against the year's posted bills (gstr2b.reconcile)."""

    permission_classes = [IsAuthenticated, CanCompileReturns]

    def get(self, request):
        period = request.query_params.get("period")
        if not period:
            raise DRFValidationError(["Give a period as YYYY-MM."])
        try:
            return Response(reconcile(period))
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)


def _moment(value, what):
    """An ISO date and time from the portal's answer; naive is read as local time."""
    if value in (None, ""):
        return None
    parsed = parse_datetime(str(value))
    if parsed is None:
        raise DRFValidationError([f"{what} is not a date and time (YYYY-MM-DDTHH:MM)."])
    return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed


class EInvoiceViewSet(RowHeldViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                      mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """
    POST {invoice} builds the payload to register (again, until the portal
    has answered). Through the GSP (gst.portal): register/ sends it and keeps
    the answer; cancel-on-portal/ cancels the IRN (the GST Officer's, as
    cancel/ is), and follow-cancellation/ posts the credit note that follows
    it (whoever posts invoices, as record_cancellation/ is). By hand:
    record/ keeps the portal's answer, checked against it; cancel/ builds the
    cancellation and record_cancellation/ keeps its answer.
    """

    queryset = einvoice.EInvoice.objects.select_related("invoice")
    serializer_class = EInvoiceSerializer
    filter_fields = ["invoice"]
    search_fields = ["invoice__number", "irn", "ack_number"]
    # Recording the portal's cancellation posts a full credit note: whoever posts invoices does it,
    # not the officer who files the return and books nothing (review F8). Through the GSP the same two
    # steps: the officer cancels the IRN, whoever posts invoices follows it in the books (review of w3-gst:
    # one call checking only the right to post let the AR Manager cancel an IRN alone).
    action_permission_map = {"record": "gst.change_einvoice", "cancel": "gst.change_einvoice",
                             "record_cancellation": "sales.post_invoice", "register": "gst.change_einvoice",
                             "cancel_on_portal": "gst.change_einvoice", "follow_cancellation": "sales.post_invoice"}

    @action(detail=True, methods=["post"])
    def register(self, request, pk=None):
        """{}: send the payload to the portal through the GSP and keep its answer (gst.portal)."""
        from .portal import register_einvoice

        takes_only(request.data)
        return Response(EInvoiceSerializer(register_einvoice(self.get_object())).data)

    @action(detail=True, methods=["post"], url_path="cancel-on-portal")
    def cancel_on_portal(self, request, pk=None):
        """
        {reason, remarks}: cancel the IRN through the GSP, within 24 hours. The GST Officer's, as building the
        cancellation by hand is. The books follow it by the full credit note in the same call only for someone who
        may post invoices too; otherwise whoever posts invoices follows it (follow-cancellation/).
        """
        from .portal import cancel_einvoice

        takes_only(request.data, "reason", "remarks")
        record = cancel_einvoice(self.get_object(), str(request.data.get("reason", "")),
                                 str(request.data.get("remarks", "")),
                                 follow=request.user.has_perm("sales.post_invoice"))
        return Response(EInvoiceSerializer(record).data)

    @action(detail=True, methods=["post"], url_path="follow-cancellation")
    def follow_cancellation(self, request, pk=None):
        """
        {}: the books follow the cancellation the portal made through the GSP, by the full credit note. Needs the
        right to post invoices and to read e-invoices, as recording one by hand does.
        """
        from .portal import follow_einvoice_cancellation

        if not request.user.has_perm("gst.view_einvoice"):
            raise PermissionDenied("Following a cancellation needs the e-invoices as well as the right to post.")
        takes_only(request.data)
        return Response(EInvoiceSerializer(follow_einvoice_cancellation(self.get_object())).data)

    def create(self, request):
        from apps.sales.models import Invoice

        takes_only(request.data, "invoice")
        invoice = get_object_or_404(Invoice, pk=request.data.get("invoice"))
        return Response(EInvoiceSerializer(einvoice.prepare(invoice)).data, status=201)

    @action(detail=True, methods=["post"])
    def record(self, request, pk=None):
        takes_only(request.data, "irn", "ack_number", "ack_date", "signed_qr")
        record = self.get_object()
        record.record(
            irn=request.data.get("irn"), ack_number=request.data.get("ack_number"),
            ack_date=_moment(request.data.get("ack_date"), "The acknowledgement date"),
            signed_qr=str(request.data.get("signed_qr", "")),
        )
        return Response(EInvoiceSerializer(record).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """{reason (1 duplicate, 2 data entry mistake, 3 order cancelled, 4 others), remarks}: the request to send."""
        takes_only(request.data, "reason", "remarks")
        record = self.get_object()
        record.cancellation(str(request.data.get("reason", "")), str(request.data.get("remarks", "")))
        return Response(EInvoiceSerializer(record).data)

    @action(detail=True, methods=["post"])
    def record_cancellation(self, request, pk=None):
        """
        The portal's answer to the cancellation, {irn, cancelled_at} (its Irn and CancelDate): the books
        reverse the invoice by a full credit note. Needs the right to post invoices and to read e-invoices.
        """
        if not request.user.has_perm("gst.view_einvoice"):
            raise PermissionDenied("Recording a cancellation needs the e-invoices as well as the right to post.")
        takes_only(request.data, "irn", "cancelled_at")
        record = self.get_object()
        answered = str(request.data.get("irn") or "").strip().lower()
        if answered != record.irn:
            raise DRFValidationError({"irn": [
                f"The portal's answer names IRN {answered or 'none'}; this e-invoice's is {record.irn}. Give the "
                "IRN and the cancellation date the portal returned."]})
        record.record_cancellation(_moment(request.data.get("cancelled_at"), "The cancellation date"))
        return Response(EInvoiceSerializer(record).data)


# What an e-way bill is drafted from (POST), every key create() reads (O574).
EWAY_BILL_TAKES = ("invoice", "challan", "delivery", "carried_on", "declared_value", "mode", "distance_km",
                   "transporter_id", "transporter_name", "vehicle_number", "vehicle_type", "transport_doc_number",
                   "transport_doc_date")


class EwayBillViewSet(RowHeldViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                      mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """
    POST {invoice | challan | delivery (with declared_value), carried_on, mode, distance_km, transporter_id,
    transporter_name, vehicle_number, vehicle_type, transport_doc_number,
    transport_doc_date} builds the payload, and refuses any other key; record/ keeps the number the
    portal gave; cancel/ within 24 hours of it.
    """

    queryset = ewaybill.EwayBill.objects.select_related("invoice", "challan", "delivery", "carried_on")
    serializer_class = EwayBillSerializer
    filter_fields = ["invoice", "delivery", "challan", "carried_on"]
    search_fields = ["number", "vehicle_number", "invoice__number", "transporter_name", "carried_on__number"]
    action_permission_map = {"record": "gst.change_ewaybill", "cancel": "gst.change_ewaybill",
                             "consignments": "gst.view_ewaybill", "lacking": "gst.view_ewaybill",
                             # Where a posted invoice's goods went is recorded by whoever makes its bill.
                             "record_where_it_went": "gst.add_ewaybill",
                             "withdraw_where_it_went": "gst.change_ewaybill",
                             # Through the GSP (gst.portal), and the same changes recorded by hand.
                             "generate": "gst.change_ewaybill", "cancel_on_portal": "gst.change_ewaybill",
                             "extend": "gst.change_ewaybill", "update_vehicle": "gst.change_ewaybill",
                             "record_extension": "gst.change_ewaybill", "record_vehicle": "gst.change_ewaybill"}

    def create(self, request):
        from apps.manufacturing.jobwork import JobWorkChallan
        from apps.sales.models import Delivery, Invoice

        data = request.data
        takes_only(data, *EWAY_BILL_TAKES)
        named = [key for key in ("invoice", "challan", "delivery") if data.get(key)]
        if len(named) != 1:
            raise DRFValidationError(["Name an invoice, a challan or a delivery: one of them."])
        model = {"invoice": Invoice, "challan": JobWorkChallan, "delivery": Delivery}[named[0]]
        document = get_object_or_404(model, pk=data[named[0]])
        doc_date = data.get("transport_doc_date")
        if doc_date and parse_date(str(doc_date)) is None:
            raise DRFValidationError(["The transport document's date is YYYY-MM-DD."])
        carried_on = (get_object_or_404(Delivery, pk=data["carried_on"]) if data.get("carried_on") else None)
        bill = ewaybill.prepare(
            document, carried_on=carried_on,
            mode=str(data.get("mode", ewaybill.TransportMode.ROAD)),
            distance_km=data.get("distance_km", 0),
            transporter_id=data.get("transporter_id", ""),
            transporter_name=data.get("transporter_name", ""),
            vehicle_number=data.get("vehicle_number", ""),
            vehicle_type=data.get("vehicle_type", ewaybill.VehicleType.REGULAR),
            transport_doc_number=data.get("transport_doc_number", ""),
            transport_doc_date=parse_date(str(doc_date)) if doc_date else None,
            declared_value=data.get("declared_value"),
        )
        return Response(EwayBillSerializer(bill).data, status=201)

    @action(detail=False, methods=["get"])
    def consignments(self, request):
        """?invoice=: the trucks an invoice went on, each with its share of the invoice and its bill, if made."""
        from apps.sales.models import Invoice

        invoice = get_object_or_404(Invoice, pk=request.query_params.get("invoice") or 0)
        rows = []
        for delivery in ewaybill.consignments(invoice):
            row = {"delivery": delivery.pk, "number": delivery.number, "delivery_date": delivery.delivery_date,
                   "vehicle_number": delivery.vehicle_number, "lr_number": delivery.lr_number,
                   "transporter_name": delivery.transporter.name if delivery.transporter_id else ""}
            try:
                payload, needed, because = ewaybill._invoice_payload(invoice, delivery)
            except DjangoValidationError as refused:
                row["refused"] = " ".join(refused.messages)
            else:
                row |= {"document_type": payload["docType"], "document_number": payload["docNo"],
                        "taxable": Decimal(str(payload["totalValue"])), "value": Decimal(str(payload["totInvValue"])),
                        "required": needed, "required_because": because}
            standing = ewaybill.EwayBill.objects.filter(carried_on=delivery, cancelled_at__isnull=True).first()
            row["eway_bill"] = standing.pk if standing else None
            row["eway_bill_number"] = standing.number if standing else ""
            rows.append(row)
        return Response(rows)

    @action(detail=False, methods=["get"])
    def lacking(self, request):
        """Posted invoices no e-way bill can be made for until where their goods went is recorded (O544, O545)."""
        return Response([{"invoice": invoice.pk, "number": invoice.number, "invoice_date": invoice.invoice_date,
                          "customer_name": invoice.customer.name, "export": invoice.party_registration == "overseas",
                          "why": why} for invoice, why in ewaybill.lacking_where_they_went()])

    @action(detail=False, methods=["post"], url_path="record-where-it-went")
    def record_where_it_went(self, request):
        """{invoice, state | port_address}: on a posted invoice, the state delivered in or, an export, its port."""
        from apps.core.models import Address
        from apps.sales.models import Invoice

        takes_only(request.data, "invoice", "state", "port_address")
        invoice = get_object_or_404(Invoice, pk=request.data.get("invoice") or 0)
        port = (get_object_or_404(Address, pk=request.data["port_address"])
                if request.data.get("port_address") else None)
        invoice.record_where_it_went(request.user, state=str(request.data.get("state") or ""), port_address=port)
        return Response(_where_it_went(invoice))

    @action(detail=False, methods=["post"], url_path="withdraw-where-it-went")
    def withdraw_where_it_went(self, request):
        from apps.sales.models import Invoice

        takes_only(request.data, "invoice")
        invoice = get_object_or_404(Invoice, pk=request.data.get("invoice") or 0)
        invoice.withdraw_where_it_went()
        return Response(_where_it_went(invoice))

    @action(detail=True, methods=["post"])
    def record(self, request, pk=None):
        takes_only(request.data, "number", "generated_at", "valid_until")
        bill = self.get_object()
        bill.record(
            number=request.data.get("number"),
            generated_at=_moment(request.data.get("generated_at"), "The generation time"),
            valid_until=_moment(request.data.get("valid_until"), "The expiry"),
        )
        return Response(EwayBillSerializer(bill).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        takes_only(request.data, "reason", "remarks")
        bill = self.get_object()
        bill.cancel(str(request.data.get("reason", "")), str(request.data.get("remarks", "")))
        return Response(EwayBillSerializer(bill).data)

    @action(detail=True, methods=["post"])
    def generate(self, request, pk=None):
        """{}: send the payload to the portal through the GSP and keep the number and validity it gives."""
        from .portal import generate_eway_bill

        takes_only(request.data)
        return Response(EwayBillSerializer(generate_eway_bill(self.get_object())).data)

    @action(detail=True, methods=["post"], url_path="cancel-on-portal")
    def cancel_on_portal(self, request, pk=None):
        """{reason, remarks}: cancel it through the GSP, within 24 hours of generation."""
        from .portal import cancel_eway_bill

        takes_only(request.data, "reason", "remarks")
        bill = cancel_eway_bill(self.get_object(), str(request.data.get("reason", "")),
                                str(request.data.get("remarks", "")))
        return Response(EwayBillSerializer(bill).data)

    @action(detail=True, methods=["post"])
    def extend(self, request, pk=None):
        """{EXTENSION_TAKES}: extend it through the GSP, within 8 hours either side of its expiry."""
        from .portal import extend_eway_bill

        takes_only(request.data, *EXTENSION_TAKES)
        bill = extend_eway_bill(self.get_object(), **_road_change(request.data, EXTENSION_TAKES))
        return Response(EwayBillSerializer(bill).data)

    @action(detail=True, methods=["post"], url_path="update-vehicle")
    def update_vehicle(self, request, pk=None):
        """{VEHICLE_TAKES}: Part B through the GSP, the vehicle the goods now move on."""
        from .portal import update_vehicle

        takes_only(request.data, *VEHICLE_TAKES)
        bill = update_vehicle(self.get_object(), **_road_change(request.data, VEHICLE_TAKES))
        return Response(EwayBillSerializer(bill).data)

    @action(detail=True, methods=["post"], url_path="record-extension")
    def record_extension(self, request, pk=None):
        """{EXTENSION_TAKES, at, valid_until}: an extension made on the portal by hand."""
        takes_only(request.data, *EXTENSION_TAKES, "at", "valid_until")
        bill = self.get_object()
        bill.record_extension(_moment(request.data.get("at"), "When it was extended"),
                              _moment(request.data.get("valid_until"), "The new expiry"),
                              **_road_change(request.data, EXTENSION_TAKES))
        return Response(EwayBillSerializer(ewaybill.EwayBill.objects.get(pk=bill.pk)).data)

    @action(detail=True, methods=["post"], url_path="record-vehicle")
    def record_vehicle(self, request, pk=None):
        """{VEHICLE_TAKES, at, valid_until}: a change of vehicle made on the portal by hand."""
        takes_only(request.data, *VEHICLE_TAKES, "at", "valid_until")
        bill = self.get_object()
        bill.record_vehicle(_moment(request.data.get("at"), "When the vehicle changed"),
                            _moment(request.data.get("valid_until"), "The expiry"),
                            **_road_change(request.data, VEHICLE_TAKES))
        return Response(EwayBillSerializer(ewaybill.EwayBill.objects.get(pk=bill.pk)).data)


# What a change on the road takes (gst.ewaybill vehicle_request, extension_request): every key read, any other refused.
VEHICLE_TAKES = ("vehicle_number", "reason", "remarks", "from_place", "from_state", "mode", "transport_doc_number",
                 "transport_doc_date")
EXTENSION_TAKES = ("reason", "remarks", "remaining_km", "from_place", "from_state", "from_pincode", "vehicle_number",
                   "mode", "transport_doc_number", "transport_doc_date")


def _road_change(data, takes):
    """The keys of `takes` the request gave, as the model reads them: a date as a date, the rest as text."""
    given = {}
    for key in takes:
        value = data.get(key)
        if value in (None, ""):
            continue
        if key == "transport_doc_date":
            value = parse_date(str(value))
            if value is None:
                raise DRFValidationError({key: ["A date, YYYY-MM-DD."]})
        else:
            value = str(value)
        given[key] = value
    return given


def _where_it_went(invoice):
    by = invoice.delivery_recorded_by
    return {"invoice": invoice.pk, "number": invoice.number, "delivery_state": invoice.delivery_state,
            "port": invoice.port, "recorded_at": invoice.delivery_recorded_at,
            "recorded_by": (by.get_full_name() or by.username) if by else ""}


# -- Reverse charge: the self-invoice, the payment voucher, the tax paid in cash ------------------------

from apps.accounting.models import Account, Payment  # noqa: E402
from apps.core.api import record_or_404, required  # noqa: E402
from apps.purchasing.models import Bill  # noqa: E402

from . import reverse_charge  # noqa: E402
from .serializers import GstCashPaymentSerializer, PaymentVoucherSerializer, SelfInvoiceSerializer  # noqa: E402


class SelfInvoiceViewSet(viewsets.ReadOnlyModelViewSet):
    """POST {bill, date} issues one (s.31(3)(f), Rule 47A); cancel/ {reason, date} takes it back."""

    queryset = reverse_charge.SelfInvoice.objects.select_related("bill")
    serializer_class = SelfInvoiceSerializer
    filter_fields = ["bill", "cancelled_on__isnull"]
    search_fields = ["number", "bill__number", "supplier_name"]
    date_field = "date"
    action_permission_map = {"cancel": "gst.change_selfinvoice", "awaiting": "gst.view_selfinvoice"}

    def create(self, request):
        takes_only(request.data, "bill", "date")
        bill = record_or_404(Bill, request.data.get("bill"), "bill")
        made = reverse_charge.SelfInvoice.issue(bill, on_date=request.data.get("date") or None)
        return Response(SelfInvoiceSerializer(made).data, status=201)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        takes_only(request.data, "reason", "date")
        record = self.get_object()
        record.cancel(str(request.data.get("reason", "")), on_date=request.data.get("date") or None)
        return Response(SelfInvoiceSerializer(record).data)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """The self-invoice as it was issued (Rule 46), for the file and the supplier."""
        from django.http import HttpResponse

        from .reverse_charge_documents import render_self_invoice_pdf

        record = self.get_object()
        response = HttpResponse(render_self_invoice_pdf(record), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{record.number}.pdf"'
        return response

    @action(detail=False, methods=["get"])
    def awaiting(self, request):
        """The reverse-charge supplies from unregistered suppliers with no self-invoice standing."""
        return Response([{"bill": bill.pk, "bill_number": bill.number, "vendor": bill.vendor.name,
                          "received_on": received, "due_by": last}
                         for bill, received, last in reverse_charge.awaiting_self_invoice()])


class PaymentVoucherViewSet(viewsets.ReadOnlyModelViewSet):
    """POST {payment}: a voucher for each reverse-charge bill it settles (s.31(3)(g), Rule 52)."""

    queryset = reverse_charge.PaymentVoucher.objects.select_related("bill", "payment")
    serializer_class = PaymentVoucherSerializer
    filter_fields = ["payment", "bill", "cancelled_on__isnull"]
    search_fields = ["number", "bill__number", "payment__number"]
    date_field = "date"

    action_permission_map = {"awaiting": "gst.view_paymentvoucher"}

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """The payment voucher as it was issued (Rule 52)."""
        from django.http import HttpResponse

        from .reverse_charge_documents import render_payment_voucher_pdf

        record = self.get_object()
        response = HttpResponse(render_payment_voucher_pdf(record), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{record.number}.pdf"'
        return response

    @action(detail=False, methods=["get"])
    def awaiting(self, request):
        """Payments for a reverse-charge supply with no voucher standing."""
        return Response([{"payment": row.payment_id, "payment_number": row.payment.number, "bill": row.bill_id,
                          "bill_number": row.bill.number, "amount": row.amount}
                         for row in reverse_charge.awaiting_payment_voucher()])

    def create(self, request):
        takes_only(request.data, "payment")
        payment = record_or_404(Payment, request.data.get("payment"), "payment")
        made = reverse_charge.PaymentVoucher.issue_for(payment)
        # The first made, as a record screen opens what it created; the rest are listed by number with it.
        data = PaymentVoucherSerializer(made[0]).data
        data["issued"] = [voucher.number for voucher in made]
        return Response(data, status=201)


class GstCashPaymentViewSet(viewsets.ReadOnlyModelViewSet):
    """pay/ {month, date, bank_account, cash_ledger_account, cpin}; void/ {date}; cash_ledger/ ?account=."""

    queryset = reverse_charge.GstCashPayment.objects.all()
    serializer_class = GstCashPaymentSerializer
    filter_fields = ["month", "voided_entry__isnull"]
    search_fields = ["cpin"]
    date_field = "date"
    # Voiding a challan reverses money through the bank: the bill poster's decision, as a TDS challan's (O128).
    action_permission_map = {"pay": "gst.add_gstcashpayment", "void": "purchasing.post_bill",
                             "cash_ledger": "gst.view_gstcashpayment"}

    @action(detail=False, methods=["post"])
    def pay(self, request):
        takes_only(request.data, "bank_account", "cash_ledger_account", "cpin", "date", "month")
        data = request.data
        bank = record_or_404(Account, data.get("bank_account"), "bank_account")
        ledger = record_or_404(Account, data.get("cash_ledger_account"), "cash_ledger_account")
        required(data, "month", "date", "cpin")
        payment = reverse_charge.GstCashPayment.pay(str(data["month"]), data["date"], bank, ledger, data["cpin"])
        return Response(self.get_serializer(payment).data, status=201)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "date")
        payment = self.get_object()
        payment.void(on_date=request.data.get("date") or None)
        return Response(self.get_serializer(payment).data)

    @action(detail=False, methods=["get"])
    def cash_ledger(self, request):
        """?account= for one; without it, every account a challan used as the cash ledger."""
        if not request.query_params.get("account"):
            return Response([dict(ledger, account=ledger["account"].pk) for ledger in
                             map(reverse_charge.cash_ledger, reverse_charge.cash_ledger_accounts())])
        account = record_or_404(Account, request.query_params.get("account"), "account")
        # Only the accounts this ledger is about: any other pk read the books of whatever account it named, the
        # payables control included, for a role that reads no account at all (review_rcm F1).
        if not reverse_charge.ledger_accounts().filter(pk=account.pk).exists():
            raise DRFValidationError({"account": ["Not a GST cash ledger or reverse-charge payable account."]})
        ledger = reverse_charge.cash_ledger(account)
        ledger["account"] = account.pk
        return Response(ledger)


class GstLedgersViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The accounts the credit ledger's entries post to: set up once, changed, never deleted."""

    queryset = GstLedgers.objects.all()
    serializer_class = GstLedgersSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]


class CreditReversalViewSet(viewsets.ReadOnlyModelViewSet):
    """
    The credit taken back and given back (reversals.py): on bills, and on free samples' deliveries (17(5)(h)).
    due/ GET: what a review today would book; review/ POST: book it. Each event is booked by the review, never
    typed: the law and the payments decide it.
    """

    queryset = CreditReversal.objects.select_related("bill__vendor", "delivery__sales_order__customer")
    serializer_class = CreditReversalSerializer
    filter_fields = ["bill", "delivery", "kind", "period"]
    search_fields = ["bill__number", "bill__reference", "delivery__number", "delivery__reference"]
    date_field = "date"
    action_permission_map = {"review": "gst.add_creditreversal", "due": "gst.view_creditreversal"}

    @action(detail=False, methods=["get"])
    def due(self, request):
        from .reversals import review

        return Response(review(dry_run=True))

    @action(detail=False, methods=["post"])
    def review(self, request):
        from .reversals import review

        takes_only(request.data)
        done = review()
        return Response(self.get_serializer(done, many=True).data, status=201 if done else 200)


class BlockedCreditViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    Bill lines whose tax section 17(5) blocks, flagged by the GST Officer. Removed or re-claused only while no
    filed return has reported the bill (BlockedCredit.save, delete).
    """

    queryset = BlockedCredit.objects.select_related("bill_line__bill__vendor")
    serializer_class = BlockedCreditSerializer
    filter_fields = ["clause", "bill_line__bill"]
    search_fields = ["bill_line__bill__number", "bill_line__bill__reference", "reason"]


class GstSetOffViewSet(viewsets.ReadOnlyModelViewSet):
    """
    The monthly set-off (setoff.py). working/ GET ?period=YYYY-MM&date=YYYY-MM-DD: what it would do, for the GST
    Officer to check; POST: make it, paying the challan from the bank (the AP Manager's, as the reverse-charge
    challan is); {id}/void/ POST: reverse it, the latest standing one only.
    """

    queryset = GstSetOff.objects.all()
    serializer_class = GstSetOffSerializer
    filter_fields = ["period"]
    search_fields = ["period", "cpin"]
    date_field = "date"
    action_permission_map = {"create": "gst.add_gstsetoff", "void": "gst.add_gstsetoff",
                             "working": "gst.view_gstsetoff"}
    http_method_names = ["get", "post", "head", "options"]

    @action(detail=False, methods=["get"])
    def working(self, request):
        from apps.core.models import to_date

        from .setoff import working

        day = request.query_params.get("date")
        try:
            found = working(request.query_params.get("period") or "", to_date(day) if day else timezone.localdate())
        except (TypeError, KeyError, ValueError) as exc:
            raise DRFValidationError({"period": ["A month, as YYYY-MM."]}) from exc
        return Response(found)

    def create(self, request):
        from apps.accounting.models import Account
        from apps.core.models import to_date

        takes_only(request.data, "period", "date", "bank_account", "cpin")
        try:
            day = to_date(request.data.get("date"))
        except (TypeError, ValueError):
            day = None
        if day is None:
            raise DRFValidationError({"date": ["The day it is set off, as YYYY-MM-DD."]})
        bank = request.data.get("bank_account")
        bank = Account.objects.filter(pk=bank).first() if bank else None
        made = GstSetOff.make(str(request.data.get("period") or ""), day,
                              bank_account=bank, cpin=request.data.get("cpin") or "")
        return Response(self.get_serializer(made).data, status=201)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        from apps.core.models import to_date

        takes_only(request.data, "on_date")
        day = request.data.get("on_date")
        self.get_object().void(on_date=to_date(day) if day else None)
        return Response(self.get_serializer(GstSetOff.objects.get(pk=pk)).data)
