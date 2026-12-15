"""
A return to the vendor typed in by hand (O645), the mirror of the
customer's return: create_return held it to what was left of each line,
and posting asked only whether the shelf had the goods, so with other
goods on it 20 went back off a receipt of 10. Posting now asks every
return what is left of its line and of its receipt's share of the order
line (refuse_taking_back_past_what_came).

The numbers are worked apart from the code in calc_g76/calc_o645.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .models import GoodsReceipt, GoodsReceiptLine
from .tests_lifecycle import PurchasingLifecycleTestCase


def by_hand(receipt, quantity, naming=True):
    """A return of `receipt` as one is typed in: one line, naming the line or not."""
    back = GoodsReceipt.objects.create(purchase_order=receipt.purchase_order, reverses=receipt,
                                       receipt_date=datetime.date(2026, 1, 7))
    line = receipt.lines.get()
    GoodsReceiptLine.objects.create(receipt=back, order_line=line.order_line, warehouse=line.warehouse,
                                    reverses_line=line if naming else None, quantity_received=Decimal(quantity))
    return back


class AReturnToTheVendorTypedInByHandSendsBackOnlyWhatIsLeftTests(PurchasingLifecycleTestCase):
    def two_receipts(self):
        bought = self.make_order("20", "5")
        first = self.receive(bought, "10")
        self.receive(bought, "10")
        return bought.lines.get(), first

    def figures(self, line):
        return line.quantity_received(), self.item.on_hand_at(self.warehouse)

    def test_no_more_of_a_line_than_it_received_with_other_goods_on_the_shelf(self):
        line, first = self.two_receipts()
        with self.assertRaisesMessage(ValidationError, f"Only 10 of {line.label()} on {first} is left to take "
                                                       "back; this return takes back 15."):
            by_hand(first, "15").post()
        self.assertEqual(self.figures(line), (Decimal("20"), Decimal("20")))

    def test_a_receipt_sent_back_in_full_sends_nothing_more_naming_no_line(self):
        line, first = self.two_receipts()
        first.create_return(debit_bills=False)
        self.assertEqual(self.figures(line), (Decimal("10"), Decimal("10")))
        with self.assertRaisesMessage(ValidationError, f"Only 0 of {line.label()} on {first} is left to take "
                                                       "back; this return takes back 5."):
            by_hand(first, "5", naming=False).post()
        self.assertEqual(self.figures(line), (Decimal("10"), Decimal("10")))

    def test_what_a_return_naming_no_line_sent_back_is_not_offered_again(self):
        line, first = self.two_receipts()
        by_hand(first, "4", naming=False).post()
        self.assertEqual(self.figures(line), (Decimal("16"), Decimal("16")))
        self.assertEqual(first.lines.get().quantity_returnable(), Decimal("6"))
        first.create_return(debit_bills=False)
        self.assertEqual(self.figures(line), (Decimal("10"), Decimal("10")))

    def test_refused_over_the_api_as_warehouse_staff(self):
        line, first = self.two_receipts()
        back = by_hand(first, "15")
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("warehouse_staff")
        user.groups.add(Group.objects.get(name="Warehouse Staff"))
        client = APIClient()
        client.force_authenticate(user)
        posted = client.post(f"/api/purchasing/goods-receipts/{back.pk}/post_receipt/", {}, format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("is left to take back", posted.content.decode())
        back.refresh_from_db()
        self.assertEqual((back.posted, *self.figures(line)), (False, Decimal("20"), Decimal("20")))
