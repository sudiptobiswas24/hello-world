"""
A stock adjustment or count past the company's limit is approved by somebody other than whoever wrote it before it
posts (g105). The Stores Manager posted any write-off alone, of any value: the review panel's supply chain seat
named it pilferage's open door.

Figures (calc_g97/g105/scenarios.py): 100 W held at 5.00 each; the limit 200.00.
  write off 40: 200.00, not asked (at the limit)      write off 41: 205.00, asked
  found 50 at 5: 250.00, asked                          off 20 W, found 21 G at 5: 205.00 gross (5.00 net), asked
  count 100 -> 50: 250.00, asked                        count 100 -> 70: 150.00, not asked
  100 more W at 7 after an approval of 41 off: 41 off now worth 246.00, still approved
Refusals first.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.core.approvals import PolicyRefusal
from apps.imports.tests import GO_LIVE, ImportTestCase
from apps.core.models import Company

from .adjustments import StockAdjustment, StockAdjustmentLine, StockCount
from .models import Item, Warehouse, set_standard_cost
from .tests_adjustments import AdjustmentTestCase


class ApprovalTestCase(AdjustmentTestCase):
    def setUp(self):
        super().setUp()
        Company.objects.update(stock_adjustment_approval_above=Decimal("200.00"))
        self.stock("100", "5")
        self.clerk = User.objects.create_user("clerk")
        self.controller = User.objects.create_user("controller")
        self.controller.user_permissions.add(Permission.objects.get(codename="approve_stockadjustment"))
        self.controller = User.objects.get(pk=self.controller.pk)

    def draft(self, *lines, reason=None):
        """Written by the clerk: each line (quantity, item, cost)."""
        adjustment = StockAdjustment.objects.create(adjustment_date=datetime.date(2026, 3, 1),
                                                    warehouse=self.warehouse, reason=reason or self.recount,
                                                    created_by=self.clerk)
        for quantity, item, cost in lines:
            StockAdjustmentLine.objects.create(adjustment=adjustment, item=item or self.item, quantity=Decimal(quantity),
                                               unit_cost=None if cost is None else Decimal(cost), created_by=self.clerk)
        return StockAdjustment.objects.get(pk=adjustment.pk)

    def refused(self, document):
        with self.assertRaises(PolicyRefusal) as refusal:
            document.post()
        document.refresh_from_db()
        self.assertFalse(document.posted)
        self.assertEqual(document.number, "")
        return refusal.exception


class PastTheLimitItWaits(ApprovalTestCase):
    def test_a_write_off_past_the_limit_does_not_post_unapproved_and_says_its_worth_to_who_may_read_it(self):
        refusal = self.refused(self.draft(("-41", None, None)))
        self.assertIn("It moves stock worth 205.00 at cost, more than the 200.00 one person posts alone.",
                      refusal.in_full)
        # Read by anyone, the refusal carries no figure.
        self.assertNotIn("205.00", str(refusal))
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("100"))

    def test_at_the_limit_it_posts_alone(self):
        adjustment = self.draft(("-40", None, None))
        adjustment.post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("60"))

    def test_stock_found_counts_as_stock_taken(self):
        self.refused(self.draft(("50", None, "5")))

    def test_both_ways_are_added_not_netted(self):
        other = Item.objects.create(sku="G", name="Gadget", uom=self.each)
        self.stock("10", "5", item=other)
        self.refused(self.draft(("-20", None, None), ("21", other, "5")))

    def test_without_a_limit_nothing_is_asked(self):
        Company.objects.update(stock_adjustment_approval_above=None)
        self.draft(("-100", None, None)).post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("0"))


class WhoApproves(ApprovalTestCase):
    def test_whoever_wrote_it_does_not_approve_it_even_holding_the_right(self):
        self.clerk.user_permissions.add(Permission.objects.get(codename="approve_stockadjustment"))
        clerk = User.objects.get(pk=self.clerk.pk)
        adjustment = self.draft(("-41", None, None))
        with self.assertRaisesMessage(ValidationError, "clerk raised or changed"):
            adjustment.approve(by=clerk)
        adjustment.refresh_from_db()
        self.assertIsNone(adjustment.approved_at)

    def test_whoever_changed_a_line_does_not_approve_it(self):
        adjustment = self.draft(("-41", None, None))
        StockAdjustmentLine.objects.filter(adjustment=adjustment).update(updated_by=self.controller)
        with self.assertRaisesMessage(ValidationError, "controller raised or changed"):
            adjustment.approve(by=self.controller)

    def test_one_without_the_right_does_not_approve_it(self):
        adjustment = self.draft(("-41", None, None))
        with self.assertRaisesMessage(ValidationError, "is for someone who may"):
            adjustment.approve(by=User.objects.create_user("passer-by"))

    def test_under_the_limit_there_is_nothing_to_approve(self):
        with self.assertRaisesMessage(ValidationError, "needs no approval"):
            self.draft(("-40", None, None)).approve(by=self.controller)

    def test_approved_by_another_it_posts(self):
        adjustment = self.draft(("-41", None, None))
        adjustment.approve(by=self.controller)
        adjustment.post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("59"))
        self.assertEqual(self.balance(self.shrinkage), Decimal("205.00"))

    def test_a_cost_moving_under_an_approval_does_not_take_it_away(self):
        adjustment = self.draft(("-41", None, None))
        adjustment.approve(by=self.controller)
        self.stock("100", "7")
        adjustment.post()
        self.assertEqual(self.balance(self.shrinkage), Decimal("246.00"))


class AChangeTakesTheApprovalAway(ApprovalTestCase):
    def approved(self, *lines):
        adjustment = self.draft(*(lines or [("-41", None, None)]))
        adjustment.approve(by=self.controller)
        return adjustment

    def test_a_line_changed(self):
        adjustment = self.approved()
        line = adjustment.lines.get()
        line.quantity = Decimal("-60")
        line.save()
        self.refused(adjustment)

    def test_a_line_added(self):
        adjustment = self.approved()
        StockAdjustmentLine.objects.create(adjustment=adjustment, item=self.item, quantity=Decimal("-1"))
        self.refused(adjustment)

    def test_a_line_removed(self):
        adjustment = self.approved(("-41", None, None), ("-1", None, None))
        adjustment.lines.order_by("pk").last().delete()
        self.refused(adjustment)

    def test_a_line_moved_in_from_another_adjustment_takes_both_away(self):
        first, second = self.approved(), self.approved()
        line = second.lines.get()
        line.adjustment = first
        line.save()
        for document in (first, second):
            document.refresh_from_db()
            self.assertIsNone(document.approved_at)

    def test_the_warehouse_or_the_reason_changed(self):
        for change in ({"warehouse": Warehouse.objects.create(code="W2", name="Second")}, {"reason": self.shrink}):
            with self.subTest(change=list(change)):
                adjustment = self.approved()
                for name, value in change.items():
                    setattr(adjustment, name, value)
                adjustment.save()
                adjustment.refresh_from_db()
                self.assertIsNone(adjustment.approved_at)

    def test_its_memo_changed_keeps_it(self):
        adjustment = self.approved()
        adjustment.memo = "Rats in the godown"
        adjustment.save()
        adjustment.post()
        self.assertTrue(adjustment.posted)


class ACountSheet(ApprovalTestCase):
    def sheet(self, counted):
        count = StockCount.objects.create(count_date=datetime.date(2026, 3, 1), warehouse=self.warehouse,
                                          reason=self.recount, created_by=self.clerk)
        count.add(self.item, counted)
        return StockCount.objects.get(pk=count.pk)

    def test_a_count_past_the_limit_waits_and_raises_nothing(self):
        count = self.sheet("50")
        with self.assertRaises(PolicyRefusal) as refusal:
            count.post()
        self.assertIn("worth 250.00", refusal.exception.in_full)
        count.refresh_from_db()
        self.assertFalse(count.posted)
        self.assertFalse(StockAdjustment.objects.filter(count=count).exists())

    def test_under_the_limit_it_posts_alone(self):
        self.sheet("70").post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("70"))

    def test_the_sheet_approved_its_adjustment_posts_unasked(self):
        count = self.sheet("50")
        count.approve(by=self.controller)
        adjustment = count.post()
        self.assertTrue(adjustment.posted)
        self.assertIsNone(adjustment.approved_at)
        self.assertEqual(self.balance(self.shrinkage), Decimal("250.00"))

    def test_a_count_changed_after_approval_asks_again(self):
        count = self.sheet("50")
        count.approve(by=self.controller)
        line = count.lines.get()
        line.counted_quantity = Decimal("10")
        line.save()
        with self.assertRaises(PolicyRefusal):
            count.post()

    def test_a_count_line_removed_after_approval_asks_again(self):
        count = self.sheet("50")
        count.approve(by=self.controller)
        count.lines.get().delete()
        count.refresh_from_db()
        self.assertIsNone(count.approved_at)


class WhatFollowsItsSource(ApprovalTestCase):
    def test_a_job_raised_adjustment_is_its_documents_to_decide(self):
        adjustment = self.draft(("-100", None, None))
        StockAdjustment.objects.filter(pk=adjustment.pk).update(raised_by="spare issue")
        adjustment.refresh_from_db()
        # Raised by a document, it posts only through it (the review of O731), as it voids only through it.
        with self.assertRaisesMessage(ValidationError, "it posts there"):
            adjustment.post()
        adjustment.post(through="spare issue")
        self.assertTrue(adjustment.posted)

    def test_a_loss_a_document_raised_is_asked_the_limit(self):
        # A transfer closed short or a pass lost: no document of its own approved the loss (the review of O730/1).
        adjustment = self.draft(("-100", None, None))
        StockAdjustment.objects.filter(pk=adjustment.pk).update(raised_by="stock transfer")
        adjustment.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "needs approval"):
            adjustment.post(through="stock transfer")

    def test_opening_stock_brought_in_at_cut_over(self):
        adjustment = self.draft(("50", None, "5"))
        adjustment.post(opening_stock=True)
        self.assertTrue(adjustment.posted)

    def test_a_change_of_standard_revalues_unasked(self):
        standard = Item.objects.create(sku="S", name="Standard sack", uom=self.each, costing_method="standard",
                                       standard_cost=Decimal("5"))
        self.stock("100", "5", item=standard)
        raised = set_standard_cost(standard, Decimal("9"), reason=self.recount, on_date=datetime.date(2026, 3, 1))
        self.assertEqual([adjustment.posted for adjustment in raised], [True])


class OverTheApi(ApprovalTestCase):
    """As the people who do it: the Stores Manager writes and posts, the Controller approves."""

    def setUp(self):
        super().setUp()
        self.fixture = self
        call_command("setup_roles", verbosity=0)
        self.stores = self.login("Stores Manager")
        self.controller = self.login("Controller")

    def login(self, role):
        user = User.objects.create_user(role.replace(" ", "_").lower() + "_api")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_written_and_posted_by_stores_approved_by_the_controller(self):
        made = self.stores.post("/api/inventory/stock-adjustments/", {
            "adjustment_date": "2026-03-01", "warehouse": self.fixture.warehouse.pk, "reason": self.fixture.recount.pk,
        }, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        url = f"/api/inventory/stock-adjustments/{made.data['id']}/"
        line = self.stores.post("/api/inventory/stock-adjustment-lines/", {
            "adjustment": made.data["id"], "item": self.fixture.item.pk, "quantity": "-41"}, format="json")
        self.assertEqual(line.status_code, 201, line.content)

        read = self.stores.get(url)
        self.assertEqual(read.data["approval"]["status"], "pending")
        self.assertIn("worth 205.00", read.data["approval"]["reasons"][0])
        listed = self.stores.get("/api/inventory/stock-adjustments/")
        self.assertIsNone(listed.data[0]["approval"] if isinstance(listed.data, list) else
                          listed.data["results"][0]["approval"])

        refused = self.stores.post(f"{url}post/", {}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("worth 205.00", refused.content.decode())
        self.assertEqual(self.stores.post(f"{url}approve/", {}, format="json").status_code, 403)

        approved = self.controller.post(f"{url}approve/", {"note": "Rats, seen"}, format="json")
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(approved.data["approved_by_name"], "controller_api")
        self.assertEqual(approved.data["approval"]["status"], "approved")
        posted = self.stores.post(f"{url}post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertTrue(posted.data["posted"])

    def test_one_who_does_not_read_stock_value_is_told_no_figure(self):
        adjustment = self.draft(("-41", None, None))
        reader = User.objects.create_user("reader")
        reader.user_permissions.add(*Permission.objects.filter(
            codename__in=["view_stockadjustment", "view_stockadjustmentline"]))
        client = APIClient()
        client.force_authenticate(User.objects.get(pk=reader.pk))
        read = client.get(f"/api/inventory/stock-adjustments/{adjustment.pk}/")
        self.assertEqual(read.status_code, 200, read.content)
        self.assertEqual(read.data["approval"]["reasons"], ["It moves stock worth more than one person posts alone."])

    def test_the_limit_is_set_on_the_company(self):
        company = Company.objects.get()
        response = self.controller.patch(f"/api/core/company/{company.pk}/",
                                         {"stock_adjustment_approval_above": "50000.00"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        company.refresh_from_db()
        self.assertEqual(company.stock_adjustment_approval_above, Decimal("50000.00"))


class TheOpeningStockImport(ImportTestCase):
    """The cut-over's position comes in whole, past any limit: it is tied to the trial balance it opens."""

    def test_250_at_4_20_comes_in_past_a_limit_of_100(self):
        from apps.imports.importer import run

        from .adjustments import AdjustmentReason

        Company.objects.update(stock_adjustment_approval_above=Decimal("100.00"))
        AdjustmentReason.objects.create(code="OPENING", name="Opening stock", account=self.opening)
        self.open_books()
        before = self.item.on_hand_at(self.warehouse)
        report = run("opening_stock", "sku,warehouse,quantity,unit_cost\nWDG-1,WH1,250,4.2\n", commit=True,
                     date=GO_LIVE, reason="OPENING")
        self.assertEqual((report.committed, report.errors), (True, []))
        self.assertEqual(self.item.on_hand_at(self.warehouse) - before, 250)


class TheApproveRight(TestCase):
    def test_it_asks_a_second_factor(self):
        from apps.core.second_factor import required

        user = User.objects.create_user("approver")
        user.user_permissions.add(Permission.objects.get(codename="approve_stockadjustment"))
        self.assertTrue(required(User.objects.get(pk=user.pk)))


class TheGoLiveCheck(AdjustmentTestCase):
    def check(self):
        from io import StringIO

        from django.core.management import CommandError

        out = StringIO()
        try:
            call_command("go_live_check", stdout=out)
        except CommandError:
            pass
        return out.getvalue()

    def test_it_warns_until_a_limit_is_set(self):
        self.assertIn("WARN  Stock adjustment approval", self.check())
        Company.objects.update(stock_adjustment_approval_above=Decimal("25000"))
        self.assertNotIn("Stock adjustment approval", self.check())
