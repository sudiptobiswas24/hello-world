"""
ABC by consumption value and XYZ by monthly variation (depth), and the cycle count it drives: what is due, a sheet
raised for it that posts only once each item is counted, and each step's reverse. Driven through the API as the
Stores Manager and Warehouse Staff. Numbers worked in /home/user/work/calc_w1-inv/abc_xyz.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType
from apps.core.models import Company, UnitOfMeasure
from apps.purchasing import tests_consignment, tests_lifecycle

from .adjustments import AdjustmentReason, StockCount
from .classification import ClassificationRun, consumption
from .models import Item, MovementType, StockMovement, Warehouse

D = Decimal
AT = datetime.time(10, 0)


class ClassifiedByConsumptionAndCountedByClass(TestCase):
    USED = {"PP-RAFFIA": ([100, 100, 100], "100"), "MB-WHITE": ([10, 0, 20], "500"),
            "THREAD": ([5, 5, 0], "200"), "BEARING": ([0, 0, 4], "250"), "OIL": ([0, 0, 0], "120")}

    def setUp(self):
        call_command("setup_roles", verbosity=0)
        self.inventory = Account.objects.create(code="1200", name="Stores", account_type=AccountType.ASSET)
        self.shrink = Account.objects.create(code="6400", name="Shrinkage", account_type=AccountType.EXPENSE)
        Company.objects.update(default_inventory_account=self.inventory)
        self.reason = AdjustmentReason.objects.create(code="COUNT", name="Count difference", account=self.shrink)
        kg = UnitOfMeasure.objects.create(code="kg", name="Kilogram", category="weight")
        self.store = Warehouse.objects.create(code="ST", name="General store")
        self.items = {}
        for sku, (monthly, cost) in self.USED.items():
            item = self.items[sku] = Item.objects.create(sku=sku, name=sku.title(), uom=kg)
            self.move(item, "1000", cost, datetime.date(2026, 8, 3), MovementType.RECEIPT)
            for month, quantity in zip((9, 10, 11), monthly):
                if quantity:
                    self.move(item, -quantity, cost, datetime.date(2026, month, 10), MovementType.ISSUE)
        # Moved but not consumed: a transfer and a write-off count for nothing.
        self.move(self.items["OIL"], "-5", "120", datetime.date(2026, 10, 4), MovementType.ADJUSTMENT)
        self.stores = self.client_as("Stores Manager")
        self.staff = self.client_as("Warehouse Staff")

    def move(self, item, quantity, cost, day, kind):
        quantity = D(quantity)
        moment = timezone.make_aware(datetime.datetime.combine(day, AT))
        StockMovement.objects.create(item=item, warehouse=self.store, uom=item.uom, quantity=quantity,
                                     movement_type=kind, unit_cost=D(cost), value=quantity * D(cost),
                                     occurred_at=moment)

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

    def run_it(self, client=None):
        return self.ok((client or self.stores).post("/api/inventory/classification-runs/", {
            "period_from": "2026-09-01", "period_to": "2026-11-30"}, format="json"), 201)

    def test_classes_worked_out_as_run_and_kept(self):
        self.assertEqual(self.staff.post("/api/inventory/classification-runs/", {
            "period_from": "2026-09-01", "period_to": "2026-11-30"}, format="json").status_code, 403)
        run = self.run_it()
        self.assertEqual(run["total_value"], "48000.00")
        got = {row["item_label"].split(" · ")[0]: (row["consumption_value"], row["abc"], row["variation"], row["xyz"],
                                                  row["cumulative_share"]) for row in run["rows"]}
        self.assertEqual(got, {
            "PP-RAFFIA": ("30000.00", "A", "0.0000", "X", "62.5000"),
            "MB-WHITE": ("15000.00", "A", "0.8165", "Y", "93.7500"),
            "THREAD": ("2000.00", "B", "0.7071", "Y", "97.9167"),
            "BEARING": ("1000.00", "C", "1.4142", "Z", "100.0000"),
            "OIL": ("0.00", "C", None, "Z", "100.0000"),
        })
        # The counter reads the classes, not the money (O331).
        seen = self.ok(self.staff.get(f"/api/inventory/classification-runs/{run['id']}/"))
        self.assertNotIn("consumption_value", seen["rows"][0])
        self.assertNotIn("total_value", seen)
        # Kept as run: a correction afterwards changes the next run, not this one.
        self.move(self.items["THREAD"], "-100", "200", datetime.date(2026, 11, 20), MovementType.ISSUE)
        again = self.ok(self.stores.get(f"/api/inventory/classification-runs/{run['id']}/"))
        self.assertEqual(again["total_value"], "48000.00")
        url = f"/api/inventory/classification-runs/{run['id']}/"
        self.assertEqual(self.stores.patch(url, {"a_share": "70"}, format="json").status_code, 405)
        self.assertIn(self.stores.delete(url).status_code, (403, 405))
        self.assertTrue(ClassificationRun.objects.filter(pk=run["id"]).exists())
        for body, words in (({"period_from": "2026-11-30", "period_to": "2026-09-01"}, "ends after it starts"),
                            ({"period_from": "2026-09-01", "period_to": "2099-01-31"}, "still to come"),
                            ({"period_from": "2026-09-01", "period_to": "2026-11-30", "a_share": "96"},
                             "at least A")):
            with self.subTest(words):
                refused = self.stores.post("/api/inventory/classification-runs/", body, format="json")
                self.assertEqual(refused.status_code, 400)
                self.assertIn(words, str(refused.data))

    def test_the_cycle_count_counts_what_its_class_says_is_due(self):
        due = "/api/inventory/classification-runs/due/"
        refused = self.staff.get(due, {"warehouse": self.store.pk})
        self.assertIn("No classification is in force", str(refused.data))
        first = self.run_it()
        self.assertEqual(self.staff.post(f"/api/inventory/classification-runs/{first['id']}/apply/").status_code, 403)
        self.ok(self.stores.post(f"/api/inventory/classification-runs/{first['id']}/apply/"))
        rows = self.ok(self.staff.get(due, {"warehouse": self.store.pk}))
        self.assertEqual({row["item_label"].split(" · ")[0]: row["interval_days"] for row in rows},
                         {"PP-RAFFIA": 30, "MB-WHITE": 30, "THREAD": 90, "BEARING": 90, "OIL": 90},
                         "never counted, every item is due; a Z item at half its class's interval")

        made = self.ok(self.staff.post("/api/inventory/classification-runs/start-count/", {
            "warehouse": self.store.pk, "reason": self.reason.pk, "classes": "A"}, format="json"), 201)
        self.assertEqual(made["items"], 2)
        count = StockCount.objects.get(pk=made["id"])
        sheet = self.ok(self.staff.get(f"/api/inventory/stock-counts/{count.pk}/sheet/", {"uncounted": "true"}))
        self.assertEqual(sorted(row["item_label"].split(" · ")[0] for row in sheet), ["MB-WHITE", "PP-RAFFIA"])
        self.ok(self.staff.post(f"/api/inventory/stock-counts/{count.pk}/add/",
                                {"item": self.items["PP-RAFFIA"].pk, "counted_quantity": "700"}, format="json"))
        refused = self.stores.post(f"/api/inventory/stock-counts/{count.pk}/post/", format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("not on this sheet", str(refused.data))
        self.ok(self.staff.post(f"/api/inventory/stock-counts/{count.pk}/add/",
                                {"item": self.items["MB-WHITE"].pk, "counted_quantity": "970"}, format="json"))
        self.ok(self.stores.post(f"/api/inventory/stock-counts/{count.pk}/post/", format="json"))
        rows = self.ok(self.staff.get(due, {"warehouse": self.store.pk}))
        self.assertEqual(sorted(row["item_label"].split(" · ")[0] for row in rows), ["BEARING", "OIL", "THREAD"])
        later = timezone.localdate() + datetime.timedelta(days=30)
        rows = self.ok(self.staff.get(due, {"warehouse": self.store.pk, "on": str(later)}))
        self.assertIn("PP-RAFFIA", {row["item_label"].split(" · ")[0] for row in rows}, "30 days on, A is due again")

        # A draft raised and deleted: its items are due again (worked out, never stored).
        made = self.ok(self.stores.post("/api/inventory/classification-runs/start-count/", {
            "warehouse": self.store.pk, "reason": self.reason.pk, "classes": "B"}, format="json"), 201)
        self.ok(self.stores.delete(f"/api/inventory/stock-counts/{made['id']}/"), 204)
        self.assertIn("THREAD", {row["item_label"].split(" · ")[0]
                                 for row in self.ok(self.staff.get(due, {"warehouse": self.store.pk}))})

        # Withdrawn, the run applied before it is in force again; withdrawing the last leaves none.
        second = self.run_it()
        self.ok(self.stores.post(f"/api/inventory/classification-runs/{second['id']}/apply/"))
        self.assertEqual(ClassificationRun.in_force().pk, second["id"])
        refused = self.stores.post(f"/api/inventory/classification-runs/{second['id']}/withdraw/", format="json")
        self.assertIn("Say why", str(refused.data))
        self.ok(self.stores.post(f"/api/inventory/classification-runs/{second['id']}/withdraw/",
                                 {"reason": "period chosen wrongly"}, format="json"))
        self.assertEqual(ClassificationRun.in_force().pk, first["id"])
        again = self.stores.post(f"/api/inventory/classification-runs/{second['id']}/apply/")
        self.assertIn("withdrawn", str(again.data))


class AnIssueThatNamesWhatItGivesBackIsNotUsed(ClassifiedByConsumptionAndCountedByClass):
    """
    O761: an issue that names the receipt it gives back (gives_back) is not use, whoever writes it, so 3 bearings
    given back in October do not read as used. No writer names it on an issue yet: purchasing's return to the
    vendor is read by how it notes it, driven for real in PurchasingsReturnToTheVendorIsNotUsed below. Numbers:
    /home/user/work/calc_w1g-inv/o761_consumption.py.
    """

    test_classes_worked_out_as_run_and_kept = test_the_cycle_count_counts_what_its_class_says_is_due = None

    def test_a_return_to_the_vendor_is_not_consumed(self):
        """BEARING keeps its 4 in November, 1,000.00 and 1.4142 (Z); counted, it read 7, 1,750.00 and 0.7284."""
        bearing = self.items["BEARING"]
        bought = StockMovement.objects.get(item=bearing, movement_type=MovementType.RECEIPT)
        # An issue of what the receipt brought, at the shelf's cost, that names the receipt it gives back.
        StockMovement.objects.create(
            item=bearing, warehouse=self.store, uom=bearing.uom, quantity=D("-3"), movement_type=MovementType.ISSUE,
            unit_cost=D("250"), value=D("-750"), gives_back=bought,
            occurred_at=timezone.make_aware(datetime.datetime.combine(datetime.date(2026, 10, 12), AT)))
        run = self.run_it()
        row = next(row for row in run["rows"] if row["item_label"].startswith("BEARING"))
        self.assertEqual((run["total_value"], row["consumption_quantity"], row["consumption_value"],
                          row["months_used"], row["variation"], row["xyz"]),
                         ("48000.00", "4.0000", "1000.00", 1, "1.4142", "Z"))

    def test_only_the_same_goods_moved_the_other_way_are_given_back(self):
        bearing, oil = self.items["BEARING"], self.items["OIL"]
        bought = StockMovement.objects.get(item=bearing, movement_type=MovementType.RECEIPT)
        moment = timezone.make_aware(datetime.datetime.combine(datetime.date(2026, 10, 12), AT))
        for item, quantity in ((oil, "-1"), (bearing, "1")):
            with self.assertRaisesMessage(ValidationError, "it gives back the same goods, moved the other way"):
                StockMovement.objects.create(item=item, warehouse=self.store, uom=item.uom, quantity=D(quantity),
                                             movement_type=MovementType.ADJUSTMENT, unit_cost=D("1"),
                                             value=D(quantity), gives_back=bought, occurred_at=moment)


class ConsumptionIsNetOfWhatCameBackToStores(ClassifiedByConsumptionAndCountedByClass):
    """
    O761, the 24 December drive (inv4): a store issue returned in full still counted as consumed, because a return
    to stores books a receipt and consumption read issues alone. A return nets against its own issue: only an issue
    the period counts, and in that issue's month. Numbers: /home/user/work/calc_w1f-inv/inv4.py and inv4_review.py.
    """

    test_classes_worked_out_as_run_and_kept = test_the_cycle_count_counts_what_its_class_says_is_due = None

    def setUp(self):
        super().setUp()
        from apps.accounting.analytic import CostCentre
        from apps.core.models import Party, PartyRole, PartyRoleAssignment
        from apps.hr.models import Department, Employee

        self.maint = Department.objects.create(code="MAINT", name="Maintenance",
                                               centre=CostCentre.objects.create(code="LOOM", name="Loom shed"))
        person = Party.objects.create(code="E-1", name="Ganesh")
        PartyRoleAssignment.objects.create(party=person, role=PartyRole.EMPLOYEE)
        self.ganesh = Employee.objects.create(party=person, employee_number="E-1",
                                              hire_date=datetime.date(2025, 1, 1), department=self.maint)
        self.spares = Account.objects.create(code="6310", name="Spares consumed", account_type=AccountType.EXPENSE)
        if not Company.objects.exists():
            from apps.core.models import Currency

            Company.objects.create(name="Plant", base_currency=Currency.objects.create(code="INR", name="Rupee",
                                                                                      is_base=True),
                                   default_inventory_account=self.inventory)
        self.boss = User.objects.create_superuser("boss")

    def bearings_out_and_back(self, issued_on, issued, returned_on, returned):
        """A store issue of bearings, posted, and a return of part or all of it, posted."""
        from .issues import StoreIssue, StoreIssueLine, StoreReturn, StoreReturnLine

        issue = StoreIssue.objects.create(issue_date=issued_on, warehouse=self.store, department=self.maint,
                                          expense_account=self.spares, receiver=self.ganesh)
        StoreIssueLine.objects.create(issue=issue, item=self.items["BEARING"], quantity=D(issued))
        issue.post(by=self.boss)
        back = StoreReturn.objects.create(issue=issue, return_date=returned_on)
        StoreReturnLine.objects.create(store_return=back, issue_line=issue.lines.get(), quantity=D(returned))
        back.post()

    def bearing(self, run):
        row = next(row for row in run["rows"] if row["item_label"].startswith("BEARING"))
        return (row["consumption_quantity"], row["consumption_value"], row["months_used"], row["variation"],
                row["xyz"])

    def test_a_return_to_stores_is_not_consumed(self):
        """3 bearings out on 15 November at 250, 1 back on the 20th: 6 used and 1,500.00, not 7 and 1,750.00."""
        self.bearings_out_and_back(datetime.date(2026, 11, 15), "3", datetime.date(2026, 11, 20), "1")
        run = self.run_it()
        self.assertEqual(run["total_value"], "48500.00")
        self.assertEqual(self.bearing(run), ("6.0000", "1500.00", 1, "1.4142", "Z"))

    def test_a_return_of_an_issue_before_the_period_takes_nothing_off_it(self):
        """
        Review of inv4: 10 bearings out on 20 August, before the period, and all 10 back on 5 September, in it.
        The August issue was never the period's, so its return is not either: BEARING still reads its 4 in
        November, 1,000.00 and 1.4142. Netting it read -6, a value held at 0.00, no variation, and a total of
        47,000.00, so a return could push an item down to C/Z and stretch its count interval.
        """
        self.bearings_out_and_back(datetime.date(2026, 8, 20), "10", datetime.date(2026, 9, 5), "10")
        run = self.run_it()
        self.assertEqual(run["total_value"], "48000.00")
        self.assertEqual(self.bearing(run), ("4.0000", "1000.00", 1, "1.4142", "Z"))

    def test_a_return_nets_in_its_issues_month(self):
        """
        3 bearings out on 15 September, 1 back on 20 October: September used 2, October nothing, November 4, so the
        variation is 0.8165 (Y). Netted in the month it came back, October would read -1 and the variation 1.0801
        (Z): a month cannot use less than nothing.
        """
        self.bearings_out_and_back(datetime.date(2026, 9, 15), "3", datetime.date(2026, 10, 20), "1")
        run = self.run_it()
        self.assertEqual(run["total_value"], "48500.00")
        self.assertEqual(self.bearing(run), ("6.0000", "1500.00", 2, "0.8165", "Y"))


class PurchasingsReturnToTheVendorIsNotUsed(tests_lifecycle.PurchasingLifecycleTestCase):
    """
    O761, the return-to-vendor half, review2: the goods go back through purchasing's own path (create_return, then
    GoodsReceipt.post, or _move_consignment for a consignment store), which writes an issue naming nothing it gives
    back. Consumption read it as use: of 10 bought at 5.00, 3 used and 4 sent back read 7 used, 35.00. Numbers:
    /home/user/work/calc_w1g-inv/o761_rtv_review2.py.
    """

    JANUARY = (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))

    def test_goods_sent_back_off_our_own_shelf_are_not_used(self):
        receipt = self.receive(self.make_order("10", "5"), "10")
        line = receipt.lines.get()
        # What did leave as use, at the shelf's 5.00: a delivery as sales writes one.
        StockMovement.objects.create(
            item=self.item, warehouse=self.warehouse, uom=self.uom, quantity=D("-3"), movement_type=MovementType.ISSUE,
            unit_cost=D("5"), value=D("-15.00"), reference="DN-1", occurred_at=timezone.now(),
            booked_on=datetime.date(2026, 1, 20), notes="Delivery for SO-1 (DN-1)")
        receipt.create_return(quantities={line: D("4")}, on_date=datetime.date(2026, 1, 25))
        sent = StockMovement.objects.get(movement_type=MovementType.ISSUE, notes__startswith="Return for")
        self.assertEqual((sent.quantity, sent.value, sent.booked_on),
                         (D("-4"), D("-20.00"), datetime.date(2026, 1, 25)))
        self.assertEqual(consumption(*self.JANUARY), {self.item.pk: (D("3"), D("15.00"), [D("3")])})


class ConsignmentSentBackToItsVendorIsNotUsed(tests_consignment.ConsignmentTestCase):
    """The same for a consignment store: 30 of 100 sent back read 30 used, at no value (O761, review2)."""

    def test_consignment_sent_back_is_not_used(self):
        _, receipt = self.deliver("100")
        receipt.create_return(quantities={receipt.lines.get(): D("30")}, on_date=datetime.date(2026, 1, 25))
        sent = StockMovement.objects.get(movement_type=MovementType.ISSUE)
        self.assertEqual((sent.quantity, sent.value, sent.warehouse), (D("-30"), D("0"), self.store))
        self.assertEqual(self.item.on_hand_at(self.store), D("70"))
        self.assertEqual(consumption(datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)), {})
