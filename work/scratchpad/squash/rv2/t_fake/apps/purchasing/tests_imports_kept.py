"""
O637, the import side: a bill of entry voided (its duty bill debited, its landings released) and a rate-difference
note cancelled (its draft deleted, its receipts freed) stay so. Each guard let any save naming update_fields past:
the entry was stood up again by its status, and its day voided cleared, reading as posted while its duty bill
stood debited in full; the note went back to a draft by its status and cancelled_at, reading its receipts as varied
by a note with no bill behind it. Both guards now refuse any save once the document stands, and core's
correction_stands keeps the void and the cancellation.
"""
import datetime

from django.core.exceptions import ValidationError

from .imports import BillOfEntry, EntryStatus
from .rate_contracts import NoteStatus, RateDifferenceNote
from .tests_imports import D, ImportPlantTestCase
from .tests_rate_contracts import RateContractTestCase


class AVoidedBillOfEntryStaysVoidTests(ImportPlantTestCase):
    def test_its_void_is_not_undone_by_its_status_or_its_day(self):
        self.import_order()
        entry = BillOfEntry.objects.create(
            be_number="4417823", be_date=datetime.date(2026, 10, 6), port_code="INCCU1", currency=self.usd,
            customs_rate=D("84.1000"), freight=D("1500.00"), insurance=None, bcd_rate=D("7.5"),
            customs_party=self.customs, payable_account=self.duty_payable, duty_account=self.duty,
            igst_account=self.igst_in)
        entry.clear_receipt(self.receipt_a, self.bill)
        entry.clear_receipt(self.receipt_b, self.bill)
        entry.post()
        entry.void(on_date=datetime.date(2026, 10, 8), reason="Assessed in error")
        for field, value, update_fields in (("status", EntryStatus.POSTED, ["status"]),
                                            ("voided_on", None, ["voided_on"]),
                                            ("status", EntryStatus.POSTED, None)):
            with self.subTest(field=field, update_fields=update_fields):
                standing = BillOfEntry.objects.get(pk=entry.pk)
                setattr(standing, field, value)
                with self.assertRaisesMessage(ValidationError, "a re-assessment is a new bill of entry"):
                    standing.save(update_fields=update_fields)
        kept = BillOfEntry.objects.get(pk=entry.pk)
        self.assertEqual((kept.status, kept.voided_on), (EntryStatus.VOID, datetime.date(2026, 10, 8)))
        self.assertEqual(self.balance(self.duty_payable), D("0"))
        with self.assertRaisesMessage(ValidationError, "is void"):
            kept.void(reason="again")


class ACancelledRateDifferenceNoteStaysCancelledTests(RateContractTestCase):
    def test_its_cancellation_is_not_undone_and_its_receipts_stay_free(self):
        self.three_lots()
        self.revise("102.5000")
        first = self.note()
        first.cancel()
        for update_fields in (["status", "cancelled_at"], ["cancelled_at"], ["status"]):
            with self.subTest(update_fields=update_fields):
                standing = RateDifferenceNote.objects.get(pk=first.pk)
                standing.status, standing.cancelled_at = NoteStatus.DRAFT, None
                with self.assertRaisesMessage(ValidationError, "stands as raised"):
                    standing.save(update_fields=update_fields)
        self.assertEqual(RateDifferenceNote.objects.get(pk=first.pk).status, NoteStatus.CANCELLED)
        second = self.note(reference="HPT/RD/0032")
        self.assertEqual(second.total(), D("45000.00"))
