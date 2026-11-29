"""
O637, a customer's TDS reversed when they never filed it: the 100 is owed by them again, on the invoice and in
receivables alike. CustomerTds had no guard of its own; saved with no reversal it stood again, the invoice
reading as paid while its reversal stood and receivables held the 100. Core's correction_stands refuses it.
"""
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.accounting.models import Account, AccountType, TdsSection

from .models import Invoice
from .tds import CustomerTds
from .tests_base import SalesTestCase

DAY = datetime.date(2026, 3, 20)


class AReversedCustomerTdsStaysReversedTests(SalesTestCase):
    def test_its_reversal_is_not_undone_and_the_invoice_still_reads_the_100_owed(self):
        tds_receivable = Account.objects.create(code="1450", name="TDS receivable", account_type=AccountType.ASSET)
        goods = TdsSection.objects.create(code="194Q", name="Purchase of goods", mode="excess",
                                          annual_threshold=Decimal("5000000"), receivable_account=tds_receivable)
        invoice = self.bill(self.make_order("1", "118000"))
        tds = invoice.record_tds(goods, "100", on_date=DAY)
        self.allocate(self.receipt("117900"), invoice, "117900")
        tds.reverse(on_date=datetime.date(2026, 6, 1))
        reversal = CustomerTds.objects.get(pk=tds.pk).reversed_entry_id
        standing = CustomerTds.objects.get(pk=tds.pk)
        standing.reversed_entry = None
        with self.assertRaisesMessage(ValidationError, "a correction stands"):
            standing.save()
        self.assertEqual(CustomerTds.objects.get(pk=tds.pk).reversed_entry_id, reversal)
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).amount_due(), Decimal("100.00"))
        self.assertEqual((self.balance(self.ar), self.balance(tds_receivable)), (Decimal("100.00"), Decimal("0")))
