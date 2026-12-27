from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import HttpResponse
from rest_framework.generics import get_object_or_404
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated

from apps.accounting.defaults import chosen_or_default
from apps.core.api import flag, money_amount, number, posts_its_notes, quantities_by_line, record_or_404, takes_only
from apps.core.papers import PrintsItsPaper
from apps.inventory.models import Warehouse
from apps.core.models import lock_rows, to_date
from apps.core.permissions import ActionPermission, RequiredPermission
from rest_framework.response import Response

from apps.core.audit import AuditableViewSetMixin

from django.db import transaction
from django.db.models import Prefetch

from .models import (
    BILL_FIGURES,
    Bill,
    BillPayment,
    BillLine,
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseRequisitionLine,
    ap_aging,
    billed_not_held,
    bills_still_owed,
    consignment_on_hand,
    draw_consignment,
    open_requisition_lines,
    orders_to_receive,
    payment_run,
    put_back_on_consignment,
    raise_reorder_requisition,
    reorder_raised,
    reorder_suggestions,
    request_quotes,
    vendor_balance,
    vendor_performance,
    with_line_figures,
)
from .documents import render_receipt_pdf
from .documents_api import _item_label
from .serializers import (
    BillPaymentSerializer,
    BillLineSerializer,
    BillSerializer,
    GoodsReceiptLineSerializer,
    GoodsReceiptSerializer,
    PurchaseOrderLineSerializer,
    PurchaseOrderSerializer,
)


def _order_lines():
    """Order lines with what their received and billed quantities read."""
    return with_line_figures(
        PurchaseOrderLine.objects.select_related("item", "uom", "charge").prefetch_related(
            "taxes", "components")
    )


class PurchaseOrderViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    extra_params = ('to_receive',)
    search_fields = ["number", "reference", "old_number", "vendor__code", "vendor__name"]
    filter_fields = ["vendor", "status"]
    date_field = "order_date"
    ordering_fields = ["order_date", "number"]

    queryset = PurchaseOrder.objects.select_related(
        "vendor__tax_profile", "currency"
    ).prefetch_related(Prefetch("lines", queryset=_order_lines()))
    serializer_class = PurchaseOrderSerializer
    action_permission_map = {
        "send": "purchasing.change_purchaseorder",
        "receive": "purchasing.add_goodsreceipt",
        "approve": "purchasing.approve_purchaseorder",
        "create_bill": "purchasing.add_bill",
        "prepayment": "purchasing.add_bill",
        "confirm": "purchasing.change_purchaseorder",
        "cancel": "purchasing.change_purchaseorder",
        # The components leave one shelf of ours for another, the subcontractor's: a transfer.
        "issue_components": "inventory.add_stocktransfer",
    }

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        # ?to_receive=true: confirmed, with goods still to come.
        if flag(self.request.query_params, "to_receive", False):
            queryset = queryset.filter(pk__in=orders_to_receive(queryset))
        return queryset

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        document = self.get_object()
        response = HttpResponse(document.render_pdf(), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{document.number or f"draft-{document.pk}"}.pdf"'
        return response

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        """Email the PDF; {"to", "subject", "body"} override the party's address and the wording."""
        takes_only(request.data, "body", "subject", "to")
        document = self.get_object()
        recipient = document.email_to_vendor(to=request.data.get("to") or None, subject=request.data.get("subject") or None,
                                 body=request.data.get("body") or None, user=request.user)
        return Response({"sent_to": recipient})

    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        """{receipt_date?, warehouse?}: a draft receipt of what is still to come."""
        takes_only(request.data, "receipt_date", "warehouse")
        order = self.get_object()
        warehouse = request.data.get("warehouse")
        receipt = order.create_receipt(
            receipt_date=request.data.get("receipt_date"),
            warehouse=record_or_404(Warehouse, warehouse, "warehouse", optional=True),
        )
        return Response(GoodsReceiptSerializer(receipt).data, status=201)

    @action(detail=True, methods=["post"])
    def issue_components(self, request, pk=None):
        """
        {warehouse, quantities?}: send a subcontract order's components from that warehouse to the
        subcontractor's. Without quantities, what the order still needs that has not gone; with
        {"<item id>": "2"}, exactly that on top, the top-up for what the subcontractor scrapped.
        """
        from apps.inventory.models import Item

        takes_only(request.data, "quantities", "warehouse")
        order = self.get_object()
        warehouse = record_or_404(Warehouse, request.data.get("warehouse"), "warehouse")
        given = request.data.get("quantities") or None
        quantities = None
        if given is not None:
            if not isinstance(given, dict):
                raise DRFValidationError({"quantities": ["Name each component by its item's id: {\"<id>\": \"2\"}."]})
            quantities = {record_or_404(Item, key, "quantities"): number(given, key, 4)
                          for key in given}
        try:
            moved = order.issue_components(warehouse, quantities=quantities)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response({"issued": [{"item": item.pk, "sku": item.sku, "quantity": quantity}
                                    for item, quantity in moved]})

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        order = self.get_object()
        try:
            order.confirm()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["get"])
    def approval(self, request, pk=None):
        """What, if anything, is holding this order up."""
        order = self.get_object()
        return Response({
            "status": order.approval_status(),
            "reasons": order.approval_reasons(),
            "approved_by": str(order.approved_by) if order.approved_by_id else None,
            "approved_at": order.approved_at,
        })

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        """
        Sign off what breaches the policy. Who may sign for how much is the
        order's own check (its tiers), not this view's. The mirror of sales:
        purchasing had the permission and the tiers and no way to use them.
        """
        takes_only(request.data, "note")
        order = self.get_object()
        try:
            order.approve(by=request.user, note=request.data.get("note", ""))
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        order = self.get_object()
        try:
            order.cancel()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["post"])
    def create_bill(self, request, pk=None):
        takes_only(request.data, "bill_date", "payable_account", "reference")
        order = self.get_object()
        account = chosen_or_default(request.data, "payable_account", "payable")
        try:
            bill = order.create_bill(
                account,
                bill_date=request.data.get("bill_date"),
                reference=request.data.get("reference", ""),
            )
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(BillSerializer(bill).data)

    @action(detail=True, methods=["post"])
    def prepayment(self, request, pk=None):
        """
        {payable_account?, amount | percent, bill_date?, description?}: a
        draft prepayment bill, the vendor asking for money up front.
        """
        takes_only(request.data, "amount", "bill_date", "description", "payable_account", "percent")
        order = self.get_object()
        account = chosen_or_default(request.data, "payable_account", "payable")
        # An amount to the paisa, or a percent to four places; the model asks that just one is given.
        figures = {name: figure for name, places in (("amount", 2), ("percent", 4))
                   if (figure := number(request.data, name, places, default=None)) is not None}
        try:
            bill = order.create_prepayment_bill(
                account,
                bill_date=request.data.get("bill_date"),
                description=request.data.get("description", ""),
                **figures,
            )
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(BillSerializer(bill).data, status=201)


class PurchaseOrderLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = _order_lines().select_related("order__vendor__tax_profile")
    serializer_class = PurchaseOrderLineSerializer
    # The orders a blanket or a requisition became, found from it.
    filter_fields = ["order", "order__vendor", "order__status", "item", "blanket_line__blanket",
                     "requisition_line__requisition"]
    action_permission_map = {"close_short": "purchasing.change_purchaseorder",
                             "reopen": "purchasing.change_purchaseorder"}

    @action(detail=True, methods=["post"], url_path="close-short")
    def close_short(self, request, pk=None):
        """{reason}: the vendor will send no more of this line."""
        takes_only(request.data, "reason")
        line = self.get_object()
        try:
            line.close_short(request.data.get("reason", ""))
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(line).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        line = self.get_object()
        try:
            line.reopen()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(line).data)


class BillViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    extra_params = ('open',)
    search_fields = ["number", "reference", "vendor__code", "vendor__name", "purchase_order__number"]
    filter_fields = ["vendor", "posted", "debits", "debits__isnull", "is_prepayment",
                     "purchase_order", "payable_account", "currency"]
    date_field = "bill_date"
    ordering_fields = ["bill_date", "due_date", "number"]

    queryset = Bill.objects.select_related(
        "vendor__tax_profile", "currency", "payment_terms", "debits"
    ).prefetch_related(*BILL_FIGURES, "lines__item", "lines__charge", "carried__delivery",
                       "carried__release__debit_note", "released__charge__delivery")
    serializer_class = BillSerializer
    action_permission_map = {
        "post_bill": "purchasing.post_bill",
        "debit_note": "purchasing.post_bill",
        "supplier_note": "purchasing.post_bill",
        "debit_old_supply": "purchasing.post_bill",
        "deduct_tds": "purchasing.add_tdsdeduction",
        "carried": "purchasing.change_bill",
        "released": "purchasing.change_bill",
        "retake_taxes": "purchasing.change_bill",
        "take_settlement_discount": "purchasing.add_billpayment",
        "match_report": "purchasing.view_bill",
        # Capitalising posts the entry that moves the cost onto the asset account, as
        # un-capitalising takes it back: the right to post, not merely to add an asset.
        "capitalise": "accounting.post_journalentry",
    }

    @action(detail=True, methods=["post"])
    def capitalise(self, request, pk=None):
        """
        Make one of this posted bill's lines fixed assets, one a unit (O26):
        {"line", "category", "name", "in_service_date", "life_months",
        "salvage_value", "on_date"}; `line` and `category` are needed.
        `on_date` is for capitalising again after an undo. Answers with the
        assets made, drafts until each is put into service. On the bill,
        whose reader the controller is, rather than on its line.
        """
        from apps.assets.models import AssetCategory, FixedAsset
        from apps.assets.serializers import FixedAssetSerializer
        from apps.core.api import NOT_NEGATIVE, number, whole_number

        takes_only(request.data, "category", "in_service_date", "life_months", "line", "name", "on_date",
                   "salvage_value")
        bill = self.get_object()
        line = record_or_404(BillLine.objects.filter(bill=bill), request.data.get("line"), "line")
        category = record_or_404(AssetCategory, request.data.get("category"), "category")
        made = _run(
            line.capitalise_as_asset, category, name=str(request.data.get("name") or "").strip(),
            in_service_date=_run(to_date, request.data.get("in_service_date")),
            life_months=whole_number(request.data, "life_months", least=1),
            # Left empty, the category's (O902); 0 is a residual like any other, where money_amount refuses it.
            salvage_value=number(request.data, "salvage_value", field=FixedAsset._meta.get_field("salvage_value"),
                                 sign=NOT_NEGATIVE, default=None),
            on_date=_run(to_date, request.data.get("on_date")),
        )
        return Response(FixedAssetSerializer(made, many=True, context=self.get_serializer_context()).data,
                        status=201)

    @action(detail=True, methods=["get"])
    def match_report(self, request, pk=None):
        """Ordered, received and billed per line, for anyone checking a bill (O109: built and never reached)."""
        from decimal import Decimal

        def places(key, value):
            # A sum comes back bare on SQLite and at the column's scale on PostgreSQL: quantities at four.
            if isinstance(value, Decimal) and (key.startswith("quantity") or key == "billed_not_held"):
                return value.quantize(Decimal("0.0001"))
            return value

        bill = self.get_object()
        return Response([{**{key: places(key, value) for key, value in row.items() if key not in ("line", "item")},
                          "line": row["line"].pk, "item": row["item"].pk if row["item"] else None,
                          "label": row["line"].description or (str(row["item"]) if row["item"] else "")}
                         for row in bill.match_report()])

    @action(detail=True, methods=["post"])
    def take_settlement_discount(self, request, pk=None):
        """The vendor's early-payment discount on the payment ({"payment"}) made within its days (O109)."""
        from apps.accounting.models import Payment

        takes_only(request.data, "date", "payment")
        bill = self.get_object()
        payment = record_or_404(Payment, request.data.get("payment"), "payment")
        try:
            bill.take_settlement_discount(on_date=request.data.get("date") or None, payment=payment)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        bill.refresh_from_db()
        return Response(self.get_serializer(bill).data)

    @action(detail=True, methods=["post"])
    def retake_taxes(self, request, pk=None):
        """Every line that took its item's taxes by default takes them again under the vendor's position now (O446)."""
        bill = self.get_object()
        try:
            bill.retake_taxes()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(self.get_queryset().get(pk=bill.pk)).data)

    @action(detail=True, methods=["post", "delete"])
    def carried(self, request, pk=None):
        """A delivery this freight bill charges for ({"delivery"}), or one taken off it (DELETE ?delivery=)."""
        from apps.sales.models import Delivery

        from .freight import carry, uncarry

        takes_only(request.data, "delivery")
        bill = self.get_object()
        given = request.data.get("delivery") if request.method == "POST" else request.query_params.get("delivery")
        delivery = record_or_404(Delivery, given, "delivery")
        (carry if request.method == "POST" else uncarry)(bill, delivery)
        return Response(self.get_serializer(self.get_queryset().get(pk=bill.pk)).data)

    @action(detail=True, methods=["post", "delete"])
    def released(self, request, pk=None):
        """
        A delivery this draft debit note takes back from the freight bill it corrects ({"delivery"}), or one taken
        off the note (DELETE ?delivery=): once the note posts, the delivery may be charged on the bill that owes it.
        """
        from apps.sales.models import Delivery

        from .freight import release, unrelease

        takes_only(request.data, "delivery")
        note = self.get_object()
        given = request.data.get("delivery") if request.method == "POST" else request.query_params.get("delivery")
        delivery = record_or_404(Delivery, given, "delivery")
        (release if request.method == "POST" else unrelease)(note, delivery)
        return Response(self.get_serializer(self.get_queryset().get(pk=note.pk)).data)

    @action(detail=True, methods=["post"])
    def deduct_tds(self, request, pk=None):
        """Tax deducted from what the bill owes: under {"section"}, or the vendor's own."""
        from apps.accounting.models import TdsSection

        takes_only(request.data, "date", "section")
        bill = self.get_object()
        section = request.data.get("section")
        section = record_or_404(TdsSection, section, "section", optional=True)
        bill.deduct_tds(section=section, on_date=request.data.get("date") or None)
        return Response(self.get_serializer(self.get_queryset().get(pk=bill.pk)).data)

    @action(detail=True, methods=["post"])
    def debit_old_supply(self, request, pk=None):
        """
        {lines: [{item?, description, quantity, unit_price, taxes, expense_account}],
        memo?, on_date?, old_value?}: a debit note with GST on a bill the old
        system booked, which takes the input tax back.
        """
        from apps.accounting.old_supply import from_request
        from apps.inventory.models import Item

        takes_only(request.data, "expense_account", "lines", "memo", "old_value", "on_date", "supplier_note_date",
                   "supplier_note_number")
        bill = self.get_object()
        lines, memo, on_date, old_value = from_request(request.data, "expense_account", Item)
        try:
            note = bill.debit_old_supply(lines, memo=memo, on_date=on_date, old_value=old_value,
                                         supplier_note_number=request.data.get("supplier_note_number") or "",
                                         supplier_note_date=request.data.get("supplier_note_date") or None)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(note).data, status=201)

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        # ?open=true: posted bills that still owe the vendor, as amount_due()
        # reckons it.
        if flag(self.request.query_params, "open", False):
            queryset = bills_still_owed(queryset)
        return queryset

    @action(detail=True, methods=["post"])
    def post_bill(self, request, pk=None):
        # late: a supplier's invoice dated in a month whose GSTR-3B is filed, reported in this month's (O727).
        takes_only(request.data, "memo", "late")
        bill = self.get_object()
        try:
            bill.post(memo=request.data.get("memo"), late=flag(request.data, "late", False))
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(bill).data)

    @action(detail=True, methods=["post"])
    def supplier_note(self, request, pk=None):
        """
        {supplier_note_number, supplier_note_date?, reason?}: the supplier's credit
        note for this debit note, recorded when it arrives, posted or not (O159);
        on a posted note recorded already, corrected only with a reason.
        Asked of whoever may issue debit notes.
        """
        takes_only(request.data, "reason", "supplier_note_date", "supplier_note_number")
        note = self.get_object()
        try:
            note.record_supplier_note(request.data.get("supplier_note_number") or "",
                                      request.data.get("supplier_note_date") or None, by=request.user,
                                      reason=str(request.data.get("reason") or ""))
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)
        return Response(self.get_serializer(Bill.objects.get(pk=note.pk)).data)

    @action(detail=True, methods=["post"])
    def debit_note(self, request, pk=None):
        """
        Debit the whole bill, or pass {"quantities": {"<bill_line_id>": "3"}}
        to give back part of it; {"supplier_note_number", "supplier_note_date"}
        record the supplier's credit note for it. On a freight bill, {"take_back": [delivery ids]} names the
        deliveries it charged in error: posted, the note frees each to be carried on the bill that owes it.
        {"draft": true} leaves the note a draft, posted later as a bill is (O831): its lines given back cut to what
        goes back, and on a freight bill the deliveries it takes back named on it, where the screen can do both.
        """
        from apps.sales.models import Delivery

        from .freight import release

        takes_only(request.data, "amount", "draft", "memo", "quantities", "supplier_note_date",
                   "supplier_note_number", "take_back")
        as_draft = flag(request.data, "draft", False)
        bill = self.get_object()
        quantities = quantities_by_line(request.data.get("quantities"), bill.lines.all(), "bill")
        amount = money_amount(request.data, "amount")  # a prepayment's, part of what is left
        take_back = request.data.get("take_back") or []
        if not isinstance(take_back, list):
            raise DRFValidationError({"take_back": ["Name the deliveries it takes back as a list."]})
        deliveries = [record_or_404(Delivery, given, "take_back") for given in take_back]
        try:
            with transaction.atomic():
                # The deliveries first, as carrying holds them before the bill (the lock order); each named on the
                # note before it posts, as a draft names them (release), then posted.
                lock_rows(*deliveries)
                debit_note = bill.create_debit_note(memo=request.data.get("memo", ""),
                                                    quantities=quantities, amount=amount,
                                                    supplier_note_number=request.data.get("supplier_note_number") or "",
                                                    supplier_note_date=request.data.get("supplier_note_date") or None,
                                                    post=not deliveries and not as_draft)
                for delivery in deliveries:
                    release(debit_note, delivery)
                if deliveries and not as_draft:
                    debit_note.post(memo=request.data.get("memo", "") or None)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(self.get_queryset().get(pk=debit_note.pk)).data)


class BillPaymentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    Which bill a payment settles. Only the admin could say before review,
    while the sales side had always had its mirror over the API.
    """

    filter_fields = ["bill", "payment"]

    queryset = BillPayment.objects.select_related("bill", "payment")
    serializer_class = BillPaymentSerializer
    action_permission_map = {"oldest_first": "purchasing.add_billpayment"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    @action(detail=False, methods=["post"], url_path="oldest-first")
    def oldest_first(self, request):
        """
        {payment}: what is left of a payment to a vendor applied to their open bills, oldest due first, each up to
        what it still owes: the mirror of a customer's receipt, by the one rule (settlement.apply_oldest_first).
        """
        from apps.accounting.models import Payment
        from apps.accounting.settlement import apply_oldest_first

        from .models import not_paid_in_full

        takes_only(request.data, "payment")
        payment = record_or_404(Payment, request.data.get("payment"), "payment")
        bills = (not_paid_in_full(Bill.objects.filter(
            vendor_id=payment.party_id, posted=True, debits__isnull=True, is_prepayment=False,
            currency_id=payment.currency_id, payable_account_id=payment.counterpart_account_id))
            .exclude(payment_allocations__payment=payment).order_by("due_date", "bill_date", "pk"))
        made = _run(apply_oldest_first, payment, list(bills), lambda bill, amount: BillPayment.objects.create(
            bill=bill, payment=payment, amount=amount))
        return Response(self.get_serializer(made, many=True).data, status=201)


class BillLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = BillLine.objects.select_related(
        "bill__vendor__tax_profile", "item", "debits_line"
    ).prefetch_related("taxes", "recorded_taxes__tax")
    serializer_class = BillLineSerializer
    # A line is found by its bill, its supplier or what it bought (drive gst2): the blocked-credit picker searched
    # and every term listed the same first lines, so a later bill's line could never be flagged.
    search_fields = ["bill__number", "bill__reference", "bill__vendor__code", "bill__vendor__name", "description",
                     "item__sku", "item__name", "charge__name"]
    filter_fields = ["bill", "bill__posted", "bill__vendor"]
    ordering_fields = ["bill__bill_date", "bill__number", "id"]


class GoodsReceiptViewSet(PrintsItsPaper, AuditableViewSetMixin, viewsets.ModelViewSet):
    paper = staticmethod(render_receipt_pdf)  # the goods received note (g106)
    search_fields = ["number", "reference", "purchase_order__number", "purchase_order__vendor__code", "purchase_order__vendor__name"]
    filter_fields = ["purchase_order", "purchase_order__vendor", "posted", "reverses", "reverses__isnull"]
    date_field = "receipt_date"
    ordering_fields = ["receipt_date", "number"]

    queryset = GoodsReceipt.objects.select_related("purchase_order__vendor").prefetch_related(
        Prefetch("lines", queryset=GoodsReceiptLine.objects.select_related(
            "order_line__item", "order_line__charge", "lot", "warehouse")))  # `routed` reads its warehouse's route
    serializer_class = GoodsReceiptSerializer
    action_permission_map = {
        "post_receipt": "purchasing.post_goodsreceipt",
        "return_receipt": "purchasing.post_goodsreceipt",
        # Passing or failing held goods is the inspection's decision, taken as quality's own are
        # (quality.change_inspection posts one), never with the right to record one (O128). Failing
        # sends the goods back and debits the bills.
        "accept": "purchasing.change_receiptinspection",
        # The stores, who saw the goods, or accounts payable, who got the letter (O179).
        "objection": "purchasing.object_goodsreceipt",
        "reject": "purchasing.change_receiptinspection",
        "scan": "purchasing.add_goodsreceiptline",
        "lot_labels": "purchasing.view_goodsreceipt",
    }

    @action(detail=True, methods=["post"])
    def scan(self, request, pk=None):
        """A scanned item or batch adds its line on this draft, or counts it up by `quantity`."""
        from .scanning import scan_into_receipt

        takes_only(request.data, "code", "key", "quantity")
        receipt = self.get_object()
        if not request.data.get("code"):
            raise DRFValidationError("code is required.")
        line, again = _run(scan_into_receipt, receipt, request, request.data["code"],
                           request.data.get("quantity"), key=request.data.get("key"))
        return Response({"line": GoodsReceiptLineSerializer(line).data if line is not None else None,
                         "again": again})

    @action(detail=True, methods=["get"], url_path="lot-labels", url_name="lot-labels")
    def lot_labels(self, request, pk=None):
        """A sheet of labels for the batches this receipt brought in, each its code as Code 128."""
        from django.http import HttpResponse

        from apps.inventory.scanning import label_sheet

        receipt = self.get_object()
        seen, rows = set(), []
        for line in receipt.lines.select_related("lot", "order_line__item").order_by("pk"):
            if line.lot_id and line.lot_id not in seen:
                seen.add(line.lot_id)
                rows.append((line.lot.code, f"{line.order_line.item.sku} {line.order_line.item.name}"))
        return HttpResponse(label_sheet(f"Batches received on {receipt.number or receipt.pk}", rows),
                            content_type="text/html; charset=utf-8")

    @action(detail=True, methods=["get"])
    def inspection(self, request, pk=None):
        """What is still held for inspection on this receipt, and every decision made on it."""
        receipt = self.get_object()
        from .models import ReceiptInspection

        return Response({
            "waiting": [{"line": line.pk, "item": f"{line.order_line.item.sku} · {line.order_line.item.name}",
                         "warehouse": line.warehouse.name, "quantity": quantity}
                        for line, quantity in receipt.awaiting_inspection().items()],
            "decided": [{"id": row.pk, "line": row.receipt_line_id, "quantity": row.quantity,
                         "accepted": row.accepted, "on": row.inspected_on, "note": row.note,
                         # Who decided: a concession names its decider (review F9).
                         "decided_by": row.decided_by.get_username() if row.decided_by_id else None,
                         "item": row.receipt_line.order_line.item.sku}
                        for row in ReceiptInspection.objects.filter(receipt_line__receipt=receipt)
                        .select_related("receipt_line__order_line__item", "decided_by").order_by("id")],
        })

    @action(detail=True, methods=["post", "delete"])
    def objection(self, request, pk=None):
        """
        The company's written objection to the goods (MSMED Act s.2(b), O160):
        POST {objected_on, objection} records it, within 15 days of delivery;
        POST {objection_removed_on} records the day the supplier removed it;
        DELETE withdraws one keyed in error.
        """
        takes_only(request.data, "objected_on", "objection", "objection_removed_on")
        receipt = self.get_object()
        was = (receipt.objected_on, receipt.objection_removed_on)
        if request.method == "DELETE":
            receipt.withdraw_objection(by=request.user)
            self._action_summary = f"objection withdrawn: was made {was[0]}, removed {was[1] or 'never'}"
        elif request.data.get("objection_removed_on"):
            receipt.remove_objection(request.data["objection_removed_on"], by=request.user)
            self._action_summary = f"objection of {was[0]} removed {receipt.objection_removed_on}"
        else:
            receipt.record_objection(request.data.get("objected_on"), request.data.get("objection"), by=request.user)
            self._action_summary = f"objection made {receipt.objected_on}"
        return Response(self.get_serializer(GoodsReceipt.objects.get(pk=receipt.pk)).data)

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        """
        {warehouse, quantities?, reason?}: held goods passed, cleared to a shelf they can ship from.
        Assemblies held for the batch they were made from are a concession: a reason, and
        whoever asks is named as deciding it.
        """
        takes_only(request.data, "quantities", "reason", "warehouse")
        receipt = self.get_object()
        warehouse = record_or_404(Warehouse, request.data.get("warehouse"), "warehouse")
        quantities = quantities_by_line(request.data.get("quantities"), receipt.lines.all(), "receipt")
        receipt.accept(warehouse, quantities=quantities, by=request.user,
                       # Words or nothing: str(None) is the reason "None" (review F6).
                       reason=reason if isinstance(reason := request.data.get("reason"), str) else "")
        return Response(self.get_serializer(receipt).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        """{quantities?, note, debit_bills?}: held goods failed, and sent back to the vendor."""
        takes_only(request.data, "debit_bills", "note", "quantities")
        receipt = self.get_object()
        quantities = quantities_by_line(request.data.get("quantities"), receipt.lines.all(), "receipt")
        if not str(request.data.get("note", "")).strip():
            raise DRFValidationError({"note": ["Say why they failed: it is the vendor's record."]})
        # Its debit notes post only for whoever may post bills; anyone else's wait as drafts (review F8).
        returned = receipt.reject(quantities=quantities, note=str(request.data["note"]),
                                  debit_bills=flag(request.data, "debit_bills", True),
                                  post_notes=posts_its_notes(request.user, Bill))
        return Response({"return": returned.pk, "number": returned.number}, status=201)

    @action(detail=True, methods=["post"])
    def post_receipt(self, request, pk=None):
        receipt = self.get_object()
        try:
            receipt.post(by=request.user)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        # Received and held says so in the answer, with why (O135, O148).
        answer = {**self.get_serializer(receipt).data, "held": receipt.held_assemblies()}
        told = getattr(receipt, "quality_told", None)
        if told is not None:
            answer["quality_told"] = {"told": told.told, "not_told": told.not_told,
                                      "not_mailed": told.not_mailed, "nobody": told.nobody}
        return Response(answer)

    @action(detail=True, methods=["post"])
    def return_receipt(self, request, pk=None):
        """
        Send goods back. Debits the bills that charged for them unless
        {"debit_bills": false} (a replacement is coming, not a refund);
        {"quantities": {"<receipt_line_id>": "20"}} sends back part; {"date"} the day
        they went back, which its debit notes are dated on too.
        """
        takes_only(request.data, "date", "debit_bills", "quantities")
        receipt = self.get_object()
        quantities = quantities_by_line(request.data.get("quantities"), receipt.lines.all(), "receipt")
        debit = flag(request.data, "debit_bills", True)
        try:
            # Its debit notes post only for whoever may post bills; anyone else's wait as drafts (review F8).
            return_receipt = receipt.create_return(quantities=quantities, debit_bills=debit,
                                                   post_notes=posts_its_notes(request.user, Bill),
                                                   on_date=request.data.get("date") or None)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(return_receipt).data)


def _run(callable_, *args, **kwargs):
    """Let a model's refusal reach the caller as the sentence it wrote."""
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.messages)


class ReceiptRoutingMixin:
    """
    Walking a receipt line along its route.

    An action rather than a writable field: moving goods from the bay to
    the shelf writes stock movements, and a PATCH that moved stock would
    move it again on every retry.
    """

    action_permission_map = {"advance": "purchasing.change_goodsreceipt"}

    @action(detail=True, methods=["post"], url_path="advance")
    def advance(self, request, pk=None):
        takes_only(request.data, "quantity")
        line = self.get_object()
        move = _run(line.advance, quantity=request.data.get("quantity"))
        return Response({
            "from": move.from_warehouse.code,
            "to": move.to_warehouse.code,
            "quantity": move.quantity,
            "transfer": move.transfer.number,
            "still_here": line.quantity_at(move.from_warehouse),
        })

    @action(detail=True, methods=["get"], url_path="route")
    def route(self, request, pk=None):
        """Where this line's goods are, and where they still have to go."""
        line = self.get_object()
        here = line.current_step()
        # Where Move on takes them, or nothing: at the end of the route, or in inspection (accepted, not moved on).
        onward = None if here.is_quarantine else line.warehouse.next_receipt_step(here)
        return Response({
            "destination": line.warehouse.code,
            "arrived_at": line.arrived_at().code,
            "current_step": here.code,
            "next_step": onward.code if onward is not None else None,
            "movable": line.quantity_at(here) if onward is not None else Decimal("0"),
            "steps": [
                {"warehouse": step.code, "quantity": line.quantity_at(step)}
                for step in line.route_steps() if step is not None
            ],
            # Each hop that stands, with the transfer it made: cancelling that transfer is the hop's reverse.
            "hops": [
                {"from": move.from_warehouse.code, "to": move.to_warehouse.code, "quantity": move.quantity,
                 "transfer": move.transfer_id, "transfer_number": move.transfer.number}
                for move in line.route_moves.select_related("from_warehouse", "to_warehouse", "transfer").order_by("pk")
            ],
        })


class GoodsReceiptLineViewSet(ReceiptRoutingMixin, AuditableViewSetMixin,
                             viewsets.ModelViewSet):
    queryset = GoodsReceiptLine.objects.all()
    serializer_class = GoodsReceiptLineSerializer


# The scorecard's record lists that name documents its readers may not otherwise read, and the permission each is
# read with (vendor-performance-records).
SCORECARD_RECORDS_READ_AS = {"prices": "purchasing.view_bill", "claims": "purchasing.view_weightclaim"}


class PurchasingReportViewSet(viewsets.ViewSet):
    """
    The aging, the scorecard and the payment run. All derived from
    documents, and none of them reachable.
    """

    permission_classes = [IsAuthenticated, RequiredPermission, ActionPermission]

    required_permission = "purchasing.view_purchaseorder"

    action_permission_map = {"draw": "purchasing.post_bill", "put_back": "purchasing.post_bill",
                             "draws": "purchasing.post_bill",
                             "raise_reorder": "purchasing.add_purchaserequisition",
                             "raised_by_rules": "purchasing.view_purchaserequisition",
                             # Payables, read as bills are: a store or a planner reads orders, not what is owed.
                             "payment_run_report": "purchasing.view_bill", "balance": "purchasing.view_bill",
                             "billed_not_held_report": "purchasing.view_bill",
                             "msme": "purchasing.view_bill", "msme_statement": "purchasing.view_bill",
                             "unbilled_freight": "purchasing.view_bill",
                             "to_quote": "purchasing.view_purchaserequisitionline",
                             "ask_quotes": "purchasing.add_requestforquotation"}

    def list(self, request):
        return Response({
            "aging": "aging/",
            "vendor-performance": "vendor-performance/",
            "vendor-performance-records": "vendor-performance-records/",
            "billed-not-held": "billed-not-held/",
            "reorder": "reorder/",
            "reorder-raised": "reorder-raised/",
            "raise-reorder-requisition": "raise-reorder-requisition/",
            "consignment": "consignment/",
            "payment-run": "payment-run/",
            "vendor-balance": "vendor-balance/",
            "msme": "msme/",
            "msme-statement": "msme-statement/",
            "unbilled-freight": "unbilled-freight/",
            "open-requisition-lines": "open-requisition-lines/",
            "request-quotes": "request-quotes/",
        })

    @action(detail=False, methods=["get"], url_path="open-requisition-lines")
    def to_quote(self, request):
        """Approved requisition lines with something left to order or to ask for, soonest needed first."""
        rows = []
        for row in open_requisition_lines():
            line, vendor = row["line"], row["vendor"]
            rows.append({
                "id": line.pk, "requisition": line.requisition_id, "requisition_number": line.requisition.number,
                "requested_by": line.requisition.requested_by.name, "needed_by": line.requisition.needed_by,
                "item": line.item_id, "item_label": _item_label(line.item), "uom": line.uom.code,
                "quantity": line.quantity, "ordered": row["ordered"], "quoting": row["quoting"], "open": row["open"],
                "estimated_price": line.estimated_price,
                "vendor": vendor.pk if vendor else None, "vendor_name": vendor.name if vendor else "",
            })
        return Response(rows)

    @action(detail=False, methods=["post"], url_path="request-quotes")
    def ask_quotes(self, request):
        """{lines: [requisition line ids], issue_date?, response_due?}: one request for quotation for what is left of them."""
        takes_only(request.data, "issue_date", "lines", "response_due")
        try:
            ids = {int(line_id) for line_id in (request.data.get("lines") or [])}
        except (TypeError, ValueError):
            ids = set()
        lines = list(PurchaseRequisitionLine.objects.filter(pk__in=ids).select_related("requisition"))
        if not ids or len(lines) != len(ids):
            raise DRFValidationError({"lines": ["Name the requisition lines to ask about."]})
        rfq = request_quotes(lines, issue_date=request.data.get("issue_date"),
                             response_due=request.data.get("response_due"))
        return Response({"rfq": rfq.pk, "number": rfq.number}, status=201)

    @action(detail=False, methods=["get"], url_path="unbilled-freight")
    def unbilled_freight(self, request):
        """Deliveries carried by ?transporter= (or anyone) that no freight bill names yet."""
        from apps.core.models import Party

        from .freight import unbilled_freight

        given = request.query_params.get("transporter")
        # ?search= by delivery or LR number: the freight bill's picker reads this list.
        return Response(unbilled_freight(record_or_404(Party, given, "transporter", optional=True),
                                         search=request.query_params.get("search", "").strip()))

    @action(detail=False, methods=["get"])
    def msme(self, request):
        """Micro and small vendors' bills dated ?start= to ?end=, against the Act's days, as of ?as_of=."""
        from .msme import msme_bills

        start, end = to_date(request.query_params.get("start")), to_date(request.query_params.get("end"))
        if not start or not end:
            raise DRFValidationError({"start": ["Give the first and last bill dates."]})
        return Response(msme_bills(start, end, as_of=request.query_params.get("as_of") or None))

    @action(detail=False, methods=["get"], url_path="msme-statement")
    def msme_statement(self, request):
        """
        The MSME list with its totals and the interest the Act adds (s.16), and, given ?year_start= and
        ?year_end=, the figures the year's accounts state (s.22). Shown, never posted.
        """
        from .msme import msme_note, msme_statement

        start, end = to_date(request.query_params.get("start")), to_date(request.query_params.get("end"))
        if not start or not end:
            raise DRFValidationError({"start": ["Give the first and last bill dates."]})
        found = msme_statement(start, end, as_of=request.query_params.get("as_of") or None)
        year_start = to_date(request.query_params.get("year_start") or None)
        year_end = to_date(request.query_params.get("year_end") or None)
        if year_start and year_end:
            if year_end < year_start:
                raise DRFValidationError({"year_end": ["The year ends after it starts."]})
            found["note"] = msme_note(year_start, year_end)
        return Response(found)

    @action(detail=False, methods=["get"])
    def aging(self, request):
        return Response(_serialise_aging(ap_aging(as_of=request.query_params.get("as_of"))))

    @action(detail=False, methods=["get"], url_path="vendor-performance")
    def performance(self, request):
        """Each vendor's on-time, fill, return and price record over ?start= to ?end=, or ?vendor='s alone."""
        from apps.core.models import Party

        rows = vendor_performance(
            start=request.query_params.get("start"),
            end=request.query_params.get("end"),
            vendor=record_or_404(Party, request.query_params.get("vendor"), "vendor", optional=True),
        )
        return Response([
            {**row, "vendor": str(row["vendor"]), "vendor_name": row["vendor"].name} for row in rows
        ])

    @action(detail=False, methods=["get"], url_path="vendor-performance-records")
    def performance_records(self, request):
        """
        ?vendor='s scorecard over ?start= to ?end=, with the records behind each figure (O725): its order lines,
        receipts and returns, bills priced over the order, inspections rejected, certificates outside
        specification and weight claims. Null where the vendor had no order line in the span.
        """
        from apps.core.models import Party

        from .models import vendor_performance_records

        vendor = record_or_404(Party, request.query_params.get("vendor"), "vendor")
        row = vendor_performance_records(vendor, start=request.query_params.get("start"),
                                         end=request.query_params.get("end"))
        if row is None:
            return Response({"vendor": str(vendor), "vendor_name": vendor.name, "vendor_id": vendor.pk,
                             "records": None})
        # Each record list as the documents it names are read: a store or a planner reads orders, not each bill's
        # number and price nor each weight claim (the payment run's rule). None says withheld, not that none stand.
        records = dict(row["records"])
        for kind, permission in SCORECARD_RECORDS_READ_AS.items():
            if not request.user.has_perm(permission):
                records[kind] = None
        return Response({**row, "records": records, "vendor": str(row["vendor"]), "vendor_name": row["vendor"].name})

    @action(detail=False, methods=["get"], url_path="billed-not-held")
    def billed_not_held_report(self, request):
        # Each field named, not the row passed through: the row carries
        # the order, the vendor and the line, and passing it through
        # crashed on the first one (every test had asked with none).
        return Response([
            {
                "order": row["order"].number, "order_id": row["order"].pk,
                "vendor": str(row["vendor"]), "line_id": row["line"].pk,
                "item": str(row["item"]) if row["item"] else "",
                "quantity": str(row["quantity"]), "value": str(row["value"]),
            }
            for row in billed_not_held()
        ])

    @action(detail=False, methods=["get"])
    def reorder(self, request):
        """
        What has fallen to its reorder point, net of what is on order and already asked for, with each figure
        the need is worked from and who the night's requisition would come from.
        """
        def places(value):
            return value.quantize(Decimal("0.0001")) + 0 if value is not None else None

        return Response([
            {
                "rule": row["rule"].pk,
                "item": str(row["item"]),
                "warehouse": str(row["warehouse"]),
                "on_hand": places(row["on_hand"]),
                "on_order": places(row["on_order"]),
                "requisitioned": places(row["requisitioned"]),
                "committed": places(row["committed"]),
                "projected": places(row["projected"]),
                "minimum": places(row["rule"].minimum),
                "target": places(row["rule"].target),
                # The keys the rows carry: asked as row.get("suggested"), the screen's Short by and Order were
                # blank on every row (O687).
                "shortfall": places(row["shortfall"]),
                "suggested": places(row["quantity"]),
                "vendor": row["vendor"].name if row["vendor"] else "",
                "requested_by": row["rule"].requested_by.name if row["rule"].requested_by_id else "",
            }
            for row in reorder_suggestions()
        ])

    @action(detail=False, methods=["get"], url_path="reorder-raised")
    def raised_by_rules(self, request):
        """
        What the reorder rules have asked for that no confirmed order has taken over yet: each requisition line a
        rule raised, on a requisition still asking, with what of it is still only asked for.
        """
        return Response([
            {
                "id": row["line"].pk, "requisition": row["line"].requisition_id,
                "number": row["line"].requisition.number, "status": row["line"].requisition.status,
                "request_date": row["line"].requisition.request_date,
                "requested_by": row["line"].requisition.requested_by.name,
                "item": str(row["line"].item), "warehouse": str(row["line"].warehouse or ""),
                "quantity": row["line"].quantity.quantize(Decimal("0.0001")) + 0,
                "unit": row["line"].uom.code,
                "still_asked": row["still_asked"].quantize(Decimal("0.0001")) + 0,
            }
            for row in reorder_raised()
        ])

    @action(detail=False, methods=["get"])
    def consignment(self, request):
        return Response([
            {
                "item": str(row["item"]), "item_id": row["item"].pk,
                "warehouse": str(row["warehouse"]), "warehouse_id": row["warehouse"].pk,
                "vendor": str(row["vendor"]), "vendor_id": row["vendor"].pk,
                "quantity": row["quantity"],
            }
            for row in consignment_on_hand()
        ])

    @action(detail=False, methods=["get"], url_path="payment-run")
    def payment_run_report(self, request):
        """
        What is due, so somebody can decide to pay it. A GET: proposing a
        payment run is not making one.
        """
        rows = payment_run(due_by=request.query_params.get("due_by"))
        return Response([
            {
                "vendor": str(row["vendor"]), "vendor_id": row["vendor"].pk,
                "currency": row["currency"].code if row["currency"] else None,
                "total": str(row["total"]),
                "bills": [_bill_row(entry) for entry in row["bills"]],
            }
            for row in rows
        ])


    @action(detail=False, methods=["get"], url_path="vendor-balance")
    def balance(self, request):
        """
        A vendor's net position, signed so one who has been overpaid
        reads negative rather than silently as zero.
        """
        from apps.core.models import Party

        vendor_id = request.query_params.get("vendor")
        if not vendor_id:
            raise DRFValidationError("vendor is required.")
        vendor = get_object_or_404(Party, pk=vendor_id)
        return Response({"vendor": str(vendor), "balance": vendor_balance(vendor)})

    @action(detail=False, methods=["post"], url_path="draw-consignment")
    def draw(self, request):
        """
        Take consigned stock into ownership and raise the bill for it.
        A POST because it buys goods; a GET that bought things would be
        bought again by every refresh.
        """
        from apps.inventory.models import Item, Warehouse

        takes_only(request.data, "from_warehouse", "item", "on_date", "payable_account", "quantity", "to_warehouse",
                   "unit_price")
        required = ("item", "from_warehouse", "to_warehouse", "quantity")
        missing = [field for field in required if request.data.get(field) in (None, "")]
        if missing:
            raise DRFValidationError({field: ["This is required to draw."] for field in missing})
        order, bill = _run(
            draw_consignment,
            item=get_object_or_404(Item, pk=request.data["item"]),
            from_warehouse=get_object_or_404(
                Warehouse, pk=request.data["from_warehouse"]
            ),
            to_warehouse=get_object_or_404(Warehouse, pk=request.data["to_warehouse"]),
            quantity=number(request.data, "quantity", 4),
            # The company's payables account unless one is named, as a bill made by hand takes it.
            payable_account=chosen_or_default(request.data, "payable_account", "payable"),
            unit_price=number(request.data, "unit_price", 4) if request.data.get("unit_price") not in (None, "") else None,
            on_date=request.data.get("on_date"),
        )
        return Response({"order": order.number, "order_id": order.pk, "bill": bill.number, "bill_id": bill.pk},
                        status=201)

    @action(detail=False, methods=["get"], url_path="consignment-draws")
    def draws(self, request):
        """
        The consignment draws whose goods are still ours to put back (O828): each order's item, the bay it drew from,
        what was drawn and what is still held.
        """
        rows = []
        for line in (GoodsReceiptLine.objects.filter(
                receipt__posted=True, receipt__reverses__isnull=True,
                receipt__purchase_order__drawn_from__isnull=False)
                .select_related("receipt__purchase_order__drawn_from", "receipt__purchase_order__vendor",
                                "order_line__item").order_by("-receipt__receipt_date", "-pk")):
            held = line.quantity_returnable()
            if held <= 0:
                continue
            order = line.receipt.purchase_order
            rows.append({"order": order.number, "order_id": order.pk, "drawn_on": line.receipt.receipt_date,
                         "vendor": str(order.vendor), "item": str(line.order_line.item),
                         "bay": str(order.drawn_from), "drawn": line.quantity_received, "held": held})
        return Response(rows)

    @action(detail=False, methods=["post"], url_path="put-back-on-consignment")
    def put_back(self, request):
        """
        The draw's reverse (O828): {"order", "quantity" (all still held unless given), "on_date"}. The goods drawn on
        the order go back on consignment in the vendor's bay they still stand in, by a receipt return whose debit
        note takes the bill back for them. Who may draw may put back.
        """
        takes_only(request.data, "order", "quantity", "on_date")
        if request.data.get("order") in (None, ""):
            raise DRFValidationError({"order": ["Name the consignment draw to put back."]})
        order = record_or_404(PurchaseOrder, request.data["order"], "order")
        returned = _run(
            put_back_on_consignment, order,
            quantity=number(request.data, "quantity", 4) if request.data.get("quantity") not in (None, "") else None,
            on_date=request.data.get("on_date"),
        )
        return Response({"return": returned.number, "return_id": returned.pk,
                         "debit_notes": [{"id": note.pk, "number": note.number, "total": note.total()}
                                         for note in returned.debit_notes_created]}, status=201)

    @action(detail=False, methods=["post"], url_path="raise-reorder-requisition")
    def raise_reorder(self, request):
        """
        Turn the suggestions into a requisition somebody has to approve, asked for by the employee whose login
        this is. A requisition and not an order: a rule firing on stale data should cost a conversation, not a
        delivery. It passed the login where the employee belongs, and failed with a 500 on the first item short.
        """
        from apps.core.scoping import party_of
        from apps.inventory.models import Warehouse

        takes_only(request.data, "on_date", "warehouse")
        asker = party_of(request.user)
        if asker is None:
            raise DRFValidationError(
                f"{request.user.get_username()} is not an employee's login, and a requisition names the employee "
                "who asks. Ask HR to link the login to its employee, or raise it from the employee's own.")
        warehouse_id = request.data.get("warehouse")
        requisition = _run(
            raise_reorder_requisition,
            requested_by=asker,
            warehouse=(
                get_object_or_404(Warehouse, pk=warehouse_id) if warehouse_id else None
            ),
            on_date=request.data.get("on_date"),
        )
        return Response({"id": requisition.pk, "requisition": str(requisition)}, status=201)


def _bill_row(entry):
    from apps.accounting.balances import money_of, restated_row

    if "restatement" in entry:  # on a restatement's own day, what it moved the payable by (O416)
        return restated_row(entry)
    if "payment" in entry:  # paid ahead of the bill, or refunded to us before a note took it (O412)
        payment = entry["payment"]
        return {"id": payment.pk, "number": payment.number, "reference": payment.reference,
                "vendor": str(payment.party), **money_of(entry), "kind": "payment"}
    bill = entry["bill"]
    if "currency" not in entry:
        # A payment run's row: what is paid, in the bill's own currency, as the run groups it.
        entry = {**entry, "currency": bill.currency.code if bill.currency_id else "", "due_in_currency": entry["amount_due"]}
    return {
        "id": bill.pk, "number": bill.number, "reference": bill.reference, "vendor": str(bill.vendor),
        **money_of(entry), "kind": "debit_note" if bill.debits_id else "bill",
    }


def _serialise_aging(report):
    """
    ap_aging()'s buckets, each with its bills. This once flattened rows of
    an older shape, and crashed on the first outstanding bill: every test
    had asked it with nothing owed.
    """
    return {
        key: {"count": bucket["count"], "total": bucket["total"],
              "bills": [_bill_row(entry) for entry in bucket["bills"]]}
        for key, bucket in report.items()
    }


from .models import WeightClaim  # noqa: E402
from .serializers import WeightClaimSerializer  # noqa: E402


class WeightClaimViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Goods short on the weighbridge: raised, settled by a debit note or a recovery, or withdrawn (L17)."""

    serializer_class = WeightClaimSerializer
    queryset = WeightClaim.objects.select_related("receipt__purchase_order__vendor", "transporter", "debit_note")
    http_method_names = ["get", "post", "head", "options"]
    filter_fields = ["status", "against", "receipt"]
    search_fields = ["number", "receipt__number", "receipt__purchase_order__vendor__name"]
    date_field = "raised_on"
    ordering_fields = ["raised_on", "number"]
    action_permission_map = {
        "settle": "purchasing.settle_weightclaim",
        "withdraw": "purchasing.change_weightclaim",
    }

    @action(detail=True, methods=["post"])
    def settle(self, request, pk=None):
        """{bill_line, on_date, supplier_note_number} against the supplier; {on_date} against the transporter."""
        takes_only(request.data, "bill_line", "on_date", "supplier_note_number")
        claim = self.get_object()
        bill_line = record_or_404(BillLine, request.data.get("bill_line"), "bill_line", optional=True)
        claim.settle(bill_line=bill_line, on_date=request.data.get("on_date") or None,
                     supplier_note_number=request.data.get("supplier_note_number") or "")
        return Response(self.get_serializer(claim).data)

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        takes_only(request.data, "on_date", "reason")
        claim = self.get_object()
        claim.withdraw(reason=request.data.get("reason") or "", on_date=request.data.get("on_date") or None)
        return Response(self.get_serializer(claim).data)
