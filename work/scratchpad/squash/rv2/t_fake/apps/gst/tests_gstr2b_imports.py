"""GSTR-2B's IMPG table matched with the bills of entry booked (L21), on the import of apps/purchasing/tests_imports."""

import datetime
import json
from decimal import Decimal

from apps.accounting.gst import GstSettings
from apps.accounting.models import FiscalPosition
from apps.purchasing.imports import BillOfEntry
from apps.purchasing.tests_imports import ImportPlantTestCase

from .gstr2b import keep, reconcile

D = Decimal


class ImpgTestCase(ImportPlantTestCase):
    def setUp(self):
        super().setUp()
        GstSettings.objects.create(gstin="19AABCP1234E1ZT", state="19",
                                   interstate_position=FiscalPosition.objects.create(code="INTER", name="Inter"))
        self.import_order()

    def entry(self, number):
        entry = BillOfEntry.objects.create(
            be_number=number, be_date=datetime.date(2026, 10, 6), port_code="INCCU1", currency=self.usd,
            customs_rate=D("84.1000"), freight=D("1500.00"), customs_party=self.customs,
            payable_account=self.duty_payable, duty_account=self.duty, igst_account=self.igst_in)
        return entry

    def file(self, rows, period="102026"):
        return json.dumps({"data": {"gstin": "19AABCP1234E1ZT", "rtnprd": period, "gendt": "14-11-2026",
                                    "docdata": {"impg": rows}}})


class ImpgMatchTests(ImpgTestCase):

    def test_matched_by_port_number_and_date_and_the_igst_compared(self):
        entry = self.entry("4417823")
        entry.clear_receipt(self.receipt_a, self.bill)
        entry.clear_receipt(self.receipt_b, self.bill)
        entry.post()
        keep("2026-10", self.file([
            {"refdt": "10-10-2026", "recdt": "12-10-2026", "portcode": "INCCU1", "benum": "4417823",
             "bedt": "06-10-2026", "txval": 4378456.25, "igst": 853142.00, "cess": 0, "isamd": "N"},
            {"refdt": "10-10-2026", "recdt": "12-10-2026", "portcode": "INHAL1", "benum": "5500001",
             "bedt": "08-10-2026", "txval": 100000, "igst": 20160, "cess": 0, "isamd": "N"}]))
        imports = reconcile("2026-10")["imports"]
        self.assertEqual([row["entry"]["be_number"] for row in imports["matched"]], ["4417823"])
        self.assertEqual(imports["matched"][0]["difference"], D("0.00"))
        self.assertEqual([row["line"]["be_number"] for row in imports["not_booked"]], ["5500001"])
        self.assertEqual(imports["totals"]["not_booked"], D("20160.00"))
        self.assertEqual(imports["at_risk"], [])

    def test_credit_on_a_bill_of_entry_absent_from_2b_is_at_risk(self):
        entry = self.entry("4417823")
        entry.clear_receipt(self.receipt_a, self.bill)
        entry.post()
        keep("2026-10", self.file([{"portcode": "INCCU1", "benum": "4417823", "bedt": "06-10-2026",
                                    "txval": 1, "igst": 400000, "cess": 0}]))
        differs = reconcile("2026-10")["imports"]["differs"]
        self.assertEqual(len(differs), 1)
        self.assertEqual(differs[0]["difference"], D("400000.00") - entry.totals()["igst"])
        other = self.entry("4417824")
        other.clear_receipt(self.receipt_b, self.bill)
        other.post()
        imports = reconcile("2026-10")["imports"]
        self.assertEqual([row["entry"]["be_number"] for row in imports["at_risk"]], ["4417824"])
        self.assertEqual(imports["totals"]["at_risk"], other.totals()["igst"])


class ImportCreditIn4A1Tests(ImpgTestCase):
    """O726: IGST paid at customs is claimed in 4(A)(1) off the bill of entry, once 2B's IMPG shows it."""

    ROW = {"portcode": "INCCU1", "benum": "4417823", "bedt": "06-10-2026", "txval": 4378456.25, "igst": 853142.00,
           "cess": 0, "isamd": "N"}

    def posted(self):
        entry = self.entry("4417823")
        entry.clear_receipt(self.receipt_a, self.bill)
        entry.clear_receipt(self.receipt_b, self.bill)
        entry.post()
        return entry

    def test_import_igst_is_claimed_in_4a1_once_2b_shows_it_and_is_never_exempt(self):
        from .returns import gstr3b, month

        entry = self.posted()
        before = gstr3b(*month("2026-10"))
        self.assertEqual(before["5"], {"inter": D("0"), "intra": D("0")})
        self.assertEqual(before["5_non_gst"], {"inter": D("0"), "intra": D("0")})
        self.assertEqual(before["4A1"]["igst"], D("0"))
        self.assertEqual([(row["table"], row["igst"], row["reason"]) for row in before["itc_held"]],
                         [("4A1", D("853142.00"), "Not in the IMPG table of any GSTR-2B to 2026-10.")])

        keep("2026-10", self.file([self.ROW]))
        after = gstr3b(*month("2026-10"))
        self.assertEqual(after["4A1"], {"igst": D("853142.00"), "cgst": D("0"), "sgst": D("0"), "cess": D("0")})
        self.assertEqual(after["4A1"]["igst"], entry.totals()["igst"])
        self.assertEqual(after["6.1_working"]["credit_of_the_period"]["igst"], D("853142.00"))
        self.assertEqual(after["5"], {"inter": D("0"), "intra": D("0")})

    def test_its_void_is_refused_once_a_filed_return_claimed_it_in_a_later_month(self):
        from django.core.exceptions import ValidationError

        from apps.accounting.gst import GstReturnFiled

        from .itc import CreditClaim

        entry = self.posted()
        keep("2026-11", self.file([self.ROW], period="112026"))
        # October first, which reports the import's bills: the portal takes no month before the month before's
        # (s.39(10)). Its 2B does not carry the entry, so October claims none of its IGST.
        GstReturnFiled.objects.create(return_name="gstr3b", period="2026-10", filed_on=datetime.date(2026, 11, 20))
        GstReturnFiled.objects.create(return_name="gstr3b", period="2026-11", filed_on=datetime.date(2026, 12, 20))
        claim = CreditClaim.objects.get()
        self.assertEqual((claim.bill_id, claim.period, claim.table, claim.igst),
                         (entry.duty_bill_id, "2026-11", "4A1", D("853142.00")))
        # Refused by the claim, November's, not by October's filing (O739).
        with self.assertRaisesMessage(ValidationError, f"{entry} is not voided: its credit is claimed in GSTR-3B "
                                                       "2026-11"):
            entry.void(on_date=datetime.date(2026, 12, 1), reason="Wrong port")

    def test_its_void_stands_when_its_months_return_is_filed_and_no_return_claimed_it(self):
        # O739: asked by the bill of entry's own month, the void was refused for an IGST October never claimed (it
        # was in no GSTR-2B), saying "its credit is in GSTR-3B 2026-10".
        from apps.accounting.gst import GstReturnFiled
        from apps.purchasing.imports import EntryStatus

        from .itc import CreditClaim

        entry = self.posted()
        GstReturnFiled.objects.create(return_name="gstr3b", period="2026-10", filed_on=datetime.date(2026, 11, 20))
        self.assertFalse(CreditClaim.objects.exists())
        entry.void(on_date=datetime.date(2026, 12, 1), reason="Wrong port")
        entry.refresh_from_db()
        self.assertEqual((entry.status, entry.voided_on), (EntryStatus.VOID, datetime.date(2026, 12, 1)))
        self.assertEqual((entry.void_note.reported_in, entry.void_note.total()), ("2026-12", entry.duty_bill.total()))
