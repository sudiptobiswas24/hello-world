"""
WhatsApp through the API (apps/core/whatsapp.py):

- /api/core/whatsapp-templates/: the templates as approved (Settings > WhatsApp templates). One that has been sent
  keeps its name, language and body, and is switched off rather than deleted.
- /api/core/whatsapp-opt-ins/: who agreed, on which number, when and how (Sales > Customers > WhatsApp opt-ins).
  Recorded, and withdrawn ({id}/withdraw/ {how, on, note}); never edited or deleted.
- /api/core/whatsapp-messages/: every message with its delivery status, newest first; ?model=sales.invoice&id=7 for
  one record's, ?status=failed for those that failed. {id}/resend/ sends a failed one again, once.
- /api/core/whatsapp/webhook/: the provider's receipts and replies, signed; not a person's address.
"""

import json

from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from .api import ModelSerializer, flag, takes_only
from .audit import AuditableViewSetMixin
from .endpoints import may_read, may_read_kind, model_named
from .scoping import refuse_write, scoped
from .whatsapp import How, Status, WhatsAppMessage, WhatsAppOptIn, WhatsAppTemplate, current, hear


def _who(user):
    return (user.get_full_name() or user.get_username()) if user else ""


class WhatsAppTemplateSerializer(ModelSerializer):
    places = serializers.SerializerMethodField()
    sent = serializers.SerializerMethodField()

    class Meta:
        model = WhatsAppTemplate
        fields = ["id", "purpose", "name", "language", "body", "active", "places", "sent"]

    def get_places(self, template):
        try:
            return template.places()
        except Exception:  # noqa: BLE001 - a body the save refused is never stored; read-only here
            return 0

    def get_sent(self, template):
        return template.messages.count()


class WhatsAppTemplateViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = WhatsAppTemplate.objects.all()
    serializer_class = WhatsAppTemplateSerializer
    filter_fields = ["active", "language"]
    search_fields = ["purpose", "name", "body"]
    ordering_fields = ["purpose", "name"]


class WhatsAppOptInSerializer(ModelSerializer):
    contact_name = serializers.CharField(source="contact.full_name", read_only=True)
    party = serializers.IntegerField(source="contact.party_id", read_only=True)
    party_name = serializers.CharField(source="contact.party.name", read_only=True)
    how_label = serializers.CharField(source="get_how_display", read_only=True)
    withdrawn_how_label = serializers.CharField(source="get_withdrawn_how_display", read_only=True)
    withdrawn_by_name = serializers.SerializerMethodField()
    recorded_by = serializers.SerializerMethodField()
    standing = serializers.SerializerMethodField()
    sent = serializers.SerializerMethodField()

    class Meta:
        model = WhatsAppOptIn
        fields = ["id", "contact", "contact_name", "party", "party_name", "mobile", "given_on", "how", "how_label",
                  "evidence", "standing", "withdrawn_on", "withdrawn_how", "withdrawn_how_label", "withdrawn_note",
                  "withdrawn_by", "withdrawn_by_name", "withdrawn_through", "recorded_by", "created_at", "sent"]
        read_only_fields = ["withdrawn_on", "withdrawn_how", "withdrawn_note", "withdrawn_by", "withdrawn_through",
                            "created_at"]

    def get_unique_together_validators(self):
        # One standing opt-in a contact: refused by save() in words naming the one that stands, the database's
        # constraint the floor beneath it, not by DRF's generic "must make a unique set".
        return []

    def get_withdrawn_by_name(self, opt_in):
        return _who(opt_in.withdrawn_by)

    def get_recorded_by(self, opt_in):
        return _who(opt_in.created_by)

    def get_standing(self, opt_in):
        return opt_in.standing()

    def get_sent(self, opt_in):
        return opt_in.messages.count()


class WhatsAppOptInViewSet(AuditableViewSetMixin, mixins.CreateModelMixin, mixins.ListModelMixin,
                           mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Recorded and withdrawn, never edited or deleted: the contact's word as they gave it."""

    queryset = WhatsAppOptIn.objects.select_related("contact__party", "withdrawn_by", "created_by")
    serializer_class = WhatsAppOptInSerializer
    filter_fields = ["contact", "contact__party", "how"]
    search_fields = ["contact__first_name", "contact__last_name", "contact__party__name", "mobile", "evidence"]
    date_field = "given_on"
    ordering_fields = ["given_on"]
    action_permission_map = {"withdraw": "core.withdraw_whatsappoptin"}
    extra_params = ("standing",)
    READS = ("list", "retrieve", "metadata")

    def get_queryset(self):
        rows = scoped(super().get_queryset(), self.request.user, "contact__party",
                      write=getattr(self, "action", None) not in self.READS)
        standing = self.request.query_params.get("standing")
        if standing not in (None, ""):
            rows = rows.filter(withdrawn_on__isnull=flag(self.request.query_params, "standing", True))
        return rows

    def perform_create(self, serializer):
        contact = serializer.validated_data.get("contact")
        said = refuse_write(self.request.user, contact.party if contact else None)
        if said:
            raise DRFValidationError({"contact": [said]})
        super().perform_create(serializer)

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        """The contact's word that they want no more messages: {how, on (a day, today if empty), note}."""
        takes_only(request.data, "how", "on", "note")
        opt_in = self.get_object()
        said = refuse_write(request.user, opt_in.contact.party)
        if said:
            raise DRFValidationError([said])
        how = request.data.get("how") or ""
        if how == How.STOP:
            raise DRFValidationError({"how": ["STOP is what the contact writes on WhatsApp, heard from the provider."]})
        opt_in.withdraw(how, on=request.data.get("on") or None, note=request.data.get("note", ""), by=request.user)
        return Response(self.get_serializer(opt_in).data)


class WhatsAppMessageSerializer(ModelSerializer):
    template_purpose = serializers.CharField(source="template.purpose", read_only=True)
    contact_name = serializers.CharField(source="contact.full_name", read_only=True)
    party_name = serializers.CharField(source="contact.party.name", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    rule_name = serializers.CharField(source="rule.name", read_only=True, default="")
    record_kind = serializers.SerializerMethodField()
    made_by_name = serializers.SerializerMethodField()
    resent_as = serializers.SerializerMethodField()
    may_resend = serializers.SerializerMethodField()

    class Meta:
        model = WhatsAppMessage
        fields = ["id", "template", "template_purpose", "rule", "rule_name", "opt_in", "contact", "contact_name",
                  "party_name", "to_number", "content_type", "object_id", "record", "record_kind", "parameters",
                  "said", "status", "status_label", "provider", "provider_id", "failure", "made_at", "made_by",
                  "made_by_name", "accepted_at", "sent_at", "delivered_at", "read_at", "failed_at", "resend_of",
                  "resent_as", "may_resend"]
        read_only_fields = fields

    def get_record_kind(self, message):
        return message.content_type.app_label + "." + message.content_type.model

    def get_made_by_name(self, message):
        return _who(message.made_by) or ("rule: " + message.rule.name if message.rule_id else "")

    def get_resent_as(self, message):
        again = getattr(message, "resent_as", None)
        return again.pk if again is not None else None

    def get_may_resend(self, message):
        return (message.status == Status.FAILED and message.resend_of_id is None
                and getattr(message, "resent_as", None) is None)


class WhatsAppMessageViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """
    The messages of the parties and the kinds of record the reader may read: each names its record and what it said
    of it. ?model=&id= for one record's.
    """

    queryset = WhatsAppMessage.objects.select_related("template", "rule", "contact__party", "made_by", "content_type",
                                                      "resent_as")
    serializer_class = WhatsAppMessageSerializer
    filter_fields = ["status", "template", "rule", "contact", "contact__party", "opt_in"]
    search_fields = ["record", "to_number", "contact__first_name", "contact__last_name", "contact__party__name",
                     "failure"]
    date_field = "made_at"
    ordering_fields = ["made_at"]
    action_permission_map = {"resend": "core.resend_whatsappmessage"}
    extra_params = ("model", "id")

    def get_queryset(self):
        user = self.request.user
        rows = scoped(super().get_queryset(), user, "contact__party")
        params = self.request.query_params
        if params.get("model") or params.get("id"):
            model = model_named(str(params.get("model", "")))
            pk = str(params.get("id", ""))
            if model is None or not pk.isdigit():
                raise DRFValidationError({"model": ["Name the record as app.model and its id."]})
            if not may_read(user, model, int(pk)):
                return rows.none()
            from django.contrib.contenttypes.models import ContentType

            return rows.filter(content_type=ContentType.objects.get_for_model(model), object_id=int(pk))
        if user.is_superuser:
            return rows
        from django.contrib.contenttypes.models import ContentType

        kinds = ContentType.objects.filter(pk__in=WhatsAppMessage.objects.values("content_type").distinct())
        return rows.filter(content_type__in=[kind.pk for kind in kinds if kind.model_class() is not None
                                             and may_read_kind(user, kind.model_class())])

    @action(detail=True, methods=["post"])
    def resend(self, request, pk=None):
        """A failed message sent again, once (WhatsAppMessage.resend)."""
        takes_only(request.data)
        message = self.get_object()
        again = message.resend(by=request.user)
        again.refresh_from_db()
        return Response(self.get_serializer(again).data, status=201)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def webhook(request):
    """
    The provider's webhook. GET is its subscription handshake: the challenge echoed for the verify token in the
    settings. POST carries receipts and replies, taken only with the provider's signature of the body by the app
    secret in the settings; each receipt is heard once, so a replay changes nothing. Nothing here is a person's.
    """
    provider = current()
    if provider is None:
        return HttpResponseForbidden("WhatsApp is not set up on this server.")
    if request.method == "GET":
        challenge = provider.challenge(request.GET)
        if challenge is None:
            return HttpResponseForbidden("Not the verify token this server holds.")
        return HttpResponse(challenge, content_type="text/plain")
    raw = request.body
    if not provider.signed(raw, request.headers):
        return HttpResponseForbidden("Not signed by the provider.")
    try:
        said = json.loads(raw or b"{}")
    except ValueError:
        return JsonResponse({"detail": "Not JSON."}, status=400)
    return JsonResponse(hear(provider, said))
