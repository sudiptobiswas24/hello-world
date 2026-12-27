"""
The customer portal (w3-portal, part 1). Figures from /home/user/work/calc_w3-portal/portal_scenarios.py.

Refusals first: another customer's person finds none of this customer's records (404, every detail address of the
portal, walked off its router), a portal login is refused by every office address the server routes (walked off the
resolver, not a sample), an office login is refused by the portal, and the office's own refusals on accounts.
"""

import base64
import datetime
import re
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.core.notifications import Notification
from apps.core.outside import SIGN_IN_PAGES, view_of
from apps.core.tests_second_factor import factor_for_tests, staff_session
from apps.inventory.models import Item, MovementType, StockMovement
from apps.inventory.tracking import Lot
from apps.manufacturing.complaints import Complaint, ComplaintStatus
from apps.sales.artwork import Artwork, ArtworkVersion, VersionStatus
from apps.sales.models import Delivery, DeliveryLine, SalesOrder, SalesOrderLine
from apps.sales.tenders import Tender
from apps.sales.tests_base import SalesTestCase

from .models import AccountStatus, PortalAccount

SITE = "http://testserver"
MARCH = datetime.date(2026, 3, 1)
PORTAL = "/api/portal/"


def person(role, name):
    user = User.objects.create_user(name)
    user.groups.add(Group.objects.get(name=role))
    return user


def office(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


class PortalFixture:
    """
    Acme (A): an order of 10 sacks x 100.00 shipped from batch LOT-A1 and invoiced on 1 March, 400.00 received; a
    second order of 8 x 50.00 with 3 shipped; a free sample order; a version of artwork sent to them; a tender; an open
    complaint. Bharat Bags (B): an order of 5 x 100.00 invoiced and unpaid, a draft order and a delivery not posted,
    which B never sees either.
    """

    def build_portal(self):
        """Over the sales fixture (SalesTestCase), with the roles set up."""
        self.manager = person("Sales Manager", "sales_manager")
        # Sacks are tracked by batch, so a delivery names the batch it came off (the fixture's widget is not).
        self.sack = Item.objects.create(sku="SACK-50", name="HDPE sack 50 kg", uom=self.uom, sale_price=Decimal("10"),
                                        tracking="lot")
        self.lot = Lot.objects.create(item=self.sack, code="LOT-A1")
        StockMovement.objects.create(item=self.sack, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=self.uom, quantity=Decimal("100"), unit_cost=Decimal("4"), lot=self.lot,
                                     occurred_at=timezone.now())
        # A: 10 x 100.00 shipped from LOT-A1, invoiced 1,000.00, 400.00 received against it: 600.00 due.
        self.a_order = self.order_for(self.customer, "10", "100", item=self.sack)
        self.a_delivery = self.ship_lot(self.a_order, "10", self.lot)
        self.a_invoice = self.bill(self.a_order, on=MARCH)
        self.allocate(self.receipt("400"), self.a_invoice, "400")
        self.a_second = self.order_for(self.customer, "8", "50")
        self.ship(self.a_second, "3")
        self.a_sample = self.order_for(self.customer, "2", "0", sample="free")
        self.artwork = Artwork.objects.create(customer=self.customer, item=self.item, title="Acme 50 kg print")
        self.a_version = ArtworkVersion.objects.create(artwork=self.artwork, changes="BIS licence number",
                                                       file_reference="acme-50.pdf")
        self.a_version.send(MARCH)
        self.a_tender = Tender.objects.create(customer=self.customer, reference="ACME/T/7", title="HDPE sacks",
                                              due_on=datetime.date(2026, 3, 20))
        self.a_complaint = Complaint.objects.create(customer=self.customer, received_on=MARCH, category="seam",
                                                    description="Stitching opens at the mouth")
        # B: 5 x 100.00 invoiced and unpaid; a draft order and an unposted delivery it never sees.
        self.bharat = Party.objects.create(code="C-2", name="Bharat Bags", default_currency=self.usd,
                                           payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=self.bharat, role=PartyRole.CUSTOMER)
        self.b_order = self.order_for(self.bharat, "5", "100")
        self.ship(self.b_order, "5")
        self.bill(self.b_order, on=MARCH)
        self.b_draft = SalesOrder.objects.create(customer=self.bharat, order_date=MARCH, currency=self.usd)
        self.b_unposted = Delivery.objects.create(sales_order=self.b_order, delivery_date=MARCH)
        self.ravi = PortalAccount.open(self.customer, "Ravi Kumar", "ravi@acme.example", self.manager, SITE)
        self.bina = PortalAccount.open(self.bharat, "Bina Shah", "bina@bharat.example", self.manager, SITE)

    def order_for(self, customer, quantity, price, sample="", item=None):
        order = SalesOrder.objects.create(customer=customer, order_date=MARCH, currency=self.usd, sample=sample)
        SalesOrderLine.objects.create(order=order, item=item or self.item, uom=self.uom, quantity=Decimal(quantity),
                                      unit_price=Decimal(price), revenue_account=self.revenue)
        order.confirm()
        return order

    def ship_lot(self, order, quantity, lot):
        delivery = Delivery.objects.create(sales_order=order, delivery_date=datetime.date(2026, 3, 3))
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.first(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal(quantity), lot=lot)
        delivery.post()
        return delivery


class PortalTestCase(PortalFixture, SalesTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.build_portal()

    def portal(self, account):
        """A session as the sign-in leaves it: the password given and the code from their phone."""
        return staff_session(APIClient(), account.user)


class AnotherCustomersRecordsAreNotThereTests(PortalTestCase):
    """Audit shape 8: every read scoped by party. B's person asks for A's records and finds none of them."""

    def a_records(self):
        """Each portal detail address's record of A's, by the router's basename: a new one must be named here."""
        return {
            "portal-order": self.a_order.pk, "portal-sample": self.a_sample.pk,
            "portal-delivery": self.a_delivery.pk, "portal-invoice": self.a_invoice.pk,
            "portal-complaint": self.a_complaint.pk, "portal-artwork": self.a_version.pk,
            "portal-tender": self.a_tender.pk,
        }

    def detail_routes(self):
        from apps.portal.urls import router

        found = []
        for pattern in router.urls:
            route = str(pattern.pattern)
            if "(?P<pk>" not in route or "format" in route or pattern.name.startswith("portal-account"):
                continue
            # Not HEAD: DRF's view adds it to the route's own actions the first time the route answers a GET, so after
            # any earlier test asked one (core's route walkers, in the same run) it was counted here too: 28, not 16.
            found.append((pattern.name, route, sorted((method, name) for method, name in pattern.callback.actions.items()
                                                      if method != "head")))
        return found

    def test_every_detail_address_of_another_customers_record_is_not_there(self):
        bina, records, asked = self.portal(self.bina), self.a_records(), 0
        for name, route, actions in self.detail_routes():
            basename = next(key for key in records if name.startswith(key + "-"))
            path = PORTAL + route.lstrip("^").rstrip("$").replace(r"(?P<pk>[^/.]+)", str(records[basename]))
            path = path.replace(r"(?P<file_id>\d+)", "1")
            for method, _ in actions:
                answer = getattr(bina, method)(path, {}, format="json")
                asked += 1
                self.assertEqual(answer.status_code, 404, f"{method.upper()} {path} answered {answer.status_code}")
        # Seven kinds: each read and its PDF, the complaint's reopen, the artwork's three answers and its files.
        self.assertEqual(asked, 16)
        # And nothing was done to A's records by asking.
        self.a_version.refresh_from_db()
        self.assertEqual(self.a_version.status, VersionStatus.SENT)

    def test_lists_hold_only_their_own(self):
        bina = self.portal(self.bina)
        for path in ("orders/", "samples/", "deliveries/", "invoices/", "complaints/", "artwork/", "tenders/"):
            rows = bina.get(PORTAL + path).json()
            numbers = {row.get("number") for row in rows}
            self.assertFalse(numbers & {self.a_order.number, self.a_sample.number, self.a_delivery.number,
                                        self.a_invoice.number, self.a_complaint.number, self.a_tender.number}, path)
        self.assertEqual([row["number"] for row in bina.get(PORTAL + "orders/").json()], [self.b_order.number])
        statement = bina.get(PORTAL + "statement/").json()
        self.assertEqual(statement["closing_balance"], "500.00")
        self.assertEqual(bina.get(PORTAL + "summary/").json()["amount_due"], "500.00")

    def test_what_the_office_has_not_finished_is_not_shown_to_its_own_customer(self):
        bina = self.portal(self.bina)
        self.assertEqual(bina.get(f"{PORTAL}orders/{self.b_draft.pk}/").status_code, 404)
        self.assertEqual(bina.get(f"{PORTAL}deliveries/{self.b_unposted.pk}/").status_code, 404)
        self.assertEqual(bina.get(f"{PORTAL}deliveries/{self.b_unposted.pk}/pdf/").status_code, 404)


def routed_paths():
    """Every address the server routes, as a path a request can be sent to: each parameter given as 1."""
    found = []

    def walk(patterns, prefix):
        for pattern in patterns:
            text = prefix + str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                walk(pattern.url_patterns, text)
            elif isinstance(pattern, URLPattern):
                found.append(text)

    walk(get_resolver().url_patterns, "")
    paths = set()
    for text in found:
        path = re.sub(r"<(?:\w+:)?\w+>", "1", text)
        path = re.sub(r"\(\?P<\w+>[^)]*\)", "1", path)
        path = re.sub(r"\\\.1/\?", ".json", path)
        path = path.replace("^", "").replace("$", "").replace("\\", "").replace("?", "")
        paths.add("/" + path)
    return sorted(paths)


class TheOfficeRefusesAPortalLoginEverywhereTests(PortalTestCase):
    """
    Every address the server routes that is not the portal's own or a sign-in page refuses a portal login: an API
    with 403, a page by GET by sending it to the portal, any other write with 403. Asked of every one, so a view
    added tomorrow is refused until it names the portal, whatever its own permissions would let in.
    """

    def test_every_office_address_refuses_a_portal_login(self):
        ravi, asked, wrong = self.portal(self.ravi), 0, []
        for path in routed_paths():
            view, name = view_of(path)
            if name in SIGN_IN_PAGES or getattr(view, "outside_accounts", None) == "portal":
                continue
            for method in ("get", "post", "patch", "delete"):
                answer = getattr(ravi, method)(path, {}, format="json") if method != "get" else ravi.get(path)
                asked += 1
                if path.startswith("/api/") or method != "get":
                    expected = answer.status_code == 403
                else:
                    expected = answer.status_code == 302 and answer["Location"] == "/portal/"
                if not expected:
                    wrong.append(f"{method.upper()} {path}: {answer.status_code}")
        self.assertEqual(wrong, [])
        self.assertGreater(asked, 2000)
        # The portal itself still answers them.
        self.assertEqual(ravi.get(PORTAL + "summary/").status_code, 200)

    def test_the_views_that_let_in_anyone_signed_in_do_not_let_them_in(self):
        ravi = self.portal(self.ravi)
        for path in ("/api/core/me/", "/api/core/notifications/", "/api/core/saved-filters/", "/api/core/endpoints/",
                     "/app/"):
            answer = ravi.get(path)
            self.assertIn(answer.status_code, (302, 403), path)
            self.assertNotIn(b"Bharat", answer.content, path)

    def test_a_password_alone_never_signs_a_portal_login_in(self):
        self.ravi.user.set_password("Mill-Gate-Pw-2026-qz")
        self.ravi.user.save()
        basic = APIClient()
        pair = base64.b64encode(b"ravi@acme.example:Mill-Gate-Pw-2026-qz").decode()
        basic.credentials(HTTP_AUTHORIZATION=f"Basic {pair}")
        self.assertIn(basic.get(PORTAL + "summary/").status_code, (401, 403))
        self.assertIn(basic.get("/api/sales/invoices/").status_code, (401, 403))
        # Signed in with the password and not yet the code: nobody, to the portal too.
        half = APIClient()
        half.force_login(self.ravi.user)
        self.assertEqual(half.get(PORTAL + "summary/").status_code, 403)

    def test_wrong_passwords_lock_a_portal_login_as_they_lock_the_offices(self):
        from apps.core.auth import LOCK_AFTER

        self.ravi.user.set_password("Mill-Gate-Pw-2026-qz")
        self.ravi.user.save()
        # The control: the password alone gets as far as the code (half signed in, apps/core/second_factor.py).
        control = APIClient()
        control.post("/accounts/login/", {"username": "ravi@acme.example", "password": "Mill-Gate-Pw-2026-qz"})
        self.assertEqual(control.session.get("_auth_user_id"), str(self.ravi.user.pk))
        for _ in range(LOCK_AFTER):
            self.client.post("/accounts/login/", {"username": "ravi@acme.example", "password": "a guess"})
        self.client.post("/accounts/login/", {"username": "ravi@acme.example", "password": "Mill-Gate-Pw-2026-qz"})
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_a_portal_login_holds_no_role_and_is_not_among_the_offices_logins(self):
        # Each refusal in a savepoint of its own, as a request's write is (AuditableViewSetMixin): Django adds to a
        # many-to-many inside the caller's transaction, which a refusal there leaves unusable.
        with self.assertRaisesMessage(ValidationError, "is given no role"), transaction.atomic():
            self.ravi.user.groups.add(Group.objects.get(name="Sales Manager"))
        with self.assertRaisesMessage(ValidationError, "is given no role"), transaction.atomic():
            Group.objects.get(name="Controller").user_set.add(self.ravi.user)
        self.ravi.user.is_staff = True
        with self.assertRaisesMessage(ValidationError, "standing on the admin site"), transaction.atomic():
            self.ravi.user.save()
        self.ravi.user.refresh_from_db()
        self.assertEqual((self.ravi.user.groups.count(), self.ravi.user.is_staff), (0, False))
        keeper = person("HR Admin", "keeper")  # reads who may sign in (setup_roles)
        logins = [row["username"] for row in staff_session(APIClient(), keeper).get("/api/core/users/?page_size=500").json()]
        self.assertIn("sales_manager", logins)
        self.assertNotIn("ravi@acme.example", logins)

    def test_the_office_is_not_a_customer(self):
        for client in (office(self.manager), staff_session(APIClient(), User.objects.create_superuser("root"))):
            for path in ("summary/", "orders/", "invoices/", f"orders/{self.a_order.pk}/", "statement/"):
                self.assertEqual(client.get(PORTAL + path).status_code, 403, path)
        # The page sends an office login to its own application.
        page = APIClient()
        page.force_login(self.manager)
        self.assertEqual(page.get("/portal/")["Location"], "/app/")


class TheirOwnRecordsTests(PortalTestCase):
    def test_the_summary_says_what_they_owe(self):
        summary = self.portal(self.ravi).get(PORTAL + "summary/").json()
        self.assertEqual((summary["party"], summary["name"]), ("Acme", "Ravi Kumar"))
        # 1,000.00 invoiced on 1 March less 400.00 received; due 31 March, long past.
        self.assertEqual((summary["amount_due"], summary["overdue"]), ("600.00", [{"currency": "USD", "amount": "600.00"}]))
        self.assertEqual((summary["open_complaints"], summary["artwork_waiting"]), (1, 1))

    def test_orders_say_what_has_gone_and_what_is_to_come(self):
        rows = {row["number"]: row for row in self.portal(self.ravi).get(PORTAL + "orders/").json()}
        self.assertEqual(set(rows), {self.a_order.number, self.a_second.number})  # the sample is on its own list
        first, second = rows[self.a_order.number], rows[self.a_second.number]
        self.assertEqual(first["total"], "1000.00")
        self.assertEqual((Decimal(first["lines"][0]["shipped"]), Decimal(first["lines"][0]["to_come"])),
                         (Decimal("10"), Decimal("0")))
        self.assertEqual(second["total"], "400.00")
        self.assertEqual((Decimal(second["lines"][0]["shipped"]), Decimal(second["lines"][0]["to_come"])),
                         (Decimal("3"), Decimal("5")))
        self.assertEqual([row["number"] for row in first["invoices"]], [self.a_invoice.number])
        self.assertNotIn("broker", first)
        self.assertNotIn("sales_rep", first)
        samples = self.portal(self.ravi).get(PORTAL + "samples/").json()
        self.assertEqual([(row["number"], row["sample"]) for row in samples], [(self.a_sample.number, "free")])

    def test_deliveries_name_the_batches_and_invoices_what_is_left(self):
        ravi = self.portal(self.ravi)
        delivery = ravi.get(f"{PORTAL}deliveries/{self.a_delivery.pk}/").json()
        self.assertEqual((delivery["order"], delivery["lines"][0]["lots"]), (self.a_order.number, ["LOT-A1"]))
        invoice = ravi.get(f"{PORTAL}invoices/{self.a_invoice.pk}/").json()
        self.assertEqual((invoice["total"], invoice["amount_due"], invoice["overdue"], invoice["due_date"]),
                         ("1000.00", "600.00", True, "2026-03-31"))

    def test_the_statement_foots_to_what_they_owe(self):
        statement = self.portal(self.ravi).get(PORTAL + "statement/").json()
        self.assertEqual([(row["kind"], Decimal(row["debit"]), Decimal(row["credit"]), row["balance"])
                          for row in statement["entries"]],
                         [("Invoice", Decimal("1000"), Decimal("0"), "1000.00"),
                          ("Payment", Decimal("0"), Decimal("400"), "600.00")])
        self.assertEqual(statement["closing_balance"], "600.00")

    def test_a_statement_runs_between_days_given_as_dates(self):
        ravi = self.portal(self.ravi)
        # To 5 March: the invoice of 1 March, not yet the receipt of 10 March.
        statement = ravi.get(PORTAL + "statement/?as_of=2026-03-05").json()
        self.assertEqual((statement["closing_balance"], len(statement["entries"])), ("1000.00", 1))
        self.assertEqual(ravi.get(PORTAL + "statement/?as_of=05-03-2026").json()["as_of"],
                         ["05-03-2026 is not a date: give it as 2026-03-31."])
        refused = ravi.get(PORTAL + "statement/?as_of=2026-03-05&since=2026-03-06")
        self.assertEqual((refused.status_code, refused.json()["since"]),
                         (400, ["The statement starts on or before the day it runs to."]))

    def test_each_paper_is_a_pdf(self):
        ravi = self.portal(self.ravi)
        for path in (f"orders/{self.a_order.pk}/pdf/", f"orders/{self.a_order.pk}/pdf/?kind=proforma",
                     f"samples/{self.a_sample.pk}/pdf/", f"deliveries/{self.a_delivery.pk}/pdf/",
                     f"invoices/{self.a_invoice.pk}/pdf/", "statement/pdf/"):
            answer = ravi.get(PORTAL + path)
            self.assertEqual(answer.status_code, 200, path)
            self.assertEqual(answer["Content-Type"], "application/pdf", path)
            self.assertTrue(answer.content.startswith(b"%PDF"), path)
        self.assertEqual(ravi.get(f"{PORTAL}orders/{self.a_order.pk}/pdf/?kind=quote").status_code, 400)

    def test_tenders_say_where_they_stand_and_nothing_of_the_others_bids(self):
        rows = self.portal(self.ravi).get(PORTAL + "tenders/").json()
        self.assertEqual([(row["reference"], row["status"], row["our_bid"]) for row in rows], [("ACME/T/7", "open", None)])
        self.assertNotIn("result_reason", rows[0])


class WhatTheyDoTests(PortalTestCase):
    def test_a_complaint_raised_names_the_batches_shipped_to_them(self):
        quality = person("Quality Manager", "quality_head")
        answer = self.portal(self.ravi).post(PORTAL + "complaints/", {
            "category": "strength", "description": "Bags burst at 40 kg", "quantity_affected": "20",
            "lots": ["lot-a1"]}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        made = Complaint.objects.get(pk=answer.json()["id"])
        self.assertEqual((made.customer, made.received_on, made.created_by), (self.customer, timezone.localdate(),
                                                                             self.ravi.user))
        self.assertEqual(answer.json()["batches"], ["LOT-A1"])
        self.assertTrue(Notification.objects.filter(user=quality, link=f"/open/manufacturing.complaint/{made.pk}").exists())

    def test_a_batch_never_shipped_to_them_is_refused_in_the_same_words_whoever_had_it(self):
        Lot.objects.create(item=self.item, code="LOT-B9")
        before = Complaint.objects.count()
        for code in ("LOT-B9", "NO-SUCH"):
            answer = self.portal(self.bina).post(PORTAL + "complaints/", {
                "category": "strength", "description": "Bags burst", "lots": [code]}, format="json")
            self.assertEqual(answer.status_code, 400)
            self.assertEqual(answer.json()["lots"], [f"No batch {code} was shipped to you: give the code on the "
                                                     "bag's label."])
        # LOT-A1 is A's: B is told the same, and nothing of A's.
        answer = self.portal(self.bina).post(PORTAL + "complaints/", {
            "category": "strength", "description": "Bags burst", "lots": ["LOT-A1"]}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertNotIn("Acme", answer.content.decode())
        self.assertEqual(Complaint.objects.count(), before)

    def test_a_complaint_closed_or_rejected_is_reopened_saying_why(self):
        ravi = self.portal(self.ravi)
        url = f"{PORTAL}complaints/{self.a_complaint.pk}/reopen/"
        self.assertEqual(ravi.post(url, {"reason": "Again"}, format="json").status_code, 400)  # open
        self.a_complaint.reject("Seam to specification", by=None)
        self.assertEqual(ravi.post(url, {}, format="json").status_code, 400)
        answer = ravi.post(url, {"reason": "The second lot opened too"}, format="json")
        self.assertEqual((answer.status_code, answer.json()["status"]), (200, ComplaintStatus.OPEN))
        self.assertEqual(answer.json()["reopened_reason"], "The second lot opened too")

    def test_artwork_approved_by_their_name_taken_back_and_rejected(self):
        manager_told = lambda: Notification.objects.filter(user=self.manager).count()  # noqa: E731
        ravi, base = self.portal(self.ravi), f"{PORTAL}artwork/{self.a_version.pk}/"
        answer = ravi.post(base + "approve/", {}, format="json")
        self.assertEqual((answer.status_code, answer.json()["status"], answer.json()["decided_by"]),
                         (200, "approved", "Ravi Kumar (portal)"))
        self.assertEqual(manager_told(), 1)
        self.assertEqual(ravi.post(base + "approve/", {}, format="json").status_code, 400)  # decided already
        self.assertEqual(ravi.post(base + "withdraw/", {"note": ""}, format="json").status_code, 400)
        answer = ravi.post(base + "withdraw/", {"note": "Our marketing wants another look"}, format="json")
        self.assertEqual(answer.json()["status"], "sent")
        self.assertEqual(ravi.post(base + "reject/", {}, format="json").json()["note"],
                         ["Say what the customer asked to change."])
        answer = ravi.post(base + "reject/", {"note": "Print the grade in red"}, format="json")
        self.assertEqual((answer.json()["status"], answer.json()["decision_note"]), ("rejected", "Print the grade in red"))
        # The office draws v2 and sends it: v1 is answered no more.
        second = ArtworkVersion.objects.create(artwork=self.artwork, changes="Grade in red")
        second.send(MARCH)
        self.assertEqual(ravi.post(base + "withdraw/", {"note": "x"}, format="json").status_code, 400)
        listed = ravi.get(PORTAL + "artwork/").json()
        self.assertEqual([(row["number"], row["is_latest"]) for row in listed], [(2, True), (1, False)])

    def test_a_draft_version_is_not_shown(self):
        ArtworkVersion.objects.filter(pk=self.a_version.pk).update(status=VersionStatus.DRAFT, sent_on=None)
        ravi = self.portal(self.ravi)
        self.assertEqual(ravi.get(PORTAL + "artwork/").json(), [])
        self.assertEqual(ravi.post(f"{PORTAL}artwork/{self.a_version.pk}/approve/", {}, format="json").status_code, 404)


class TheOfficeKeepsTheAccountsTests(PortalTestCase):
    ACCOUNTS = PORTAL + "accounts/"

    def test_an_account_made_mails_its_person_a_link_to_set_their_password(self):
        mail.outbox.clear()
        answer = office(self.manager).post(self.ACCOUNTS, {"party": self.customer.pk, "name": "Meena Iyer",
                                                           "email": "Meena@Acme.example"}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        account = PortalAccount.objects.get(pk=answer.json()["id"])
        self.assertEqual((account.email, account.user.username, account.user.has_usable_password()),
                         ("meena@acme.example", "meena@acme.example", False))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["meena@acme.example"])
        link = re.search(r"http://testserver(/accounts/reset/\S+/)", mail.outbox[0].body).group(1)
        # The link sets their own password: no step to choose another after (the address is theirs).
        page = self.client.get(link, follow=True)
        self.assertEqual(page.status_code, 200)
        done = self.client.post(page.redirect_chain[-1][0], {"new_password1": "Sack-Weaver-77-qz",
                                                             "new_password2": "Sack-Weaver-77-qz"})
        self.assertEqual(done.status_code, 302)
        account.user.refresh_from_db()
        self.assertTrue(account.user.check_password("Sack-Weaver-77-qz"))
        from apps.core.roles import must_set_own_password

        self.assertFalse(must_set_own_password(account.user))

    def test_the_office_refuses_what_is_not_an_account(self):
        manager = office(self.manager)
        vendor = Party.objects.create(code="V-1", name="Polymer Co")
        PartyRoleAssignment.objects.create(party=vendor, role=PartyRole.VENDOR)
        refused = manager.post(self.ACCOUNTS, {"party": vendor.pk, "name": "Arun", "email": "arun@polymer.example"},
                               format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("does not have the Customer role", refused.content.decode())
        self.manager.email = "asha@plant.example"
        self.manager.save()
        refused = manager.post(self.ACCOUNTS, {"party": self.customer.pk, "name": "Asha",
                                               "email": "asha@plant.example"}, format="json")
        self.assertIn("already a login's", refused.json()["email"][0])
        refused = manager.post(self.ACCOUNTS, {"party": self.customer.pk, "name": "Ravi",
                                               "email": "ravi@acme.example"}, format="json")
        self.assertIn("already has an account", refused.json()["email"][0])
        rep = office(person("Sales Rep", "rep"))
        self.assertEqual(rep.post(self.ACCOUNTS, {"party": self.customer.pk, "name": "X", "email": "x@acme.example"},
                                  format="json").status_code, 403)
        self.assertEqual(rep.post(f"{self.ACCOUNTS}{self.ravi.pk}/close/", {"reason": "x"}, format="json").status_code,
                         403)
        # Nobody holds the right to delete one (403), and the address takes no delete at all, a superuser's (405).
        self.assertEqual(manager.delete(f"{self.ACCOUNTS}{self.ravi.pk}/").status_code, 403)
        root = office(User.objects.create_superuser("root"))
        self.assertEqual(root.delete(f"{self.ACCOUNTS}{self.ravi.pk}/").status_code, 405)
        self.assertTrue(PortalAccount.objects.filter(pk=self.ravi.pk).exists())

    def test_closed_the_person_is_signed_out_at_once_and_reopened_invited_again(self):
        manager, ravi = office(self.manager), self.portal(self.ravi)
        self.assertEqual(ravi.get(PORTAL + "summary/").status_code, 200)
        url = f"{self.ACCOUNTS}{self.ravi.pk}/"
        self.assertEqual(manager.post(url + "close/", {}, format="json").json()["reason"],
                         ["Say why the account is closed."])
        answer = manager.post(url + "close/", {"reason": "Left Acme"}, format="json")
        self.assertEqual((answer.status_code, answer.json()["status"]), (200, AccountStatus.CLOSED))
        self.assertEqual(ravi.get(PORTAL + "summary/").status_code, 403)
        self.ravi.user.refresh_from_db()
        self.assertFalse(self.ravi.user.is_active)
        # Their phone went with the login (second_factor: a login switched off loses its factor): reopened, they
        # set it up again.
        from apps.core.second_factor import confirmed

        self.assertIsNone(confirmed(self.ravi.user))
        self.assertEqual(manager.post(url + "close/", {"reason": "again"}, format="json").status_code, 400)
        mail.outbox.clear()
        self.assertEqual(manager.post(url + "reopen/", {}, format="json").status_code, 400)
        answer = manager.post(url + "reopen/", {"reason": "Back at Acme"}, format="json")
        self.assertEqual((answer.json()["status"], answer.json()["reopened_reason"]), ("open", "Back at Acme"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(manager.post(url + "reopen/", {"reason": "again"}, format="json").status_code, 400)
        # Its history: made, invited, closed and reopened, each by whom.
        from apps.core.history import RecordEvent

        actions = list(RecordEvent.objects.filter(object_id=self.ravi.pk, content_type__model="portalaccount")
                       .values_list("action", flat=True))
        self.assertIn("close", actions)
        self.assertIn("reopen", actions)
        self.assertEqual(actions.count("send"), 2)

    def test_the_name_changes_and_the_address_does_not(self):
        manager, url = office(self.manager), f"{self.ACCOUNTS}{self.ravi.pk}/"
        answer = manager.patch(url, {"name": "Ravi K. Kumar", "phone": "98200 11111"}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.ravi.user.refresh_from_db()
        self.assertEqual(self.ravi.user.first_name, "Ravi K. Kumar")
        refused = manager.patch(url, {"email": "ravi.k@acme.example"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("one person's mailbox", refused.content.decode())

    def test_a_lost_phone_is_reset_and_the_person_invited_to_enrol_again(self):
        manager, url = office(self.manager), f"{self.ACCOUNTS}{self.ravi.pk}/reset-second-factor/"
        self.assertEqual(manager.post(url, {}, format="json").status_code, 400)  # nothing enrolled yet
        factor_for_tests(self.ravi.user)
        mail.outbox.clear()
        self.assertEqual(manager.post(url, {}, format="json").status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        from apps.core.second_factor import confirmed

        self.assertIsNone(confirmed(self.ravi.user))

    def test_they_enrol_from_outside_the_plant_only_while_the_invitation_stands(self):
        from apps.core import second_factor

        self.assertTrue(second_factor.required(self.ravi.user))
        signed = APIClient()
        signed.force_login(self.ravi.user)
        outside = {"HTTP_X_ERP_ZONE": "public"}
        self.assertEqual(signed.get("/accounts/second-factor/", **outside).status_code, 200)
        PortalAccount.objects.filter(pk=self.ravi.pk).update(enrol_by=timezone.now() - datetime.timedelta(minutes=1))
        self.assertEqual(signed.get("/accounts/second-factor/", **outside).status_code, 403)
        # An office login with no factor still enrols only at the plant.
        clerk = APIClient()
        clerk.force_login(person("Sales Rep", "clerk"))
        self.assertEqual(clerk.get("/accounts/second-factor/", **outside).status_code, 403)


class ReviewOfThePortalTests(PortalTestCase):
    """The review of w3-portal: the papers of a cancelled order, and an account in two currencies."""

    def test_a_cancelled_order_prints_no_papers(self):
        # Acme's order of 4 x 100.00, confirmed and then cancelled: listed still, but the office sends nothing of it
        # (SalesOrder.email_to_customer), and the portal printed both its acknowledgement and a proforma to remit.
        order = self.order_for(self.customer, "4", "100")
        ravi = self.portal(self.ravi)
        listed = {row["number"]: row for row in ravi.get(PORTAL + "orders/").json()}
        self.assertEqual(listed[order.number]["papers"], ["acknowledgement", "proforma"])
        self.assertEqual(ravi.get(f"{PORTAL}orders/{order.pk}/pdf/?kind=proforma")["Content-Type"], "application/pdf")
        order.cancel()
        with self.assertRaisesMessage(ValidationError, "This order is cancelled; nothing of it is sent."):
            order.email_to_customer(to="x@example.com", proforma=True)
        listed = {row["number"]: row for row in ravi.get(PORTAL + "orders/").json()}
        self.assertEqual((listed[order.number]["status"], listed[order.number]["papers"]), ("cancelled", []))
        for suffix in ("", "?kind=proforma"):
            refused = ravi.get(f"{PORTAL}orders/{order.pk}/pdf/{suffix}")
            self.assertEqual(refused.status_code, 400, suffix)
            self.assertEqual(refused.json(), {"kind": ["This order is cancelled; nothing of it is sent."]})

    def test_an_account_in_two_currencies_reads_one_at_a_time(self):
        # Acme billed in USD (the fixture's 1,000.00 less 400.00 received), and once in EUR: 2 x 50.00 at 1.10.
        from apps.core.models import Currency, ExchangeRate

        eur = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=eur, rate=Decimal("1.10"), valid_from=datetime.date(2026, 1, 1))
        order = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=eur)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("2"),
                                      unit_price=Decimal("50"), revenue_account=self.revenue)
        order.confirm()
        self.ship(order, "2")
        invoice = self.bill(order, on=MARCH)
        self.assertEqual((invoice.total(), invoice.currency.code), (Decimal("100.00"), "EUR"))
        ravi = self.portal(self.ravi)
        summary = ravi.get(PORTAL + "summary/")
        self.assertEqual(summary.status_code, 200, summary.content)
        overdue = {row["currency"]: row["amount"] for row in summary.json()["overdue"]}
        self.assertEqual(set(overdue), {"EUR", "USD"})
        self.assertEqual((overdue["USD"], overdue["EUR"]), ("600.00", "100.00"))
        statement = ravi.get(PORTAL + "statement/")
        self.assertEqual(statement.status_code, 200, statement.content)
        self.assertEqual(sorted(statement.json()["currencies"]), ["EUR", "USD"])
        euros = ravi.get(PORTAL + "statement/?currency=eur").json()
        self.assertEqual((euros["currency"], euros["closing_balance"]), ("EUR", "100.00"))
        dollars = ravi.get(PORTAL + "statement/?currency=USD").json()
        self.assertEqual((dollars["currency"], dollars["closing_balance"]), ("USD", "600.00"))
        self.assertEqual(ravi.get(PORTAL + "statement/pdf/?currency=EUR")["Content-Type"], "application/pdf")
        refused = ravi.get(PORTAL + "statement/?currency=GBP")
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json(), {"currency": ["Your account has nothing in GBP; it is in USD, EUR."]})


class TheOrderListReadsTheCustomerOnceTests(PortalTestCase):
    def test_more_orders_read_the_party_no_more_often(self):
        # O938: get_papers asks refused_paper of every order listed, which reads its customer; the queryset did not
        # select it, so each order on the list read the party again.
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        ravi = self.portal(self.ravi)

        def party_reads():
            with CaptureQueriesContext(connection) as asked:
                self.assertEqual(ravi.get(PORTAL + "orders/").status_code, 200)
            return sum(1 for query in asked.captured_queries if 'FROM "core_party"' in query["sql"])

        two = party_reads()
        self.order_for(self.customer, "1", "10")
        self.order_for(self.customer, "1", "10")
        self.assertEqual(party_reads(), two)


class ThePortalRefusesPapersAsTheOfficeDoesTests(PortalTestCase):
    """
    O935: the portal's refused_paper was a copy of SalesOrder.email_to_customer's checks, worded and ordered its
    own way (mistake 5). Each paper of each state answers the office's own refusal, word for word.
    """

    def office_refuses(self, order, kind):
        try:
            order.email_to_customer(to="buyer@acme.example", proforma=kind == "proforma")
        except ValidationError as refusal:
            return " ".join(refusal.messages)
        return ""

    def test_each_state_is_refused_in_the_offices_words(self):
        from .api import refused_paper

        empty = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=self.usd)
        empty_cancelled = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=self.usd)
        empty_cancelled.cancel()
        draft = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=self.usd)
        SalesOrderLine.objects.create(order=draft, item=self.item, uom=self.uom, quantity=Decimal("4"),
                                      unit_price=Decimal("100"), revenue_account=self.revenue)
        cancelled = self.order_for(self.customer, "4", "100")
        cancelled.cancel()
        expected = {
            (empty, "acknowledgement"): "The order has no lines yet; there is nothing to send.",
            (empty_cancelled, "proforma"): "The order has no lines yet; there is nothing to send.",
            (draft, "acknowledgement"): "An order is acknowledged once it is confirmed. Send a proforma before that.",
            (cancelled, "proforma"): "This order is cancelled; nothing of it is sent.",
        }
        for (order, kind), words in expected.items():
            with self.subTest(order=order.pk, kind=kind):
                self.assertEqual(self.office_refuses(order, kind), words)
                self.assertEqual(refused_paper(order, kind), words)
        # A draft's proforma goes, from either place.
        self.assertEqual(refused_paper(draft, "proforma"), "")
