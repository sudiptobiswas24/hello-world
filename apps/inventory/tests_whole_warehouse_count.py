"""
O732: a whole-warehouse count sheet, the list of what nobody counted before it posts, and an optional freeze of
the warehouse while it is counted.

Numbers: /home/user/work/calc_w1-inv/o732_count.py.
"""

from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, JournalLine
from apps.core.models import Company, Currency, UnitOfMeasure

from .models import (AdjustmentReason, Item, MovementType, StockCount, StockCountLine, StockMovement, Warehouse)

D = Decimal


class WholeWarehouseTestCase(TestCase):
    def setUp(self):
        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)
        acc = lambda code, name, kind: Account.objects.create(code=code, name=name, account_type=kind)  # noqa: E731
        self.inventory = acc("1200", "Stores", AccountType.ASSET)
        self.shrinkage = acc("6200", "Stock shrinkage", AccountType.EXPENSE)
        Company.objects.create(name="Plant", base_currency=inr, default_inventory_account=self.inventory,
                               default_cogs_account=acc("5000", "Cost of sales", AccountType.EXPENSE))
        self.reason = AdjustmentReason.objects.create(code="COUNT", name="Count", account=self.shrinkage)
        unit = UnitOfMeasure.objects.create(code="ea", name="Each")
        self.oil = Item.objects.create(sku="OIL", name="Loom oil", uom=unit)
        self.thread = Item.objects.create(sku="THREAD", name="Sewing thread", uom=unit)
        self.belt = Item.objects.create(sku="BELT", name="Drive belt", uom=unit)
        self.store = Warehouse.objects.create(code="ST", name="General store")
        self.other = Warehouse.objects.create(code="FG", name="Finished goods")
        for item, quantity, cost in ((self.oil, "10", "101"), (self.oil, "20", "102.50"),
                                     (self.thread, "50", "40"), (self.belt, "4", "250")):
            self.receive(item, quantity, cost)

    def receive(self, item, quantity, cost, warehouse=None):
        return StockMovement.objects.create(item=item, warehouse=warehouse or self.store,
                                            movement_type=MovementType.RECEIPT, uom=item.uom, quantity=D(quantity),
                                            unit_cost=D(cost), value=D(quantity) * D(cost),
                                            occurred_at=timezone.now())

    def sheet(self, whole=True):
        count = StockCount.objects.create(count_date=timezone.localdate(), warehouse=self.store, reason=self.reason,
                                          whole_warehouse=whole)
        count.add(self.oil, "28")
        count.add(self.thread, "50")
        return count


class WhatNobodyCountedIsListedAndNotLeftOnTheBooks(WholeWarehouseTestCase):
    def test_uncounted_refused_then_posted_as_found_nil(self):
        count = self.sheet()
        self.assertEqual([row["item"] for row in count.uncounted()], [self.belt.pk])
        with self.assertRaisesMessage(ValidationError, "1 place the books hold stock in ST - General store is not "
                                                       "on this sheet (BELT - Drive belt). Count it"):
            count.post()
        self.assertFalse(StockCount.objects.get(pk=count.pk).posted)
        adjustment = StockCount.objects.get(pk=count.pk).post(uncounted_as_nil=True)
        self.assertEqual(sorted((line.item.sku, line.quantity, line.value()) for line in adjustment.lines.all()),
                         [("BELT", D("-4.0000"), D("-1000.00")), ("OIL", D("-2.0000"), D("-204.00"))])
        self.assertEqual(sum((line.debit - line.credit for line in JournalLine.objects.filter(
            account=self.shrinkage)), D("0")), D("1204.00"))
        self.assertEqual(self.belt.on_hand_at(self.store), D("0"))

    def test_a_partial_sheet_lists_but_does_not_refuse(self):
        count = self.sheet(whole=False)
        self.assertEqual(len(count.uncounted()), 1)
        adjustment = count.post()
        self.assertEqual([line.item.sku for line in adjustment.lines.all()], ["OIL"])
        self.assertEqual(self.belt.on_hand_at(self.store), D("4"))


class AFrozenWarehouseMovesNothingButItsCount(WholeWarehouseTestCase):
    def test_freeze_post_and_release(self):
        count = self.sheet()
        count.freeze()
        with self.assertRaisesMessage(ValidationError, "General store is frozen for"):
            self.receive(self.oil, "1", "100")
        self.receive(self.oil, "1", "100", warehouse=self.other)  # another warehouse moves
        with self.assertRaisesMessage(ValidationError, "already frozen"):
            StockCount.objects.create(count_date=timezone.localdate(), warehouse=self.store,
                                      reason=self.reason).freeze()
        moved = StockCount.objects.get(pk=count.pk)
        moved.warehouse = self.other
        with self.assertRaisesMessage(ValidationError, "release the freeze"):
            moved.save()
        StockCount.objects.get(pk=count.pk).post(uncounted_as_nil=True)  # its own differences move
        self.receive(self.oil, "1", "100")  # posted, it holds nothing

    def test_release_is_the_reverse_and_deleting_the_draft_ends_it(self):
        count = self.sheet()
        count.freeze()
        StockCount.objects.get(pk=count.pk).release()
        self.receive(self.oil, "1", "100")
        count = StockCount.objects.get(pk=count.pk)
        count.freeze()
        StockCountLine.objects.filter(count=count).delete()
        StockCount.objects.get(pk=count.pk).delete()
        self.receive(self.oil, "1", "100")


class TheSheetThroughTheApi(WholeWarehouseTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def login(self, name, role):
        user = User.objects.create_user(name)
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_counter_counts_blind_and_the_head_freezes_and_posts(self):
        counter, head = self.login("counter", "Warehouse Staff"), self.login("head", "Stores Manager")
        made = counter.post("/api/inventory/stock-counts/", {
            "count_date": str(timezone.localdate()), "warehouse": self.store.pk, "reason": self.reason.pk,
            "whole_warehouse": True}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        url = f"/api/inventory/stock-counts/{made.json()['id']}/"
        self.assertEqual(counter.post(url + "freeze/").status_code, 403)
        self.assertEqual(head.post(url + "freeze/").json()["frozen_at"] is not None, True)
        blind = counter.get(url + "sheet/").json()
        self.assertEqual([(row["item_label"], row["counted"]) for row in blind],
                         [("BELT · Drive belt", False), ("OIL · Loom oil", False), ("THREAD · Sewing thread", False)])
        self.assertNotIn("quantity", blind[0])
        self.assertEqual(counter.post(url + "add/", {"item": self.oil.pk, "counted_quantity": "28"},
                                      format="json").status_code, 200)
        self.assertEqual([row["item_label"] for row in head.get(url + "sheet/", {"uncounted": "true"}).json()],
                         ["BELT · Drive belt", "THREAD · Sewing thread"])
        self.assertEqual(head.get(url + "sheet/").json()[0]["quantity"], "4.0000")
        refused = head.post(url + "post/", {}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("2 places", str(refused.json()))
        posted = head.post(url + "post/", {"uncounted_as_nil": True}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(self.thread.on_hand_at(self.store), D("0"))
        self.assertEqual(self.oil.on_hand_at(self.store), D("28"))
