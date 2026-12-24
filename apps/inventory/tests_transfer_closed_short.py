"""
O731: a transfer received short can be closed short, the rest written off the transit warehouse at
cost_of_removing under an adjustment reason; reopened, the write-off is voided and the rest can still arrive.
Driven through the API as the Stores Manager and Warehouse Staff. Numbers in /home/user/work/calc_w1-inv/o731_short.py.
"""

from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, JournalLine

from .adjustments import AdjustmentReason, StockAdjustment
from .tests_transfers import TransferTestCase

D = Decimal


class ATransferReceivedShortIsClosedShort(TransferTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.scrap = Account.objects.create(code="6400", name="Transit losses", account_type=AccountType.EXPENSE)
        self.reason = AdjustmentReason.objects.create(code="TRANSIT", name="Lost in transit", account=self.scrap,
                                                      direction="decrease")
        self.stock("10", "95")
        self.stock("10", "105.40")
        self.stores = self.client_as("Stores Manager")
        self.staff = self.client_as("Warehouse Staff")

    def client_as(self, role):
        user = User.objects.create_user("api_" + role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        client.user = user
        return client

    def ok(self, response, status=200):
        self.assertEqual(response.status_code, status, getattr(response, "data", response))
        return response.data

    def shelf(self, warehouse):
        quantity, value = self.item.valuation_at(warehouse)
        return quantity, value.quantize(D("0.01"))

    def balance(self, account):
        return sum((row.debit - row.credit for row in JournalLine.objects.filter(account=account, entry__posted=True)),
                   D("0"))

    def test_short_closed_with_the_loss_posted_and_reopened(self):
        move = self.transfer("12", transit=True)
        url = f"/api/inventory/stock-transfers/{move.pk}/"
        self.ok(self.staff.post(url + "dispatch/"))
        line = move.lines.get()
        self.ok(self.staff.post(url + "receive/", {"quantities": {str(line.pk): "9"}}, format="json"))
        self.assertEqual(self.shelf(self.transit), (D("3"), D("300.60")))
        self.assertEqual(self.shelf(self.south), (D("9"), D("901.80")))

        body = {"reason": self.reason.pk, "note": "three cartons fell off at the toll plaza"}
        self.assertEqual(self.staff.post(url + "close-short/", body, format="json").status_code, 403,
                         "a write-off is the store's head's")
        refused = self.stores.post(url + "close-short/", {"reason": self.reason.pk}, format="json")
        self.assertIn("Say what happened", str(refused.data))
        closed = self.ok(self.stores.post(url + "close-short/", body, format="json"))
        self.assertEqual((closed["status"], closed["lines"][0]["outstanding"]), ("closed_short", D("0")))
        loss = StockAdjustment.objects.get(number=closed["short_closes"][0]["adjustment_number"])
        self.assertEqual(loss.total_value(), D("-300.60"))
        self.assertEqual(self.shelf(self.transit), (D("0"), D("0.00")))
        self.assertEqual((self.balance(self.scrap), self.balance(self.inventory)), (D("300.60"), D("-300.60")))
        self.assertEqual(self.company_value(), D("1703.40"), "2,004.00 less the 300.60 lost")
        self.assertEqual(self.staff.post(url + "receive/").status_code, 400, "closed: nothing more arrives")
        refused = self.stores.post(url + "cancel/", {"memo": "lorry turned back"}, format="json")
        self.assertIn("reopen it before cancelling", str(refused.data))
        refused = self.stores.post(url + "close-short/", body, format="json")
        self.assertEqual(refused.status_code, 400, "closed once")
        from django.core.exceptions import ValidationError
        with self.assertRaisesMessage(ValidationError, "undo it there"):
            loss.void()

        # The reverse: the cartons turned up.
        self.assertEqual(self.staff.post(url + "reopen-short/", {"reason": "found"}, format="json").status_code, 403)
        reopened = self.ok(self.stores.post(url + "reopen-short/", {"reason": "the transporter found them"},
                                            format="json"))
        self.assertEqual((reopened["status"], reopened["lines"][0]["outstanding"]), ("in_transit", D("3")))
        self.assertEqual(self.shelf(self.transit), (D("3"), D("300.60")))
        self.assertEqual((self.balance(self.scrap), self.balance(self.inventory)), (D("0"), D("0")))
        done = self.ok(self.staff.post(url + "receive/"))
        self.assertEqual(done["status"], "received")
        self.assertEqual(self.shelf(self.south), (D("12"), D("1202.40")))
        self.assertEqual(self.company_value(), D("2004.00"))

    def test_what_closing_short_refuses(self):
        direct = self.transfer("5")
        direct.post()
        url = f"/api/inventory/stock-transfers/{direct.pk}/close-short/"
        body = {"reason": self.reason.pk, "note": "lost"}
        self.assertIn("only a transfer in transit", str(self.stores.post(url, body, format="json").data))
        on = AdjustmentReason.objects.create(code="FOUND", name="Found", account=self.scrap, direction="increase")
        move = self.transfer("4", transit=True, to=self.north, source=self.south)
        self.stock("4", "10", warehouse=self.south)
        move.dispatch()
        url = f"/api/inventory/stock-transfers/{move.pk}/close-short/"
        refused = self.stores.post(url, {"reason": on.pk, "note": "lost"}, format="json")
        self.assertIn("writes the shortage off", str(refused.data))
        move.receive()
        self.assertIn("only a transfer in transit", str(self.stores.post(url, body, format="json").data))


class AShortCloseAboveTheLimitWaitsForApproval(ATransferReceivedShortIsClosedShort):
    """
    The review of O731: a write-off a transfer raised skipped the company's approval limit (g105), because every
    adjustment a document raised was taken as following its source. A loss has no source that approved it.
    Numbers in /home/user/work/calc_w1-inv-fix/review_findings.py: 3 short at an average of 100.20 = 300.60.
    """

    # The parent's tests run once, under it.
    test_short_closed_with_the_loss_posted_and_reopened = None
    test_what_closing_short_refuses = None

    def test_closing_short_above_the_limit_waits_for_the_controller(self):
        from apps.core.models import Company

        Company.objects.update(stock_adjustment_approval_above=D("100"))
        controller = self.client_as("Controller")
        move = self.transfer("12", transit=True)
        url = f"/api/inventory/stock-transfers/{move.pk}/"
        self.ok(self.staff.post(url + "dispatch/"))
        line = move.lines.get()
        self.ok(self.staff.post(url + "receive/", {"quantities": {str(line.pk): "9"}}, format="json"))
        body = {"reason": self.reason.pk, "note": "three cartons fell off at the toll plaza"}

        waiting = self.ok(self.stores.post(url + "close-short/", body, format="json"), 202)
        self.assertEqual((waiting["status"], waiting["lines"][0]["outstanding"]), ("in_transit", D("3")))
        draft = StockAdjustment.objects.get(pk=waiting["write_off_waiting"])
        self.assertEqual((draft.posted, draft.worth_now()), (False, D("300.60")))
        self.assertEqual(self.shelf(self.transit), (D("3"), D("300.60")), "nothing written off yet")
        self.assertEqual(self.balance(self.scrap), D("0"))
        # Not posted round the transfer, and not approved by whoever asked.
        self.assertIn("it posts there", str(self.stores.post(f"/api/inventory/stock-adjustments/{draft.pk}/post/").data))
        self.assertEqual(self.ok(self.stores.post(url + "close-short/", body, format="json"), 202)["write_off_waiting"],
                         draft.pk, "asked again unapproved, the same draft waits")

        self.ok(controller.post(f"/api/inventory/stock-adjustments/{draft.pk}/approve/"))
        closed = self.ok(self.stores.post(url + "close-short/", body, format="json"))
        self.assertEqual((closed["status"], closed["write_off_waiting"]), ("closed_short", None))
        draft.refresh_from_db()
        self.assertTrue(draft.posted)
        self.assertEqual(closed["short_closes"][0]["adjustment_number"], draft.number)
        self.assertEqual((self.balance(self.scrap), self.balance(self.inventory)), (D("300.60"), D("-300.60")))
        self.assertEqual(self.shelf(self.transit), (D("0"), D("0.00")))

        # The reverse: reopened, the approved write-off is voided.
        self.ok(self.stores.post(url + "reopen-short/", {"reason": "found at the depot"}, format="json"))
        self.assertEqual(self.balance(self.scrap), D("0.00"))

    def test_a_waiting_close_is_withdrawn_by_what_arrives_and_by_deleting_it(self):
        from apps.core.models import Company

        Company.objects.update(stock_adjustment_approval_above=D("100"))
        controller = self.client_as("Controller")
        move = self.transfer("12", transit=True)
        url = f"/api/inventory/stock-transfers/{move.pk}/"
        self.ok(self.staff.post(url + "dispatch/"))
        line = move.lines.get()
        self.ok(self.staff.post(url + "receive/", {"quantities": {str(line.pk): "9"}}, format="json"))
        body = {"reason": self.reason.pk, "note": "lost"}
        draft = self.ok(self.stores.post(url + "close-short/", body, format="json"), 202)["write_off_waiting"]
        self.ok(controller.post(f"/api/inventory/stock-adjustments/{draft}/approve/"))
        # One more arrives: the approval was for three, so the request is gone and two need approving afresh.
        after = self.ok(self.staff.post(url + "receive/", {"quantities": {str(line.pk): "1"}}, format="json"))
        self.assertIsNone(after["write_off_waiting"])
        self.assertFalse(StockAdjustment.objects.filter(pk=draft).exists())
        again = self.ok(self.stores.post(url + "close-short/", body, format="json"), 202)["write_off_waiting"]
        self.assertEqual(StockAdjustment.objects.get(pk=again).worth_now(), D("200.40"))
        # Deleted, the request is withdrawn; the transfer is in transit as it was.
        self.assertEqual(self.stores.delete(f"/api/inventory/stock-adjustments/{again}/").status_code, 204)
        self.assertIsNone(self.ok(self.stores.get(url))["write_off_waiting"])

    def test_within_the_limit_it_closes_at_once(self):
        from apps.core.models import Company

        Company.objects.update(stock_adjustment_approval_above=D("400"))
        move = self.transfer("12", transit=True)
        url = f"/api/inventory/stock-transfers/{move.pk}/"
        self.ok(self.staff.post(url + "dispatch/"))
        line = move.lines.get()
        self.ok(self.staff.post(url + "receive/", {"quantities": {str(line.pk): "9"}}, format="json"))
        closed = self.ok(self.stores.post(url + "close-short/", {"reason": self.reason.pk, "note": "lost"},
                                          format="json"))
        self.assertEqual(closed["status"], "closed_short")
