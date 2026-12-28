"""
Approval in stages (apps/core/approval_stages.py, L10), on sales orders: stage 1 a Sales Manager for every order
that needs approval (no amount; from 0.00 where a test asks it of every order), stage 2 an AR Manager as well from
5,00,000.00. Each stage keeps the one rule of every approval (nobody approves what
they raised), one person one stage, and an approval covers the order as it was read. Scenarios S1 to S12 in
calc_w2-plat/part2/scenarios.py: order A 25,000 x 12.00 = 3,00,000.00, order B 50,000 x 12.00 = 6,00,000.00.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core import approval_stages
from apps.core.approval_stages import ApprovalStage, StageApproval, progress
from apps.inventory.adjustments import StockAdjustment, StockCount
from apps.inventory.models import Item, set_standard_cost
from apps.core.approvals import PolicyRefusal
from apps.inventory.tests_adjustment_approval import ApprovalTestCase
from apps.purchasing.tests_lifecycle import PurchasingLifecycleTestCase
from apps.sales.models import SalesOrder, SalesOrderLine
from apps.sales.tests_base import SalesTestCase


class StagesTestCase(SalesTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        # The class's stages are rolled back with it: no kind is staged now, said without asking the database, so
        # the next test's first approval asks nothing more than it did (approval_stages._STAGED).
        approval_stages.forget_staged(known=set())

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.manager = self.person("sm", "Sales Manager")
        self.second_manager = self.person("sm2", "Sales Manager")
        self.ar_manager = self.person("arm", "AR Manager")
        self.keeper = self.person("keeper", "Controller")
        self.kind = ContentType.objects.get_for_model(SalesOrder)

    def person(self, name, *roles):
        user = User.objects.create_user(name)
        user.groups.add(*Group.objects.filter(name__in=roles))
        return user

    def stages(self, first_from=None):
        first = ApprovalStage.objects.create(document=self.kind, sequence=1, name="Sales head",
                                             role=Group.objects.get(name="Sales Manager"),
                                             from_amount=None if first_from is None else Decimal(first_from))
        second = ApprovalStage.objects.create(document=self.kind, sequence=2, name="Credit",
                                              role=Group.objects.get(name="AR Manager"),
                                              from_amount=Decimal("500000.00"))
        return first, second

    def draft(self, quantity, price="12.00", by=None):
        order = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 3, 2),
                                          currency=self.usd, created_by=by)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                      unit_price=Decimal(price), revenue_account=self.revenue)
        return SalesOrder.objects.get(pk=order.pk)

    def again(self, order):
        return SalesOrder.objects.get(pk=order.pk)


class SetUpTests(StagesTestCase):
    def test_s1_a_role_that_may_not_approve_orders_approves_no_stage(self):
        with self.assertRaises(ValidationError) as refused:
            ApprovalStage.objects.create(document=self.kind, sequence=1, role=Group.objects.get(name="Director"))
        self.assertEqual(refused.exception.message_dict["role"], [
            "Director may not approve a sales order; choose a role that holds 'sales.approve_order'."])

    def test_s2_two_stages_in_one_turn_are_refused_over_the_api(self):
        self.stages()
        client = APIClient()
        client.force_authenticate(self.keeper)
        answer = client.post("/api/core/approval-stages/", {"document": self.kind.pk, "sequence": 2,
                                                            "role": Group.objects.get(name="Sales Manager").pk},
                             format="json")
        self.assertEqual(answer.status_code, 400)

    def test_s3_a_stage_approved_under_is_switched_off_not_changed_or_deleted(self):
        first, _second = self.stages(first_from="0.00")
        order = self.draft(25000)
        order.approve(by=self.manager)
        first.role = Group.objects.get(name="AR Manager")
        with self.assertRaisesMessage(ValidationError, "has approved documents as it stands"):
            first.save()
        first.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "switch it off rather than delete it"):
            first.delete()
        first.active = False
        first.save()

    def test_only_the_controller_keeps_the_stages(self):
        client = APIClient()
        client.force_authenticate(self.manager)
        self.assertEqual(client.post("/api/core/approval-stages/", {"document": self.kind.pk, "sequence": 1},
                                     format="json").status_code, 403)


class ApprovingInStagesTests(StagesTestCase):
    def test_s12_without_stages_an_order_with_nothing_to_approve_needs_none(self):
        order = self.draft(50000)
        self.assertEqual(order.approval_reasons(), [])
        order.confirm()

    def test_s7_a_stage_with_no_amount_is_not_asked_of_order_a_which_needs_no_approval(self):
        # Review F3: its help text says "Empty: of every one that needs approval". Asked of every order, it refused
        # every quotation a Sales Rep accepted, none breaching anything.
        self.stages()
        order = self.draft(25000)
        self.assertEqual(order.total_in_base(), Decimal("300000.00"))
        self.assertEqual(order.approval_reasons(), [])
        order.confirm()
        self.assertEqual(self.again(order).status, "confirmed")

    def test_s7_a_stage_with_no_amount_is_asked_of_order_a_where_its_policy_needs_approval(self):
        from apps.sales.models import ApprovalPolicy

        ApprovalPolicy.objects.create(code="STD", name="Standard", max_discount_percent=Decimal("15"))
        self.stages()
        order = self.draft(25000)
        line = order.lines.get()
        line.discount_percent = Decimal("20")
        line.save()
        order = self.again(order)
        self.assertEqual(order.total_in_base(), Decimal("240000.00"))
        reasons = order.approval_reasons()
        self.assertEqual(reasons[1:], ["Stage 1, Sales head (Sales Manager): awaits approval."])
        self.assertIn("discounted 20.00%", reasons[0])
        order.approve(by=self.manager)
        self.assertEqual(self.again(order).approved_by, self.manager)
        self.again(order).confirm()

    def test_s7_a_stage_from_nothing_is_asked_of_every_order_and_order_a_needs_it_alone(self):
        self.stages(first_from="0.00")
        order = self.draft(25000)
        self.assertEqual(order.approval_reasons(), ["Stage 1, Sales head (Sales Manager) (from 0.00 USD): awaits approval."])
        order.approve(by=self.manager)
        order = self.again(order)
        self.assertEqual(order.approved_by, self.manager)
        order.confirm()

    def test_s7_a_sales_rep_accepts_a_quotation_that_breaches_nothing_with_stages_on(self):
        from apps.sales.models import Quotation, QuotationLine

        self.stages()
        quote = Quotation.objects.create(customer=self.customer, quotation_date=datetime.date(2026, 3, 1),
                                         currency=self.usd)
        QuotationLine.objects.create(quotation=quote, item=self.item, uom=self.uom, quantity=Decimal("25000"),
                                     unit_price=Decimal("12.00"), revenue_account=self.revenue)
        order = Quotation.objects.get(pk=quote.pk).accept(order_date=datetime.date(2026, 3, 2), approve_as=None)
        self.assertEqual((order.status, order.total_in_base()), ("confirmed", Decimal("300000.00")))

    def test_s8_s10_order_b_awaits_stage_two_and_is_approved_by_the_second(self):
        self.stages()
        order = self.draft(50000)
        self.assertEqual(order.total_in_base(), Decimal("600000.00"))
        order.approve(by=self.manager)
        order = self.again(order)
        self.assertIsNone(order.approved_at)
        with self.assertRaises(ValidationError) as refused:
            order.confirm()
        self.assertIn("Stage 2, Credit (AR Manager) (from 5,00,000.00 USD): awaits approval.",
                      refused.exception.messages[0])
        self.assertEqual([(row["sequence"], row["approved_by"]) for row in progress(order)], [(1, "sm"), (2, "")])
        order.approve(by=self.ar_manager)
        order = self.again(order)
        self.assertEqual(order.approved_by, self.ar_manager)
        self.assertEqual(list(StageApproval.objects.filter(object_id=order.pk).values_list("stage__sequence", "by__username",
                                                                                            "amount")),
                         [(1, "sm", Decimal("600000.00")), (2, "arm", Decimal("600000.00"))])
        order.confirm()

    def test_s4_a_stage_is_approved_by_its_role(self):
        self.stages()
        order = self.draft(50000)
        with self.assertRaisesMessage(ValidationError, "awaits Stage 1, Sales head (Sales Manager); whoever has the "
                                                       "role Sales Manager approves it."):
            order.approve(by=self.ar_manager)

    def test_s5_nobody_approves_what_they_raised(self):
        self.stages()
        order = self.draft(25000, by=self.manager)
        with self.assertRaisesMessage(ValidationError, "sm raised or changed"):
            order.approve(by=self.manager)

    def test_s6_one_person_one_stage(self):
        self.stages()
        both = self.person("both", "Sales Manager", "AR Manager")
        order = self.draft(50000)
        order.approve(by=both)
        with self.assertRaisesMessage(ValidationError, "both has approved one stage of"):
            self.again(order).approve(by=both)

    def test_s9_a_line_added_after_stage_one_asks_it_again(self):
        self.stages()
        order = self.draft(50000)
        order.approve(by=self.manager)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("1000"),
                                      unit_price=Decimal("12.00"), revenue_account=self.revenue)
        order = self.again(order)
        self.assertEqual(order.total_in_base(), Decimal("612000.00"))
        self.assertEqual([row["approved_by"] for row in progress(order)], ["", ""])
        with self.assertRaisesMessage(ValidationError, "whoever has the role Sales Manager approves it"):
            order.approve(by=self.ar_manager)
        order.approve(by=self.second_manager)
        self.again(order).approve(by=self.ar_manager)
        self.assertIsNotNone(self.again(order).approved_at)

    def test_s11_stages_switched_off_the_order_is_its_own_policys_again(self):
        first, second = self.stages()
        order = self.draft(50000)
        order.approve(by=self.manager)
        for stage in (first, second):
            stage.active = False
            stage.save()
        order = self.again(order)
        self.assertEqual(order.approval_reasons(), [])
        order.confirm()

    def test_withdrawn_the_stages_go_with_the_approval(self):
        self.stages(first_from="0.00")
        order = self.draft(25000)
        order.approve(by=self.manager)
        self.again(order).withdraw_approval()
        self.assertEqual([row["approved_by"] for row in progress(self.again(order))], [""])
        self.assertTrue(StageApproval.objects.filter(object_id=order.pk, withdrawn_at__isnull=False).exists())

    def test_through_the_api_the_order_says_where_it_stands_in_its_stages(self):
        self.stages()
        order = self.draft(50000)
        client = APIClient()
        client.force_authenticate(self.manager)
        answer = client.post(f"/api/sales/sales-orders/{order.pk}/approve/", {}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        shown = client.get(f"/api/sales/sales-orders/{order.pk}/approval/").data
        self.assertEqual((shown["status"], shown["reasons"]), ("pending", [
            "Stage 1, Sales head (Sales Manager): approved by sm.",
            "Stage 2, Credit (AR Manager) (from 5,00,000.00 USD): awaits approval."]))


class StagesOnStockAdjustments(ApprovalTestCase):
    """
    Review F1: a stock adjustment's stage weighs what posting would move at cost (worth_now), as the company's limit
    does, and is asked of nothing its own source decides or that is posted. 100 W at 5.00, the limit 200.00
    (ApprovalTestCase); calc_w2-plat/review/scenarios.py.
    """

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        approval_stages.forget_staged(known=set())

    def setUp(self):
        super().setUp()
        self.role = Group.objects.create(name="Stage approvers")
        self.role.permissions.add(Permission.objects.get(codename="approve_stockadjustment"))

    def stage(self, amount):
        return ApprovalStage.objects.create(document=ContentType.objects.get_for_model(StockAdjustment), sequence=1,
                                            name="Big write-offs", role=self.role, from_amount=Decimal(amount))

    def test_p2_a_write_off_under_the_stages_amount_is_not_asked_it(self):
        self.stage("500000.00")
        adjustment = self.draft(("-40", None, None))
        self.assertEqual(adjustment.worth_now(), Decimal("200.00"))
        self.assertEqual(adjustment.approval_reasons(), [])
        adjustment.post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("60"))

    def test_a_write_off_reaching_the_stages_amount_awaits_it(self):
        self.stage("300.00")
        adjustment = self.draft(("-80", None, None))
        self.assertEqual(adjustment.worth_now(), Decimal("400.00"))
        self.assertEqual(adjustment.approval_reasons()[1:],
                         [f"Stage 1, Big write-offs (Stage approvers) (from 300.00 {self.base_code()}): awaits approval."])
        self.refused(adjustment)

    def test_a_write_off_under_the_stage_but_past_the_limit_is_its_own_policys(self):
        self.stage("300.00")
        adjustment = self.draft(("-50", None, None))
        self.assertEqual(adjustment.worth_now(), Decimal("250.00"))
        self.assertEqual(len(adjustment.approval_reasons()), 1)  # the limit's, and no stage

    def test_p3_a_count_posts_its_adjustment_whatever_the_stages(self):
        self.stage("100.00")
        count = StockCount.objects.create(count_date=datetime.date(2026, 3, 1), warehouse=self.warehouse,
                                          reason=self.recount, created_by=self.clerk)
        count.add(self.item, "70")
        count = StockCount.objects.get(pk=count.pk)
        self.assertEqual(count.worth_now(), Decimal("150.00"))
        count.post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("70"))

    def test_p7_a_change_of_standard_revalues_whatever_the_stages(self):
        self.stage("100.00")
        standard = Item.objects.create(sku="S", name="Standard sack", uom=self.each, costing_method="standard",
                                       standard_cost=Decimal("5"))
        self.stock("100", "5", item=standard)
        raised = set_standard_cost(standard, Decimal("9"), reason=self.recount, on_date=datetime.date(2026, 3, 1))
        self.assertEqual([adjustment.posted for adjustment in raised], [True])
        self.assertEqual(raised[0].total_value(), Decimal("400.00"))

    def test_a_posted_adjustment_awaits_no_stage(self):
        adjustment = self.draft(("-40", None, None))
        adjustment.post()
        self.stage("100.00")
        self.assertEqual(StockAdjustment.objects.get(pk=adjustment.pk).approval_reasons(), [])

    def base_code(self):
        from apps.core.models import Currency

        return Currency.objects.get(is_base=True).code


class AConfirmedOrderChangedTests(StagesTestCase):
    """
    Review F2: a confirmed order's change is asked the stages as its policy is. Stage 1 from 0.00 (every order), stage
    2 from 5,00,000.00. Order A 25,000 x 12.00 = 3,00,000.00, approved by stage 1 alone and confirmed.
    """

    def confirmed_a(self):
        self.stages(first_from="0.00")
        order = self.draft(25000)
        order.approve(by=self.manager)
        self.again(order).confirm()
        return self.again(order)

    def test_p1c_a_confirmed_approved_order_reads_its_stage_as_approved(self):
        order = self.confirmed_a()
        self.assertEqual(order.approval_reasons(), ["Stage 1, Sales head (Sales Manager) (from 0.00 USD): approved by sm."])

    def test_p1d_raised_past_stage_two_on_the_confirmed_order_it_is_refused(self):
        order = self.confirmed_a()
        line = order.lines.get()
        line.quantity = Decimal("50000")
        with self.assertRaises(PolicyRefusal) as refused:
            line.save()
        self.assertIn("Stage 2, Credit (AR Manager) (from 5,00,000.00 USD) is asked of it now, and has not approved it.",
                      refused.exception.messages[0])
        order = self.again(order)
        self.assertEqual((order.total_in_base(), order.status), (Decimal("300000.00"), "confirmed"))

    def test_a_line_added_past_stage_two_is_refused(self):
        order = self.confirmed_a()
        with self.assertRaisesMessage(PolicyRefusal, "Stage 2, Credit (AR Manager)"):
            SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("30000"),
                                          unit_price=Decimal("12.00"), revenue_account=self.revenue)
        self.assertEqual(self.again(order).total_in_base(), Decimal("300000.00"))

    def test_a_cut_within_its_stages_stands(self):
        order = self.confirmed_a()
        line = order.lines.get()
        line.quantity = Decimal("20000")
        line.save()
        self.assertEqual(self.again(order).total_in_base(), Decimal("240000.00"))

    def test_an_order_confirmed_before_stage_two_existed_is_changed_under_what_stood(self):
        order = self.draft(50000)
        order.confirm()
        self.stages(first_from="0.00")
        line = self.again(order).lines.get()
        line.quantity = Decimal("45000")
        line.save()  # stage 2 applied before the cut and after it: nothing new
        self.assertEqual(self.again(order).total_in_base(), Decimal("540000.00"))


class AConfirmedOrdersHeaderChangedTests(StagesTestCase):
    """
    O870: a confirmed order's header change that moves its total in the base currency is asked the stages as a line's
    is. A EUR order, 4,000 x 100.00 = 4,00,000.00 EUR: at 1.20 (from 1 March) 4,80,000.00 in the base, under stage 2's
    5,00,000.00; at 1.30 (from 15 March) 5,20,000.00, over it. calc_w3-portal/part3_scenarios.py.
    """

    def setUp(self):
        super().setUp()
        from apps.core.models import Currency, ExchangeRate

        self.eur = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=self.eur, rate=Decimal("1.20"), valid_from=datetime.date(2026, 3, 1))
        ExchangeRate.objects.create(currency=self.eur, rate=Decimal("1.30"), valid_from=datetime.date(2026, 3, 15))

    def confirmed_eur(self):
        self.stages(first_from="0.00")
        order = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 3, 2), currency=self.eur)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("4000"),
                                      unit_price=Decimal("100.00"), revenue_account=self.revenue)
        order = self.again(order)
        self.assertEqual(order.total_in_base(), Decimal("480000.00"))
        order.approve(by=self.manager)
        self.again(order).confirm()
        return self.again(order)

    def test_a_new_date_whose_rate_crosses_stage_two_is_refused(self):
        order = self.confirmed_eur()
        order.order_date = datetime.date(2026, 3, 16)
        with self.assertRaises(PolicyRefusal) as refused:
            order.save()
        self.assertIn("Stage 2, Credit (AR Manager) (from 5,00,000.00 USD) is asked of it now, and has not approved it.",
                      refused.exception.messages[0])
        order = self.again(order)
        self.assertEqual((order.order_date, order.total_in_base(), order.status),
                         (datetime.date(2026, 3, 2), Decimal("480000.00"), "confirmed"))

    def test_a_new_date_under_the_same_rate_stands(self):
        order = self.confirmed_eur()
        order.order_date = datetime.date(2026, 3, 10)
        order.save()
        order = self.again(order)
        self.assertEqual((order.order_date, order.total_in_base()), (datetime.date(2026, 3, 10), Decimal("480000.00")))


class AnOrderConfirmedBeforeAStageTests(StagesTestCase):
    """
    O871: an order confirmed before a stage from an amount was set up, and over that amount, read "Awaiting
    approval". Order B, 50,000 x 12.00 = 6,00,000.00, confirmed with no stage; stage 1 (every order) and stage 2 from
    5,00,000.00 set up after.
    """

    def test_it_reads_as_needing_none_and_awaits_no_stage(self):
        order = self.draft(50000)
        order.confirm()
        self.stages()
        order = self.again(order)
        self.assertEqual(order.approval_status(), "not_required")
        self.assertEqual(progress(order), [])
        self.assertEqual(order.approval_reasons(), [])
        # A draft of the same amount awaits both, as before: stage 1 names no amount, so it asks of every order.
        draft = self.draft(50000)
        self.assertEqual(draft.approval_status(), "pending")
        self.assertEqual([row["name"] for row in progress(draft)], ["Sales head", "Credit"])

    def test_a_confirmed_order_keeps_the_stages_it_was_given(self):
        self.stages(first_from="0.00")
        order = self.draft(25000)
        order.approve(by=self.manager)
        self.again(order).confirm()
        order = self.again(order)
        self.assertEqual(order.approval_status(), "approved")
        self.assertEqual([(row["name"], row["approved_by"]) for row in progress(order)], [("Sales head", "sm")])


class APurchaseOrderChangedTests(PurchasingLifecycleTestCase):
    """Review F2 on the purchasing side, the same path: a stage from 5,000.00; an order of 4,000.00 raised to 6,000.00."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        approval_stages.forget_staged(known=set())

    def test_a_confirmed_purchase_order_raised_past_a_stage_is_refused(self):
        from django.contrib.auth.models import Permission

        from apps.purchasing.models import PurchaseOrder, PurchaseOrderLine

        role = Group.objects.create(name="Buyers' head")
        role.permissions.add(Permission.objects.get(codename="approve_purchaseorder"))
        ApprovalStage.objects.create(document=ContentType.objects.get_for_model(PurchaseOrder), sequence=1,
                                     name="Big orders", role=role, from_amount=Decimal("5000.00"))
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 1, 1))
        line = PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("4000"),
                                                unit_price=Decimal("1"))
        order = PurchaseOrder.objects.get(pk=order.pk)
        self.assertEqual(order.total_in_base(), Decimal("4000.00"))
        order.confirm()
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        line.quantity = Decimal("6000")
        with self.assertRaisesMessage(PolicyRefusal, "Stage 1, Big orders (Buyers' head) (from 5,000.00"):
            line.save()
        self.assertEqual(PurchaseOrder.objects.get(pk=order.pk).total_in_base(), Decimal("4000.00"))
