from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Exists, OuterRef, Prefetch
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated

from apps.core.permissions import ActionPermission, RequiredPermission
from rest_framework.response import Response

from apps.core.api import NOT_NEGATIVE, flag, number, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Company, Party, to_date
from apps.core.scoping import scoped

from decimal import Decimal

from .analytic import CostCentre
from .budgets import Budget, BudgetLine, budget_report
from .recurring import RecurringJournal, RecurringJournalLine, generate_due_journals
from . import annual, annual_workbooks
from .reports import balance_sheet, profit_and_loss, trial_balance
from .models import (
    Account,
    AccountingPeriod,
    BankStatementLine,
    FiscalPosition,
    FiscalPositionTaxMapping,
    JournalEntry,
    JournalLine,
    Payment,
    PartyTaxProfile,
    Tax,
    TaxGroup,
    compute_taxes,
)
from .serializers import (
    AccountingPeriodSerializer,
    BudgetLineSerializer,
    BudgetSerializer,
    CostCentreSerializer,
    RecurringJournalLineSerializer,
    RecurringJournalSerializer,
    AccountSerializer,
    FiscalPositionSerializer,
    FiscalPositionTaxMappingSerializer,
    JournalEntrySerializer,
    JournalLineSerializer,
    PartyTaxProfileSerializer,
    PaymentSerializer,
    TaxGroupSerializer,
    TaxSerializer,
)


class CostCentreViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The analytic dimension (analytic.py): the centres, and ?from=&to= `report/` of posted expenses by centre."""

    search_fields = ["code", "name"]
    filter_fields = ["is_active"]
    ordering_fields = ["code", "name"]
    queryset = CostCentre.objects.all()
    serializer_class = CostCentreSerializer
    action_permission_map = {"report": "accounting.view_journalentry"}

    @action(detail=False, methods=["get"])
    def report(self, request):
        from .analytic import costs_by_centre

        return Response(costs_by_centre(request.query_params.get("from") or None, request.query_params.get("to") or None))


class AccountingPeriodViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The months and years the books are reported for, and which are closed against posting."""

    search_fields = ["name", "note"]
    filter_fields = ["closed"]
    date_field = "end_date"
    ordering_fields = ["start_date", "end_date", "name"]
    queryset = AccountingPeriod.objects.select_related("closed_by")
    serializer_class = AccountingPeriodSerializer
    action_permission_map = {
        "close": "accounting.close_accountingperiod",
        "reopen": "accounting.close_accountingperiod",
    }

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """Lock the period: nothing further posts into it ({"note"} says why or by whose sign-off)."""
        takes_only(request.data, "note")
        period = self.get_object()
        period.close(by=request.user, note=str(request.data.get("note") or ""))
        return Response(self.get_serializer(period).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        takes_only(request.data, "note")
        period = self.get_object()
        period.reopen(by=request.user, note=str(request.data.get("note") or ""))
        return Response(self.get_serializer(period).data)


class BudgetViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Budgets (budgets.py), and each one's `report/?as_of=` against what posted."""

    search_fields = ["code", "name"]
    filter_fields = ["is_active"]
    date_field = "start_date"
    ordering_fields = ["start_date", "code", "name"]
    queryset = Budget.objects.prefetch_related("lines__account", "lines__cost_centre")
    serializer_class = BudgetSerializer
    action_permission_map = {"report": "accounting.view_journalentry"}

    @action(detail=True, methods=["get"])
    def report(self, request, pk=None):
        return Response(budget_report(self.get_object(), request.query_params.get("as_of") or None))


class BudgetLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    filter_fields = ["budget", "account", "cost_centre"]
    queryset = BudgetLine.objects.select_related("budget", "account", "cost_centre")
    serializer_class = BudgetLineSerializer


class RecurringJournalViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Schedules of journal entries (recurring.py): `generate/` takes one's next entry, `run/` every entry due."""

    search_fields = ["code", "memo"]
    filter_fields = ["is_active", "interval", "auto_post"]
    date_field = "next_run_date"
    ordering_fields = ["next_run_date", "code"]
    queryset = RecurringJournal.objects.prefetch_related("lines__account", "lines__party", "lines__cost_centre")
    serializer_class = RecurringJournalSerializer
    action_permission_map = {
        "generate": "accounting.add_journalentry",
        "run": "accounting.add_journalentry",
    }

    def _may_post(self, request, schedules):
        from apps.core.permissions import MONEY_FROM_THE_PLANT, from_the_plant

        # A schedule that posts what it makes posts as whoever runs it.
        if any(schedule.auto_post for schedule in schedules) and not request.user.has_perm(
                "accounting.post_journalentry"):
            raise PermissionDenied("This schedule posts each entry it makes, which takes the right to post "
                                   "journal entries.")
        # And only from the plant, as posting one by hand is (g118): run from outside, it posted what a journal's own
        # Post was refused.
        if any(schedule.auto_post for schedule in schedules) and not from_the_plant(request):
            raise PermissionDenied(MONEY_FROM_THE_PLANT)

    @action(detail=True, methods=["post"])
    def generate(self, request, pk=None):
        """Take the next entry from this schedule ({"on_date"} dates it other than its due day)."""
        takes_only(request.data, "next_run_date", "on_date")
        schedule = self.get_object()
        self._may_post(request, [schedule])
        entry = schedule.generate_one(on_date=request.data.get("on_date") or None,
                                      expected=request.data.get("next_run_date") or None)
        return Response(JournalEntrySerializer(entry).data)

    @action(detail=False, methods=["post"])
    def run(self, request):
        """Take every entry now due across the active schedules ({"as_of"} runs as of another day)."""
        takes_only(request.data, "as_of")
        as_of = request.data.get("as_of") or None
        self._may_post(request, [s for s in RecurringJournal.objects.filter(is_active=True) if s.is_due(as_of)])
        made, refused = generate_due_journals(as_of=as_of)
        return Response({"made": JournalEntrySerializer(made, many=True).data,
                         "refused": [{"code": code, "why": why} for code, why in refused]})


class RecurringJournalLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    filter_fields = ["schedule"]
    queryset = RecurringJournalLine.objects.select_related("schedule", "account", "party", "cost_centre")
    serializer_class = RecurringJournalLineSerializer


class AccountViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    search_fields = ["code", "name"]
    # holds_money=true&is_active=true: what a "paid from" picker offers.
    filter_fields = ["account_type", "is_active", "parent", "holds_money"]
    ordering_fields = ["code", "name"]

    queryset = Account.objects.select_related("parent")
    serializer_class = AccountSerializer
    # ?settled_by_payment=true: what a payment this person records may stand against, Money paid's Settles picker
    # (accounting.money.accounts_a_payment_may_settle); =staff, for one of the staff.
    extra_params = ("settled_by_payment",)

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        asked = self.request.query_params.get("settled_by_payment")
        if asked == "staff" or flag(self.request.query_params, "settled_by_payment", False):
            from .money import accounts_a_payment_may_settle

            queryset = queryset.filter(pk__in=accounts_a_payment_may_settle(
                self.request.user, staff=asked == "staff").values("pk"))
        return queryset
    # The chart is reference data every role reads; what was posted to an
    # account is the books, and reading it is reading journal entries.
    action_permission_map = {"ledger": "accounting.view_journalentry"}

    @action(detail=True, methods=["get"])
    def ledger(self, request, pk=None):
        """
        ?from=&to=&page=&page_size=: the account's posted lines, newest
        first, each with the balance after it, under what it opened and
        closed at. The running balance is the database's window over the
        whole period, so page five is as right as page one; the opening is
        everything before `from`, summed in the database too.
        """
        from django.db.models import F, Sum, Value, Window
        from django.db.models.functions import Coalesce

        from apps.core.api import whole_number
        from apps.core.models import to_date

        account = self.get_object()
        params = request.query_params
        start, end = to_date(params.get("from")), to_date(params.get("to"))
        page = whole_number(params, "page", default=1, least=1)
        size = min(whole_number(params, "page_size", default=50, least=1), 500)
        zero = Value(Decimal("0"))

        posted = JournalLine.objects.filter(account=account, entry__posted=True)

        def movement(lines):
            return lines.aggregate(debit=Coalesce(Sum("debit"), zero), credit=Coalesce(Sum("credit"), zero))

        before = movement(posted.filter(entry__date__lt=start)) if start else {"debit": 0, "credit": 0}
        opening = Decimal(before["debit"]) - Decimal(before["credit"])
        period = posted
        if start:
            period = period.filter(entry__date__gte=start)
        if end:
            period = period.filter(entry__date__lte=end)
        totals = movement(period)
        if params.get("download") == "xlsx":
            return _ledger_workbook(account, start, end, opening, totals, period)
        count = period.count()
        rows = period.select_related("entry", "party").annotate(moved=Window(
            Sum(F("debit") - F("credit")),
            order_by=[F("entry__date").asc(), F("entry_id").asc(), F("id").asc()],
        )).order_by("-entry__date", "-entry_id", "-id")[(page - 1) * size: page * size]
        response = Response({
            "account": {"id": account.pk, "code": account.code, "name": account.name,
                        "account_type": account.account_type},
            "from": start, "to": end,
            "opening": opening,
            "debit": totals["debit"], "credit": totals["credit"],
            "closing": opening + totals["debit"] - totals["credit"],
            "lines": [{
                "id": line.pk, "entry": line.entry_id, "date": line.entry.date,
                "reference": line.entry.reference, "memo": line.description or line.entry.memo,
                "party": line.party.name if line.party_id else "",
                "debit": line.debit, "credit": line.credit,
                "balance": opening + line.moved,
            } for line in rows],
        })
        response["X-Total-Count"] = str(count)
        response["X-Page"] = str(page)
        response["X-Page-Size"] = str(size)
        return response


class JournalEntryViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    search_fields = ["reference", "memo"]
    filter_fields = ["posted", "recurring_journal"]
    date_field = "date"
    ordering_fields = ["date"]

    queryset = JournalEntry.objects.prefetch_related(
        Prefetch("lines", queryset=JournalLine.objects.select_related("account", "party")))
    serializer_class = JournalEntrySerializer
    action_permission_map = {
        "post_entry": "accounting.post_journalentry",
        "reverse": "accounting.post_journalentry",
    }

    def get_serializer_context(self):
        # Which document keeps an entry is asked of every model that can: one page's worth, not a list's.
        return {**super().get_serializer_context(), "one": self.action == "retrieve"}

    @action(detail=True, methods=["post"])
    def post_entry(self, request, pk=None):
        entry = self.get_object()
        try:
            entry.refuse_accounts_in_another_currency()
            entry.post()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(entry).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        takes_only(request.data, "memo", "date")
        entry = self.get_object()
        try:
            reversal = entry.reverse_by_hand(memo=request.data.get("memo", ""),
                                             on_date=request.data.get("date") or None)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(reversal).data)


class JournalLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    # ?account=…&entry__posted=true&from=…&to=… is an account's ledger,
    # newest first: the entry date index answers a page of it without
    # sorting every line the account ever had.
    filter_fields = ["account", "party", "entry", "entry__posted"]
    date_field = "entry__date"

    queryset = JournalLine.objects.select_related("entry", "account", "party").order_by(
        "-entry__date", "-entry_id", "-id")
    serializer_class = JournalLineSerializer


class TaxGroupViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = TaxGroup.objects.all()
    serializer_class = TaxGroupSerializer
    search_fields = ["code", "name"]


class TaxViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Tax.objects.select_related("group", "collected_account", "paid_account")
    serializer_class = TaxSerializer
    filter_fields = ["group", "scope", "is_active", "gst_head", "computation"]
    search_fields = ["code", "name"]
    # A POST that works an amount out and keeps nothing: reading taxes.
    action_permission_map = {"preview": "accounting.view_tax"}

    @action(detail=False, methods=["post"])
    def preview(self, request):
        """
        Compute tax on an amount without creating a document:
        {"amount": "100.00", "quantity": "1", "tax_ids": [1, 2], "party_id": 5}
        """
        takes_only(request.data, "amount", "party_id", "quantity", "tax_ids")
        # A line's price and quantity, at their columns' places (accounting/mixins.py); a credit's line is positive too.
        amount = number(request.data, "amount", 2, sign=NOT_NEGATIVE)
        quantity = number(request.data, "quantity", 4, default="1")

        taxes = list(Tax.objects.filter(pk__in=request.data.get("tax_ids", [])))

        party_id = request.data.get("party_id")
        if party_id:
            profile = PartyTaxProfile.objects.filter(party_id=party_id).first()
            if profile:
                taxes = profile.applicable_taxes(taxes)

        base, lines, total = compute_taxes(taxes, amount, quantity)
        return Response({
            "base": base,
            "taxes": [
                {"id": tax.pk, "code": tax.code, "name": tax.name, "amount": tax_amount}
                for tax, tax_amount in lines
            ],
            "total": total,
        })


class FiscalPositionViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = FiscalPosition.objects.prefetch_related("tax_mappings__source_tax", "tax_mappings__target_tax")
    serializer_class = FiscalPositionSerializer
    filter_fields = ["is_active", "country"]
    search_fields = ["code", "name"]


class FiscalPositionTaxMappingViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = FiscalPositionTaxMapping.objects.select_related("source_tax", "target_tax")
    serializer_class = FiscalPositionTaxMappingSerializer
    filter_fields = ["fiscal_position", "source_tax"]


class PartyTaxProfileViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    A party's tax standing, read and written within the party scope
    (apps/core/scoping.py): a rep read another rep's customer's PAN here,
    and the notes, files and history on it, which ask this queryset.
    """

    queryset = PartyTaxProfile.objects.select_related("party", "fiscal_position")
    serializer_class = PartyTaxProfileSerializer
    filter_fields = ["party", "fiscal_position", "tax_exempt"]
    search_fields = ["gstin", "party__name"]

    def get_queryset(self):
        return scoped(super().get_queryset(), self.request.user, "party")

    def _check_party(self, serializer):
        party = serializer.validated_data.get("party", getattr(serializer.instance, "party", None))
        if party is not None and not scoped(Party.objects.filter(pk=party.pk), self.request.user).exists():
            raise DRFValidationError({"party": ["Not a party you may see."]})

    def perform_create(self, serializer):
        self._check_party(serializer)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self._check_party(serializer)
        super().perform_update(serializer)


class PaymentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    search_fields = ["number", "reference", "memo", "party__code", "party__name"]
    # counterpart_account: what a settlement's Pay may be paid by, net pay payable's alone (hr0).
    filter_fields = ["party", "direction", "posted", "bank_account", "instrument", "counterpart_account"]
    date_field = "payment_date"
    ordering_fields = ["payment_date", "number", "amount", "cheque_date"]
    # ?unapplied=true: posted, standing, with money applied to nothing. ?held=true: the register of cheques in hand
    # (cheques.held), soonest date first; with ?due=true, those whose date has come (cheques.due_for_deposit).
    # ?net_pay=true: booked against the company's net pay payable, what a leaver's settlement or a pay run is paid
    # by (a settlement's Pay offered every payment, receipts and drafts included: review of hr0).
    extra_params = ("unapplied", "held", "due", "net_pay")

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if flag(self.request.query_params, "net_pay", False):
            queryset = queryset.filter(counterpart_account=Company.get().net_pay_account_id)
        if flag(self.request.query_params, "held", False):
            from .cheques import held

            queryset = queryset.filter(pk__in=held().values("pk")).order_by("cheque_date", "pk")
            if flag(self.request.query_params, "due", False):
                queryset = queryset.filter(cheque_date__lte=timezone.localdate())
        if flag(self.request.query_params, "unapplied", False):
            from .settlement import unapplied

            queryset = unapplied(queryset.filter(posted=True, voided_entry__isnull=True))
        return queryset

    queryset = Payment.objects.select_related(
        "party", "bank_account", "counterpart_account", "journal_entry"
    ).prefetch_related("journal_entry__reversed_by", "invoice_allocations", "bill_allocations").annotate(
        # Payment.is_reconciled for the page in one subquery: asked a row at a time, a query a payment (O497).
        statement_matched=Exists(BankStatementLine.objects.filter(payment=OuterRef("pk"))))
    serializer_class = PaymentSerializer
    action_permission_map = {
        "post_payment": "accounting.post_payment",
        "void": "accounting.post_payment",
        "deposit": "accounting.post_payment",
        "bounce": "accounting.post_payment",
        "send": "accounting.change_payment",
    }

    @action(detail=True, methods=["post"])
    def deposit(self, request, pk=None):
        """A cheque held, deposited (ours: presented): {"date"}, today if left out; never before its date."""
        takes_only(request.data, "date")
        payment = self.get_object().deposit(day=request.data.get("date") or None)
        return Response(self.get_serializer(self.get_queryset().get(pk=payment.pk)).data)

    @action(detail=True, methods=["post"])
    def bounce(self, request, pk=None):
        """The bank returned the cheque unpaid: {"date", "charges", "charges_account", "memo"}."""
        takes_only(request.data, "date", "charges", "charges_account", "memo")
        charges = number(request.data, "charges", 2, sign=NOT_NEGATIVE, default=None)
        payment = self.get_object().bounce(on_date=request.data.get("date") or None, charges=charges,
                                           charges_account=request.data.get("charges_account") or None,
                                           memo=str(request.data.get("memo") or ""))
        return Response(self.get_serializer(self.get_queryset().get(pk=payment.pk)).data)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """The remittance advice (money out) or the receipt (money in)."""
        payment = self.get_object()
        response = HttpResponse(payment.render_pdf(), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{payment.number or f"draft-{payment.pk}"}.pdf"'
        return response

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        """Email it to the party; {"to", "subject", "body"} override the address and the wording."""
        takes_only(request.data, "body", "subject", "to")
        payment = self.get_object()
        try:
            recipient = payment.email_to_party(to=request.data.get("to") or None,
                                               subject=request.data.get("subject") or None,
                                               body=request.data.get("body") or None, user=request.user)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response({"sent_to": recipient})

    @action(detail=True, methods=["post"])
    def post_payment(self, request, pk=None):
        payment = self.get_object()
        try:
            payment.post()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(payment).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "date", "memo")
        payment = self.get_object()
        try:
            payment.void(memo=request.data.get("memo", ""), on_date=request.data.get("date") or None)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(payment).data)


class FinancialStatementViewSet(viewsets.ViewSet):
    """
    The statements. They derived from the ledger and nothing could ask
    for them — a double-entry system that cannot produce a trial balance
    on request can record a year of trading and answer nothing about it.
    """

    permission_classes = [IsAuthenticated, RequiredPermission, ActionPermission]

    required_permission = "accounting.view_journalentry"

    def list(self, request):
        return Response({
            "trial-balance": "trial-balance/",
            "profit-and-loss": "profit-and-loss/",
            "balance-sheet": "balance-sheet/",
            "schedule-iii-balance-sheet": "schedule-iii-balance-sheet/",
            "schedule-iii-profit-and-loss": "schedule-iii-profit-and-loss/",
            "cash-flow": "cash-flow/",
            "day-book": "day-book/",
        })

    @staticmethod
    def _wants_workbook(request):
        # Not ?format=: DRF reads that as a renderer and answers 404 for one it has not got.
        return request.query_params.get("download") == "xlsx"

    @action(detail=False, methods=["get"])
    def headings(self, request):
        """The Schedule III headings an account may be given, by the side of the statements they sit on."""
        return Response([{"key": key, "label": label, "side": side, "group": group}
                         for key, label, side, group in annual.HEADINGS])

    @action(detail=False, methods=["get"], url_path="schedule-iii-balance-sheet")
    def schedule_iii_balance_sheet(self, request):
        """?as_of=&previous=: the balance sheet in Schedule III form, beside the end of the year before (L30)."""
        report = annual.balance_sheet(as_of=request.query_params.get("as_of"),
                                      previous=request.query_params.get("previous"))
        if self._wants_workbook(request):
            return annual_workbooks.balance_sheet(report)
        return Response(report)

    @action(detail=False, methods=["get"], url_path="schedule-iii-profit-and-loss")
    def schedule_iii_profit_and_loss(self, request):
        """?start=&end=: the statement of profit and loss for the year, beside the year before (L30)."""
        report = annual.profit_and_loss(start=request.query_params.get("start"), end=request.query_params.get("end"))
        if self._wants_workbook(request):
            return annual_workbooks.profit_and_loss(report)
        return Response(report)

    @action(detail=False, methods=["get"], url_path="cash-flow")
    def cash_flow_report(self, request):
        """?start=&end=: the cash-flow statement, indirect method (AS 3), beside the year before (L30)."""
        report = annual.cash_flow(start=request.query_params.get("start"), end=request.query_params.get("end"))
        if self._wants_workbook(request):
            return annual_workbooks.cash_flow(report)
        return Response(report)

    @action(detail=False, methods=["get"], url_path="day-book")
    def day_book_report(self, request):
        """
        ?from=&to=&page=&page_size=: every posted entry in the window, oldest first, its lines with it, and the
        window's debits and credits, which agree or the ledger is broken (L30).
        """
        from django.db.models import Sum

        from apps.core.api import whole_number

        params = request.query_params
        entries = annual.day_book(params.get("from"), params.get("to"))
        totals = JournalLine.objects.filter(entry__in=entries).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        debit, credit = annual.money(totals["debit"] or 0), annual.money(totals["credit"] or 0)
        if self._wants_workbook(request):
            return annual_workbooks.day_book(params.get("from"), params.get("to"), annual.day_book_rows(entries),
                                             debit, credit)
        page = whole_number(params, "page", default=1, least=1)
        size = min(whole_number(params, "page_size", default=50, least=1), 500)
        count = entries.count()
        response = Response({
            "from": params.get("from") or None, "to": params.get("to") or None,
            "debit": debit, "credit": credit, "balanced": debit == credit,
            "entries": annual.day_book_rows(entries[(page - 1) * size: page * size]),
        })
        response["X-Total-Count"] = str(count)
        response["X-Page"] = str(page)
        response["X-Page-Size"] = str(size)
        return response

    @action(detail=False, methods=["get"], url_path="trial-balance")
    def trial_balance_report(self, request):
        report = trial_balance(
            as_of=request.query_params.get("as_of"),
            start=request.query_params.get("start"),
            include_zero=flag(request.query_params, "include_zero", False),
        )
        if self._wants_workbook(request):
            return annual_workbooks.trial_balance(report)
        return Response({
            "balanced": report["balanced"],
            "total_debit": report["total_debit"],
            "total_credit": report["total_credit"],
            "rows": [
                {
                    "account": row["account"].code,
                    "account_id": row["account"].pk,
                    "name": row["account"].name,
                    "opening": row["opening"],
                    "debit": row["debit"],
                    "credit": row["credit"],
                    "balance": row["balance"],
                    "natural": row["natural"],
                }
                for row in report["rows"]
            ],
        })

    @action(detail=False, methods=["get"], url_path="profit-and-loss")
    def profit_and_loss_report(self, request):
        start, end = to_date(request.query_params.get("start")), to_date(request.query_params.get("end"))
        if start and end and start > end:
            # Answered with zeros, a window typed backwards read 'Profit 0.00' (drive acct9).
            raise DRFValidationError(f"The window starts on {start:%d-%m-%Y}, after it ends on {end:%d-%m-%Y}.")
        report = profit_and_loss(start=start, end=end)
        return Response({
            "income_total": report["income_total"],
            "expense_total": report["expense_total"],
            "net_profit": report["net_profit"],
            "income": [
                {"account": row["account"].code, "account_id": row["account"].pk, "name": row["account"].name,
                 "balance": row["balance"], "natural": row["natural"]}
                for row in report["income"]
            ],
            "expenses": [
                {"account": row["account"].code, "account_id": row["account"].pk, "name": row["account"].name,
                 "balance": row["balance"], "natural": row["natural"]}
                for row in report["expenses"]
            ],
        })

    @action(detail=False, methods=["get"], url_path="balance-sheet")
    def balance_sheet_report(self, request):
        report = balance_sheet(as_of=request.query_params.get("as_of"))
        return Response({
            "balanced": report["balanced"],
            "asset_total": report["asset_total"],
            "total_liabilities_and_equity": report["total_liabilities_and_equity"],
            "retained_brought_forward": report["retained_brought_forward"],
            "profit_for_year": report["profit_for_year"],
            "assets": [
                {"account": row["account"].code, "account_id": row["account"].pk, "name": row["account"].name,
                 "balance": row["balance"], "natural": row["natural"]}
                for row in report["assets"]
            ],
            "liabilities": [
                {"account": row["account"].code, "account_id": row["account"].pk, "name": row["account"].name,
                 "balance": row["balance"], "natural": row["natural"]}
                for row in report["liabilities"]
            ],
            "equity": [
                {"account": row["account"].code, "account_id": row["account"].pk, "name": row["account"].name,
                 "balance": row["balance"], "natural": row["natural"]}
                for row in report["equity"]
            ],
        })


def _ledger_workbook(account, start, end, opening, totals, period):
    """The ledger's whole window, oldest first with the running balance, as the screen shows it (L30)."""
    rows = period.select_related("entry", "party").order_by("entry__date", "entry_id", "id")
    return annual_workbooks.ledger(account, start, end, opening, totals, rows)
