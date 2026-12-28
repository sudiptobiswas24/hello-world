"""
Balance confirmations over the API (accounting.confirmations).

balance-confirmation-runs/: a day and a side; {id}/add_every_party/ writes a letter to every party with a balance
on that side at that day. balance-confirmations/: POST {"run", "party"} adds one; {id}/pdf/ is the letter;
{id}/send/ {"to", "subject", "body"} emails it; {id}/reply/ {"agreed", "replied_on", "their_balance", "note"};
{id}/withdraw_reply/. reply-items/: their list where it differs; {id}/clear/ {"date", "note"}, {id}/unclear/.
balance-confirmations/differences/ lists what is left to clear.
"""

from django.core.exceptions import ValidationError
from django.http import HttpResponse
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import ModelSerializer, flag, number, takes_only, ANY_SIGN
from apps.core.audit import AuditableViewSetMixin

from .confirmations import (BalanceConfirmation, BalanceConfirmationLine, BalanceConfirmationRun, ReplyItem,
                            differences_to_clear)


class RunSerializer(ModelSerializer):
    letters = serializers.SerializerMethodField()
    answered = serializers.SerializerMethodField()

    class Meta:
        model = BalanceConfirmationRun
        fields = ["id", "number", "as_at", "side", "note", "letters", "answered"]
        read_only_fields = ["number"]

    def get_letters(self, run):
        return len(run.confirmations.all())

    def get_answered(self, run):
        return sum(1 for letter in run.confirmations.all() if letter.status != "awaiting")


class LineSerializer(ModelSerializer):
    class Meta:
        model = BalanceConfirmationLine
        fields = ["id", "kind", "reference", "their_reference", "date", "currency_code", "open_in_currency", "amount"]
        read_only_fields = fields


class ReplyItemSerializer(ModelSerializer):
    cleared_by_name = serializers.CharField(source="cleared_by.username", read_only=True, default="")

    class Meta:
        model = ReplyItem
        fields = ["id", "confirmation", "reference", "date", "amount", "description", "cleared_on", "cleared_note",
                  "cleared_by", "cleared_by_name"]
        read_only_fields = ["cleared_on", "cleared_note", "cleared_by"]


class ConfirmationSerializer(ModelSerializer):
    party_code = serializers.CharField(source="party.code", read_only=True)
    party_name = serializers.CharField(source="party.name", read_only=True)
    as_at = serializers.DateField(source="run.as_at", read_only=True)
    side = serializers.CharField(source="run.side", read_only=True)
    run_number = serializers.CharField(source="run.number", read_only=True)
    difference = serializers.SerializerMethodField()
    unexplained = serializers.SerializerMethodField()
    lines = LineSerializer(many=True, read_only=True)
    reply_items = ReplyItemSerializer(many=True, read_only=True)

    class Meta:
        model = BalanceConfirmation
        fields = ["id", "run", "run_number", "party", "party_code", "party_name", "number", "as_at", "side",
                  "balance", "emailed_at", "emailed_to", "status", "replied_on", "their_balance", "reply_note",
                  "difference", "unexplained", "lines", "reply_items"]
        read_only_fields = ["number", "balance", "emailed_at", "emailed_to", "status", "replied_on",
                            "their_balance", "reply_note"]

    def get_difference(self, letter):
        return letter.difference()

    def get_unexplained(self, letter):
        return letter.unexplained()

    def create(self, validated_data):
        # The balance and lines are the books' at the run's day, worked out now and kept (BalanceConfirmation.make).
        return BalanceConfirmation.make(validated_data.pop("run"), validated_data.pop("party"), **validated_data)

    def to_representation(self, letter):
        data = super().to_representation(letter)
        view = self.context.get("view")
        if view is not None and getattr(view, "action", None) != "list":
            # The books for the day as they read now, beside what the letter told (never what a reply is weighed
            # against): what has been posted back into the day since shows as moved.
            now = letter.books_now()
            data["books_now"], data["moved_since"] = now, now - letter.balance
        return data


class RunViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = BalanceConfirmationRun.objects.prefetch_related("confirmations")
    serializer_class = RunSerializer
    search_fields = ["number", "note"]
    filter_fields = ["side"]
    date_field = "as_at"
    ordering_fields = ["as_at", "number"]
    action_permission_map = {"add_every_party": "accounting.add_balanceconfirmation"}

    @action(detail=True, methods=["post"])
    def add_every_party(self, request, pk=None):
        """A letter to every party with a balance on the run's side at its day, not already written to."""
        takes_only(request.data)
        run = self.get_object()
        made = run.add_every_party(created_by=request.user, updated_by=request.user)
        return Response({"added": len(made), **self.get_serializer(self.get_queryset().get(pk=run.pk)).data})


class ConfirmationViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = BalanceConfirmation.objects.select_related("run", "party").prefetch_related(
        "lines", "reply_items__cleared_by")
    serializer_class = ConfirmationSerializer
    search_fields = ["number", "party__code", "party__name"]
    filter_fields = ["run", "party", "status"]
    ordering_fields = ["number", "balance"]
    # A letter is the books' at its day: nothing of it is edited. Delete one not sent or answered, and add again.
    http_method_names = ["get", "post", "delete", "head", "options"]
    action_permission_map = {"send": "accounting.change_balanceconfirmation",
                             "reply": "accounting.reply_balanceconfirmation",
                             "withdraw_reply": "accounting.reply_balanceconfirmation",
                             "clear_item": "accounting.clear_replyitem"}

    def answer(self, letter):
        return Response(self.get_serializer(self.get_queryset().get(pk=letter.pk)).data)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        letter = self.get_object()
        response = HttpResponse(letter.render_pdf(), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{letter.number}.pdf"'
        return response

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        """Email the letter to the party; {"to", "subject", "body"} override the address and the wording."""
        takes_only(request.data, "body", "subject", "to")
        letter = self.get_object()
        sent_to = letter.email_to_party(to=request.data.get("to") or None, subject=request.data.get("subject") or None,
                                        body=request.data.get("body") or None, user=request.user)
        return Response({"sent_to": sent_to, **self.get_serializer(self.get_queryset().get(pk=letter.pk)).data})

    @action(detail=True, methods=["post"])
    def reply(self, request, pk=None):
        """Their answer: {"agreed": true} or {"agreed": false, "their_balance"}; "replied_on" and "note"."""
        takes_only(request.data, "agreed", "replied_on", "their_balance", "note")
        letter = self.get_object()
        theirs = number(request.data, "their_balance", 2, sign=ANY_SIGN, default=None)
        letter.record_reply(agreed=flag(request.data, "agreed", False), replied_on=request.data.get("replied_on") or None,
                            their_balance=theirs, note=str(request.data.get("note") or ""))
        return self.answer(letter)

    @action(detail=True, methods=["post"])
    def withdraw_reply(self, request, pk=None):
        takes_only(request.data)
        letter = self.get_object()
        letter.withdraw_reply()
        return self.answer(letter)

    @action(detail=True, methods=["post"])
    def clear_item(self, request, pk=None):
        """One of their items dealt with: {"item", "date", "note"} (ReplyItem.clear)."""
        takes_only(request.data, "item", "date", "note")
        letter = self.get_object()
        item = letter.reply_items.filter(pk=request.data.get("item") or None).first()
        if item is None:
            raise ValidationError({"item": [f"Choose one of {letter.party.name}'s items on {letter.number}."]})
        item.clear(on_date=request.data.get("date") or None, note=str(request.data.get("note") or ""),
                   by=request.user)
        return self.answer(letter)

    @action(detail=False, methods=["get"])
    def differences(self, request):
        """What is left to clear of the replies that differ: each item not cleared, and what no item explains."""
        side = request.query_params.get("side") or None
        rows = differences_to_clear(side)
        return Response({"count": len(rows), "results": rows})


class ReplyItemViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ReplyItem.objects.select_related("confirmation__party", "cleared_by")
    serializer_class = ReplyItemSerializer
    search_fields = ["reference", "description"]
    filter_fields = ["confirmation"]
    date_field = "date"
    action_permission_map = {"clear": "accounting.clear_replyitem", "unclear": "accounting.clear_replyitem"}

    @action(detail=True, methods=["post"])
    def clear(self, request, pk=None):
        """Dealt with: {"date", "note"}, what was done about it."""
        takes_only(request.data, "date", "note")
        item = self.get_object()
        item.clear(on_date=request.data.get("date") or None, note=str(request.data.get("note") or ""),
                   by=request.user)
        return Response(self.get_serializer(ReplyItem.objects.get(pk=item.pk)).data)

    @action(detail=True, methods=["post"])
    def unclear(self, request, pk=None):
        takes_only(request.data)
        item = self.get_object()
        item.unclear()
        return Response(self.get_serializer(ReplyItem.objects.get(pk=item.pk)).data)
