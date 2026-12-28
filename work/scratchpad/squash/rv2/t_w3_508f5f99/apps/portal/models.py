"""
The customer portal's accounts (w3-portal, part 1; calc_w3-portal/portal_scenarios.py).

A portal account is one person at one customer: their own login, which belongs to that party and to nothing else.
The office makes it, closes it and reopens it, each with who and why in the account's history; the person never
holds a role, and core fences their login off every office page and API (apps/core/outside.py, PortalKind below).

**Made**: a login named by the person's email, with no password anybody knows, and an invitation mailed to that
address: a link to set their own password, standing as long as Django's reset links do (PASSWORD_RESET_TIMEOUT).
While it stands they may set up their second factor from outside the plant, which nobody else may: a customer's
person never comes to the plant to enrol. A password alone never signs a portal login in (second_factor.required).

Why the email is not kept as the office's credential (roles.KeptCredential.EMAIL) as an office login's is: that
record exists so a keeper who chose a login's address stops knowing its password once the login is given a role
above them. A portal login is given no role at every door (roles._no_role_for_an_outside_login), so the record
would only make the person choose their password twice (O216's step after a reset through an address someone
else set). Who made the account, with which address, is in its history all the same.

**Closed**: the login is switched off (its second factor goes with it, second_factor._a_leaver_loses_the_factor)
and every open session ends at once. Closed is not deleted: what the person did through the portal stays signed
by them. **Reopened**: switched on again, and invited again, since the factor went with the close.

The email is fixed once made: an account is one person's mailbox. A new address is a new account; the old one is
closed, saying why.
"""

import datetime

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import AuditModel, Party, PartyRole, require_role, serialised
from apps.core.outside import OutsideKind

HOME = "/portal/"


class AccountStatus(models.TextChoices):
    OPEN = "open", "Open"
    CLOSED = "closed", "Closed"


def _text(value):
    return " ".join(str(value or "").split())


def invitation_lasts():
    """As long as the link it mails: Django's reset links stand PASSWORD_RESET_TIMEOUT seconds."""
    return datetime.timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT)


class PortalAccount(AuditModel):
    party = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="portal_accounts",
                              help_text="The customer whose orders, invoices and statement the person sees.")
    user = models.OneToOneField(User, on_delete=models.PROTECT, related_name="portal_account", editable=False)
    name = models.CharField(max_length=128, help_text="The person at the customer.")
    email = models.EmailField(help_text="Their own address: they sign in with it, and the invitation goes there.")
    phone = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=8, choices=AccountStatus.choices, default=AccountStatus.OPEN,
                              editable=False)
    invited_at = models.DateTimeField(null=True, blank=True, editable=False)
    enrol_by = models.DateTimeField(null=True, blank=True, editable=False,
                                    help_text="Until when the invitation lets them set up their phone from outside.")
    closed_on = models.DateField(null=True, blank=True, editable=False)
    closed_reason = models.CharField(max_length=255, blank=True, editable=False)
    reopened_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["party__name", "name", "pk"]
        permissions = [("close_portalaccount", "Can close and reopen a customer's portal account")]

    def __str__(self):
        return f"{self.name} ({self.party})"

    def is_open(self):
        return self.status == AccountStatus.OPEN

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.name = _text(self.name)
        if not self.name:
            raise ValidationError({"name": ["Say who the account is for."]})
        if self._state.adding:
            require_role(self.party, PartyRole.CUSTOMER)
        else:
            stored = PortalAccount.objects.get(pk=self.pk)
            if stored.party_id != self.party_id:
                raise ValidationError({"party": ["An account is one customer's: close it and make one for the other."]})
            if stored.email.lower() != self.email.lower():
                raise ValidationError({"email": ["An account is one person's mailbox: close it, saying why, and make "
                                                 "another for the new address."]})
        super().save(*args, **kwargs)
        if self.user.first_name != self.name[:150]:
            self.user.first_name = self.name[:150]
            self.user.save(update_fields=["first_name"])

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is kept, with what the person did through the portal: close it instead.")

    # -- made ----------------------------------------------------------

    @classmethod
    @transaction.atomic
    def open(cls, party, name, email, by, site, phone="", *, invite=True):
        """
        A new account for `party`'s person, its login made and the invitation mailed (`site`: the address the link
        starts with, such as https://erp.example.in). Refused where the address is already a login's. With
        `invite=False` nothing is mailed and the login has no password until Invite again is pressed: the demo plant
        mails nobody (apps/web/demo_w3portal.py).
        """
        from apps.core.roles import KeptCredential, record_credential

        email = (email or "").strip().lower()
        if not email:
            raise ValidationError({"email": ["Give the person's own email address: they sign in with it."]})
        taken = PortalAccount.objects.filter(email__iexact=email).first()
        if taken is not None:
            raise ValidationError({"email": [
                f"{email} already has an account ({taken.party}, {taken.get_status_display().lower()})"
                + (": reopen it." if not taken.is_open() else ".")]})
        if User.objects.filter(models.Q(username__iexact=email) | models.Q(email__iexact=email)).exists():
            raise ValidationError({"email": [f"{email} is already a login's: a portal account is a customer's "
                                             "person's own address, never an office login's."]})
        user = User(username=email, email=email, first_name=_text(name)[:150], is_active=True)
        user.set_unusable_password()
        user.save()
        account = cls(party=party, user=user, name=name, email=email, phone=phone, created_by=by, updated_by=by)
        account.save()
        # Who made the login is kept, as for any login (users_api); its address and password are its person's.
        record_credential(user, KeptCredential.LOGIN, by)
        if invite:
            account.invite(by, site)
        return account

    def invitation_link(self, site):
        from django.contrib.auth.tokens import default_token_generator
        from django.urls import reverse
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        path = reverse("password_reset_confirm", kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(self.user.pk)),
            "token": default_token_generator.make_token(self.user)})
        return f"{site.rstrip('/')}{path}"

    @serialised("status")
    def invite(self, by, site):
        """The invitation mailed again (a link that lapsed, a phone lost): a fresh link, and the time to enrol."""
        from apps.core.mail import deliver
        from apps.core.models import Company

        if not self.is_open():
            raise ValidationError(f"{self}'s account is closed: reopen it, which invites them again.")
        company = Company.get()
        lasts = invitation_lasts()
        days = max(1, lasts.days)
        body = (f"Dear {self.name},\n\n{company.name} has opened an account for you on its customer portal, for "
                f"{self.party.name}: your orders, deliveries, invoices and statement, your complaints and the "
                "artwork waiting for your approval.\n\n"
                f"Set your password here (the link works once, for {days} day{'s' if days != 1 else ''}):\n"
                f"{self.invitation_link(site)}\n\n"
                f"Then sign in with this address, {self.email}, at {site.rstrip('/')}{HOME}. The first time, you "
                "will set up an authenticator app on your phone: from then on it gives you a code each time you "
                "sign in.\n\n"
                f"Regards,\n{company.name}\n")
        deliver(self, self.email, f"Your customer portal account with {company.name}", body, user=by,
                what="Portal invitation")
        now = timezone.now()
        self.invited_at, self.enrol_by, self.updated_by = now, now + lasts, by
        self.save(update_fields=["invited_at", "enrol_by", "updated_by", "updated_at"])

    def may_enrol_from_outside(self):
        from apps.core.second_factor import confirmed

        return (self.is_open() and self.enrol_by is not None and timezone.now() <= self.enrol_by
                and confirmed(self.user) is None)

    # -- closed and reopened -------------------------------------------

    @serialised("status")
    def close(self, reason, by):
        """From this moment: a sign-in is switched off when it is, never back-dated."""
        from apps.core.second_factor import end_sessions

        reason = _text(reason)
        if not self.is_open():
            raise ValidationError(f"{self}'s account is already closed.")
        if not reason:
            raise ValidationError({"reason": ["Say why the account is closed."]})
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        end_sessions(self.user)
        self.status, self.closed_on = AccountStatus.CLOSED, timezone.localdate()
        self.closed_reason, self.enrol_by, self.updated_by = reason[:255], None, by
        self.save(update_fields=["status", "closed_on", "closed_reason", "enrol_by", "updated_by", "updated_at"])

    @serialised("status")
    def reopen(self, reason, by, site):
        """Switched on again and invited again: its second factor went with the close, so it enrols afresh."""
        reason = _text(reason)
        if self.is_open():
            raise ValidationError(f"{self}'s account is open.")
        if not reason:
            raise ValidationError({"reason": ["Say why the account is reopened."]})
        self.user.is_active = True
        self.user.save(update_fields=["is_active"])
        self.status, self.closed_on, self.reopened_reason, self.updated_by = AccountStatus.OPEN, None, reason[:255], by
        self.save(update_fields=["status", "closed_on", "reopened_reason", "updated_by", "updated_at"])
        self.invite(by, site)

    @serialised("status")
    def reset_second_factor(self, by, site):
        """A lost phone: the factor goes, every session ends, and the person is invited to enrol again."""
        from apps.core.second_factor import reset

        if not self.is_open():
            raise ValidationError(f"{self}'s account is closed.")
        if not reset(self.user, by):
            raise ValidationError(f"{self.name} has no second factor yet: invite them again instead.")
        self.invite(by, site)


def account_of(user):
    """The open portal account `user` signs in as, or None (an office login, nobody, or a closed account)."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return PortalAccount.objects.select_related("party", "user").filter(
        user_id=user.pk, status=AccountStatus.OPEN).first()


class PortalKind(OutsideKind):
    """What core asks of the portal's logins (apps/core/outside.py)."""

    name = "portal"
    home = HOME

    def holds(self, user):
        return PortalAccount.objects.filter(user_id=user.pk).exists()

    def user_ids(self):
        return User.objects.filter(portal_account__isnull=False).values("pk")

    def may_enrol_from_outside(self, user):
        account = PortalAccount.objects.filter(user_id=user.pk).first()
        return account is not None and account.may_enrol_from_outside()
