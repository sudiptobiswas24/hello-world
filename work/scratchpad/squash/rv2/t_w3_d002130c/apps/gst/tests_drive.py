"""
What driving the GST screens found, asked through the API as the people who use them (drive gst1, gst2).
"""

import datetime

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from .tests import D
from .tests_itc import LedgerTestCase


class DriveApiTestCase(LedgerTestCase):
    def as_(self, role):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(role.replace(" ", ""), password="x")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client


class BillLineSearchTests(DriveApiTestCase):
    def test_a_line_is_found_by_its_bill_number_supplier_or_item_and_named_by_its_bill(self):
        # Drive gst2: ?search= was ignored, so every term listed the same first lines.
        bills = [self.bill_on(self.vendor, str(1000 + n), datetime.date(2026, 11, 1 + n)) for n in range(10)]
        officer = self.as_("GST Officer")
        found = officer.get("/api/purchasing/bill-lines/", {"search": bills[-1].number, "page_size": 8})
        self.assertEqual(found.status_code, 200, found.content)
        self.assertEqual([(row["bill"], row["bill_number"], row["vendor_name"]) for row in found.json()],
                         [(bills[-1].pk, bills[-1].number, self.vendor.name)])
        by_supplier = officer.get("/api/purchasing/bill-lines/", {"search": self.vendor.name, "page_size": 50})
        self.assertEqual(len(by_supplier.json()), 10)
        self.assertEqual(officer.get("/api/purchasing/bill-lines/", {"search": "no such thing"}).json(), [])


class LateIntoTests(DriveApiTestCase):
    def test_a_draft_dated_in_a_filed_month_says_where_a_late_post_reports_it(self):
        # Drive gst1: the screen had no way to know a late post was the way, nor where it would go.
        from apps.purchasing.models import Bill, BillLine

        bill = Bill.objects.create(vendor=self.vendor, bill_date=datetime.date(2026, 10, 28), payable_account=self.ap,
                                   reference="SPAR/2610/031")
        line = BillLine.objects.create(bill=bill, item=self.sack, quantity=D("1"), unit_price=D("5760"),
                                       expense_account=self.expense)
        line.taxes.set(self.pair)
        clerk = self.as_("AP Manager")
        self.assertEqual(clerk.get(f"/api/purchasing/bills/{bill.pk}/").json()["late_into"], "")
        self.file("2026-10")
        now = f"{timezone.localdate():%Y-%m}"
        self.assertEqual(clerk.get(f"/api/purchasing/bills/{bill.pk}/").json()["late_into"], now)
        refused = clerk.post(f"/api/purchasing/bills/{bill.pk}/post_bill/", {}, format="json")
        self.assertEqual(refused.status_code, 400)
        posted = clerk.post(f"/api/purchasing/bills/{bill.pk}/post_bill/", {"late": True}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual((posted.json()["reported_in"], posted.json()["late_into"]), (now, ""))
