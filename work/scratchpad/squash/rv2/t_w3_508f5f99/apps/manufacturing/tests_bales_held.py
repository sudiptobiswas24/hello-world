"""
A sealed bale's bags go only as the bale (O691). Nothing held them: a write-off, a transfer or a loose delivery
drew them while the bale still read sealed with its label. They are held now by the lot hold every draw asks, as
tape on a run's creels is, but for the delivery line the bale is loaded on; and unlike tape they still cover a
plan's demand, the bale shipping whole.

The fixture's bale holds bundles of 500 bags each off C-1 (b1, b2); a bundle of 400 off C-2 (b3) is loose.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.accounting.models import Account, AccountType
from apps.inventory.adjustments import AdjustmentReason, StockAdjustment, StockAdjustmentLine
from apps.inventory.models import Warehouse
from apps.inventory.transfers import StockTransfer, StockTransferLine
from apps.planning.mrp import unusable_on_hand
from apps.sales.models import DeliveryLine

from .bales import Bale, break_bale, load
from .tests_bales import BaleTestCase
from .tests_orders import TODAY


class ABaledBagGoesOnlyAsItsBale(BaleTestCase):
    def setUp(self):
        super().setUp()
        self.sealed = self.bale()

    def write_off(self, lot, bags):
        account = Account.objects.get_or_create(code="6200", defaults={"name": "Shrinkage",
                                                                        "account_type": AccountType.EXPENSE})[0]
        reason = AdjustmentReason.objects.get_or_create(code="LOSS", defaults={"name": "Loss", "account": account})[0]
        adjustment = StockAdjustment.objects.create(adjustment_date=TODAY, warehouse=self.plant, reason=reason)
        StockAdjustmentLine.objects.create(adjustment=adjustment, item=self.bag, uom=self.pcs, lot=lot,
                                           quantity=-Decimal(bags))
        return adjustment

    def test_a_write_off_of_its_bags_is_refused_naming_the_bale(self):
        adjustment = self.write_off(self.b1, "1")
        with self.assertRaisesMessage(ValidationError, f"500 sealed in bale {self.sealed}"):
            adjustment.post()
        self.assertEqual(self.b1.on_hand_at(self.plant), Decimal("500"))

    def test_a_transfer_of_its_bags_is_refused(self):
        godown = Warehouse.objects.create(code="FG", name="Godown")
        transfer = StockTransfer.objects.create(transfer_date=TODAY, from_warehouse=self.plant, to_warehouse=godown)
        StockTransferLine.objects.create(transfer=transfer, item=self.bag, uom=self.pcs, lot=self.b2,
                                         quantity=Decimal("10"))
        with self.assertRaisesMessage(ValidationError, "sealed in bale"):
            transfer.post()
        self.assertEqual(self.b2.on_hand_at(self.plant), Decimal("500"))

    def test_a_loose_line_naming_its_batch_is_refused(self):
        delivery = self.delivery("10")
        DeliveryLine.objects.create(delivery=delivery, order_line=delivery.sales_order.lines.get(),
                                    warehouse=self.plant, lot=self.b1, quantity_shipped=Decimal("10"))
        with self.assertRaisesMessage(ValidationError, "sealed in bale"):
            delivery.post()

    def test_a_plan_naming_no_batch_chooses_the_loose_bundle_and_a_line_naming_it_ships(self):
        from apps.inventory.picking import plan_issue

        self.assertEqual([(lot, quantity) for lot, _bin, quantity in plan_issue(self.bag, self.plant, Decimal("100"))],
                         [(self.b3, Decimal("100"))])
        delivery = self.delivery("100")
        DeliveryLine.objects.create(delivery=delivery, order_line=delivery.sales_order.lines.get(),
                                    warehouse=self.plant, lot=self.b3, quantity_shipped=Decimal("100"))
        delivery.post()
        self.assertEqual([lot.on_hand_at(self.plant) for lot in (self.b1, self.b2, self.b3)],
                         [Decimal("500"), Decimal("500"), Decimal("300")])

    def test_loaded_its_own_line_ships_it_and_another_line_on_the_same_delivery_does_not(self):
        delivery = self.delivery("1010")
        load(delivery, [self.sealed])
        extra = DeliveryLine.objects.create(delivery=delivery, order_line=delivery.sales_order.lines.get(),
                                            warehouse=self.plant, lot=self.b1, quantity_shipped=Decimal("10"))
        with self.assertRaisesMessage(ValidationError, f"loaded on {delivery}"):
            delivery.post()
        extra.delete()
        self.assertEqual([row["problem"] for row in delivery.pick_list()], ["", ""])
        delivery.post()
        self.assertEqual(Bale.objects.get(pk=self.sealed.pk).status(), "shipped")
        self.assertEqual(self.b1.on_hand_at(self.plant), Decimal("0"))

    def test_broken_it_holds_nothing(self):
        break_bale(self.sealed, "Re-pressed")
        adjustment = self.write_off(self.b1, "1")
        adjustment.post()
        self.assertEqual(self.b1.on_hand_at(self.plant), Decimal("499"))

    def test_its_bags_still_cover_a_plan(self):
        self.assertEqual(unusable_on_hand(self.bag, self.plant, TODAY + datetime.timedelta(days=1)), Decimal("0"))

    def test_its_bags_expire_in_the_plan_as_bags_on_the_shelf_do(self):
        from apps.planning.mrp import expiring_unused

        type(self.b1).objects.filter(pk=self.b1.pk).update(expires_on=TODAY + datetime.timedelta(days=10))
        self.b1.refresh_from_db()
        rows = expiring_unused(self.bag, self.plant, TODAY, [])
        self.assertEqual([(row.date, row.quantity) for row in rows],
                         [(TODAY + datetime.timedelta(days=11), Decimal("500"))])
