"""
The night's reorder requisition (raise_nightly_reorder, manage.py reorder_nightly), and the need it is asked
against: the reorder rule's shortfall net of what is on order and of what is already asked for. Every figure is
worked in calc_w2-pur/part2_scenarios.py: minimum 20, target 100, 15 on the shelf, so 85 is short (H1).
"""

import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from apps.core.models import Party, PartyRole, PartyRoleAssignment, UnitOfMeasure
from apps.inventory.models import Item, Warehouse

from .models import (
    GoodsReceipt,
    GoodsReceiptLine,
    OrderStatus,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    ReorderRule,
    RequisitionStatus,
    raise_reorder_requisition,
)
from .tests_reorder import ReorderTestCase


class NightTestCase(ReorderTestCase):
    def setUp(self):
        super().setUp()
        self.stock("15")
        self.the_rule = self.rule("20", "100", requested_by=self.employee)

    def night(self, on_date=None):
        said = io.StringIO()
        call_command("reorder_nightly", stdout=said, **({"on_date": on_date} if on_date else {}))
        return said.getvalue()

    def raised(self):
        return list(PurchaseRequisition.objects.order_by("id"))

    def approved(self, requisition):
        requisition.submit()
        requisition.approve(by=get_user_model().objects.create_user(f"approver-{requisition.pk}"))
        return requisition


class WhatTheNightRaisesTests(NightTestCase):
    def test_a_draft_requisition_for_the_shortfall_from_the_rules_asker(self):
        """H1: 15 on the shelf, minimum 20, target 100: 85, as a draft, from Dana."""
        said = self.night()
        requisition, = self.raised()
        self.assertEqual((requisition.status, requisition.requested_by), (RequisitionStatus.DRAFT, self.employee))
        line = requisition.lines.get()
        self.assertEqual((line.item, line.quantity, line.warehouse, line.reorder_rule),
                         (self.item, Decimal("85"), self.warehouse, self.the_rule))
        self.assertEqual((line.suggested_vendor, line.estimated_price), (self.vendor, Decimal("4")))
        self.assertIn("WDG-1 85 at WH1", said)
        self.assertIn("1 requisition(s) drafted.", said)

    def test_two_rules_two_askers_two_requisitions(self):
        """H4: Dana's 85 of the widget, Mohan's 40 of the sprocket (10 on the shelf, minimum 20, target 50)."""
        mohan = Party.objects.create(code="E-2", name="Mohan")
        PartyRoleAssignment.objects.create(party=mohan, role=PartyRole.EMPLOYEE)
        sprocket = Item.objects.create(sku="SPR-1", name="Sprocket", uom=self.uom)
        from apps.inventory.models import MovementType, StockMovement
        from django.utils import timezone

        StockMovement.objects.create(item=sprocket, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=self.uom, quantity=Decimal("10"), unit_cost=Decimal("4"),
                                     occurred_at=timezone.now())
        ReorderRule.objects.create(item=sprocket, warehouse=self.warehouse, minimum=Decimal("20"),
                                   target=Decimal("50"), requested_by=mohan)
        self.night()
        self.assertEqual(sorted((r.requested_by.code, r.lines.get().item.sku, r.lines.get().quantity)
                                for r in self.raised()),
                         [("E-1", "WDG-1", Decimal("85")), ("E-2", "SPR-1", Decimal("40"))])


class NotRaisedTests(NightTestCase):
    def test_plenty_on_the_shelf_raises_nothing(self):
        """R1."""
        self.stock("485")  # 500 in all
        self.assertIn("Nothing has fallen to its reorder point, net of what is on order or asked for.", self.night())
        self.assertEqual(self.raised(), [])

    def test_a_rule_switched_off_raises_nothing(self):
        """R2."""
        self.the_rule.is_active = False
        self.the_rule.save()
        self.night()
        self.assertEqual(self.raised(), [])

    def test_a_rule_naming_nobody_fails_the_night_after_drafting_the_rest(self):
        """R3: never passed over in silence. The widget is drafted; the sprocket's 40 is named in the failure."""
        sprocket = Item.objects.create(sku="SPR-1", name="Sprocket", uom=self.uom)
        ReorderRule.objects.create(item=sprocket, warehouse=self.warehouse, minimum=Decimal("20"),
                                   target=Decimal("40"))
        with self.assertRaisesMessage(CommandError, "SPR-1 at WH1 is short by 40 and its reorder rule names nobody"):
            self.night()
        requisition, = self.raised()
        self.assertEqual(requisition.lines.get().item, self.item)


class NeverTwiceTests(NightTestCase):
    """Audit shape 5: the same need asked for once, however often the night runs or a hand raises it."""

    def test_the_same_night_run_again_raises_nothing(self):
        """R4, the worst case: the scheduler started twice, or the job run again by hand the same night."""
        self.night()
        said = self.night()
        self.assertEqual(len(self.raised()), 1)
        self.assertIn("Nothing has fallen to its reorder point", said)

    def test_a_hand_raise_after_the_night_is_refused_and_the_night_after_a_hand_raise_raises_nothing(self):
        """R5, both ways round."""
        self.night()
        with self.assertRaisesMessage(ValidationError, "net of what is on order or asked for"):
            raise_reorder_requisition(self.employee)
        PurchaseRequisition.objects.all().delete()
        raise_reorder_requisition(self.employee)
        self.night()
        self.assertEqual(len(self.raised()), 1)

    def test_approved_ordered_confirmed_and_received_it_is_never_asked_again(self):
        """R6: asked for until its order is confirmed, on order until it comes, on the shelf after."""
        self.night()
        requisition = self.approved(self.raised()[0])
        order = requisition.create_order(self.vendor)
        self.assertEqual((order.status, self.the_rule.requisitioned(), self.the_rule.on_order()),
                         (OrderStatus.DRAFT, Decimal("85"), Decimal("0")))
        self.night()
        order.confirm()
        self.assertEqual((self.the_rule.requisitioned(), self.the_rule.on_order()), (Decimal("0"), Decimal("85")))
        self.night()
        receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=order.order_date)
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=order.lines.get(), warehouse=self.warehouse,
                                        quantity_received=Decimal("85"))
        receipt.post()
        self.assertEqual(self.the_rule.projected(), Decimal("100"))
        self.night()
        self.assertEqual(len(self.raised()), 1)

    def test_asked_for_in_tonnes_counts_in_kilogrammes(self):
        """R7: 0.05 t (50 kg) covers it; 0.004 t (4 kg) leaves 19 projected, and 81 is raised."""
        kg = UnitOfMeasure.objects.create(code="kg", name="Kilogramme")
        tonne = UnitOfMeasure.objects.create(code="t", name="Tonne", base_unit=kg, conversion_factor=Decimal("1000"))
        granule = Item.objects.create(sku="PP-GRAN", name="PP granules", uom=kg)
        from apps.inventory.models import MovementType, StockMovement
        from django.utils import timezone

        StockMovement.objects.create(item=granule, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=kg, quantity=Decimal("15"), unit_cost=Decimal("90"),
                                     occurred_at=timezone.now())
        self.the_rule.delete()
        rule = ReorderRule.objects.create(item=granule, warehouse=self.warehouse, minimum=Decimal("20"),
                                          target=Decimal("100"), requested_by=self.employee)
        by_hand = PurchaseRequisition.objects.create(requested_by=self.employee, request_date=timezone.localdate())
        asked = PurchaseRequisitionLine.objects.create(requisition=by_hand, item=granule, uom=tonne,
                                                       quantity=Decimal("0.05"), warehouse=self.warehouse)
        self.assertEqual((rule.requisitioned(), rule.projected()), (Decimal("50"), Decimal("65")))
        self.night()
        self.assertEqual(PurchaseRequisition.objects.count(), 1)
        asked.quantity = Decimal("0.004")
        asked.save()
        self.night()
        line = PurchaseRequisitionLine.objects.exclude(pk=asked.pk).get()
        self.assertEqual((line.quantity, line.uom), (Decimal("81"), kg))

    def test_asked_for_elsewhere_is_not_asked_for_here_and_naming_none_is_the_default_receiving_ones(self):
        """R8 and R9."""
        from django.utils import timezone

        south = Warehouse.objects.create(code="W2", name="South")
        elsewhere = PurchaseRequisition.objects.create(requested_by=self.employee, request_date=timezone.localdate())
        PurchaseRequisitionLine.objects.create(requisition=elsewhere, item=self.item, uom=self.uom,
                                               quantity=Decimal("85"), warehouse=south)
        self.assertEqual(self.the_rule.requisitioned(), Decimal("0"))
        line = elsewhere.lines.get()
        line.warehouse = None
        line.save()
        Warehouse.objects.filter(pk=self.warehouse.pk).update(receives_by_default=True)
        self.assertEqual(self.the_rule.requisitioned(), Decimal("85"))
        self.night()
        self.assertEqual(len(self.raised()), 1)


class ReverseEditAndDeleteTests(NightTestCase):
    def test_cancelled_or_rejected_it_asks_for_nothing_and_the_next_night_raises_it_again(self):
        """V1 and R10."""
        self.night()
        first = self.raised()[0]
        first.cancel(may_decide=True)
        self.assertEqual(self.the_rule.requisitioned(), Decimal("0"))
        self.night()
        second = self.raised()[1]
        self.assertEqual(second.lines.get().quantity, Decimal("85"))
        second.submit()
        second.reject(by=get_user_model().objects.create_user("decider"), note="Item discontinued")
        self.night()
        self.assertEqual(len(self.raised()), 3)

    def test_deleted_while_a_draft_the_next_night_raises_it_again(self):
        """V2."""
        self.night()
        self.raised()[0].delete()
        self.night()
        self.assertEqual([r.lines.get().quantity for r in self.raised()], [Decimal("85")])

    def test_its_line_cut_down_the_next_night_raises_the_difference(self):
        """V3: 85 cut to 4 projects 19, and 81 more is raised: 85 asked for in all."""
        self.night()
        line = self.raised()[0].lines.get()
        line.quantity = Decimal("4")
        line.save()
        self.night()
        self.assertEqual([r.lines.get().quantity for r in self.raised()], [Decimal("4"), Decimal("81")])

    def test_its_draft_order_cancelled_it_is_asked_for_again_and_nothing_new_is_raised(self):
        """V4."""
        self.night()
        order = self.approved(self.raised()[0]).create_order(self.vendor)
        order.cancel()
        self.assertEqual(self.the_rule.requisitioned(), Decimal("85"))
        self.night()
        self.assertEqual(len(self.raised()), 1)


class AskerTests(NightTestCase):
    def test_the_asker_is_an_employee(self):
        self.the_rule.requested_by = self.vendor
        with self.assertRaisesMessage(ValidationError, "does not have the Employee role"):
            self.the_rule.save()


class OverTheApiTests(NightTestCase):
    def setUp(self):
        super().setUp()
        from apps.hr.models import Employee
        import datetime

        call_command("setup_roles", verbosity=0)
        self.ap = get_user_model().objects.create_user("ap")
        self.ap.groups.add(Group.objects.get(name="AP Manager"))
        Employee.objects.create(party=self.employee, employee_number="E-1", hire_date=datetime.date(2020, 1, 1),
                                user=self.ap)
        self.client_ = APIClient()
        self.client_.force_authenticate(self.ap)

    def test_a_hand_raise_asks_as_the_employee_whose_login_it_is(self):
        """It passed the login where the employee belongs and failed with a 500 on the first item short."""
        answer = self.client_.post("/api/purchasing/purchasing-reports/raise-reorder-requisition/", {},
                                   format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        requisition = PurchaseRequisition.objects.get(pk=answer.json()["id"])
        self.assertEqual((requisition.requested_by, requisition.lines.get().quantity), (self.employee, Decimal("85")))
        again = self.client_.post("/api/purchasing/purchasing-reports/raise-reorder-requisition/", {},
                                  format="json")
        self.assertEqual(again.status_code, 400)
        self.assertIn("net of what is on order or asked for", str(again.json()))

    def test_a_login_with_no_employee_is_told_so(self):
        stranger = get_user_model().objects.create_user("contractor")
        stranger.groups.add(Group.objects.get(name="AP Manager"))
        self.client_.force_authenticate(stranger)
        answer = self.client_.post("/api/purchasing/purchasing-reports/raise-reorder-requisition/", {},
                                   format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertIn("not an employee's", str(answer.json()))

    def test_what_is_short_and_what_the_rules_have_asked_for(self):
        shown = self.client_.get("/api/purchasing/purchasing-reports/reorder/").json()
        self.assertEqual([(row["item"], row["on_hand"], row["requisitioned"], row["projected"], row["suggested"],
                           row["requested_by"]) for row in shown],
                         [("WDG-1 - Widget", "15.0000", "0.0000", "15.0000", "85.0000", "Dana")])
        self.night()
        self.assertEqual(self.client_.get("/api/purchasing/purchasing-reports/reorder/").json(), [])
        asked = self.client_.get("/api/purchasing/purchasing-reports/reorder-raised/").json()
        self.assertEqual([(row["item"], row["quantity"], row["status"], row["requested_by"]) for row in asked],
                         [("WDG-1 - Widget", "85.0000", "draft", "Dana")])

    def test_a_clerk_reads_it_and_cannot_raise_it(self):
        clerk = get_user_model().objects.create_user("clerk")
        clerk.groups.add(Group.objects.get(name="Purchasing Clerk"))
        self.client_.force_authenticate(clerk)
        self.assertEqual(self.client_.get("/api/purchasing/purchasing-reports/reorder-raised/").status_code, 200)
        self.assertEqual(self.client_.post("/api/purchasing/purchasing-reports/raise-reorder-requisition/", {},
                                           format="json").status_code, 403)

    def test_a_new_rule_asks_as_the_login_that_makes_it(self):
        sprocket = Item.objects.create(sku="SPR-1", name="Sprocket", uom=self.uom)
        made = self.client_.post("/api/purchasing/reorder-rules/", {
            "item": sprocket.pk, "warehouse": self.warehouse.pk, "minimum": "20", "target": "40"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["requested_by"], self.employee.pk)


class NeverTwiceAcrossAUnitTests(NightTestCase):
    """
    Review of w2-pur, finding 3 (calc_w2-pur/review_scenarios.py, F3). Granule counted in kg; minimum 20, target 100;
    15 kg on the shelf: 85 short. A requisition for 0.085 t asks 85 kg; ordered as 0.085 t and confirmed, on_order()
    is 85 kg in the stocking unit, projected 100 and nothing is raised. Counted in the line's unit, on_order() read
    0.085, projected 15.085, and the night asked for 84.915 kg a second time for the one need.
    """

    def setUp(self):
        super().setUp()
        from django.utils import timezone

        from apps.inventory.models import MovementType, StockMovement

        self.kgs = UnitOfMeasure.objects.create(code="kg", name="Kilogramme")
        self.tonne = UnitOfMeasure.objects.create(code="t", name="Tonne", base_unit=self.kgs,
                                                  conversion_factor=Decimal("1000"))
        self.granule = Item.objects.create(sku="PP-GRAN", name="PP granules", uom=self.kgs)
        StockMovement.objects.create(item=self.granule, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=self.kgs, quantity=Decimal("15"), unit_cost=Decimal("90"),
                                     value=Decimal("1350.00"), booked_on=timezone.localdate(),
                                     occurred_at=timezone.now())
        self.the_rule.delete()
        self.granules = ReorderRule.objects.create(item=self.granule, warehouse=self.warehouse, minimum=Decimal("20"),
                                                   target=Decimal("100"), requested_by=self.employee)
        from .models import VendorPrice

        VendorPrice.objects.create(vendor=self.vendor, item=self.granule, currency=self.usd,
                                   unit_price=Decimal("90"), is_preferred=True)

    def test_a_requisition_in_tonnes_ordered_and_confirmed_is_not_asked_again(self):
        from django.utils import timezone

        by_hand = PurchaseRequisition.objects.create(requested_by=self.employee, request_date=timezone.localdate())
        PurchaseRequisitionLine.objects.create(requisition=by_hand, item=self.granule, uom=self.tonne,
                                               quantity=Decimal("0.085"), warehouse=self.warehouse)
        self.assertEqual((self.granules.requisitioned(), self.granules.projected()), (Decimal("85"), Decimal("100")))
        self.night()
        self.assertEqual(PurchaseRequisition.objects.count(), 1)
        self.approved(by_hand)
        order = by_hand.create_order(self.vendor)
        line = order.lines.get()
        line.unit_price = Decimal("90000")
        line.save()
        self.assertEqual((line.quantity, line.uom), (Decimal("0.0850"), self.tonne))
        order.confirm()
        rule = ReorderRule.objects.get(pk=self.granules.pk)
        self.assertEqual((rule.requisitioned(), rule.on_order(), rule.projected()),
                         (Decimal("0"), Decimal("85"), Decimal("100")))
        self.night()
        self.assertEqual(PurchaseRequisition.objects.exclude(pk=by_hand.pk).count(), 0)

    def test_a_sale_in_tonnes_is_taken_off_in_kilos(self):
        """Sold 0.05 t still to ship: 50 kg committed. With 85 kg on order, projected 15 + 85 - 50 = 50."""
        import datetime

        from apps.accounting.models import Account, AccountType
        from apps.sales.models import SalesOrder, SalesOrderLine

        revenue = Account.objects.create(code="4000", name="Revenue", account_type=AccountType.INCOME)
        customer = Party.objects.create(code="C-1", name="Acme", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        sale = SalesOrder.objects.create(customer=customer, order_date=datetime.date(2026, 1, 1), currency=self.usd)
        SalesOrderLine.objects.create(order=sale, item=self.granule, uom=self.tonne, quantity=Decimal("0.05"),
                                      unit_price=Decimal("100000"), revenue_account=revenue)
        sale.confirm()
        from .models import PurchaseOrder, PurchaseOrderLine

        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 1, 1))
        PurchaseOrderLine.objects.create(order=order, item=self.granule, uom=self.tonne, quantity=Decimal("0.085"),
                                         unit_price=Decimal("90000"))
        order.confirm()
        rule = ReorderRule.objects.get(pk=self.granules.pk)
        self.assertEqual((rule.on_order(), rule.committed(), rule.projected()),
                         (Decimal("85"), Decimal("50"), Decimal("50")))
