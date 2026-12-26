"""
Wave 3, the customer portal, on the demo (w3-portal), called by its own one-line step in load_demo.

Narmada Sugar Mills' purchase officer, Sanjay Patil, has a portal account, made by the administrator. He signs in
at /portal/ as sanjay@narmada.example with the demo's password, sets up his phone at his first sign-in, and reads
Narmada's orders, deliveries, invoices, statement and what Narmada owes, as the steps before left them: none of it
is made here. The demo plant mails nobody, so no invitation is sent; the password is the demo's, set as the demo
sets every login's.
"""

from django.apps import apps
from django.contrib.auth import get_user_model


def load(password):
    PortalAccount = apps.get_model("portal.PortalAccount")
    narmada = apps.get_model("core.Party").objects.get(code="C-NARM")
    admin = get_user_model().objects.get(username="admin")
    account = PortalAccount.open(narmada, "Sanjay Patil", "sanjay@narmada.example", admin, "", phone="98250 41122",
                                 invite=False)
    account.user.set_password(password)
    account.user.save()
    return account
