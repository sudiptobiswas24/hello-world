"""
The office's side of the portal: customers' people given an account, invited, closed and reopened, over
/api/portal/accounts/ (w3-portal, part 1). Each step is in the account's history: made, each invitation mailed (with
the address it went to), closed and reopened with why, by whom.

Making one takes portal.add_portalaccount; changing the person's name or phone, inviting again and resetting a lost
phone take portal.change_portalaccount; closing and reopening take portal.close_portalaccount. Nothing is deleted:
what the person did through the portal stays signed by them.
"""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import ModelSerializer, takes_only
from apps.core.audit import AuditableViewSetMixin

from .models import PortalAccount


def site_of(request):
    """Where the invitation's link starts: the address the office reached this server at."""
    return request.build_absolute_uri("/").rstrip("/")


class PortalAccountSerializer(ModelSerializer):
    party_name = serializers.CharField(source="party.name", read_only=True)
    username = serializers.CharField(source="user.username", read_only=True)
    last_login = serializers.DateTimeField(source="user.last_login", read_only=True)
    second_factor = serializers.SerializerMethodField()

    class Meta:
        model = PortalAccount
        fields = ["id", "party", "party_name", "name", "email", "phone", "status", "username", "invited_at",
                  "enrol_by", "last_login", "second_factor", "closed_on", "closed_reason", "reopened_reason",
                  "created_at"]
        read_only_fields = ["status", "invited_at", "enrol_by", "closed_on", "closed_reason", "reopened_reason",
                            "created_at"]

    def get_second_factor(self, obj):
        from apps.core.second_factor import confirmed

        return confirmed(obj.user) is not None

    def create(self, validated_data):
        request = self.context["request"]
        return PortalAccount.open(validated_data["party"], validated_data.get("name", ""),
                                  validated_data.get("email", ""), request.user, site_of(request),
                                  phone=validated_data.get("phone", ""))


class PortalAccountViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Customers' people and their portal accounts."""

    queryset = PortalAccount.objects.select_related("party", "user").order_by("party__name", "name", "pk")
    serializer_class = PortalAccountSerializer
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    search_fields = ["name", "email", "party__name", "party__code"]
    filter_fields = ["party", "status"]
    ordering_fields = ["name", "created_at"]
    action_permission_map = {
        "invite": "portal.change_portalaccount",
        "reset_second_factor": "portal.change_portalaccount",
        "close": "portal.close_portalaccount",
        "reopen": "portal.close_portalaccount",
    }

    def _answer(self, account):
        return Response(self.get_serializer(self.get_queryset().get(pk=account.pk)).data)

    @action(detail=True, methods=["post"])
    def invite(self, request, pk=None):
        """The invitation mailed again: a fresh link to set a password, and the days to set up their phone."""
        account = self.get_object()
        account.invite(request.user, site_of(request))
        return self._answer(account)

    @action(detail=True, methods=["post"], url_path="reset-second-factor")
    def reset_second_factor(self, request, pk=None):
        """A lost phone: the person's factor goes, their sessions end, and they are invited to set up the new one."""
        account = self.get_object()
        account.reset_second_factor(request.user, site_of(request))
        return self._answer(account)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """{reason}: the person signs in no more, from this moment; what they did stays theirs."""
        takes_only(request.data, "reason")
        account = self.get_object()
        account.close(str(request.data.get("reason") or ""), request.user)
        return self._answer(account)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """{reason}: switched on again, and invited again to set up their phone."""
        takes_only(request.data, "reason")
        account = self.get_object()
        account.reopen(str(request.data.get("reason") or ""), request.user, site_of(request))
        return self._answer(account)
