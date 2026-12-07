"""
A subcontract receipt's return typed in the admin, and the to-dos a return closes (O652, O653, O654).

O652: _restore_components reads what of the components comes back off the receipt line a return names. Naming none,
it took the first consumption and counted the return as all that was left: 4 of 10 assemblies sent back put all 10
frames and 20 motors back with the vendor (320.00 where 128.00 belongs), twice 20 and 40. A subcontract return
names its line now, as create_return's always did.

O653: only create_return closed the Quality Manager's to-do once nothing was held; post() closes it now, for every
return. O654: and closing it closed every open to-do on the receipt, a person's own planned one too; close_to_dos
closes what a rule raised and leaves a person's to them.

The figures are worked apart from the code in calc_g79/calc_o652_o654.py: an assembly is 1 frame at 8, 2 motors at
12 and the vendor's 5, 37.00 on the shelf.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType
from apps.core.chatter import FollowUp
from apps.core.models import Company

from .models import GoodsReceipt, GoodsReceiptLine
from .tests_lifecycle import PurchasingLifecycleTestCase
from . import tests_subcontract as subcontract  # the module, so its test classes are not collected here again


def by_hand(receipt, quantity, naming=True, lot=None):
    """A return of `receipt`'s one line as the admin builds one, naming the line or not."""
    back = GoodsReceipt.objects.create(purchase_order=receipt.purchase_order, reverses=receipt,
                                       receipt_date=datetime.date(2026, 2, 3))
    line = receipt.lines.get()
    GoodsReceiptLine.objects.create(receipt=back, order_line=line.order_line, warehouse=line.warehouse,
                                    reverses_line=line if naming else None, lot=lot,
                                    quantity_received=Decimal(quantity))
    return back


class ASubcontractReturnNamesTheLineItReturnsTests(subcontract.SubcontractTestCase):
    def setUp(self):
        super().setUp()
        # With a price variance account the unnamed return posted, and put every component back; without one it
        # was refused for the variance it made, which hid it.
        company = Company.get()
        self.ppv = Account.objects.create(code="5100", name="Price variance", account_type=AccountType.EXPENSE)
        company.purchase_price_variance_account = self.ppv
        company.save()
        order = self.subcontract_order("10")
        order.issue_components(self.warehouse)
        self.receipt = self.receive(order, "10")

    def figures(self):
        return (self.frame.on_hand_at(self.subcontractor), self.frame.stock_value_at(self.subcontractor),
                self.motor.on_hand_at(self.subcontractor), self.motor.stock_value_at(self.subcontractor),
                self.assembly.on_hand_at(self.warehouse), self.assembly.stock_value_at(self.warehouse),
                self.balance(self.grni), self.balance(self.ppv))

    NOTHING_BACK = (Decimal("0"), Decimal("0.00"), Decimal("0"), Decimal("0.00"), Decimal("10"), Decimal("370.00"),
                    Decimal("-50.00"), Decimal("0"))

    def test_naming_no_line_is_refused(self):
        with self.assertRaisesMessage(ValidationError, f"{self.line.label()} is made from components the vendor "
                                                       f"holds: a return of it names the line of "
                                                       f"{self.receipt.number} it came in on"):
            by_hand(self.receipt, "4", naming=False).post()
        self.assertEqual(self.figures(), self.NOTHING_BACK)

    def test_naming_its_line_puts_back_its_share(self):
        by_hand(self.receipt, "4").post()
        self.assertEqual(self.figures(), (Decimal("4"), Decimal("32.00"), Decimal("8"), Decimal("96.00"),
                                          Decimal("6"), Decimal("222.00"), Decimal("-30.00"), Decimal("0")))

    def test_refused_over_the_api_as_warehouse_staff(self):
        back = by_hand(self.receipt, "4", naming=False)
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("warehouse_staff")
        user.groups.add(Group.objects.get(name="Warehouse Staff"))
        client = APIClient()
        client.force_authenticate(user)
        posted = client.post(f"/api/purchasing/goods-receipts/{back.pk}/post_receipt/", {}, format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("is made from components the vendor holds", posted.content.decode())
        back.refresh_from_db()
        self.assertEqual((back.posted, *self.figures()), (False, *self.NOTHING_BACK))


class AReturnTypedInClosesTheHoldsToDoTests(subcontract.TheQualityManagersToDoClosesWhenNothingIsHeldTests):
    """Ten assemblies of A-1 from rejected F-1, the Quality Manager told (the fixture); sent back by hand."""

    # The fixture's own tests run in their own class.
    test_sent_back_in_full_it_closes_and_in_part_it_does_not = None
    test_the_source_batch_passed_again_closes_it = None
    test_the_assembly_lot_released_by_the_quality_manager_closes_it = None

    def test_all_back_by_hand_closes_it(self):
        by_hand(self.receipt, "10", lot=self.made).post()
        self.assertEqual((self.receipt.held_assemblies(), self.open()), ([], 0))

    def test_part_back_by_hand_leaves_it(self):
        by_hand(self.receipt, "4", lot=self.made).post()
        self.assertEqual(self.open(), 1)


class APersonsOwnToDoOnAReceiptStandsTests(PurchasingLifecycleTestCase):
    def test_a_return_leaves_a_to_do_a_clerk_planned(self):
        receipt = self.receive(self.make_order("10", "5"), "10")
        call_command("setup_roles", verbosity=0)
        clerk = User.objects.create(username="clerk")
        clerk.groups.add(Group.objects.get(name="Warehouse Staff"))
        planned = FollowUp.objects.create(content_type=ContentType.objects.get_for_model(GoodsReceipt),
                                          object_id=receipt.pk, summary="Chase the vendor's invoice",
                                          due_on=datetime.date(2026, 1, 20), assigned_to=clerk, created_by=clerk)
        receipt.create_return(quantities={receipt.lines.get(): Decimal("1")}, debit_bills=False)
        planned.refresh_from_db()
        self.assertEqual((planned.done_on, planned.done_by, planned.outcome), (None, None, ""))
