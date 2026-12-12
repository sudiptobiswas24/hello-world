"""
Goods re-batched since they came in, sent back to the vendor from the receipt (O650). create_return asked for the
batch the line came in as: 10 received as L-1 and re-sorted into L-2 (6) and L-3 (4) were refused "Only 0 each of
batch L-1 on hand", and only a return typed in the admin could send them back. It now takes the line's own batch
first, then each batch re-made from it, in the order they were made and through later re-batches, by what each
holds where the goods are (GoodsReceiptLine.batches_at, rebatch.followed); what none holds stays on the line's own
batch and the shelf refuses it.

The figures are worked apart from the code in calc_g78/calc_o650.py: 10 at 5.00, and a re-batch carries the value
with the goods by quantity, so every sack is worth 5.00 whichever batch it is in.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import Sum
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, JournalLine
from apps.inventory.adjustments import AdjustmentDirection, AdjustmentReason, StockAdjustment, StockAdjustmentLine
from apps.inventory.models import Lot, StockMovement
from apps.manufacturing.rebatch import rebatch

from . import tests_inspection as inspection  # the module, so its test classes are not collected here again
from .models import GoodsReceipt, GoodsReceiptLine
from .tests_lifecycle import PurchasingLifecycleTestCase


class ReBatchedGoodsGoBackFromTheReceiptTests(PurchasingLifecycleTestCase):
    def setUp(self):
        super().setUp()
        self.item.refresh_from_db()
        self.item.tracking = "lot"
        self.item.save()
        self.lots = {code: Lot.objects.create(item=self.item, code=code) for code in ("L-1", "L-2", "L-3")}
        bought = self.make_order("10", "5")
        self.receipt = GoodsReceipt.objects.create(purchase_order=bought, receipt_date=datetime.date(2026, 1, 5))
        GoodsReceiptLine.objects.create(receipt=self.receipt, order_line=bought.lines.get(), lot=self.lots["L-1"],
                                        warehouse=self.warehouse, quantity_received=Decimal("10"))
        self.receipt.post()
        self.line = self.receipt.lines.get()

    def remade(self, taken, made, on=datetime.date(2026, 2, 5)):
        """Re-sort `taken` of the named batch into the {code: quantity} given, making any batch not made yet."""
        source, quantity = taken
        for code in made:
            if code not in self.lots:
                self.lots[code] = Lot.objects.create(item=self.item, code=code)
        return rebatch(self.item, self.warehouse, [(self.lots[source], Decimal(quantity))],
                       [(self.lots[code], Decimal(count)) for code, count in made.items()], "Re-sorted by width",
                       on_date=on)

    def back(self, quantity=None):
        quantities = None if quantity is None else {self.line: Decimal(quantity)}
        return self.receipt.create_return(debit_bills=False, quantities=quantities,
                                          on_date=datetime.date(2026, 2, 6))

    def balance(self, account):
        rows = JournalLine.objects.filter(account=account).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))

    def figures(self):
        shelf = {code: StockMovement.objects.filter(item=self.item, lot=lot).aggregate(q=Sum("quantity"))["q"]
                 for code, lot in self.lots.items()}
        return shelf, self.balance(self.inventory), self.balance(self.grni), self.line.quantity_returnable()

    def sent(self, back):
        return [(row.lot.code, row.quantity_received) for row in back.lines.order_by("pk")]

    def test_refused_where_a_batch_re_made_from_it_has_been_used_since(self):
        self.remade(("L-1", "10"), {"L-2": "6", "L-3": "4"})
        shrink = AdjustmentReason.objects.create(
            code="SHRINK", name="Shrinkage", direction=AdjustmentDirection.DECREASE,
            account=Account.objects.create(code="6200", name="Shrinkage", account_type=AccountType.EXPENSE))
        written_off = StockAdjustment.objects.create(adjustment_date=datetime.date(2026, 2, 6),
                                                     warehouse=self.warehouse, reason=shrink)
        StockAdjustmentLine.objects.create(adjustment=written_off, item=self.item, uom=self.uom,
                                           quantity=Decimal("-6"), lot=self.lots["L-2"])
        written_off.post()
        with self.assertRaisesMessage(ValidationError, "Only 0 each of batch L-1 on hand at WH1 - Main; cannot "
                                                       "send back 6"):
            self.back("10")
        self.assertEqual(self.figures(), ({"L-1": Decimal("0"), "L-2": Decimal("0"), "L-3": Decimal("4")},
                                          Decimal("20.00"), Decimal("-50.00"), Decimal("10")))

    def test_part_goes_back_as_the_first_batch_made(self):
        self.remade(("L-1", "10"), {"L-2": "6", "L-3": "4"})
        back = self.back("4")
        self.assertEqual(self.sent(back), [("L-2", Decimal("4"))])
        self.assertEqual(self.figures(), ({"L-1": Decimal("0"), "L-2": Decimal("2"), "L-3": Decimal("4")},
                                          Decimal("30.00"), Decimal("-30.00"), Decimal("6")))

    def test_all_goes_back_as_every_batch_made(self):
        self.remade(("L-1", "10"), {"L-2": "6", "L-3": "4"})
        back = self.back()
        self.assertEqual(self.sent(back), [("L-2", Decimal("6")), ("L-3", Decimal("4"))])
        self.assertEqual(self.figures(), ({"L-1": Decimal("0"), "L-2": Decimal("0"), "L-3": Decimal("0")},
                                          Decimal("0.00"), Decimal("0.00"), Decimal("0")))

    def test_its_own_batch_first_where_part_of_it_was_re_made(self):
        self.remade(("L-1", "6"), {"L-2": "3", "L-3": "3"})
        back = self.back("8")
        self.assertEqual(self.sent(back), [("L-1", Decimal("4")), ("L-2", Decimal("3")), ("L-3", Decimal("1"))])
        self.assertEqual(self.figures(), ({"L-1": Decimal("0"), "L-2": Decimal("0"), "L-3": Decimal("2")},
                                          Decimal("10.00"), Decimal("-10.00"), Decimal("2")))

    def test_its_own_batch_once_the_re_batch_is_voided(self):
        self.remade(("L-1", "10"), {"L-2": "6", "L-3": "4"}).void("Sorted wrong")
        back = self.back("4")
        self.assertEqual(self.sent(back), [("L-1", Decimal("4"))])
        self.assertEqual(self.figures(), ({"L-1": Decimal("6"), "L-2": Decimal("0"), "L-3": Decimal("0")},
                                          Decimal("30.00"), Decimal("-30.00"), Decimal("6")))

    def test_through_a_batch_re_made_again(self):
        self.remade(("L-1", "10"), {"L-2": "6", "L-3": "4"})
        self.remade(("L-3", "4"), {"L-4": "2", "L-5": "2"}, on=datetime.date(2026, 2, 6))
        back = self.back()
        self.assertEqual(self.sent(back), [("L-2", Decimal("6")), ("L-4", Decimal("2")), ("L-5", Decimal("2"))])
        self.assertEqual(self.figures(), ({code: Decimal("0") for code in ("L-1", "L-2", "L-3", "L-4", "L-5")},
                                          Decimal("0.00"), Decimal("0.00"), Decimal("0")))

    def test_over_the_api_as_warehouse_staff(self):
        self.remade(("L-1", "10"), {"L-2": "6", "L-3": "4"})
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("warehouse_staff")
        user.groups.add(Group.objects.get(name="Warehouse Staff"))
        client = APIClient()
        client.force_authenticate(user)
        answered = client.post(f"/api/purchasing/goods-receipts/{self.receipt.pk}/return_receipt/",
                               {"quantities": {str(self.line.pk): "4"}, "debit_bills": False,
                                "date": "2026-02-06"}, format="json")
        self.assertEqual(answered.status_code, 200, answered.content)
        self.assertEqual(self.figures(), ({"L-1": Decimal("0"), "L-2": Decimal("2"), "L-3": Decimal("4")},
                                          Decimal("30.00"), Decimal("-30.00"), Decimal("6")))


class RejectedGoodsReBatchedInTheBayGoBackTests(inspection.ARejectedBatchIsNotClearedTests):
    """
    reject() sends back through create_return, from the inspection step, and so takes the same split: ten drums of
    DR-7 received into the bay, re-sorted there into DR-8 (6) and DR-9 (4), rejected (g79's probe). The holds follow
    the batches made (quality.release, "re-made from a batch that is held"), so a re-batch launders nothing.
    """

    test_accepting_a_rejected_batch_is_refused_and_it_goes_back_instead = None  # the fixture's own, run there

    def test_go_back_as_the_batches_made_from_the_rejected_one(self):
        eight, nine = (Lot.objects.create(item=self.item, code=code) for code in ("DR-8", "DR-9"))
        rebatch(self.item, self.quarantine, [(self.drums, Decimal("10"))],
                [(eight, Decimal("6")), (nine, Decimal("4"))], "Split for drums", on_date=datetime.date(2026, 1, 6))
        back = self.receipt.reject(note="Melt flow 4.2", debit_bills=False)
        self.assertEqual([(row.lot.code, row.quantity_received) for row in back.lines.order_by("pk")],
                         [("DR-8", Decimal("6")), ("DR-9", Decimal("4"))])
        self.assertEqual({lot.code: lot.on_hand_at(self.quarantine) for lot in (self.drums, eight, nine)},
                         {"DR-7": Decimal("0"), "DR-8": Decimal("0"), "DR-9": Decimal("0")})

