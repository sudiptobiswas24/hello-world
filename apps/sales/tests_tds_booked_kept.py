"""
O639, a customer's TDS as it was booked: its amount, section and day are what its entry moved from receivables
to the TDS claimed. CustomerTds had no guard of its own on them: saved with 50 it read 50 while its entry moved
100, and the invoice read as owing what the books did not. Core's kept_as_made keeps each, and still lets through
confirming it against Form 26AS, taking that back, and reversing it.
"""
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.accounting.models import Account, AccountType, TdsSection

from .tds import CustomerTds
from .tests_base import SalesTestCase

DAY = datetime.date(2026, 3, 20)


class ACustomerTdsIsKeptAsBookedTests(SalesTestCase):
    def test_what_it_booked_stands_and_it_is_still_confirmed_and_reversed(self):
        tds_receivable = Account.objects.create(code="1450", name="TDS receivable", account_type=AccountType.ASSET)
        goods = TdsSection.objects.create(code="194Q", name="Purchase of goods", mode="excess",
                                          annual_threshold=Decimal("5000000"), receivable_account=tds_receivable)
        invoice = self.bill(self.make_order("1", "118000"))
        tds = invoice.record_tds(goods, "100", on_date=DAY)
        for field, value, words in (("amount", Decimal("50"), "amount"),
                                    ("date", datetime.date(2026, 3, 25), "date")):
            for update_fields in (None, [field, "updated_at"]):
                with self.subTest(field=field, update_fields=update_fields):
                    standing = CustomerTds.objects.get(pk=tds.pk)
                    setattr(standing, field, value)
                    with self.assertRaisesMessage(ValidationError, f"is kept as it was made, and this would change "
                                                                   f"its {words}"):
                        standing.save(update_fields=update_fields)
        with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted"):
            CustomerTds.objects.get(pk=tds.pk).delete()
        kept = CustomerTds.objects.get(pk=tds.pk)
        self.assertEqual((kept.amount, kept.date), (Decimal("100.00"), DAY))
        self.assertEqual(self.balance(tds_receivable), Decimal("100.00"))
        kept.confirm(on_date=datetime.date(2026, 5, 1), certificate="ABCD1234")
        kept.confirm(on_date=datetime.date(2026, 5, 2), certificate="ABCD1235")
        kept.unconfirm()
        kept.reverse(on_date=datetime.date(2026, 6, 1))
        done = CustomerTds.objects.get(pk=tds.pk)
        self.assertEqual((done.confirmed_on, done.certificate, done.reversed_entry_id is not None),
                         (None, "ABCD1235", True))
