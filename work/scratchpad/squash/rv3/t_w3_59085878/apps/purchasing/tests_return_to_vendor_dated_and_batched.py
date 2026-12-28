"""
A return to the vendor typed in (O647, O648). The goods receipt admin offers `reverses` and its line inline
`reverses_line`, and the API posts the draft. create_return dated a return by correction_date and sent back the
line's own batch; post() asked neither, so a return dated the day before its goods came, or a year on, posted
with its entry on that day, and 4 of PL-2 went back under PL-1's line while PL-1 kept all 10 on the shelf. Both
are asked as it posts now; a batch re-made from the line's (a re-batch) is the same goods under a new code and
goes back under it.

The figures are worked apart from the code in calc_g77/calc_o647_o648.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import Sum
from django.utils import timezone
from rest_framework.test import APIClient

from apps.inventory.models import Lot, StockMovement
from apps.manufacturing.rebatch import rebatch

from .models import GoodsReceipt, GoodsReceiptLine
from .tests_lifecycle import PurchasingLifecycleTestCase

SAME = object()


def by_hand(receipt, quantity, on, lot=SAME, naming=True):
    """A return of `receipt`'s one line as the admin builds one: dated `on`, naming the line or not."""
    back = GoodsReceipt.objects.create(purchase_order=receipt.purchase_order, reverses=receipt, receipt_date=on)
    line = receipt.lines.get()
    GoodsReceiptLine.objects.create(receipt=back, order_line=line.order_line, warehouse=line.warehouse,
                                    reverses_line=line if naming else None, lot=line.lot if lot is SAME else lot,
                                    quantity_received=Decimal(quantity))
    return back


def posted_over_the_api(back):
    call_command("setup_roles", verbosity=0)
    user = User.objects.create_user("warehouse_staff")
    user.groups.add(Group.objects.get(name="Warehouse Staff"))
    client = APIClient()
    client.force_authenticate(user)
    return client.post(f"/api/purchasing/goods-receipts/{back.pk}/post_receipt/", {}, format="json")


class AReturnToTheVendorIsDatedAsACorrectionTests(PurchasingLifecycleTestCase):
    def received(self):
        bought = self.make_order("10", "5")
        return bought.lines.get(), self.receive(bought, "10")

    def test_not_the_day_before_its_goods_came(self):
        line, receipt = self.received()
        with self.assertRaisesMessage(ValidationError, f"{receipt.number} is not returned on 2026-01-04: the goods "
                                                       "came in on 2026-01-05."):
            by_hand(receipt, "4", datetime.date(2026, 1, 4)).post()
        self.assertEqual(line.quantity_received(), Decimal("10"))

    def test_not_on_a_day_still_to_come(self):
        line, receipt = self.received()
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaisesMessage(ValidationError, f"{receipt.number} is not returned on {tomorrow}: that day "
                                                       "has not come."):
            by_hand(receipt, "4", tomorrow).post()
        self.assertEqual(line.quantity_received(), Decimal("10"))

    def test_on_the_day_its_goods_came_or_today(self):
        for day in (datetime.date(2026, 1, 5), timezone.localdate()):
            with self.subTest(day=day):
                line, receipt = self.received()
                back = by_hand(receipt, "4", day)
                back.post()
                back.refresh_from_db()
                self.assertEqual((back.receipt_date, back.journal_entry.date, line.quantity_received()),
                                 (day, day, Decimal("6")))

    def test_refused_over_the_api_as_warehouse_staff(self):
        line, receipt = self.received()
        back = by_hand(receipt, "4", datetime.date(2026, 1, 4))
        posted = posted_over_the_api(back)
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn(f"{receipt.number} is not returned on 2026-01-04", posted.content.decode())
        back.refresh_from_db()
        self.assertEqual((back.posted, line.quantity_received()), (False, Decimal("10")))


class AReturnToTheVendorSendsBackTheBatchItsGoodsCameInAsTests(PurchasingLifecycleTestCase):
    def setUp(self):
        super().setUp()
        self.item.refresh_from_db()
        self.item.tracking = "lot"
        self.item.save()
        self.first, self.second = (Lot.objects.create(item=self.item, code=code) for code in ("PL-1", "PL-2"))
        self.bought = self.make_order("20", "5")
        self.receipts = [self.received_as(lot) for lot in (self.first, self.second)]

    def received_as(self, lot):
        receipt = GoodsReceipt.objects.create(purchase_order=self.bought, receipt_date=datetime.date(2026, 1, 5))
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=self.bought.lines.get(), lot=lot,
                                        warehouse=self.warehouse, quantity_received=Decimal("10"))
        receipt.post()
        return receipt

    def figures(self):
        shelf = {lot.code: StockMovement.objects.filter(item=self.item, lot=lot).aggregate(q=Sum("quantity"))["q"]
                 for lot in (self.first, self.second)}
        return shelf, self.receipts[0].lines.get().quantity_returnable()

    def refused(self, lot, naming=True):
        first = self.receipts[0]
        sent = f"batch {lot.code}" if lot else "no batch"
        with self.assertRaisesMessage(ValidationError, f"{self.bought.lines.get().label()} came in on {first.number} "
                                                       f"as batch PL-1; this return sends back {sent}."):
            by_hand(first, "4", datetime.date(2026, 1, 7), lot=lot, naming=naming).post()
        self.assertEqual(self.figures(), ({"PL-1": Decimal("10"), "PL-2": Decimal("10")}, Decimal("10")))

    def test_not_another_batch_under_its_line(self):
        self.refused(self.second)

    def test_not_without_a_batch_under_its_line(self):
        self.refused(None)

    def test_naming_no_line_not_a_batch_its_receipt_did_not_bring(self):
        self.refused(self.second, naming=False)

    def test_its_own_batch_naming_its_line(self):
        by_hand(self.receipts[0], "4", datetime.date(2026, 1, 7)).post()
        self.assertEqual(self.figures(), ({"PL-1": Decimal("6"), "PL-2": Decimal("10")}, Decimal("6")))

    def test_its_own_batch_naming_no_line(self):
        by_hand(self.receipts[0], "4", datetime.date(2026, 1, 7), naming=False).post()
        self.assertEqual(self.figures(), ({"PL-1": Decimal("6"), "PL-2": Decimal("10")}, Decimal("6")))

    def test_refused_over_the_api_as_warehouse_staff(self):
        back = by_hand(self.receipts[0], "4", datetime.date(2026, 1, 7), lot=self.second)
        posted = posted_over_the_api(back)
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("as batch PL-1; this return sends back batch PL-2.", posted.content.decode())
        back.refresh_from_db()
        self.assertEqual((back.posted, *self.figures()),
                         (False, {"PL-1": Decimal("10"), "PL-2": Decimal("10")}, Decimal("10")))


class AReMadeBatchGoesBackUnderTheLineItWasMadeFromTests(PurchasingLifecycleTestCase):
    """L-1 (10) re-sorted into L-2 (6) and L-3 (4), typed in; create_return sends them back so too since O650."""

    def setUp(self):
        super().setUp()
        self.item.refresh_from_db()
        self.item.tracking = "lot"
        self.item.save()
        self.first, self.six, self.four = (Lot.objects.create(item=self.item, code=code)
                                           for code in ("L-1", "L-2", "L-3"))
        bought = self.make_order("10", "5")
        self.receipt = GoodsReceipt.objects.create(purchase_order=bought, receipt_date=datetime.date(2026, 1, 5))
        GoodsReceiptLine.objects.create(receipt=self.receipt, order_line=bought.lines.get(), lot=self.first,
                                        warehouse=self.warehouse, quantity_received=Decimal("10"))
        self.receipt.post()
        rebatch(self.item, self.warehouse, [(self.first, Decimal("10"))],
                [(self.six, Decimal("6")), (self.four, Decimal("4"))], "Re-sorted by width",
                on_date=datetime.date(2026, 2, 5))

    def figures(self):
        shelf = {lot.code: StockMovement.objects.filter(item=self.item, lot=lot).aggregate(q=Sum("quantity"))["q"]
                 for lot in (self.first, self.six, self.four)}
        return shelf, self.receipt.lines.get().quantity_returnable()

    def test_goes_back_as_a_batch_made_from_it(self):
        by_hand(self.receipt, "4", datetime.date(2026, 2, 6), lot=self.four).post()
        self.assertEqual(self.figures(), ({"L-1": Decimal("0"), "L-2": Decimal("6"), "L-3": Decimal("0")},
                                          Decimal("6")))

    def test_not_as_a_batch_not_made_from_it(self):
        stranger = Lot.objects.create(item=self.item, code="PL-9")
        with self.assertRaisesMessage(ValidationError, f"came in on {self.receipt.number} as batch L-1, re-made "
                                                       "since as L-2, L-3; this return sends back batch PL-9."):
            by_hand(self.receipt, "4", datetime.date(2026, 2, 6), lot=stranger).post()
        self.assertEqual(self.figures(), ({"L-1": Decimal("0"), "L-2": Decimal("6"), "L-3": Decimal("4")},
                                          Decimal("10")))
