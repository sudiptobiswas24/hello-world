"""
O637, the GST side: a self-invoice cancelled, and a payment voucher cancelled with its payment's void, stay
cancelled. Each one's guard kept what it was issued with and left its cancellation out: saved with no
cancellation, the self-invoice stood again beside the one issued for the same supply, and the voucher of a
payment that never happened stood with it. Core's correction_stands refuses both; the reason a self-invoice was
cancelled for is kept as written with the rest of it.
"""
import datetime

from django.core.exceptions import ValidationError

from apps.accounting.models import Payment
from apps.web.health import _payment_vouchers

from .reverse_charge import PaymentVoucher, SelfInvoice
from .tests import DAY
from .tests_rcm_cash import ReverseChargeCashTestCase

CANCELLED = datetime.date(2026, 9, 12)


class ACancelledSelfInvoiceStaysCancelledTests(ReverseChargeCashTestCase):
    def test_its_cancellation_is_not_undone_moved_or_reworded(self):
        made = SelfInvoice.issue(self.freight_bill(), on_date=DAY)
        made.cancel("wrong figures", on_date=CANCELLED)
        for value in (None, CANCELLED + datetime.timedelta(days=1)):
            with self.subTest(cancelled_on=value):
                standing = SelfInvoice.objects.get(pk=made.pk)
                standing.cancelled_on = value
                with self.assertRaisesMessage(ValidationError, "a correction stands"):
                    standing.save()
        reworded = SelfInvoice.objects.get(pk=made.pk)
        reworded.cancellation_reason = "issued in error"
        with self.assertRaisesMessage(ValidationError, "cancel it and issue another"):
            reworded.save()
        kept = SelfInvoice.objects.get(pk=made.pk)
        self.assertEqual((kept.cancelled_on, kept.cancellation_reason), (CANCELLED, "wrong figures"))
        again = SelfInvoice.issue(made.bill, on_date=CANCELLED)
        self.assertEqual(again.number, "SI-2026-00002")


class AVoucherCancelledWithItsPaymentStaysCancelledTests(ReverseChargeCashTestCase):
    def test_its_cancellation_is_not_undone(self):
        bill = self.freight_bill(vendor=self.gta)
        payment = self.paid_supplier(bill, "4000")
        [voucher] = PaymentVoucher.issue_for(payment)
        Payment.objects.get(pk=payment.pk).void(on_date=datetime.date(2026, 9, 18))
        standing = PaymentVoucher.objects.get(pk=voucher.pk)
        standing.cancelled_on = None
        with self.assertRaisesMessage(ValidationError, "a correction stands"):
            standing.save()
        self.assertEqual(PaymentVoucher.objects.get(pk=voucher.pk).cancelled_on, datetime.date(2026, 9, 18))
        self.assertTrue(_payment_vouchers(DAY)["ok"])
