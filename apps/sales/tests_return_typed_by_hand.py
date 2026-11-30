"""
A customer return made other than by create_return (O645). No screen, API or admin makes one (O649): the
delivery's `reverses` is read-only in both and `reverses_line` is in neither, and create_return posts what it
builds at once. post() holds such a return all the same, as CLAUDE.md asks a rule to be held where it cannot be
walked round; a goods receipt's return, which the admin does let be typed in, is held by the same check.

create_return held a return to what was left of each line it named, and
posting held it to nothing: return_plan read a line whose every batch had
gone home as one with nothing behind it, so a line returned in full was
returned again and the shelf gained ten that never came back; and a return
naming no line took fifteen back off a delivery of ten. Posting now asks
every return what is left, by its line and by its delivery's share of the
order line (refuse_taking_back_past_what_came), the receipt's return to its
vendor alike.

The numbers are worked apart from the code in calc_g76/calc_o645.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .models import Delivery, DeliveryLine
from .tests_base import SalesTestCase


def by_hand(delivery, quantity, naming=True, on=datetime.date(2026, 3, 5)):
    """A return of `delivery` built in code: one line, naming the line or not, dated `on`."""
    back = Delivery.objects.create(sales_order=delivery.sales_order, reverses=delivery, delivery_date=on)
    line = delivery.lines.get()
    DeliveryLine.objects.create(delivery=back, order_line=line.order_line, warehouse=line.warehouse,
                                reverses_line=line if naming else None, quantity_shipped=Decimal(quantity))
    return back


class AReturnTypedInByHandTakesBackOnlyWhatIsLeftTests(SalesTestCase):
    def delivered(self):
        sold = self.make_order("10", "100")
        return sold.lines.get(), self.ship(sold, "10")

    def figures(self, line):
        return line.quantity_shipped(), self.item.on_hand_at(self.warehouse)

    def test_a_line_returned_in_full_is_not_returned_again(self):
        line, delivery = self.delivered()
        delivery.create_return(credit_invoices=False)
        self.assertEqual(self.figures(line), (Decimal("0"), Decimal("500")))
        with self.assertRaisesMessage(ValidationError, f"Only 0 of {line.label()} on {delivery} is left to take "
                                                       "back; this return takes back 10."):
            by_hand(delivery, "10").post()
        self.assertEqual(self.figures(line), (Decimal("0"), Decimal("500")))

    def test_a_return_naming_no_line_takes_back_no_more_than_the_delivery_moved(self):
        line, delivery = self.delivered()
        with self.assertRaisesMessage(ValidationError, f"Only 10 of {line.label()} on {delivery} is left to take "
                                                       "back; this return takes back 15."):
            by_hand(delivery, "15", naming=False).post()
        self.assertEqual(self.figures(line), (Decimal("10"), Decimal("490")))

    def test_what_a_return_naming_no_line_took_is_not_offered_again(self):
        line, delivery = self.delivered()
        by_hand(delivery, "4", naming=False).post()
        self.assertEqual(self.figures(line), (Decimal("6"), Decimal("494")))
        self.assertEqual(delivery.lines.get().quantity_returnable(), Decimal("6"))
        delivery.create_return(credit_invoices=False)
        self.assertEqual(self.figures(line), (Decimal("0"), Decimal("500")))
        with self.assertRaisesMessage(ValidationError, "Only 0 of"):
            by_hand(delivery, "1", naming=False).post()

    def test_a_line_of_another_delivery_is_not_returned_here(self):
        line, delivery = self.delivered()
        other = self.ship(self.make_order("10", "100"), "10")
        back = by_hand(delivery, "1")
        back.lines.update(reverses_line=other.lines.get())
        with self.assertRaisesMessage(ValidationError, f"is on {other}; this return takes back {delivery}"):
            back.post()
        self.assertEqual(self.figures(line), (Decimal("10"), Decimal("480")))

    def test_refused_over_the_api_as_warehouse_staff(self):
        line, delivery = self.delivered()
        delivery.create_return(credit_invoices=False)
        back = by_hand(delivery, "10")
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("warehouse_staff")
        user.groups.add(Group.objects.get(name="Warehouse Staff"))
        client = APIClient()
        client.force_authenticate(user)
        posted = client.post(f"/api/sales/deliveries/{back.pk}/post_delivery/", {}, format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("is left to take back", posted.content.decode())
        back.refresh_from_db()
        self.assertEqual((back.posted, *self.figures(line)), (False, Decimal("0"), Decimal("500")))

    def test_not_dated_before_its_goods_went_out(self):
        """O647's mirror: create_return dates a return today, or on the delivery's day while that is to come."""
        line, delivery = self.delivered()
        with self.assertRaisesMessage(ValidationError, f"{delivery.number} is not taken back on 2026-03-02: it went "
                                                       "out on 2026-03-03."):
            by_hand(delivery, "4", on=datetime.date(2026, 3, 2)).post()
        self.assertEqual(self.figures(line), (Decimal("10"), Decimal("490")))
        back = by_hand(delivery, "4", on=datetime.date(2026, 3, 3))
        back.post()
        back.refresh_from_db()
        self.assertEqual((back.delivery_date, *self.figures(line)),
                         (datetime.date(2026, 3, 3), Decimal("6"), Decimal("494")))
