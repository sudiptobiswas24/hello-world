"""
O727: a sale or purchase dated in a month whose GST return is filed is not posted into it. A supplier's
invoice received late is posted as late: reported, and its credit claimed, in this month's return.
Figures from /home/user/work/calc_w1-gst/itc_ledger.py (the 2,000 bill: 180.00 + 180.00).
"""

import datetime

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import PartyRole
from apps.purchasing.models import Bill, BillLine
from apps.sales.models import Invoice

from .returns import gstr3b, month, reported
from .tests import D, gstin
from .tests_itc import LedgerTestCase

LATE_DAY = datetime.date(2026, 9, 15)


def this_month():
    return f"{timezone.localdate():%Y-%m}"


class APostIntoAFiledReturnIsRefusedTests(LedgerTestCase):
    def buyer(self):
        return self.party("BUY", gstin=gstin("27AAACB1234K1Z"), gst_registration="regular")

    def test_a_sale_dated_in_a_month_whose_gstr1_is_filed_is_refused(self):
        buyer = self.buyer()
        self.file("2026-09", name="gstr1")
        with self.assertRaisesMessage(ValidationError, "in GSTR-1 2026-09, filed on 20-10-2026: a document is not "
                                                       "posted into a return already filed"):
            self.sell(buyer, "1000", day=datetime.date(2026, 9, 25))
        self.assertFalse(Invoice.objects.filter(posted=True).exists())
        self.assertEqual(self.sell(buyer, "1000", day=datetime.date(2026, 10, 1)).reported_in, "2026-10")

    def test_and_one_whose_gstr3b_alone_is_filed(self):
        buyer = self.buyer()
        self.file("2026-09")
        with self.assertRaisesMessage(ValidationError, "in GSTR-3B 2026-09"):
            self.sell(buyer, "1000", day=datetime.date(2026, 9, 25))

    def test_a_bill_dated_in_a_filed_3b_is_refused_unless_posted_late(self):
        self.file("2026-09")
        with self.assertRaisesMessage(ValidationError, "is posted as late: it is reported, and its credit "
                                                       f"claimed, in {this_month()}"):
            self.bill_on(self.vendor, "2000", LATE_DAY)
        self.assertFalse(Bill.objects.filter(posted=True).exists())

        late = self.bill_on(self.vendor, "2000", LATE_DAY, late=True)
        self.assertEqual(late.reported_in, this_month())
        self.show_in_2b("2026-09", late)
        # Claimed in this month's return; September as filed and October are not moved.
        self.assertEqual(gstr3b(*month(this_month()))["4A5"]["cgst"], D("180.00"))
        self.assertEqual(gstr3b(*month("2026-10"))["4A5"]["cgst"], D("0"))
        self.assertEqual(reported("gstr3b", "2026-09")["4A5"]["cgst"], D("0"))

    def test_a_late_bill_is_in_this_months_tables_not_its_own_months(self):
        backyard = self.party("BACK", role=PartyRole.VENDOR, gst_registration="unregistered")
        self.file("2026-09")
        self.bill_on(backyard, "700", LATE_DAY, taxes=[], late=True)
        self.assertEqual(gstr3b(*month(this_month()))["5"], {"inter": D("0"), "intra": D("700.00")})
        self.assertEqual(gstr3b(*month("2026-09"))["5"], {"inter": D("0"), "intra": D("0")})

    def test_a_bill_whose_month_has_only_its_gstr1_filed_is_reported_in_its_own_month(self):
        self.file("2026-09", name="gstr1")
        bill = self.bill_on(self.vendor, "2000", LATE_DAY, late=True)
        self.assertEqual(bill.reported_in, "2026-09")

    def test_late_has_no_month_to_go_to_when_this_months_3b_is_filed_too(self):
        self.file("2026-09")
        from apps.accounting.gst import GstReturnFiled

        # Every month to this one, in their order: the portal takes none before the month before's (s.39(10)).
        from .returns import _month_before

        between, period = [], this_month()
        while _month_before(period) > "2026-09":
            period = _month_before(period)
            between.insert(0, period)
        for period in [*between, this_month()]:
            GstReturnFiled.objects.create(return_name="gstr3b", period=period, filed_on=timezone.localdate())
        with self.assertRaisesMessage(ValidationError, f"GSTR-3B {this_month()} is filed as well"):
            self.bill_on(self.vendor, "2000", LATE_DAY, late=True)

    def test_through_the_api_as_the_ap_manager(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap")
        user.groups.add(Group.objects.get(name="AP Manager"))
        client = APIClient()
        client.force_authenticate(user)
        self.file("2026-09")
        bill = Bill.objects.create(vendor=self.vendor, bill_date=LATE_DAY, payable_account=self.ap,
                                   reference="LATE/1")
        line = BillLine.objects.create(bill=bill, item=self.sack, quantity=D("1"), unit_price=D("2000"),
                                       expense_account=self.expense)
        line.taxes.set(self.pair)
        url = f"/api/purchasing/bills/{bill.pk}/post_bill/"

        refused = client.post(url, {}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("is posted as late", refused.content.decode())
        posted = client.post(url, {"late": "true"}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        bill.refresh_from_db()
        self.assertEqual((bill.posted, bill.reported_in), (True, this_month()))
