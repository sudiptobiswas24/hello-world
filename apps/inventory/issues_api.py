"""
The API for indents, store issues and their returns (O735). Approving, posting, filling and closing are actions:
a status somebody could PATCH is not a state machine.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from apps.core.api import ModelSerializer, takes_only
from apps.core.audit import AuditableViewSetMixin

from .issues import Indent, IndentLine, StoreIssue, StoreIssueLine, StoreReturn, StoreReturnLine
from .serializers import HidesStockMoney, approval_of, sees_stock_value
from .views import ApprovedAboveALimitActions


def _run(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)


def _label(item):
    return f"{item.sku} · {item.name}"


class IndentLineSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    uom_code = serializers.CharField(source="uom.code", read_only=True, default="")
    issued = serializers.SerializerMethodField()
    outstanding = serializers.SerializerMethodField()

    class Meta:
        model = IndentLine
        fields = ["id", "indent", "item", "uom", "quantity", "notes", "item_label", "uom_code", "issued",
                  "outstanding"]
        extra_kwargs = {"uom": {"required": False}}

    def get_item_label(self, line):
        return _label(line.item)

    def get_issued(self, line):
        return line.issued()

    def get_outstanding(self, line):
        return line.outstanding()


class IndentSerializer(ModelSerializer):
    lines = IndentLineSerializer(many=True, read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True, default="")
    cost_centre_name = serializers.CharField(source="cost_centre.name", read_only=True, default="")
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True, default="")
    expense_account_name = serializers.CharField(source="expense_account.name", read_only=True, default="")
    requested_by_name = serializers.CharField(source="requested_by.party.name", read_only=True, default="")
    approved_by_name = serializers.CharField(source="approved_by", read_only=True, default="")

    class Meta:
        model = Indent
        fields = ["id", "number", "indent_date", "department", "cost_centre", "warehouse", "expense_account",
                  "requested_by", "machine", "needed_by", "notes", "status", "approved_by", "approved_at", "lines",
                  "department_name", "cost_centre_name", "warehouse_name", "expense_account_name",
                  "requested_by_name", "approved_by_name"]
        read_only_fields = ["number", "status", "approved_by", "approved_at"]
        extra_kwargs = {"cost_centre": {"required": False}}


class StoreIssueLineSerializer(HidesStockMoney, ModelSerializer):
    stock_money = ("unit_cost", "posted_value")
    item_label = serializers.SerializerMethodField()
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")
    uom_code = serializers.CharField(source="uom.code", read_only=True, default="")
    returned = serializers.SerializerMethodField()

    class Meta:
        model = StoreIssueLine
        fields = ["id", "issue", "indent_line", "item", "uom", "quantity", "lot", "bin", "notes", "stock_quantity",
                  "unit_cost", "posted_value", "movement", "item_label", "lot_code", "uom_code", "returned"]
        read_only_fields = ["stock_quantity", "unit_cost", "posted_value", "movement"]
        # The item, where the indent line it fills says it (the model's save): no screen could leave it out.
        extra_kwargs = {"uom": {"required": False}, "item": {"required": False}}

    def get_item_label(self, line):
        return _label(line.item)

    def get_returned(self, line):
        return line.returned()


class StoreIssueSerializer(HidesStockMoney, ModelSerializer):
    stock_money = ("total_value",)
    lines = StoreIssueLineSerializer(many=True, read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True, default="")
    cost_centre_name = serializers.CharField(source="cost_centre.name", read_only=True, default="")
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True, default="")
    expense_account_name = serializers.CharField(source="expense_account.name", read_only=True, default="")
    receiver_name = serializers.CharField(source="receiver.party.name", read_only=True, default="")
    indent_number = serializers.CharField(source="indent.number", read_only=True, default="")
    total_value = serializers.SerializerMethodField()
    # An issue with no indent, past the company's limit: who approved it, and what holds a draft up (g105).
    approved_by_name = serializers.CharField(source="approved_by", read_only=True, default="")
    approval = serializers.SerializerMethodField()

    def get_approval(self, issue):
        return approval_of(self, issue)

    class Meta:
        model = StoreIssue
        fields = ["id", "number", "issue_date", "warehouse", "indent", "department", "cost_centre",
                  "expense_account", "machine", "receiver", "memo", "posted", "posted_at", "journal_entry", "lines",
                  "department_name", "cost_centre_name", "warehouse_name", "expense_account_name", "receiver_name",
                  "indent_number", "total_value", "approved_by", "approved_by_name", "approved_at", "approval_note",
                  "approval"]
        read_only_fields = ["number", "posted", "posted_at", "journal_entry", "approved_by", "approved_at",
                            "approval_note"]
        # Each taken from the indent when it fills one (the model's save): required, no screen could leave
        # them out.
        extra_kwargs = {key: {"required": False} for key in ("warehouse", "department", "cost_centre",
                                                             "expense_account")}

    def get_total_value(self, issue):
        """Posted, what it booked; a draft, what posting it now would take (worth_now), never the 0.00 its unposted
        lines added up to (the 24 December drive, inv14). A draft's figure replays the shelf for every line, so it is
        worked out on the one record read, as approval_of() is, and only for whoever reads stock value: priced on
        the list too, a page of drafts cost about four queries a line, paid mostly by store staff whose rows
        HidesStockMoney then emptied (the round 2 review)."""
        if not sees_stock_value(self.context.get("request")):
            return None
        if not issue.posted:
            if getattr(self.context.get("view"), "action", None) == "list":
                return None
            return issue.worth_now()
        return sum((line.posted_value or Decimal("0") for line in issue.lines.all()), Decimal("0.00"))


class StoreReturnLineSerializer(HidesStockMoney, ModelSerializer):
    stock_money = ("posted_value",)
    item_label = serializers.SerializerMethodField()

    class Meta:
        model = StoreReturnLine
        fields = ["id", "store_return", "issue_line", "quantity", "notes", "posted_value", "movement", "item_label"]
        read_only_fields = ["posted_value", "movement"]

    def get_item_label(self, line):
        return _label(line.issue_line.item)


class StoreReturnSerializer(ModelSerializer):
    lines = StoreReturnLineSerializer(many=True, read_only=True)
    issue_number = serializers.CharField(source="issue.number", read_only=True, default="")

    class Meta:
        model = StoreReturn
        fields = ["id", "number", "return_date", "issue", "memo", "posted", "posted_at", "journal_entry", "lines",
                  "issue_number"]
        read_only_fields = ["number", "posted", "posted_at", "journal_entry"]


class IndentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Indent.objects.select_related("department", "cost_centre", "warehouse", "expense_account",
                                             "requested_by__party", "approved_by").prefetch_related("lines__item")
    serializer_class = IndentSerializer
    filter_fields = ["status", "department", "warehouse"]
    search_fields = ["number", "notes", "machine"]
    date_field = "indent_date"
    ordering_fields = ["indent_date", "number"]
    action_permission_map = {
        "approve": "inventory.approve_indent",
        "withdraw": "inventory.approve_indent",
        "close": "inventory.change_indent",
        "reopen": "inventory.change_indent",
        "cancel": "inventory.change_indent",
        "fill": "inventory.add_storeissue",
    }

    def _answer(self):
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().approve, by=request.user)
        return self._answer()

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().withdraw)
        return self._answer()

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().close)
        return self._answer()

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().reopen)
        return self._answer()

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().cancel)
        return self._answer()

    @action(detail=True, methods=["post"])
    def fill(self, request, pk=None):
        """{receiver, issue_date?}: a draft issue of what the shelf can cover of what is still wanted."""
        from apps.hr.models import Employee

        takes_only(request.data, "receiver", "issue_date")
        receiver = get_object_or_404(Employee, pk=request.data.get("receiver"))
        issue = _run(StoreIssue.from_indent, self.get_object(), receiver, request.data.get("issue_date"))
        return Response(StoreIssueSerializer(issue, context=self.get_serializer_context()).data)


class IndentLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = IndentLine.objects.select_related("item", "uom", "indent")
    serializer_class = IndentLineSerializer
    filter_fields = ["indent"]


class StoreIssueViewSet(ApprovedAboveALimitActions, AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StoreIssue.objects.select_related(
        "department", "cost_centre", "warehouse", "expense_account", "receiver__party", "indent",
    ).prefetch_related("lines__item", "lines__lot", "lines__uom")
    serializer_class = StoreIssueSerializer
    filter_fields = ["posted", "department", "cost_centre", "warehouse", "indent"]
    search_fields = ["number", "memo", "machine"]
    date_field = "issue_date"
    ordering_fields = ["issue_date", "number"]
    action_permission_map = {"post": "inventory.change_storeissue",
                             "approve": "inventory.approve_stockadjustment"}

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().post, by=request.user)
        return Response(self.get_serializer(self.get_object()).data)


class StoreIssueLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StoreIssueLine.objects.select_related("item", "issue", "lot", "uom")
    serializer_class = StoreIssueLineSerializer
    filter_fields = ["issue"]


class StoreReturnViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StoreReturn.objects.select_related("issue").prefetch_related("lines__issue_line__item")
    serializer_class = StoreReturnSerializer
    filter_fields = ["posted", "issue"]
    search_fields = ["number", "memo"]
    date_field = "return_date"
    ordering_fields = ["return_date", "number"]
    action_permission_map = {"post": "inventory.change_storereturn"}

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().post)
        return Response(self.get_serializer(self.get_object()).data)


class StoreReturnLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StoreReturnLine.objects.select_related("issue_line__item", "store_return")
    serializer_class = StoreReturnLineSerializer
    filter_fields = ["store_return"]
