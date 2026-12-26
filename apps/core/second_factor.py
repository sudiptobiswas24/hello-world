"""
Two-factor sign-in (L12): the password, then a code from the person's phone.

Time-based one-time codes (RFC 6238) as an authenticator app makes them,
checked with pyotp. A login needs the code when it holds a right listed
in GuardedRight (setup_roles writes them: posting a payment, seeing pay,
keeping logins), when it is a superuser, or when its person chose to
enrol. Everyone else signs in with a password alone.

- Enrolment: a secret shown as a QR code (and in letters, for a phone
  that cannot scan), confirmed with one code, and ten recovery codes
  shown once and kept only as digests. Each recovery code signs in once.
- Sign-in: the password (apps/core/auth.py counts those), then the code.
  Five wrong codes lock the code step for a quarter of an hour.
- A session made by the password alone is no session for what the code
  guards (Gate): every view sees nobody signed in, the API included,
  until the code is given in that session. HTTP basic authentication is a
  password alone, so it is refused for such a login.
- The way back from a lost phone: whoever keeps logins resets the factor
  (users_api), recorded in the login's history, and the login enrols
  again at its next sign-in. Every session the old factor passed ends
  with it, since a session is marked with the factor it passed.
- A login switched off loses its factor; switched on again, it enrols
  afresh.

The secret is kept sealed (apps/core/sealed.py, O255): checking a code
needs it back, so it cannot be hashed, and a copy of the database or a
backup must not hand over every login's second factor. The key lives in
the environment (ERP_FIELD_KEYS). A secret no key opens signs nobody in
and says so: the login is reset and enrols again. The recovery codes
are random enough (50 bits each) that a SHA-256 digest is as good as a
slow hash, and needs no salt to look one up.
"""

import datetime
import hashlib
import hmac
import secrets
from urllib.parse import quote

import pyotp
from django.conf import settings
from django.contrib.auth import get_user
from django.contrib.auth.models import AnonymousUser, Permission
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.functional import SimpleLazyObject
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from rest_framework.authentication import BasicAuthentication
from rest_framework.exceptions import AuthenticationFailed

SESSION_KEY = "_second_factor"
LOCK_AFTER = 5
LOCKED_FOR = datetime.timedelta(minutes=15)
LONGEST_LOCK = datetime.timedelta(hours=24)
RECOVERY_CODES = 10
STEP_URL = "/accounts/second-factor/"


def plant_name():
    """
    The company's name, as the sign-in page and an authenticator app show it; nothing before there is one. Read,
    never made: a sign-in page is not where a company comes into being. It was the demo company's name, written in, so
    every plant's sign-in page and every phone's authenticator named the demo (seen on a first installation).
    """
    from apps.core.models import Company

    return Company.objects.order_by("pk").values_list("name", flat=True).first() or ""


def issuer():
    """The name an authenticator app lists the code under."""
    return f"{plant_name() or 'Plant'} ERP"


class GuardedRight(models.Model):
    """A right that needs the second factor to use (setup_roles.SECOND_FACTOR writes them)."""

    # Not a business record: the company's numbering row is not taken for it (O257, apps.core.apps).
    numbering_exempt = "read and written at sign-in, beside the second factor"

    permission = models.OneToOneField(Permission, on_delete=models.CASCADE, related_name="+")

    def __str__(self):
        return f"{self.permission.content_type.app_label}.{self.permission.codename}"


class SecondFactor(models.Model):
    """One login's authenticator: confirmed once a code from it was given."""

    # Not a business record: the company's numbering row is not taken for it (O257, apps.core.apps).
    numbering_exempt = "enrolled and checked at sign-in"
    # The sign-in counters: access stamps, not edits (apps.core.history.ignored_fields). Enrolling, confirming
    # and a reset are in the log as ever, and each use of a recovery code is an action in the login's history.
    edit_log_ignores = ("last_step", "failures", "locked_until", "lockouts")

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="second_factor")
    # The authenticator's secret, sealed (O255): read and set it through `secret`.
    sealed_secret = models.TextField(editable=False)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    # The 30-second step of the last code taken: a code signs in once, never again by whoever saw it typed.
    last_step = models.BigIntegerField(null=True, blank=True)
    failures = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    # Locks in a row with no right code between them: each is twice the last (lock_for).
    lockouts = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return f"{self.user}'s second factor"

    @property
    def secret(self):
        """The secret in clear; sealed.Unreadable when no key the server holds opens it."""
        from .sealed import unseal

        return unseal(self.sealed_secret)

    @secret.setter
    def secret(self, value):
        from .sealed import seal

        self.sealed_secret = seal(value)

    @property
    def readable(self):
        from .sealed import Unreadable

        try:
            self.secret
        except Unreadable:
            return False
        return True


UNREADABLE = ("This login's second factor can no longer be read on this server: it was sealed with a key the "
              "server does not hold. Ask whoever keeps logins to reset your second factor, then set up your "
              "phone again.")


class RecoveryCode(models.Model):

    # Not a business record: the company's numbering row is not taken for it (O257, apps.core.apps).
    numbering_exempt = "spent at sign-in"
    factor = models.ForeignKey(SecondFactor, on_delete=models.CASCADE, related_name="recovery_codes")
    digest = models.CharField(max_length=64, unique=True)
    used_at = models.DateTimeField(null=True, blank=True)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def required(user):
    """Whether `user` must sign in with a second factor: a superuser, or a holder of a guarded right."""
    if not user.is_active:
        return False
    if user.is_superuser:
        return True
    from .outside import is_outside

    if is_outside(user):
        # A customer's person is reached from the internet: a password alone never signs them in (apps/core/outside.py).
        return True
    guarded = {str(row) for row in GuardedRight.objects.select_related("permission__content_type")}
    if not guarded:
        # Nothing on file is a database set up wrong, not a plant that guards nothing (review F10): the setup's list.
        from .management.commands.setup_roles import SECOND_FACTOR

        guarded = set(SECOND_FACTOR)
    return bool(guarded & user.get_all_permissions())


def confirmed(user):
    return SecondFactor.objects.filter(user=user, confirmed_at__isnull=False).first()


def needs_code(user, request=None):
    """
    Whether a password alone does not sign `user` in: required, chosen by enrolling, or asked from outside the
    plant network (`request` from there, apps/core/plant_network.py), whatever the login's rights.
    """
    if not user.is_authenticated:
        return False
    from .plant_network import from_the_plant

    return bool(required(user) or confirmed(user) or not from_the_plant(request))


def passed(request, user):
    """Whether this session gave a code from `user`'s current factor (a reset ends every session it passed)."""
    factor = confirmed(user)
    return factor is not None and request.session.get(SESSION_KEY) == factor.pk


def half_signed_in(request):
    """The login whose password this session gave and whose code it has not, or None."""
    user = get_user(request)
    if user.is_authenticated and needs_code(user, request) and not passed(request, user):
        return user
    return None


class Gate:
    """Middleware: a session that gave only the password is nobody, to every view after this one."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.user = SimpleLazyObject(lambda: _through_the_gate(request))
        # An outside login (a customer's person on the portal) reaches only its own pages, whatever a view would let
        # in: asked here of the address, before any view runs (apps/core/outside.py).
        from django.contrib.auth.middleware import get_user as session_user

        from .outside import fence

        refused = fence(request, session_user(request))
        if refused is not None:
            return refused
        return self.get_response(request)


OWN_PASSWORD_URL = "/accounts/password_change/"
ENROL_AT_THE_PLANT = ("{user} has no second factor yet, and one is set up only on the plant network. Sign in "
                      "once at the plant to set it up on your phone; after that, the phone signs you in from "
                      "anywhere.")


def _through_the_gate(request):
    from django.contrib.auth.middleware import get_user as session_user

    from .roles import must_set_own_password

    user = session_user(request)
    if not user.is_authenticated:
        return user
    # A password someone else set reaches only the page that replaces it (O216, review F1).
    if must_set_own_password(user):
        return user if request.path == OWN_PASSWORD_URL else AnonymousUser()
    if needs_code(user, request) and not passed(request, user):
        return AnonymousUser()
    return user


class PasswordOnlyBasicAuthentication(BasicAuthentication):
    """HTTP basic is a password alone: refused for a login that signs in with a second factor."""

    def authenticate_credentials(self, userid, password, request=None):
        from .roles import must_set_own_password

        user, auth = super().authenticate_credentials(userid, password, request)
        if must_set_own_password(user):
            raise AuthenticationFailed(f"{user.get_username()} signs in with a password someone else set: sign in to "
                                       "the office application and choose your own first.")
        if needs_code(user, request):
            raise AuthenticationFailed(
                f"{user.get_username()} signs in with a second factor, which a password alone does not give. Sign "
                "in to the office application, or give an integration its own login and API key.")
        return user, auth


def _code_step(factor, code):
    """The step `code` belongs to, if it is one of the three around now; None otherwise (an unreadable secret too)."""
    if not factor.readable:
        return None
    totp = pyotp.TOTP(factor.secret)
    now = totp.timecode(timezone.now())
    code = "".join(code.split())
    if not (code.isascii() and code.isdigit()):
        return None  # digits of another script are no code, and no server error (review F7)
    for step in (now - 1, now, now + 1):
        if hmac.compare_digest(totp.generate_otp(step), code):
            return step
    return None


def _took_step(factor, step):
    """Take `step` for `factor`, once: two submissions of one code at the same moment take it once."""
    return SecondFactor.objects.filter(pk=factor.pk).filter(
        Q(last_step__isnull=True) | Q(last_step__lt=step)).update(last_step=step) == 1


def lock_for(lockouts):
    """The n-th lock running: a quarter of an hour, doubled each time, a day at most (review: back off)."""
    return min(LOCKED_FOR * (2 ** max(0, lockouts - 1)), LONGEST_LOCK)


def _failed(factor):
    """
    One wrong code; the fifth locks the code step and starts the count
    again. Each lock that follows another with no code given between them
    is twice as long, a day at most: five guesses a quarter of an hour was
    480 a day to whoever held the password.
    """
    with transaction.atomic():
        SecondFactor.objects.filter(pk=factor.pk).update(failures=F("failures") + 1)
        factor.refresh_from_db(fields=["failures", "lockouts"])
        if factor.failures >= LOCK_AFTER:
            lockouts = factor.lockouts + 1
            SecondFactor.objects.filter(pk=factor.pk).update(
                failures=0, lockouts=lockouts, locked_until=timezone.now() + lock_for(lockouts))


def locked(factor):
    return factor.locked_until is not None and factor.locked_until > timezone.now()


def check(factor, code):
    """
    Whether `code` signs in with `factor`: a code from the phone not used
    before, or an unused recovery code (used up by this). Counted when wrong.
    """
    return refused(factor, code) is None


def refused(factor, code):
    """
    None where `code` signs in with `factor`; otherwise why not, as the sign-in history words it
    (apps/core/sign_ins.py): a wrong code, or a right one already used. A code is used once: given again within its
    thirty seconds it is a replay, and was kept as "Wrong code", which hid it among typing mistakes (O860). Either is
    counted towards the lock.
    """
    from . import sign_ins
    from .history import EventKind, record

    factor.refresh_from_db()
    if locked(factor):
        return sign_ins.CODE_LOCKED
    if not factor.readable:
        return sign_ins.WRONG_CODE  # no code can be checked, and no guess is counted against the person (UNREADABLE)
    code = (code or "").strip()
    digits = code.isascii() and code.isdigit()
    step = _code_step(factor, code) if digits else None
    ok = step is not None and _took_step(factor, step)
    if not ok and code and not digits:
        spent = RecoveryCode.objects.filter(factor=factor, digest=digest(code.replace("-", "").upper()),
                                            used_at__isnull=True).update(used_at=timezone.now())
        ok = spent == 1
        if ok:
            left = RecoveryCode.objects.filter(factor=factor, used_at__isnull=True).count()
            record(factor.user, factor.user, EventKind.ACTION, action="recovery_code",
                   summary=f"Signed in with a recovery code; {left} left")
    if ok:
        SecondFactor.objects.filter(pk=factor.pk).update(failures=0, lockouts=0)
        return None
    _failed(factor)
    return sign_ins.CODE_USED if step is not None else sign_ins.WRONG_CODE


def new_recovery_codes(factor):
    """Ten new codes, shown once: only their digests are kept, and the old ones go."""
    codes = []
    with transaction.atomic():
        RecoveryCode.objects.filter(factor=factor).delete()
        for _ in range(RECOVERY_CODES):
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(10))
            RecoveryCode.objects.create(factor=factor, digest=digest(code))
            codes.append(f"{code[:5]}-{code[5:]}")
    return codes


def end_sessions(user):
    """Every session `user` has, ended: whoever holds one signs in again, password first (review F2)."""
    from django.contrib.sessions.models import Session

    ended = 0
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if session.get_decoded().get("_auth_user_id") == str(user.pk):
            session.delete()
            ended += 1
    return ended


def reset(user, by, summary="Second factor reset: enrols again at the next sign-in"):
    """
    A lost phone: the factor and its codes go, every session the login has
    ends (one left open would enrol a phone of its own), and the login
    enrols again at its next sign-in, its password asked again.
    """
    from .history import EventKind, record

    gone, _ = SecondFactor.objects.filter(user=user).delete()
    if gone:
        end_sessions(user)
        record(user, by, EventKind.ACTION, action="reset_second_factor", summary=summary)
    return bool(gone)


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def _a_leaver_loses_the_factor(sender, instance, created, update_fields=None, **kwargs):
    """A login switched off loses its second factor with the rest; switched on again, it enrols afresh."""
    if not created and not instance.is_active:
        SecondFactor.objects.filter(user=instance).delete()


# The pages: the password (SignInView), then the code or the enrolment (step).


def _next(request):
    wanted = request.POST.get("next") or request.GET.get("next") or ""
    if url_has_allowed_host_and_scheme(wanted, allowed_hosts={request.get_host()},
                                       require_https=request.is_secure()):
        return wanted
    return settings.LOGIN_REDIRECT_URL


def _to_step(request, wanted):
    return redirect(f"{STEP_URL}?next={quote(wanted)}")


def _own_password_first(request, user, wanted):
    from .roles import must_set_own_password

    if must_set_own_password(user):
        return redirect(f"{OWN_PASSWORD_URL}?next={quote(wanted)}")
    return None


class SignInView(LoginView):
    """The password; then one's own password where someone else set it; then the code where one is needed."""

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "plant_name": plant_name()}

    def get(self, request, *args, **kwargs):
        user = get_user(request)
        if user.is_authenticated:
            first = _own_password_first(request, user, _next(request))
            if first:
                return first
        if half_signed_in(request):
            return _to_step(request, _next(request))
        return super().get(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        first = _own_password_first(self.request, form.get_user(), self.get_success_url())
        if first:
            return first
        if needs_code(form.get_user(), self.request):
            return _to_step(self.request, self.get_success_url())
        return response


class OwnPasswordForm(PasswordChangeForm):
    def clean_new_password1(self):
        new = self.cleaned_data.get("new_password1")
        if new and self.user.check_password(new):
            raise ValidationError("Choose a password of your own: this is the one you were given.")
        return new


class SetOwnPasswordView(PasswordChangeView):
    """
    The password-change page, and the step a login whose password someone
    else set must pass first (roles.must_set_own_password): then on to the
    code, where one is needed, and to where the person was going.
    """

    form_class = OwnPasswordForm
    # The plant's sign-in look, not Django's admin page: the first screen a new clerk sees (O420).
    template_name = "registration/own_password.html"

    def get_success_url(self):
        wanted = _next(self.request)
        user = get_user(self.request)
        if needs_code(user, self.request) and not passed(self.request, user):
            return f"{STEP_URL}?next={quote(wanted)}"
        return wanted

    def get_context_data(self, **kwargs):
        from .roles import must_set_own_password

        context = super().get_context_data(**kwargs)
        first = must_set_own_password(self.request.user)
        context.update(title="Choose your own password" if first else "Change your password", first=first,
                       plant_name=plant_name(), next=_next(self.request))
        return context


def _qr(factor):
    import segno

    uri = pyotp.TOTP(factor.secret).provisioning_uri(name=factor.user.get_username(), issuer_name=issuer())
    return mark_safe(segno.make(uri, error="m").svg_inline(scale=5, dark="#16181A", light="#ffffff"))


def step(request):
    """
    The code for a login that has a factor; the enrolment for one that has
    none yet (required, or chosen from the office application's menu).
    """
    user = half_signed_in(request) or (get_user(request) if request.user.is_authenticated else None)
    wanted = _next(request)
    if user is None:
        return redirect(f"{settings.LOGIN_URL}?next={quote(wanted)}")
    first = _own_password_first(request, user, wanted)
    if first:
        return first
    factor = confirmed(user)
    context = {"next": wanted, "user": user}
    if factor is not None:
        context["mode"] = "code"
        if not factor.readable:
            context["error"] = UNREADABLE
            return render(request, "second_factor.html", context)
        if request.method == "POST":
            from . import sign_ins

            if locked(factor):
                context["error"] = "Five wrong codes: the code step is locked for a while. Try again later."
                sign_ins.record_failure(request, user.get_username(), sign_ins.CODE_LOCKED)
            elif (why := refused(factor, request.POST.get("code", ""))) is None:
                request.session.cycle_key()
                request.session[SESSION_KEY] = factor.pk
                sign_ins.record(request, sign_ins.SignInKind.SIGNED_IN, user, detail="Password and code")
                return redirect(wanted)
            else:
                factor.refresh_from_db()
                context["error"] = ("Five wrong codes: the code step is locked for a while. Try again later."
                                    if locked(factor) else
                                    "That code has been used already. Wait for the next one your app shows."
                                    if why == sign_ins.CODE_USED else
                                    "That code did not match. Try the one your app shows now.")
                sign_ins.record_failure(request, user.get_username(), why)
        return render(request, "second_factor.html", context)
    from .outside import kind_of
    from .plant_network import from_the_plant

    outside = kind_of(user)
    if not from_the_plant(request) and not (outside is not None and outside.may_enrol_from_outside(user)):
        # Enrolled from outside, whoever held only this login's password would set up their own phone: a person
        # enrols at the plant once, and that phone signs in from anywhere after (apps/core/plant_network.py). A
        # customer's person never comes to the plant: they enrol from outside while the invitation mailed to them
        # stands, and only then (apps/core/outside.py).
        context.update(mode="outside", error=ENROL_AT_THE_PLANT.format(user=user.get_username()))
        return render(request, "second_factor.html", context, status=403)
    factor, _ = SecondFactor.objects.get_or_create(user=user, defaults={"secret": pyotp.random_base32()})
    if not factor.readable:
        # Not yet confirmed, so no phone holds it: a new secret to scan costs nobody anything.
        factor.secret = pyotp.random_base32()
        factor.save(update_fields=["sealed_secret"])
    context.update(mode="enrol", qr=_qr(factor), secret=factor.secret)
    if request.method == "POST":
        if locked(factor):
            context["error"] = "Five wrong codes: the code step is locked for a while. Try again later."
            return render(request, "second_factor.html", context)
        # The password again, in this request (review F2): a session alone, lifted or left open, enrols no phone.
        from django.contrib.auth import authenticate

        if authenticate(request, username=user.get_username(), password=request.POST.get("password", "")) is None:
            _failed(factor)
            context["error"] = "That is not this login's password. Type the password you signed in with."
            return render(request, "second_factor.html", context)
        step_taken = _code_step(factor, request.POST.get("code", ""))
        if step_taken is not None and _took_step(factor, step_taken):
            from .history import EventKind, record

            SecondFactor.objects.filter(pk=factor.pk).update(confirmed_at=timezone.now(), failures=0)
            codes = new_recovery_codes(factor)
            record(user, user, EventKind.ACTION, action="enrol_second_factor", summary="Second factor enrolled")
            if not request.user.is_authenticated:
                request.session.cycle_key()
            request.session[SESSION_KEY] = factor.pk
            from . import sign_ins

            sign_ins.record(request, sign_ins.SignInKind.SIGNED_IN, user, detail="Password and a second factor set up")
            return render(request, "second_factor.html", {"mode": "codes", "codes": codes, "next": wanted,
                                                          "user": user})
        _failed(factor)
        from . import sign_ins

        sign_ins.record_failure(request, user.get_username(),
                                sign_ins.CODE_USED if step_taken is not None else sign_ins.WRONG_CODE)
        context["error"] = ("That code has been used already. Wait for the next one your app shows."
                            if step_taken is not None else
                            "That code did not match. Scan the code again, or type the letters, and try once more.")
    return render(request, "second_factor.html", context)


class AdminSignInView(LoginView):
    """The admin site signs in where everyone does, so its sign-in asks for the code too."""

    def get(self, request, *args, **kwargs):
        wanted = _next(request) if request.GET.get("next") else "/admin/"
        return redirect(f"{settings.LOGIN_URL}?next={quote(wanted)}")

    post = get
