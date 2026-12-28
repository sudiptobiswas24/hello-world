"""
What a customer's person reads and does on the portal, over /api/portal/ (w3-portal, part 1).

Every address here answers only a person signed in to an open portal account (IsPortalPerson), and every read is
of their own party's records and no one else's (audit shape 8): the queryset of each view is cut to the party
before anything else is asked of it, so another customer's order, delivery, invoice, complaint, artwork, tender or
sample, and the PDF of any of them, is not there: 404, the answer a record that does not exist gets. What the
office keeps to itself is never sent: costs, margins, the broker and his commission, the rep, the bids of others
and why a tender was lost.

A signed-in person is never answered 403 here: the shared client reads a 403 as a session that ended
(frontend/src/api/client.ts asks /api/core/me/, which refuses a portal login), so a refusal is a 400 in words and
a record not theirs is a 404.

Shown to a customer: their orders once confirmed (a draft is the office's own), deliveries and invoices once
posted, complaints whatever their state, artwork versions once sent to them, tenders and sample orders.

What they do, each through the record's own method, never a copy of it:
- raise a complaint (Complaint.save, and add_lot for each batch they name, which refuses one never shipped to
  them), and reopen one closed or rejected, saying why (Complaint.reopen: "a customer who comes back reopens it");
- approve or reject the latest artwork version sent to them (ArtworkVersion.decide, by their own name), and take
  their answer back (withdraw_decision), which closes the printing gate again.
Withdrawing a complaint raised by mistake is the office's: it rejects it, saying so (Complaint.reject).
"""

from decimal import Decimal

from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.functional import cached_property
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from apps.core.api import ModelSerializer, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Company

from apps.manufacturing.complaints import Complaint
from apps.sales.artwork import ArtworkVersion, VersionStatus
from apps.sales.models import Delivery, Invoice, OrderStatus, SalesOrder
from apps.sales.tenders import Tender, TenderStatus

from .models import account_of

PORTAL = "portal"


class IsPortalPerson(BasePermission):
    """A person signed in to an open portal account; an office login, or nobody, is refused (403)."""

    message = "This is the customer portal: sign in with the account your supplier made for you."

    def has_permission(self, request, view):
        return view.account is not None


class PortalView:
    """What every portal address shares: who may ask, whose records it reads, and that core lets their login in."""

    outside_accounts = PORTAL  # apps/core/outside.py: the fence lets a portal login reach this view
    permission_classes = [IsPortalPerson]
    # Its own lists are short and read whole by the portal's pages: no search or filters of the office's.
    filter_backends = []

    @cached_property
    def account(self):
        return account_of(self.request.user)

    @property
    def party(self):
        return self.account.party


class PortalScopedMixin(PortalView):
    """A list cut to the person's own party before anything else is asked of it (audit shape 8)."""

    party_field = "customer"

    def get_queryset(self):
        if self.account is None:
            # Asked by no portal person (a tool building the view): nothing, never everybody's.
            return self.queryset.none()
        return self.base_queryset().filter(**{self.party_field: self.party})

    def base_queryset(self):
        return self.queryset.all()


def _pdf(content, filename):
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


def _code(value):
    return getattr(value, "code", "") or ""


# -- orders ---------------------------------------------------------------------------------------------------------


def _order_lines(order):
    rows = []
    for line in order.lines.all():
        if line.charge_id is not None:
            rows.append({"item": "", "name": line.description or str(line.charge), "quantity": None, "uom": "",
                         "unit_price": None, "amount": line.net_amount(), "shipped": None, "to_come": None})
            continue
        shipped = line.quantity_shipped()
        rows.append({
            "item": line.item.sku if line.item_id else "",
            "name": line.description or (line.item.name if line.item_id else ""),
            "their_line": line.customer_line, "their_code": line.customer_material,
            "quantity": line.quantity, "uom": _code(line.uom), "unit_price": line.unit_price,
            "amount": line.net_amount(), "shipped": shipped, "to_come": max(line.quantity - shipped, Decimal("0")),
        })
    return rows


PAPERS = ("acknowledgement", "proforma")


def refused_paper(order, kind):
    """
    Why the portal does not print `order` as `kind`, in the office's words, or "". The papers are the ones
    SalesOrder.email_to_customer sends, so they are refused as it refuses them: nothing of a cancelled order, an
    acknowledgement once confirmed, and never a line naming no tax on an item that bears it (refuse_untaxed_lines,
    O671). Asked by the PDF and by the page's buttons (OrderSerializer.papers), so the page offers what this prints.
    """
    from apps.accounting.gst import refuse_untaxed_lines

    if order.status == OrderStatus.CANCELLED:
        return "This order is cancelled; nothing of it is sent."
    if kind == "acknowledgement" and order.status != OrderStatus.CONFIRMED:
        return "An order is acknowledged once it is confirmed."
    lines = list(order.lines.all())
    if not lines:
        return "The order has no lines yet; there is nothing to send."
    try:
        refuse_untaxed_lines(lines, order.customer, f"{order.number or 'This order'} is not sent")
    except ValidationError as refusal:
        return " ".join(refusal.messages)
    return ""


class OrderSerializer(ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    sample_label = serializers.CharField(source="get_sample_display", read_only=True)
    currency = serializers.SerializerMethodField()
    subtotal = serializers.SerializerMethodField()
    tax = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()
    deliveries = serializers.SerializerMethodField()
    invoices = serializers.SerializerMethodField()
    papers = serializers.SerializerMethodField()

    class Meta:
        model = SalesOrder
        read_back_lists = ["lines", "deliveries", "invoices", "papers"]
        fields = ["id", "number", "order_date", "reference", "customer_po_date", "status", "status_label", "sample",
                  "sample_label", "currency", "subtotal", "tax", "total", "lines", "deliveries", "invoices", "papers"]
        read_only_fields = fields

    def get_papers(self, obj):
        """The papers the order prints as on the portal (refused_paper): none of a cancelled one."""
        return [kind for kind in PAPERS if not refused_paper(obj, kind)]

    def get_currency(self, obj):
        return _code(obj.currency)

    def get_subtotal(self, obj):
        return obj.subtotal()

    def get_tax(self, obj):
        return obj.tax_total()

    def get_total(self, obj):
        return obj.total()

    def get_lines(self, obj):
        return _order_lines(obj)

    def get_deliveries(self, obj):
        return [{"id": row.pk, "number": row.number, "date": row.delivery_date, "is_return": row.reverses_id is not None}
                for row in obj.deliveries.all() if row.posted]

    def get_invoices(self, obj):
        return [{"id": row.pk, "number": row.number, "date": row.invoice_date}
                for row in obj.invoices.all() if row.posted]


class OrderViewSet(PortalScopedMixin, viewsets.ReadOnlyModelViewSet):
    """The customer's orders once confirmed (a draft is the office's own), newest first, and each one's PDF."""

    serializer_class = OrderSerializer
    queryset = SalesOrder.objects.exclude(status=OrderStatus.DRAFT).select_related("currency").prefetch_related(
        "lines__item", "lines__uom", "lines__charge", "lines__delivery_lines__delivery", "lines__taxes",
        "deliveries", "invoices").order_by("-order_date", "-pk")

    def base_queryset(self):
        return self.queryset.filter(sample="")

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """?kind=acknowledgement (the default) or proforma: the papers the office sends."""
        order = self.get_object()
        kind = str(request.query_params.get("kind") or "acknowledgement")
        if kind not in PAPERS:
            raise DRFValidationError({"kind": ["The order prints as an acknowledgement or a proforma."]})
        refused = refused_paper(order, kind)
        if refused:
            raise DRFValidationError({"kind": [refused]})
        return _pdf(order.render_pdf(proforma=kind == "proforma"), f"{kind}-{order.number}.pdf")


class SampleViewSet(OrderViewSet):
    """The customer's sample orders: free (never invoiced) or billed, and whether they have gone."""

    def base_queryset(self):
        return self.queryset.exclude(sample="")


# -- deliveries -----------------------------------------------------------------------------------------------------


class DeliverySerializer(ModelSerializer):
    order = serializers.CharField(source="sales_order.number", read_only=True)
    order_id = serializers.IntegerField(source="sales_order_id", read_only=True)
    is_return = serializers.SerializerMethodField()
    returns = serializers.SerializerMethodField()
    invoice_number = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = Delivery
        read_back_lists = ["lines"]
        fields = ["id", "number", "delivery_date", "order", "order_id", "is_return", "returns", "lr_number",
                  "lr_date", "vehicle_number", "received_on", "received_by", "invoice_number", "lines"]
        read_only_fields = fields

    def get_is_return(self, obj):
        return obj.reverses_id is not None

    def get_returns(self, obj):
        return obj.reverses.number if obj.reverses_id else ""

    def get_invoice_number(self, obj):
        return obj.invoice.number if obj.invoice_id and obj.invoice.posted else ""

    def get_lines(self, obj):
        rows = []
        for line in obj.lines.all():
            order_line = line.order_line
            lots = sorted({row.lot.code for row in line.allocations.all() if row.lot_id}
                          | ({line.lot.code} if line.lot_id else set()))
            rows.append({"item": order_line.item.sku if order_line.item_id else "",
                         "name": order_line.description or (order_line.item.name if order_line.item_id else ""),
                         "quantity": line.quantity_shipped, "uom": _code(order_line.uom), "lots": lots})
        return rows


class DeliveryViewSet(PortalScopedMixin, viewsets.ReadOnlyModelViewSet):
    """What went to the customer, and what came back from them, once posted; each challan's PDF."""

    serializer_class = DeliverySerializer
    party_field = "sales_order__customer"
    queryset = Delivery.objects.filter(posted=True).select_related("sales_order", "reverses", "invoice").prefetch_related(
        "lines__order_line__item", "lines__order_line__uom", "lines__lot", "lines__allocations__lot",
    ).order_by("-delivery_date", "-pk")

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        delivery = self.get_object()
        return _pdf(delivery.render_pdf(), f"{delivery.number}.pdf")


# -- invoices -------------------------------------------------------------------------------------------------------


def _invoice_kind(invoice):
    if invoice.is_credit_note():
        return "Credit note"
    if invoice.is_debit_note():
        return "Debit note"
    return "Down payment" if invoice.is_down_payment else "Invoice"


class InvoiceSerializer(ModelSerializer):
    kind = serializers.SerializerMethodField()
    currency = serializers.SerializerMethodField()
    order = serializers.SerializerMethodField()
    against = serializers.SerializerMethodField()
    subtotal = serializers.SerializerMethodField()
    tax = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    amount_due = serializers.SerializerMethodField()
    overdue = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = ["id", "number", "kind", "invoice_date", "due_date", "reference", "currency", "order", "against",
                  "subtotal", "tax", "total", "amount_due", "overdue"]
        read_only_fields = fields

    def get_kind(self, obj):
        return _invoice_kind(obj)

    def get_currency(self, obj):
        return _code(obj.currency)

    def get_order(self, obj):
        return obj.sales_order.number if obj.sales_order_id else ""

    def get_against(self, obj):
        corrected = obj.credits if obj.credits_id else obj.debits if obj.debits_id else None
        return corrected.number if corrected is not None else ""

    def get_subtotal(self, obj):
        return obj.subtotal()

    def get_tax(self, obj):
        return obj.tax_total()

    def get_total(self, obj):
        return obj.total()

    def get_amount_due(self, obj):
        return obj.amount_due()

    def get_overdue(self, obj):
        return not obj.is_credit_note() and obj.is_overdue(timezone.localdate())


class InvoiceViewSet(PortalScopedMixin, viewsets.ReadOnlyModelViewSet):
    """The customer's invoices, credit and debit notes once posted, what is left to pay on each, and the PDF."""

    serializer_class = InvoiceSerializer
    queryset = Invoice.objects.filter(posted=True).select_related(
        "currency", "sales_order", "credits", "debits").prefetch_related("lines__taxes").order_by(
        "-invoice_date", "-pk")

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """The recipient's copy: what a buyer keeps (the office prints the transporter's and its own)."""
        invoice = self.get_object()
        return _pdf(invoice.render_pdf(copy="original"), f"{invoice.number}.pdf")


# -- the account as a whole: what is owed, the statement ------------------------------------------------------------


def account_currencies(party):
    """
    The currencies the party's account is in: those its posted invoices and its posted receipts against receivables
    are in, as sales._statement_currency finds them, the company's own first and the rest by code. A statement adds
    up one currency, so the portal reads one at a time: asked with none, the statement of a customer billed in rupees
    and once in dollars refused, and the portal's summary with it, which every page waits on.
    """
    from apps.core.models import Currency
    from apps.sales.models import Payment, receivable_accounts

    used = set(Invoice.objects.filter(customer=party, posted=True).values_list("currency_id", flat=True)) | set(
        Payment.objects.filter(party=party, posted=True, counterpart_account__in=receivable_accounts())
        .values_list("currency_id", flat=True))
    base = Company.get().base_currency_id
    return sorted(Currency.objects.filter(pk__in=used - {None}), key=lambda one: (one.pk != base, one.code))


def _statement(party, params):
    """
    The party's statement (sales.customer_statement) in one currency of its account: ?currency= its code, else the
    first of account_currencies; ?as_of= and ?since= read as dates or refused in words. Answers the statement and the
    currencies the account is in, for the page to offer the others.
    """
    from django.utils.dateparse import parse_date

    from apps.sales.models import customer_statement

    currencies = account_currencies(party)
    code = str(params.get("currency") or "").strip().upper()
    if code:
        chosen = next((one for one in currencies if one.code.upper() == code), None)
        if chosen is None:
            held = ", ".join(one.code for one in currencies) or "nothing yet"
            raise DRFValidationError({"currency": [f"Your account has nothing in {code}; it is in {held}."]})
    else:
        chosen = currencies[0] if currencies else None
    days = {}
    for key in ("as_of", "since"):
        text = str(params.get(key) or "").strip()
        try:
            days[key] = parse_date(text) if text else None
        except ValueError:
            days[key] = None
        if text and days[key] is None:
            raise DRFValidationError({key: [f"{text} is not a date: give it as 2026-03-31."]})
    if days["as_of"] and days["since"] and days["since"] > days["as_of"]:
        raise DRFValidationError({"since": ["The statement starts on or before the day it runs to."]})
    drawn = customer_statement(party, as_of=days["as_of"], since=days["since"], currency=chosen)
    return drawn, currencies


class SummaryViewSet(PortalView, viewsets.ViewSet):
    """Who is signed in, for whom, and where their account stands: owed, overdue, what waits on them."""

    def list(self, request):
        from django.conf import settings

        from apps.manufacturing.complaints import ComplaintCategory, ComplaintStatus
        from apps.sales.models import customer_statement, outstanding_balance

        account, party, company = self.account, self.party, Company.get()
        currencies = account_currencies(party)
        waiting = [version for version in ArtworkVersion.objects.filter(
            artwork__customer=party, status=VersionStatus.SENT).select_related("artwork")
            if version.artwork.latest().pk == version.pk]
        return Response({
            "name": account.name,
            "email": account.email,
            "party": party.name,
            "company": company.name,
            "base_currency": _code(company.base_currency),
            # Everything they owe, in the base currency, each invoice at the rate it posted at (outstanding_balance).
            "amount_due": outstanding_balance(party),
            # What is overdue, in each currency the account is in: a statement adds up one at a time.
            "overdue": [{"currency": _code(one), "amount": customer_statement(party, currency=one)["overdue"]}
                        for one in currencies or [company.base_currency]],
            "open_orders": SalesOrder.objects.filter(customer=party, status=OrderStatus.CONFIRMED).count(),
            "open_complaints": Complaint.objects.filter(customer=party, status=ComplaintStatus.OPEN).count(),
            "artwork_waiting": len(waiting),
            # For the page: what a complaint may be about, and the plant's clock for its times.
            "complaint_categories": [[value, label] for value, label in ComplaintCategory.choices],
            "time_zone": settings.TIME_ZONE,
        })


class StatementViewSet(PortalView, viewsets.ViewSet):
    """Every movement on their account with its running balance (?currency=, ?as_of=, ?since=), and the same as a PDF."""

    def list(self, request):
        drawn, currencies = _statement(self.party, request.query_params)
        return Response({
            "currency": _code(drawn["currency"]), "currencies": [one.code for one in currencies],
            "as_of": drawn["as_of"], "since": drawn["since"],
            "opening_balance": drawn["opening_balance"], "closing_balance": drawn["closing_balance"],
            "overdue": drawn["overdue"],
            "entries": [{"date": row.date, "kind": row.kind, "reference": row.reference,
                         "description": row.description, "debit": row.debit, "credit": row.credit,
                         "balance": row.balance} for row in drawn["entries"]],
        })

    @action(detail=False, methods=["get"])
    def pdf(self, request):
        from apps.sales.models import render_statement_pdf

        drawn, _currencies = _statement(self.party, request.query_params)
        return _pdf(render_statement_pdf(drawn), f"statement-{drawn['as_of']:%Y%m%d}.pdf")


# -- complaints -----------------------------------------------------------------------------------------------------


def shipped_lot(party, code):
    """The batch `code` as shipped to `party`, or a refusal that says nothing of anyone else's batches."""
    from apps.sales.models import DeliveryAllocation

    code = (code or "").strip()
    found = DeliveryAllocation.objects.filter(lot__code__iexact=code, line__delivery__sales_order__customer=party,
                                              line__delivery__posted=True).select_related("lot").first()
    if found is None:
        raise DRFValidationError({"lots": [f"No batch {code} was shipped to you: give the code on the bag's label."]})
    return found.lot


class ComplaintSerializer(ModelSerializer):
    category_label = serializers.CharField(source="get_category_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    lots = serializers.ListField(child=serializers.CharField(max_length=64), required=False, write_only=True,
                                 help_text="The batch codes on the bags' labels, if they have them.")
    batches = serializers.SerializerMethodField()

    class Meta:
        model = Complaint
        read_back_lists = ["batches"]
        fields = ["id", "number", "customer", "received_on", "category", "category_label", "description",
                  "quantity_affected", "status", "status_label", "root_cause", "decided_on", "rejection_reason",
                  "reopened_reason", "lots", "batches"]
        read_only_fields = ["number", "customer", "received_on", "status", "root_cause", "decided_on",
                            "rejection_reason", "reopened_reason"]

    def get_batches(self, obj):
        return [row.lot.code for row in obj.complained_lots.all()]

    def create(self, validated_data):
        codes = validated_data.pop("lots", [])
        party = validated_data["customer"]
        lots = []
        for code in codes:
            lot = shipped_lot(party, code)
            if lot not in lots:
                lots.append(lot)
        complaint = Complaint(**validated_data)
        complaint.save()
        for lot in lots:
            complaint.add_lot(lot)
        return complaint


class ComplaintViewSet(PortalScopedMixin, AuditableViewSetMixin, mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """Their complaints and what became of each; a new one raised; a closed one reopened, saying why."""

    serializer_class = ComplaintSerializer
    queryset = Complaint.objects.prefetch_related("complained_lots__lot").order_by("-received_on", "-pk")

    def perform_create(self, serializer, **extra):
        from apps.core.notifications import notify

        super().perform_create(serializer, customer=self.party, received_on=timezone.localdate(), **extra)
        complaint = serializer.instance
        notify("Quality Manager", f"{complaint.number}: {self.party} raised a complaint on the portal "
               f"({complaint.get_category_display().lower()}).", f"/open/manufacturing.complaint/{complaint.pk}")

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """{reason}: the customer comes back about a complaint closed or rejected (Complaint.reopen)."""
        takes_only(request.data, "reason")
        complaint = self.get_object()
        complaint.reopen(str(request.data.get("reason") or ""))
        return Response(self.get_serializer(self.get_queryset().get(pk=complaint.pk)).data)


# -- artwork --------------------------------------------------------------------------------------------------------


class ArtworkVersionSerializer(ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    title = serializers.CharField(source="artwork.title", read_only=True)
    item = serializers.CharField(source="artwork.item.sku", read_only=True)
    item_name = serializers.CharField(source="artwork.item.name", read_only=True)
    is_latest = serializers.SerializerMethodField()
    files = serializers.SerializerMethodField()

    class Meta:
        model = ArtworkVersion
        read_back_lists = ["files"]
        # Every field read only: the customer answers through approve, reject and withdraw, never by writing one.
        # `artwork` too, so the audit sees the model's fields named (unsettable_fields asks of any view with a post).
        fields = ["id", "artwork", "title", "item", "item_name", "number", "changes", "file_reference", "status",
                  "status_label", "sent_on", "decided_on", "decided_by", "decision_note", "is_latest", "files"]
        read_only_fields = fields

    def get_is_latest(self, obj):
        return obj.artwork.latest().pk == obj.pk

    def get_files(self, obj):
        return [{"id": row.pk, "name": row.name, "size": row.size} for row in version_files(obj)]


def version_files(version):
    """The drawings the office attached to a version (apps/core/attachments.py): what the customer is approving."""
    from django.contrib.contenttypes.models import ContentType

    from apps.core.attachments import Attachment

    return Attachment.objects.filter(content_type=ContentType.objects.get_for_model(type(version)),
                                     object_id=version.pk).order_by("pk")


class ArtworkViewSet(PortalScopedMixin, AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """
    The artwork versions sent to them, latest first: approved or rejected by their own name, and an answer taken
    back. Only the latest version of an artwork is answered (ArtworkVersion.decide says so).
    """

    serializer_class = ArtworkVersionSerializer
    party_field = "artwork__customer"
    queryset = ArtworkVersion.objects.exclude(status=VersionStatus.DRAFT).select_related(
        "artwork__item").order_by("artwork__title", "artwork_id", "-number")

    def _answered(self, version, said):
        from apps.core.notifications import notify

        notify("Sales Manager", f"{version}: {self.account.name} of {self.party} {said} on the portal.",
               f"/open/sales.artworkversion/{version.pk}")
        return Response(self.get_serializer(self.get_queryset().get(pk=version.pk)).data)

    def _by(self):
        return f"{self.account.name} (portal)"

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        """{note?}: the version approved by the signed-in person, today."""
        takes_only(request.data, "note")
        version = self.get_object()
        version.decide(True, self._by(), note=str(request.data.get("note") or ""))
        return self._answered(version, "approved it")

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        """{note}: rejected, saying what to change."""
        takes_only(request.data, "note")
        version = self.get_object()
        version.decide(False, self._by(), note=str(request.data.get("note") or ""))
        return self._answered(version, "rejected it")

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        """{note}: their answer taken back; the version waits on them again, and nothing is printed to it."""
        takes_only(request.data, "note")
        version = self.get_object()
        version.withdraw_decision(str(request.data.get("note") or ""))
        return self._answered(version, "took their answer back")

    @action(detail=True, methods=["get"], url_path=r"files/(?P<file_id>\d+)")
    def file(self, request, pk=None, file_id=None):
        """One drawing attached to the version, to download."""
        from django.http import FileResponse

        version = self.get_object()
        attachment = version_files(version).filter(pk=file_id).first()
        if attachment is None:
            raise Http404
        return FileResponse(attachment.file.open("rb"), as_attachment=True, filename=attachment.name,
                            content_type=attachment.media_type)


# -- tenders --------------------------------------------------------------------------------------------------------


class TenderSerializer(ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    our_bid = serializers.SerializerMethodField()
    order = serializers.SerializerMethodField()

    class Meta:
        model = Tender
        fields = ["id", "number", "reference", "title", "due_on", "status", "status_label", "submitted_on",
                  "result_on", "our_bid", "order"]
        read_only_fields = fields

    def get_our_bid(self, obj):
        """What we bid, once submitted: theirs to know. Nothing while it is still being prepared."""
        return None if obj.status == TenderStatus.OPEN else obj.our_total()

    def get_order(self, obj):
        return obj.sales_order.number if obj.sales_order_id else ""


class TenderViewSet(PortalScopedMixin, viewsets.ReadOnlyModelViewSet):
    """The tenders they invited us to, and where each stands: being prepared, submitted, won or lost."""

    serializer_class = TenderSerializer
    queryset = Tender.objects.select_related("sales_order").prefetch_related("lines").order_by("-due_on", "-pk")


# -- the page -------------------------------------------------------------------------------------------------------

NOT_BUILT = """<!doctype html><html lang="en"><meta charset="utf-8">
<title>Not built</title><body style="font-family:system-ui;padding:40px">
<h1>The customer portal has not been built</h1>
<p>Run <code>npm ci &amp;&amp; npm run build</code> in <code>frontend/</code>.</p></body></html>"""


@never_cache
@ensure_csrf_cookie
def page(request, path=""):
    """
    The portal's one page, for any address under /portal/: the browser draws the screen the rest names. Signed out,
    to sign in and back; an office login is sent to the office's own application, which is theirs.
    """
    from apps.web.views import POLICY

    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login

        return redirect_to_login(request.get_full_path())
    if account_of(request.user) is None:
        return redirect("/app/")
    found = finders.find("web/src/portal/index.html")
    if not found:
        response = HttpResponse(NOT_BUILT, status=503)
    else:
        with open(found, "rb") as built:
            response = HttpResponse(built.read(), content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response["Content-Security-Policy"] = POLICY
    response["Referrer-Policy"] = "same-origin"
    return response


page.outside_accounts = PORTAL
