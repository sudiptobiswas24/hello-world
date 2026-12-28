"""
A customer-material return and a return to stores, dated as corrections (O655, O656).

Each took its date as given. A customer-material return went back ten days before the receipt it returns against
came in, or was numbered in a year still to come (CMX-2027-00001); a return to stores dated before its issue
credited the run's work in progress before the issue had debited it. Each is dated now by correction_date from
what it corrects, as the gate pass's return is: never before, nor on a day still to come.

The days are worked apart from the code in calc_g80/calc_o655_o656.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from . import tests_inward as inward  # the modules, so their test classes are not collected here again
from . import tests_orders as orders
from .inward import CustomerMaterialReturn, CustomerMaterialReturnLine
from .orders import IssueDirection, MaterialIssue, MaterialIssueLine


def as_(role):
    call_command("setup_roles", verbosity=0)
    user, _ = User.objects.get_or_create(username=role.replace(" ", "_").lower())
    user.groups.add(Group.objects.get(name=role))
    client = APIClient()
    client.force_authenticate(user)
    return client


class ACustomerMaterialReturnIsDatedAsACorrectionTests(inward.InwardTestCase):
    def back_on(self, receipt, day, quantity="200"):
        sent = CustomerMaterialReturn.objects.create(customer=self.sunrise, warehouse=self.held, returned_on=day)
        CustomerMaterialReturnLine.objects.create(material_return=sent, receipt_line=receipt.lines.get(),
                                                  quantity=Decimal(quantity))
        return sent

    def refused(self, day, sentence):
        receipt = self.receive()
        with self.assertRaisesMessage(ValidationError, sentence.format(receipt=receipt.number)):
            self.back_on(receipt, day).post()
        self.assertEqual((self.virgin.on_hand_at(self.held), receipt.lines.get().returned()),
                         (Decimal("5000"), Decimal("0")))

    def test_not_before_its_material_came_in(self):
        self.refused(datetime.date(2026, 5, 24), "{receipt} is not returned on 2026-05-24: it came in on 2026-05-25.")

    def test_not_on_a_day_still_to_come(self):
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        self.refused(tomorrow, f"{{receipt}} is not returned on {tomorrow}: that day has not come.")

    def test_on_the_day_it_came_in_or_today(self):
        for index, day in enumerate((inward.ARRIVED, timezone.localdate())):
            with self.subTest(day=day):
                receipt = self.receive(challan=f"SC/{200 + index}")
                sent = self.back_on(receipt, day)
                sent.post()
                sent.refresh_from_db()
                self.assertEqual((sent.posted, sent.returned_on, receipt.lines.get().returned()),
                                 (True, day, Decimal("200")))

    def test_refused_over_the_api_as_the_stores_manager(self):
        receipt = self.receive()
        sent = self.back_on(receipt, datetime.date(2026, 5, 24))
        posted = as_("Stores Manager").post(f"/api/manufacturing/customer-material-returns/{sent.pk}/post/")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn(f"{receipt.number} is not returned on 2026-05-24", posted.content.decode())
        sent.refresh_from_db()
        self.assertEqual((sent.posted, self.virgin.on_hand_at(self.held)), (False, Decimal("5000")))


class AReturnToStoresIsDatedAsACorrectionTests(orders.RunTestCase):
    def setUp(self):
        super().setUp()
        self.run_ = self.order()
        self.run_.release(orders.TODAY)
        self.drawn = self.issue(self.run_, [(self.virgin, "10")])
        self.drawn.post()

    def back_on(self, day, quantity="4"):
        back = MaterialIssue.objects.create(work_order=self.run_, direction=IssueDirection.RETURN, issue_date=day,
                                            warehouse=self.plant)
        MaterialIssueLine.objects.create(issue=back, item=self.virgin, quantity=Decimal(quantity), uom=self.kg,
                                         line_number=1, returns_line=self.drawn.lines.get())
        return back

    def figures(self):
        return self.run_.wip_balance(), self.virgin.on_hand_at(self.plant)

    def refused(self, day, sentence):
        before = self.figures()
        with self.assertRaisesMessage(ValidationError, sentence.format(issue=self.drawn.number)):
            self.back_on(day).post()
        self.assertEqual(self.figures(), before)

    def test_not_before_it_was_issued(self):
        self.refused(datetime.date(2026, 5, 31), "{issue} is not returned on 2026-05-31: it was issued on 2026-06-01.")

    def test_not_on_a_day_still_to_come(self):
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        self.refused(tomorrow, f"{{issue}} is not returned on {tomorrow}: that day has not come.")

    def test_on_the_day_it_was_issued_or_today(self):
        for day in (orders.TODAY, timezone.localdate()):
            with self.subTest(day=day):
                back = self.back_on(day, quantity="2")
                back.post()
                back.refresh_from_db()
                self.assertEqual((back.posted, back.issue_date, back.journal_entry.date), (True, day, day))

    def test_refused_over_the_api_as_the_production_supervisor(self):
        back = self.back_on(datetime.date(2026, 5, 31))
        before = self.figures()
        posted = as_("Production Supervisor").post(f"/api/manufacturing/material-issues/{back.pk}/post/", {},
                                                   format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn(f"{self.drawn.number} is not returned on 2026-05-31", posted.content.decode())
        back.refresh_from_db()
        self.assertEqual((back.posted, *self.figures()), (False, *before))
