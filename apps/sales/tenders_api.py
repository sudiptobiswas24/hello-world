"""
Tenders over the API (tenders.py).

    /api/sales/tenders/                      the register; {id}/submit/, reopen/, record_result/ {won, reason,
                                             on_date}, undo_result/, make_order/, make_rate_contract/ {code,
                                             valid_from, valid_to}; the deposit: pay_emd/ {bank_account, on_date},
                                             refund_emd/ {bank_account, on_date}, forfeit_emd/ {reason, on_date},
                                             undo_emd/ {reason, on_date}
    /api/sales/tender-lines/                 our bid, while it is being prepared
    /api/sales/tender-bids/                  the bids as opened, with their ranks
    /api/sales/emd-movements/                the deposit's movements, read only
"""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.accounting.models import Account
from apps.core.api import ModelSerializer, flag, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin

from .tenders import EmdMovement, Tender, TenderBid, TenderLine
from .views import AgreedWithMixin


class TenderSerializer(ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    our_total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    ranking = serializers.SerializerMethodField()
    emd_state = serializers.SerializerMethodField()
    sales_order_number = serializers.CharField(source="sales_order.number", read_only=True, default="")
    # Taken back only while a draft (Tender.take_back_what_it_made): the screen offers it then alone (O850).
    sales_order_status = serializers.CharField(source="sales_order.status", read_only=True, default="")
    rate_contract_code = serializers.CharField(source="rate_contract.code", read_only=True, default="")

    class Meta:
        model = Tender
        read_back_lists = ["ranking"]
        fields = ["id", "number", "customer", "customer_name", "reference", "title", "due_on", "status",
                  "submitted_on", "emd_amount", "emd_state", "our_rank", "our_total", "ranking", "result_on",
                  "result_reason", "sales_order", "sales_order_number", "sales_order_status", "rate_contract",
                  "rate_contract_code",
                  "notes"]
        read_only_fields = ["number", "status", "submitted_on", "result_on", "result_reason", "sales_order",
                            "rate_contract"]

    def get_ranking(self, tender):
        return tender.ranking()

    def get_emd_state(self, tender):
        standing = tender.emd_movements.filter(reversed_entry__isnull=True).order_by("-pk").first()
        return standing.kind if standing else ""


class TenderViewSet(AgreedWithMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    """Read and written as the customer it is for: a rep sees the tenders of the customers they carry."""

    queryset = Tender.objects.select_related("customer", "sales_order", "rate_contract")
    serializer_class = TenderSerializer
    search_fields = ["number", "reference", "title", "customer__name"]
    filter_fields = ["status", "customer"]
    date_field = "due_on"
    ordering_fields = ["due_on", "number"]
    action_permission_map = {
        "submit": "sales.change_tender", "reopen": "sales.change_tender", "record_result": "sales.change_tender",
        "undo_result": "sales.change_tender", "make_order": "sales.add_salesorder",
        "make_rate_contract": "sales.add_pricelist", "take_back_what_it_made": "sales.change_tender",
        "pay_emd": "sales.move_emd", "refund_emd": "sales.move_emd", "forfeit_emd": "sales.move_emd",
        "undo_emd": "sales.move_emd",
    }

    def _answer(self, tender):
        tender.refresh_from_db()
        return Response(self.get_serializer(tender).data)

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        takes_only(request.data, "on_date")
        tender = self.get_object()
        tender.submit(request.data.get("on_date"))
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        takes_only(request.data)
        tender = self.get_object()
        tender.reopen()
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def record_result(self, request, pk=None):
        takes_only(request.data, "won", "reason", "on_date")
        tender = self.get_object()
        tender.record_result(flag(request.data, "won", False), str(request.data.get("reason", "")),
                             request.data.get("on_date"))
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def undo_result(self, request, pk=None):
        takes_only(request.data)
        tender = self.get_object()
        tender.undo_result()
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def make_order(self, request, pk=None):
        takes_only(request.data, "on_date")
        tender = self.get_object()
        tender.make_order(request.user, request.data.get("on_date"))
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def make_rate_contract(self, request, pk=None):
        takes_only(request.data, "code", "valid_from", "valid_to")
        tender = self.get_object()
        tender.make_rate_contract(str(request.data.get("code", "")), request.data.get("valid_from"),
                                  request.data.get("valid_to"), user=request.user)
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def take_back_what_it_made(self, request, pk=None):
        takes_only(request.data)
        tender = self.get_object()
        # Taking back deletes what the tender made: asked the permission to delete that, as its own page asks it.
        # On change_tender alone a Sales Rep, who may only read price lists, deleted a customer's rate contract
        # here that the price-list page refused them (review of w2-sal, probe test_E).
        made, needed = ((tender.sales_order, "sales.delete_salesorder") if tender.sales_order_id else
                        (tender.rate_contract, "sales.delete_pricelist") if tender.rate_contract_id else (None, None))
        if needed and not request.user.has_perm(needed):
            raise PermissionDenied(f"Taking back {tender} deletes {made}, and you may not delete "
                                   f"{'orders' if tender.sales_order_id else 'price lists'}.")
        tender.take_back_what_it_made()
        return self._answer(tender)

    def _bank(self, request):
        value = request.data.get("bank_account")
        return record_or_404(Account, value, "bank_account") if value not in (None, "") else None

    @action(detail=True, methods=["post"])
    def pay_emd(self, request, pk=None):
        takes_only(request.data, "bank_account", "on_date")
        tender = self.get_object()
        tender.pay_emd(self._bank(request), request.data.get("on_date"))
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def refund_emd(self, request, pk=None):
        takes_only(request.data, "bank_account", "on_date")
        tender = self.get_object()
        tender.refund_emd(self._bank(request), request.data.get("on_date"))
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def forfeit_emd(self, request, pk=None):
        takes_only(request.data, "reason", "on_date")
        tender = self.get_object()
        tender.forfeit_emd(str(request.data.get("reason", "")), request.data.get("on_date"))
        return self._answer(tender)

    @action(detail=True, methods=["post"])
    def undo_emd(self, request, pk=None):
        takes_only(request.data, "reason", "on_date")
        tender = self.get_object()
        tender.undo_emd(str(request.data.get("reason", "")), request.data.get("on_date"))
        return self._answer(tender)


class TenderLineSerializer(ModelSerializer):
    item_name = serializers.CharField(source="item.name", read_only=True)
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)

    class Meta:
        model = TenderLine
        fields = ["id", "tender", "item", "item_name", "description", "quantity", "uom", "rate", "amount"]
        extra_kwargs = {"uom": {"required": False}, "description": {"required": False}}


class TenderLineViewSet(AgreedWithMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    customer_path = "tender__customer"
    queryset = TenderLine.objects.select_related("item")
    serializer_class = TenderLineSerializer
    filter_fields = ["tender"]


class TenderBidSerializer(ModelSerializer):
    class Meta:
        model = TenderBid
        fields = ["id", "tender", "bidder", "amount", "rank", "note"]


class TenderBidViewSet(AgreedWithMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    customer_path = "tender__customer"
    queryset = TenderBid.objects.all()
    serializer_class = TenderBidSerializer
    filter_fields = ["tender"]


class EmdMovementSerializer(ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    bank_account_name = serializers.CharField(source="bank_account.name", read_only=True, default="")

    class Meta:
        model = EmdMovement
        fields = ["id", "tender", "kind", "kind_label", "date", "amount", "bank_account", "bank_account_name",
                  "reason", "reversed_on", "undo_reason"]
        read_only_fields = fields


class EmdMovementViewSet(AgreedWithMixin, viewsets.ReadOnlyModelViewSet):
    customer_path = "tender__customer"
    queryset = EmdMovement.objects.select_related("bank_account")
    serializer_class = EmdMovementSerializer
    filter_fields = ["tender", "kind"]
    date_field = "date"
