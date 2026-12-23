"""
The input-tax-credit ledger (itc.py): each purchase document's credit claimed in one GSTR-3B, kept as
a fact when that return's filing is recorded. Figures from /home/user/work/calc_w1-gst/itc_ledger.py.
"""

import datetime

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.gst import GstReturnFiled
from apps.core.models import PartyRole

from .itc import CreditClaim
from .returns import gstr3b, month, reported
from .tests import D, GstReturnTestCase, gstin

SEPTEMBER = month("2026-09")
OCTOBER = month("2026-10")


class LedgerTestCase(GstReturnTestCase):
    def setUp(self):
        super().setUp()
        self.vendor = self.party("VREG", role=PartyRole.VENDOR, gstin=gstin("27AABCV1234F1Z"),
                                 gst_registration="regular")
        self.far = self.party("VFAR", role=PartyRole.VENDOR, gstin=gstin("29AABCF1234F1Z"),
                              gst_registration="regular", gst_state="29")

    def bill_on(self, vendor, price, day, taxes=None, **post):
        from apps.purchasing.models import Bill, BillLine

        from .tests import INVOICE_NUMBERS

        bill = Bill.objects.create(vendor=vendor, bill_date=day, payable_account=self.ap,
                                   reference=f"INV/{next(INVOICE_NUMBERS)}")
        line = BillLine.objects.create(bill=bill, item=self.sack, quantity=D("1"), unit_price=D(price),
                                       expense_account=self.expense)
        line.taxes.set(self.pair if taxes is None else taxes)
        bill.post(**post)
        return bill

    def file(self, period, name="gstr3b"):
        start, end = month(period)
        return GstReturnFiled.objects.create(return_name=name, period=period,
                                             filed_on=end + datetime.timedelta(days=20))


class TheMonthItIsClaimedInIsKeptTests(LedgerTestCase):
    def test_filing_the_3b_writes_down_what_it_claimed(self):
        bill = self.bill_on(self.vendor, "10000", datetime.date(2026, 9, 10))
        filing = self.file("2026-09")

        claim = CreditClaim.objects.get()
        self.assertEqual((claim.bill, claim.filing, claim.period, claim.table),
                         (bill, filing, "2026-09", "4A5"))
        self.assertEqual(claim.figures(), {"igst": D("0"), "cgst": D("900.00"), "sgst": D("900.00"),
                                           "cess": D("0")})
        # Read back as filed, and October does not claim it again.
        self.assertEqual(reported("gstr3b", "2026-09")["4A5"]["cgst"], D("900.00"))
        self.assertEqual(gstr3b(*OCTOBER)["4A5"]["cgst"], D("0"))

    def test_a_bill_booked_after_its_month_was_filed_is_claimed_in_the_next_open_month(self):
        self.bill_on(self.vendor, "10000", datetime.date(2026, 9, 10))
        self.file("2026-09")
        late = self.bill_on(self.vendor, "2000", datetime.date(2026, 9, 15), **self.late())
        self.bill_on(self.far, "5000", datetime.date(2026, 10, 5), taxes=[self.igst])

        october = gstr3b(*OCTOBER)
        self.assertEqual(october["4A5"], {"igst": D("900.00"), "cgst": D("180.00"), "sgst": D("180.00"),
                                          "cess": D("0")})
        # September as filed is not moved by it.
        self.assertEqual(reported("gstr3b", "2026-09")["4A5"]["cgst"], D("900.00"))
        self.file("2026-10")
        self.assertEqual(CreditClaim.objects.get(bill=late).period, "2026-10")
        self.assertEqual(gstr3b(*month("2026-11"))["4A5"]["cgst"], D("0"))

    def late(self):
        return {}

    def test_a_claim_is_not_edited_or_deleted(self):
        self.bill_on(self.vendor, "10000", datetime.date(2026, 9, 10))
        self.file("2026-09")
        claim = CreditClaim.objects.get()
        claim.cgst = D("1")
        with self.assertRaisesMessage(ValidationError, "kept as claimed"):
            claim.save()
        with self.assertRaisesMessage(ValidationError, "kept as claimed"):
            claim.delete()

    def test_a_month_filed_before_the_ledger_keeps_what_it_claimed_then(self):
        from .models import FiledReturnFigures

        self.bill_on(self.vendor, "10000", datetime.date(2026, 9, 10))
        filing = self.file("2026-09")
        # As a filing recorded before the ledger: its figures kept without the list of what it claimed.
        CreditClaim.objects.all()._raw_delete(CreditClaim.objects.db)
        record = FiledReturnFigures.objects.get(filing=filing)
        figures = dict(record.figures)
        figures.pop("itc")
        FiledReturnFigures.objects.filter(pk=record.pk).update(figures=figures)

        self.assertEqual(gstr3b(*OCTOBER)["4A5"]["cgst"], D("0"))
        self.assertEqual(gstr3b(*SEPTEMBER)["4A5"]["cgst"], D("900.00"))


class TheLedgerThroughTheApiTests(LedgerTestCase):
    def test_the_officer_reads_the_months_claims_and_no_one_else(self):
        call_command("setup_roles", verbosity=0)
        bill = self.bill_on(self.vendor, "10000", datetime.date(2026, 9, 10))
        self.file("2026-09")

        def as_(role):
            user = User.objects.create_user(role.replace(" ", "_"))
            user.groups.add(Group.objects.get(name=role))
            client = APIClient()
            client.force_authenticate(user)
            return client

        officer = as_("GST Officer")
        response = officer.get("/api/gst/itc/?from=2026-04&to=2026-12")
        self.assertEqual(response.status_code, 200, response.content)
        (row,) = response.json()["2026-09"]
        self.assertEqual((row["bill"], row["cgst"], row["sgst"], row["table"]), (bill.pk, "900.00", "900.00", "4A5"))
        self.assertEqual(as_("Purchasing Clerk").get("/api/gst/itc/?from=2026-04&to=2026-12").status_code, 403)
        self.assertEqual(officer.get("/api/gst/itc/?from=2026-4").status_code, 400)
