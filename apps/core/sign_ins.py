"""
Every sign-in, every failed one and every sign-out, with when, from which address and on what device.

Each person reads their own (sign-ins/): a sign-in they do not recognise, or failures under their name from an
address they never used, is theirs to see first. Whoever keeps logins, the auditor and the administrator read
everyone's (sign-in-log/, core.view_signinevent).

What is written, and where it is decided:
- signed in: the password where nothing more is asked, or the second factor's code after it (second_factor.step);
- code asked: the password was right and the second factor is still to give (a sign-in half made);
- failed: a wrong password, a name no login has, a name locked by too many failures (auth.py: written once in
  its lock, not for every guess while locked), an integration's login given a password, a wrong code;
- signed out: by the person;
- ended: the session's own limits ended it, idle or too long signed in (session_limits.py).

The address is the one the plant's reverse proxy saw (auth.client_address); the device is what the browser says it
is (its User-Agent), as it says it.

A record of what happened, kept as it was made (shared rule D, WRITTEN_AFTER empty): nothing changes one after it is
written and nothing deletes one, the API and the admin included; a login removed leaves its sign-ins, by name.
"""

import ipaddress

from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.db import models
from django.dispatch import receiver
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.permissions import IsAuthenticated

from .api import ModelSerializer
from .auth import WINDOW, client_address

DEVICE = 255


class SignInKind(models.TextChoices):
    SIGNED_IN = "signed_in", "Signed in"
    CODE_ASKED = "code_asked", "Password right, code asked"
    FAILED = "failed", "Failed"
    SIGNED_OUT = "signed_out", "Signed out"
    ENDED = "ended", "Session ended"


class SignInEvent(models.Model):
    # Not a business record: written at sign-in and sign-out, it takes no numbering row (O257, apps.core.apps).
    numbering_exempt = "written at sign-in, a failed one and sign-out"
    not_edit_logged = "itself a log: one sign-in, failure or sign-out"
    WRITTEN_AFTER = ()  # kept as made: nothing is written to one after, and none is deleted

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="sign_ins")
    username = models.CharField(max_length=150, db_index=True, help_text="The name signed in with, as typed.")
    kind = models.CharField(max_length=16, choices=SignInKind.choices)
    detail = models.CharField(max_length=120, blank=True)
    address = models.GenericIPAddressField(null=True, blank=True)
    device = models.CharField(max_length=DEVICE, blank=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-at", "-id"]

    def __str__(self):
        return f"{self.username} {self.get_kind_display()} {self.at:%Y-%m-%d %H:%M}"


def login_named(username):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    exact = User.objects.filter(username=username).first()
    if exact is not None:
        return exact
    near = list(User.objects.filter(username__iexact=username)[:2])
    return near[0] if len(near) == 1 else None


def address_of(request):
    """client_address(), when it is an address: a proxy's "unknown" is kept as none, not refused by the database."""
    address = client_address(request)
    try:
        return str(ipaddress.ip_address(address)) if address else None
    except ValueError:
        return None


def record(request, kind, user=None, username="", detail=""):
    """Write one sign-in, failure or sign-out, from `request`'s address and device."""
    meta = getattr(request, "META", {}) or {}
    name = (user.get_username() if user is not None else str(username or ""))[:150]
    if user is None and kind == SignInKind.FAILED and name:
        user = login_named(name)
    return SignInEvent.objects.create(
        user=user, username=name, kind=kind, detail=detail[:120], address=address_of(request),
        device=str(meta.get("HTTP_USER_AGENT", ""))[:DEVICE])


def record_failure(request, username, detail):
    """A failed sign-in. One while a name is locked is written once in the lock, not for every guess made in it."""
    if detail in (LOCKED, CODE_LOCKED):
        address = address_of(request)
        if SignInEvent.objects.filter(username=str(username)[:150], address=address, kind=SignInKind.FAILED,
                                      detail=detail, at__gte=timezone.now() - WINDOW).exists():
            return None
    return record(request, SignInKind.FAILED, username=username, detail=detail)


WRONG_PASSWORD = "Wrong password"
NO_SUCH_LOGIN = "No login has this name"
LOCKED = "Locked after too many failures"
INTEGRATION = "An integration signs in with its key, not a password"
WRONG_CODE = "Wrong code"
CODE_USED = "Code already used"  # right, and given before within its thirty seconds: a replay (O860)
CODE_LOCKED = "Code step locked after too many wrong codes"
ENDED_BECAUSE = {"idle": "Left idle too long", "absolute": "Signed in too long"}


@receiver(user_logged_in, dispatch_uid="apps.core.sign_ins.signed_in")
def signed_in(sender, request, user, **kwargs):
    """user_logged_in: the password was right; signed in, or the code still to give."""
    from .second_factor import needs_code

    if needs_code(user, request):
        record(request, SignInKind.CODE_ASKED, user, detail="Second factor still to give")
    else:
        record(request, SignInKind.SIGNED_IN, user, detail="Password")


@receiver(user_logged_out, dispatch_uid="apps.core.sign_ins.signed_out")
def signed_out(sender, request, user, **kwargs):
    """user_logged_out: the person signed out (Django sends no user where nobody was signed in)."""
    if user is not None:
        record(request, SignInKind.SIGNED_OUT, user)


def session_ended(request, user_id, why):
    """A session its limits ended (session_limits.SessionLimits), for the login it was."""
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.filter(pk=user_id).first()
    if user is not None:
        record(request, SignInKind.ENDED, user, detail=ENDED_BECAUSE.get(why, why))


class SignInEventSerializer(ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    user_name = serializers.SerializerMethodField()

    class Meta:
        model = SignInEvent
        fields = ["id", "user", "user_name", "username", "kind", "kind_label", "detail", "address", "device", "at"]
        read_only_fields = fields

    def get_user_name(self, event):
        return (event.user.get_full_name() or event.user.get_username()) if event.user else ""


class _SignInList(viewsets.ReadOnlyModelViewSet):
    serializer_class = SignInEventSerializer
    filter_fields = ["kind", "user"]
    search_fields = ["username", "address", "device", "detail"]
    date_field = "at"
    ordering_fields = ["at"]


class MySignInViewSet(_SignInList):
    """One's own sign-ins, failures under one's name and sign-outs, newest first (?kind=, ?from=&to=)."""

    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return SignInEvent.objects.filter(user=self.request.user).select_related("user")


class SignInLogViewSet(_SignInList):
    """Everyone's, for whoever keeps logins, the auditor and the administrator (core.view_signinevent)."""

    queryset = SignInEvent.objects.select_related("user")
