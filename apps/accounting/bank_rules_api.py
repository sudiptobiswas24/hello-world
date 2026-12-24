"""Bank reconciliation rules over the API (accounting.bank_rules): the rules, and what they propose for a statement."""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import ModelSerializer, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin

from .bank_rules import BankRule, accept, proposals
from .models import BankStatement, BankStatementLine


class BankRuleSerializer(ModelSerializer):
    # A rule may name no account or no bank: "account.__str__" then read None's own __str__, and the API sent
    # "<method-wrapper '__str__' of NoneType object>" for a rule for any bank (drive acct5).
    account_name = serializers.SerializerMethodField()
    party_name = serializers.CharField(source="party.name", read_only=True, default="")
    bank_account_name = serializers.SerializerMethodField()

    def get_account_name(self, rule):
        return str(rule.account) if rule.account_id else ""

    def get_bank_account_name(self, rule):
        return str(rule.bank_account) if rule.bank_account_id else ""

    class Meta:
        model = BankRule
        fields = ["id", "name", "bank_account", "bank_account_name", "narration_contains", "amount_from", "amount_to",
                  "direction", "action", "account", "account_name", "party", "party_name", "priority", "is_active"]


class BankRuleViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    The rules. `proposals/?statement=` lists what they propose for a statement's unexplained lines, changing nothing;
    `accept/` {"line", "rule"} does one, as the person accepting it.
    """

    queryset = BankRule.objects.select_related("account", "party", "bank_account")
    serializer_class = BankRuleSerializer
    search_fields = ["name", "narration_contains"]
    filter_fields = ["bank_account", "action", "is_active"]
    ordering_fields = ["priority", "name"]
    extra_params = ("statement",)
    action_permission_map = {
        "proposals": "accounting.view_bankstatement",
        # What it would do is asked again of the person in accept(): a posting, a match or a payment recorded.
        "accept": "accounting.change_bankstatementline",
    }

    @action(detail=False, methods=["get"])
    def proposals(self, request):
        statement = record_or_404(BankStatement, request.query_params.get("statement"), "statement")
        return Response([{
            "line": line.pk, "date": line.date, "description": line.description, "reference": line.reference,
            "amount": line.amount, "rule": rule.pk, "rule_name": rule.name, **said,
        } for line, rule, said in proposals(statement)])

    @action(detail=False, methods=["post"])
    def accept(self, request):
        takes_only(request.data, "line", "rule")
        line = record_or_404(BankStatementLine, request.data.get("line"), "line")
        rule = record_or_404(BankRule, request.data.get("rule"), "rule")
        done = accept(line, rule, user=request.user)
        done.refresh_from_db()
        return Response({"line": done.pk, "payment": done.payment_id, "journal_entry": done.journal_entry_id,
                         "resolved": done.is_resolved()})
