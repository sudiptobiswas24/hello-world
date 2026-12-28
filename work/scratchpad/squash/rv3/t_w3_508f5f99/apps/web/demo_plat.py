"""
The demo's office: views kept and shared, the morning's notifications, and a few days of sign-ins.

Called from load_demo's last step, after everything the morning checks count exists:
- Rohit (Sales manager, AR Manager) keeps the posted invoices as a view shared with the AR Managers, and the
  drafts for himself; Anita (Controller) keeps the bills not yet posted, shared with the Controllers.
- Every login is told its morning checks in the application, as the nightly run tells them
  (apps.web.checks.tell): the bell shows a count on the first sign-in.
- Sign-ins of the last two days, at the plant's desks: Anita's, a wrong password of Rohit's, Kiran's with the code.
- The plant's logo, uploaded by Anita (Settings, Logo and letterhead): every PDF the demo prints carries it.
- A rule the plant's administrator set up (Settings, Rules): a lead from an exhibition gets a call planned for
  whoever entered it, two days on. Whoever sets up a rule reads what it watches, and the Controller reads no leads.
- Approval stages for sales orders (Settings, Approval stages): a Sales Manager for every order that needs approval,
  then from 5,00,000.00 an AR Manager as well. Set up switched off, so the demo's orders are approved as their policy says until someone switches
  them on.
"""

import datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone

DESK = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def load():
    from apps.core.saved_filters import SavedFilter
    from apps.core.sign_ins import SignInEvent, SignInKind
    from apps.web.checks import inbox, tell

    User = get_user_model()
    people = {user.username: user for user in User.objects.filter(username__in=["rohit", "imran", "anita", "kiran", "admin"])}
    rohit, imran, anita, kiran = people.get("rohit"), people.get("imran"), people.get("anita"), people.get("kiran")
    # Each shared view is shared with a role someone else holds, so it can be picked up (O877): shared with the AR
    # Manager and the Controller, roles Rohit and Anita alone hold, nobody could. A view is shared with a role its
    # keeper holds (apps.core.saved_filters); the administrator may share with any.
    if imran is not None:
        SavedFilter.objects.create(user=imran, screen="/sales/invoices", name="Posted invoices",
                                   query={"posted": "true"}, shared_with=Group.objects.get(name="Sales Rep"))
    if rohit is not None:
        SavedFilter.objects.create(user=rohit, screen="/sales/invoices", name="Drafts to post", query={"posted": "false"})
    if people.get("admin") is not None:
        SavedFilter.objects.create(user=people["admin"], screen="/purchasing/bills", name="Bills to post",
                                   query={"posted": "false"}, shared_with=Group.objects.get(name="AP Manager"))

    for user in User.objects.filter(is_active=True).order_by("username"):
        tell(user, inbox(user))

    now = timezone.now()
    yesterday = now - datetime.timedelta(days=1)
    rows = []
    if anita is not None:
        rows += [(anita, SignInKind.CODE_ASKED, "Second factor still to give", "10.0.0.21", yesterday),
                 (anita, SignInKind.SIGNED_IN, "Password and code", "10.0.0.21", yesterday + datetime.timedelta(seconds=40)),
                 (anita, SignInKind.SIGNED_OUT, "", "10.0.0.21", yesterday + datetime.timedelta(hours=8))]
    if rohit is not None:
        rows += [(rohit, SignInKind.FAILED, "Wrong password", "10.0.0.35", now - datetime.timedelta(hours=3)),
                 (rohit, SignInKind.SIGNED_IN, "Password", "10.0.0.35", now - datetime.timedelta(hours=3, seconds=-30))]
    if kiran is not None:
        rows += [(kiran, SignInKind.CODE_ASKED, "Second factor still to give", "10.0.0.40", now - datetime.timedelta(hours=2)),
                 (kiran, SignInKind.SIGNED_IN, "Password and code", "10.0.0.40", now - datetime.timedelta(hours=2, seconds=-25))]
    SignInEvent.objects.bulk_create([
        SignInEvent(user=user, username=user.username, kind=kind, detail=detail, address=address, device=DESK, at=at)
        for user, kind, detail, address, at in rows])

    logo(anita)
    rules(User.objects.filter(is_superuser=True).order_by("pk").first())
    stages(anita)


def logo(by):
    """A plain mark in the plant's colours, as a PNG: the head of every printed page shows it."""
    from io import BytesIO

    from PIL import Image, ImageDraw

    from apps.core import company_logo
    from apps.core.models import Company

    company = Company.objects.first()
    if company is None:
        return
    picture = Image.new("RGB", (360, 140), (255, 255, 255))
    draw = ImageDraw.Draw(picture)
    draw.rectangle((6, 6, 134, 134), fill=(20, 84, 140))
    draw.polygon([(30, 110), (70, 30), (110, 110)], fill=(240, 180, 40))
    draw.text((150, 50), company.name[:22], fill=(20, 84, 140))
    draw.text((150, 80), "Woven sacks and fabric", fill=(90, 90, 90))
    buffer = BytesIO()
    picture.save(buffer, format="PNG")
    company_logo.upload(company, buffer.getvalue(), by, "plant-logo.png")


def rules(by):
    """A lead met at an exhibition is rung within two days by whoever entered it."""
    from django.contrib.contenttypes.models import ContentType

    from apps.core.rules import Rule
    from apps.sales.crm import Lead

    Rule.objects.create(name="Exhibition leads rung in two days", model=ContentType.objects.get_for_model(Lead),
                        event="created", conditions=[{"field": "source", "op": "is", "value": "exhibition"}],
                        action="follow_up", message="Ring them about the stand", follow_up_to="created_by",
                        follow_up_days=2, follow_up_kind="call", created_by=by, updated_by=by)


def stages(by):
    """Two stages for sales orders, off until the plant switches them on."""
    from decimal import Decimal

    from django.contrib.contenttypes.models import ContentType

    from apps.core.approval_stages import ApprovalStage
    from apps.sales.models import SalesOrder

    kind = ContentType.objects.get_for_model(SalesOrder)
    ApprovalStage.objects.create(document=kind, sequence=1, name="Sales head", role=Group.objects.get(name="Sales Manager"),
                                 active=False, created_by=by, updated_by=by)
    ApprovalStage.objects.create(document=kind, sequence=2, name="Credit", role=Group.objects.get(name="AR Manager"),
                                 from_amount=Decimal("500000.00"), active=False, created_by=by, updated_by=by)
