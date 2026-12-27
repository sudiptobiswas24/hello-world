"""
Export papers (L20): the shipping bill and GSTR-1 table 6A, the IGST paid on an export moved off the buyer and
claimed back from customs, proceeds realised with the bank's eBRC and the FEMA period, and the refund claim.

Every figure is worked in /home/user/work/calc_w3-trade/l20_scenarios.py: an export of 1,000 kg at USD 1.37 with
IGST at 18%, USD 1 = INR 83 on the day invoiced, 84.10 from 15 October and 82.50 from 20 November 2026.
"""

import datetime
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TransactionTestCase, tag
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.gst import GstReturnFiled
from apps.accounting.models import Account, AccountType, Payment, PaymentDirection, bank_movements
from apps.core.models import Company, ExchangeRate
from apps.gst.returns import gstr1, gstr1_json
from apps.gst.tests import DAY, SEPTEMBER, GstReturnTestCase, gstin

from .exports import (
    FEMA_NINE_MONTHS, ExportIgst, ExportRealisation, IgstRefundClaim, IgstRefundClaimLine, RealisationPeriod,
    ShippingBill,
    add_months, claim_back, igst_on_the_buyer, igst_refunds_banked, papers, proceeds, realise, receive,
    standing_claim, write_off,
)
from .models import Invoice, InvoicePayment, SalesOrder, SalesOrderLine, customer_statement, still_owed
from .sales_settings import SalesSettings
from .tests_base import SalesTestCase

SB_DAY = datetime.date(2026, 9, 14)
OCT_15 = datetime.date(2026, 10, 15)
NOV_20 = datetime.date(2026, 11, 20)


class ExportTestCase(GstReturnTestCase):
    def setUp(self):
        super().setUp()

        def account(code, kind, **more):
            return Account.objects.create(code=code, name=code, account_type=kind, **more)

        self.bank = account("1010", AccountType.ASSET, holds_money=True)
        self.gain = account("4900", AccountType.INCOME)
        self.loss = account("5900", AccountType.EXPENSE)
        self.refund = account("1320", AccountType.ASSET)
        Company.objects.update(fx_gain_account=self.gain, fx_loss_account=self.loss)
        ExchangeRate.objects.create(currency=self.usd, rate=D("84.10"), valid_from=OCT_15)
        ExchangeRate.objects.create(currency=self.usd, rate=D("82.50"), valid_from=NOV_20)
        settings = SalesSettings.get()
        settings.export_igst_refund_account = self.refund
        settings.save()
        # Loaded by migration 0112; the fast test settings build the tables without running it.
        RealisationPeriod.objects.get_or_create(shipped_from=FEMA_NINE_MONTHS["shipped_from"],
                                                defaults=FEMA_NINE_MONTHS)
        self.abroad = self.party("GULF", currency=self.usd, gst_registration="overseas")

    def export(self, quantity="1000", customer=None, **kwargs):
        """1,000 kg at USD 1.37 on 10 September, IGST at 18% (the inter-state position maps the pair to IGST)."""
        return self.sell(customer or self.abroad, "1.37", quantity=quantity, currency=self.usd, **kwargs)

    def receipt(self, amount, on):
        payment = Payment.objects.create(party=self.abroad, direction=PaymentDirection.RECEIPT, payment_date=on,
                                         amount=D(amount), currency=self.usd, bank_account=self.bank,
                                         counterpart_account=self.ar)
        payment.post()
        return payment

    def balance(self, account):
        """Debit less credit, as an asset reads."""
        return -self.ledger(account.code)

    def bill(self, invoice, number="1234567", day=SB_DAY, port="INNSA1"):
        return ShippingBill.objects.create(invoice=invoice, sb_number=number, sb_date=day, port_code=port)


class ClaimedAsItPostsTests(ExportTestCase):
    def test_the_igst_moves_off_the_buyer_as_it_posts(self):
        """A1: the buyer owes USD 1,370.00; the receivable carries 1,13,710.00 and the refund 20,467.80."""
        invoice = self.export()
        self.assertEqual(invoice.total(), D("1616.60"))
        self.assertEqual(self.balance(self.ar), D("113710.00"))
        self.assertEqual(self.balance(self.refund), D("20467.80"))
        self.assertEqual(self.ledger("2203"), D("20467.80"))  # the output IGST stays: the plant pays it
        claim = ExportIgst.objects.get(invoice=invoice)
        self.assertEqual((claim.amount, claim.base, claim.date, claim.account), (D("246.60"), D("20467.80"), DAY,
                                                                                 self.refund))
        invoice = Invoice.objects.get(pk=invoice.pk)
        self.assertEqual(invoice.amount_due(), D("1370.00"))
        self.assertEqual(invoice.settlement_status(), "unpaid")
        self.assertIn(invoice, still_owed(Invoice.objects.all()))
        self.assertEqual(igst_on_the_buyer(invoice), D("0"))

    def test_the_statement_says_so_and_foots_to_what_the_buyer_owes(self):
        self.export()
        statement = customer_statement(self.abroad, as_of=DAY)
        self.assertEqual(sorted((e.kind, e.debit, e.credit) for e in statement["entries"]),
                         [("IGST claimed from customs", D("0"), D("246.60")), ("Invoice", D("1616.60"), D("0"))])
        self.assertEqual(statement["closing_balance"], D("1370.00"))

    def test_without_the_account_it_posts_as_before_and_is_moved_later(self):
        """A2: posted with the IGST on the buyer, listed so, and moved on 1 October."""
        SalesSettings.objects.update(export_igst_refund_account=None)
        invoice = self.export()
        self.assertEqual((invoice.amount_due(), igst_on_the_buyer(invoice)), (D("1616.60"), D("246.60")))
        self.assertEqual(self.balance(self.ar), D("134177.80"))
        with self.assertRaisesMessage(ValidationError, "name no IGST refund receivable account"):
            claim_back(invoice, on_date=datetime.date(2026, 10, 1))
        SalesSettings.objects.update(export_igst_refund_account=self.refund)
        with self.assertRaisesMessage(ValidationError, "is not claimed back on 2026-09-09"):
            claim_back(invoice, on_date=datetime.date(2026, 9, 9))
        claim = claim_back(invoice, on_date=datetime.date(2026, 10, 1))
        self.assertEqual((claim.base, claim.journal_entry.date), (D("20467.80"), datetime.date(2026, 10, 1)))
        invoice = Invoice.objects.get(pk=invoice.pk)
        self.assertEqual((invoice.amount_due(), igst_on_the_buyer(invoice)), (D("1370.00"), D("0")))
        with self.assertRaisesMessage(ValidationError, "is claimed back already"):
            claim_back(invoice)

    def test_a_buyer_who_paid_the_igst_keeps_it_on_their_account(self):
        SalesSettings.objects.update(export_igst_refund_account=None)
        invoice = self.export()
        InvoicePayment.objects.create(invoice=invoice, payment=self.receipt("1616.60", DAY), amount=D("1616.60"),
                                      date=DAY)
        SalesSettings.objects.update(export_igst_refund_account=self.refund)
        with self.assertRaisesMessage(ValidationError, "the buyer has paid the IGST"):
            claim_back(Invoice.objects.get(pk=invoice.pk))
        self.assertFalse(ExportIgst.objects.exists())

    def test_an_export_under_the_lut_and_a_domestic_sale_claim_nothing(self):
        under_lut = self.party("LUTBUYER", currency=self.usd, gst_registration="overseas", fiscal_position=self.lut)
        lut = self.export(customer=under_lut)
        home = self.sell(self.party("MH", gstin=gstin("27AABCM1234M1Z")), "1000")
        self.assertFalse(ExportIgst.objects.exists())
        with self.assertRaisesMessage(ValidationError, "bore no IGST to claim back"):
            claim_back(lut)
        with self.assertRaisesMessage(ValidationError, "is not an export"):
            claim_back(home)


class CreditNoteTests(ExportTestCase):
    def test_a_full_credit_note_gives_the_igst_back_first(self):
        """A3: the note clears the invoice and owes nothing back; the refund receivable is empty again."""
        invoice = self.export()
        note = invoice.create_credit_note(memo="Rejected", on_date=datetime.date(2026, 9, 20))
        given = ExportIgst.objects.get(note=note)
        self.assertEqual((given.amount, given.base), (D("-246.60"), D("-20467.80")))
        invoice = Invoice.objects.get(pk=invoice.pk)
        self.assertEqual((invoice.amount_due(), note.refund_due()), (D("0.00"), D("0.00")))
        self.assertEqual((self.balance(self.ar), self.balance(self.refund)), (D("0.00"), D("0.00")))

    def test_half_credited_on_an_unpaid_invoice(self):
        """A4: USD 808.30 credited, 123.30 of it IGST given back at 10,233.90; the buyer owes 685.00."""
        invoice = self.export()
        line = invoice.lines.get()
        note = invoice.create_credit_note(quantities={line: D("500")}, on_date=datetime.date(2026, 9, 20))
        self.assertEqual(note.total(), D("808.30"))
        given = ExportIgst.objects.get(note=note)
        self.assertEqual((given.amount, given.base), (D("-123.30"), D("-10233.90")))
        invoice = Invoice.objects.get(pk=invoice.pk)
        self.assertEqual(invoice.amount_due(), D("685.00"))
        self.assertEqual(self.balance(self.refund), D("10233.90"))
        self.assertEqual(self.balance(self.ar), D("56855.00"))  # 685 x 83

    def test_paid_then_half_credited_owes_the_buyer_their_half(self):
        """A4b: the buyer paid USD 1,370; half credited, 685.00 is owed back and the invoice owes nothing."""
        invoice = self.export()
        InvoicePayment.objects.create(invoice=invoice, payment=self.receipt("1370", DAY), amount=D("1370"), date=DAY)
        note = Invoice.objects.get(pk=invoice.pk).create_credit_note(
            quantities={invoice.lines.get(): D("500")}, on_date=datetime.date(2026, 9, 20))
        note = Invoice.objects.get(pk=note.pk)
        self.assertEqual((note.amount_absorbed(), note.refund_due()), (D("123.30"), D("685.00")))
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).amount_due(), D("0.00"))

    def test_the_open_list_agrees_with_amount_due_after_a_give_back(self):
        """USD 500 paid and half credited: 185.00 owed. Summed unsigned, the give-back read it as settled."""
        invoice = self.export()
        InvoicePayment.objects.create(invoice=invoice, payment=self.receipt("500", DAY), amount=D("500"), date=DAY)
        Invoice.objects.get(pk=invoice.pk).create_credit_note(
            quantities={invoice.lines.get(): D("500")}, on_date=datetime.date(2026, 9, 20))
        invoice = Invoice.objects.get(pk=invoice.pk)
        self.assertEqual(invoice.amount_due(), D("185.00"))
        self.assertIn(invoice, still_owed(Invoice.objects.all()))


class DebitNoteTests(ExportTestCase):
    def test_a_supplementary_debit_notes_igst_stays_on_the_buyer(self):
        """
        Review B: a debit note of USD 100.00 on the export, IGST 18% = 18.00, total 118.00. No shipping bill covers a
        note, so no refund claim could carry its IGST: it is not moved to the refund receivable (which stays at the
        invoice's 20,467.80) and stays on the buyer, owed 118.00 and shown as 18.00 of IGST on them. Moved, it sat in
        the receivable for good, asked of neither the buyer nor customs.
        """
        invoice = self.export()
        note = Invoice.objects.get(pk=invoice.debit(D("100"), "Price rise agreed after shipment").pk)
        self.assertEqual((note.total(), note.amount_due()), (D("118.00"), D("118.00")))
        self.assertFalse(ExportIgst.objects.filter(invoice=note).exists())
        self.assertEqual(self.balance(self.refund), D("20467.80"))
        self.assertEqual(igst_on_the_buyer(note), D("18.00"))
        with self.assertRaisesMessage(ValidationError, "is a supplementary debit note: no shipping bill covers it"):
            claim_back(note)
        with self.assertRaisesMessage(ValidationError, "is a note: the shipping bill goes on the invoice"):
            self.bill(note, "7654321")
        self.assertEqual(self.balance(self.refund), D("20467.80"))
        # The invoice's own claim is untouched, and its shipping bill still claims it in full.
        self.assertEqual(standing_claim(Invoice.objects.get(pk=invoice.pk)), (D("246.60"), D("20467.80")))


class ShippingBillTests(ExportTestCase):
    def test_what_it_refuses(self):
        invoice = self.export()
        draft = Invoice.objects.create(customer=self.abroad, invoice_date=DAY, receivable_account=self.ar,
                                       currency=self.usd)
        home = self.sell(self.party("MH", gstin=gstin("27AABCM1234M1Z")), "1000")
        note = invoice.create_credit_note(quantities={invoice.lines.get(): D("1")}, on_date=SB_DAY)
        tomorrow = timezone.localdate() + timedelta(days=1)
        for target, number, day, port, words in (
                (draft, "1234567", SB_DAY, "INNSA1", "is a draft"),
                (home, "1234567", SB_DAY, "INNSA1", "is not an export of goods"),
                (note, "1234567", SB_DAY, "INNSA1", "is a note"),
                (invoice, "1234567", SB_DAY, "INNSA", "six letters and digits"),
                (invoice, "12A4567", SB_DAY, "INNSA1", "3 to 7 digits"),
                (invoice, "12345678", SB_DAY, "INNSA1", "3 to 7 digits"),
                (invoice, "1234567", datetime.date(2026, 9, 9), "INNSA1", "not dated before it"),
                (invoice, "1234567", tomorrow, "INNSA1", "has not come")):
            with self.subTest(words), self.assertRaisesMessage(ValidationError, words):
                self.bill(target, number, day, port)
        self.assertFalse(ShippingBill.objects.exists())

    def test_one_shipping_bill_may_cover_two_invoices_but_not_at_two_dates(self):
        first, second, third = self.export(), self.export(), self.export()
        self.bill(first, port="innsa1")
        self.assertEqual(self.bill(second).port_code, "INNSA1")
        with self.assertRaisesMessage(ValidationError, "is entered already, dated 14 Sep 2026"):
            self.bill(third, day=datetime.date(2026, 9, 15))

    def test_gstr1_table_6a_carries_it_and_warns_where_none_is_recorded(self):
        invoice = self.export()
        result = gstr1(*SEPTEMBER)
        self.assertIsNone(result["exp"][0]["shipping_bill"])
        self.assertTrue(any(invoice.number in w and "no shipping bill" in w for w in result["warnings"]))
        self.assertNotIn("sbnum", gstr1_json(result)["exp"][0]["inv"][0])
        self.bill(invoice)
        result = gstr1(*SEPTEMBER)
        self.assertEqual(result["exp"][0]["shipping_bill"],
                         {"port_code": "INNSA1", "number": "1234567", "date": SB_DAY})
        row = gstr1_json(result)["exp"][0]["inv"][0]
        # Money goes into the tool's file as the exact Decimal, never a float (O728).
        self.assertEqual((type(row["val"]), row["val"], row["sbpcode"], row["sbnum"], row["sbdt"]),
                         (D, D("134177.80"), "INNSA1", "1234567", "14-09-2026"))
        self.assertEqual((row["itms"][0]["txval"], row["itms"][0]["iamt"]), (D("113710.00"), D("20467.80")))

    def test_typed_again_until_a_return_or_a_claim_reads_it(self):
        invoice = self.export()
        bill = self.bill(invoice)
        bill.sb_number = "7654321"
        bill.save()  # typed again freely
        GstReturnFiled.objects.create(return_name="gstr1", period="2026-09", filed_on=datetime.date(2026, 10, 11))
        bill.sb_number = "1111111"
        with self.assertRaisesMessage(ValidationError, "amended in table 9A"):
            bill.save()
        with self.assertRaisesMessage(ValidationError, "amended in table 9A"):
            ShippingBill.objects.get(pk=bill.pk).delete()

    def test_held_while_a_claim_stands_on_it_and_free_once_void(self):
        invoice = self.export()
        bill = self.bill(invoice)
        claim = IgstRefundClaim.objects.create(claim_date=datetime.date(2026, 9, 30))
        IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=bill)
        with self.assertRaisesMessage(ValidationError, "while the claim stands"):
            ShippingBill.objects.get(pk=bill.pk).delete()
        claim.void(reason="Filed in error", on_date=datetime.date(2026, 10, 1))
        bill = ShippingBill.objects.get(pk=bill.pk)
        bill.sb_date = datetime.date(2026, 9, 15)
        bill.save()


class RealisationTests(ExportTestCase):
    def test_realised_in_one_receipt_books_the_gain(self):
        """A5: USD 1,370 at 84.10: the bank 1,15,217.00, the receivable cleared of 1,13,710.00, 1,507.00 gained."""
        invoice = self.export()
        payment = self.receipt("1370", OCT_15)
        row = realise(invoice, payment, D("1370"), "ebrc0001", datetime.date(2026, 10, 20), on_date=OCT_15)
        self.assertEqual(row.ebrc_number, "EBRC0001")
        self.assertEqual((self.balance(self.bank), self.balance(self.ar), self.ledger(self.gain.code)),
                         (D("115217.00"), D("0.00"), D("1507.00")))
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).amount_due(), D("0.00"))

    def test_realised_in_two_a_gain_then_a_loss(self):
        """A6: USD 1,000 at 84.10 gains 1,100.00; USD 370 at 82.50 loses 185.00."""
        invoice = self.export()
        realise(invoice, self.receipt("1000", OCT_15), D("1000"), "EBRC0001", OCT_15, on_date=OCT_15)
        self.assertEqual(self.ledger(self.gain.code), D("1100.00"))
        realise(Invoice.objects.get(pk=invoice.pk), self.receipt("370", NOV_20), D("370"), "EBRC0002", NOV_20,
                on_date=NOV_20)
        self.assertEqual((self.ledger(self.gain.code), -self.ledger(self.loss.code), self.balance(self.ar)),
                         (D("1100.00"), D("185.00"), D("0.00")))
        self.assertEqual(papers(Invoice.objects.get(pk=invoice.pk))["ebrcs"], "EBRC0001, EBRC0002")

    def test_withdrawn_the_money_it_applied_goes_and_its_gain_with_it(self):
        """A9: withdrawn, the allocation goes; the gain is reversed and the buyer owes USD 1,370 again."""
        invoice = self.export()
        row = realise(invoice, self.receipt("1370", OCT_15), D("1370"), "EBRC0001", OCT_15, on_date=OCT_15)
        row.withdraw()
        self.assertFalse(InvoicePayment.objects.exists())
        self.assertEqual((self.ledger(self.gain.code), Invoice.objects.get(pk=invoice.pk).amount_due()),
                         (D("0.00"), D("1370.00")))

    def test_an_ebrc_on_money_applied_already_leaves_the_money_when_withdrawn(self):
        invoice = self.export()
        allocation = InvoicePayment.objects.create(invoice=invoice, payment=self.receipt("1370", OCT_15),
                                                   amount=D("1370"), date=OCT_15)
        row = ExportRealisation.objects.create(allocation=allocation, ebrc_number="EBRC0009", ebrc_date=OCT_15)
        self.assertFalse(row.applied_here)
        row.delete()
        self.assertTrue(InvoicePayment.objects.filter(pk=allocation.pk).exists())

    def test_what_an_ebrc_refuses(self):
        invoice = self.export()
        allocation = InvoicePayment.objects.create(invoice=invoice, payment=self.receipt("1000", OCT_15),
                                                   amount=D("1000"), date=OCT_15)
        ExportRealisation.objects.create(allocation=allocation, ebrc_number="EBRC0001", ebrc_date=OCT_15)
        other = InvoicePayment.objects.create(invoice=invoice, payment=self.receipt("370", OCT_15),
                                              amount=D("370"), date=OCT_15)
        with self.assertRaisesMessage(ValidationError, "is recorded already"):
            ExportRealisation.objects.create(allocation=other, ebrc_number="ebrc0001", ebrc_date=OCT_15)
        with self.assertRaisesMessage(ValidationError, "certifies it after"):
            ExportRealisation.objects.create(allocation=other, ebrc_number="EBRC0002",
                                             ebrc_date=datetime.date(2026, 10, 14))
        other.payment.void(memo="Returned", on_date=datetime.date(2026, 10, 16))
        with self.assertRaisesMessage(ValidationError, "nothing was realised"):
            ExportRealisation.objects.create(allocation=other, ebrc_number="EBRC0002", ebrc_date=OCT_15)
        with self.assertRaisesMessage(ValidationError, "is not a posted export invoice"):
            realise(self.sell(self.party("MH", gstin=gstin("27AABCM1234M1Z")), "1000"), other.payment, D("1"),
                    "EBRC0003", OCT_15)


class FemaPeriodTests(ExportTestCase):
    def test_nine_months_from_shipment_on_the_same_day_or_the_months_last(self):
        """A7."""
        for shipped, due in ((SB_DAY, datetime.date(2027, 6, 14)), (DAY, datetime.date(2027, 6, 10)),
                             (datetime.date(2026, 5, 31), datetime.date(2027, 2, 28)),
                             (datetime.date(2026, 3, 31), datetime.date(2026, 12, 31))):
            with self.subTest(shipped):
                self.assertEqual(add_months(shipped, 9), due)

    def test_the_overdue_list_from_the_day_after_the_period(self):
        """Shipped 14 September with USD 1,000 realised: USD 370 owed, due 14 June 2027, overdue from the 15th."""
        invoice = self.export()
        unbilled = self.export()  # no shipping bill: its period runs from the invoice, 10 June 2027
        self.bill(invoice)
        realise(invoice, self.receipt("1000", OCT_15), D("1000"), "EBRC0001", OCT_15, on_date=OCT_15)
        user = User.objects.create_superuser("controller")
        on_the_day = proceeds(user, as_of=datetime.date(2027, 6, 14), overdue_only=True)
        self.assertEqual([row["number"] for row in on_the_day], [unbilled.number])
        late = proceeds(user, as_of=datetime.date(2027, 6, 15), overdue_only=True)
        row = next(row for row in late if row["id"] == invoice.pk)
        self.assertEqual((row["due_by"], row["days_overdue"], row["outstanding"], row["realised"], row["billed"]),
                         (datetime.date(2027, 6, 14), 1, D("370.00"), D("1000.00"), D("1370.00")))
        self.assertEqual(row["shipping_bill_text"], "1234567 of 14.09.2026 at INNSA1")

    def test_a_period_is_dated_data_with_its_source(self):
        with self.assertRaisesMessage(ValidationError, "A period of some months"):
            RealisationPeriod.objects.create(shipped_from=datetime.date(2026, 4, 1), months=0, citation="x")
        with self.assertRaisesMessage(ValidationError, "Say where the period comes from"):
            RealisationPeriod.objects.create(shipped_from=datetime.date(2026, 4, 1), months=15, citation=" ")
        RealisationPeriod.objects.create(shipped_from=datetime.date(2026, 9, 1), months=15, citation="A later rule")
        self.assertEqual(papers(self.export())["due_by"], datetime.date(2027, 12, 10))


class RefundClaimTests(ExportTestCase):
    def lodged(self, *invoices, day=datetime.date(2026, 9, 30)):
        claim = IgstRefundClaim.objects.create(claim_date=day)
        for number, invoice in enumerate(invoices):
            IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=self.bill(invoice, str(1234567 + number)))
        return claim.lodge()

    def test_claimed_lodged_and_received(self):
        """C1 and C3: 20,467.80 claimed, received into the bank on 5 November."""
        claim = self.lodged(self.export())
        self.assertTrue(claim.number.startswith("IRC-"))
        self.assertEqual((claim.account, claim.total()), (self.refund, D("20467.80")))
        line = claim.lines.get()
        receive(line, D("20467.80"), self.bank, on_date=datetime.date(2026, 11, 5), reference="SCROLL-11")
        self.assertEqual((self.balance(self.refund), self.balance(self.bank)), (D("0.00"), D("20467.80")))
        self.assertEqual(line.left(), D("0.00"))

    def test_a_short_refund_leaves_the_rest_and_no_more_than_it(self):
        """C3b: 20,000.00 received leaves 467.80; 467.81 is refused."""
        line = self.lodged(self.export()).lines.get()
        receive(line, D("20000"), self.bank, on_date=datetime.date(2026, 11, 5))
        self.assertEqual(line.left(), D("467.80"))
        with self.assertRaisesMessage(ValidationError, "has 467.80 left to receive of 20467.80 claimed"):
            receive(line, D("467.81"), self.bank, on_date=datetime.date(2026, 11, 6))
        receive(line, D("467.80"), self.bank, on_date=datetime.date(2026, 11, 6))
        self.assertEqual(self.balance(self.refund), D("0.00"))

    def test_a_receipt_booked_wrong_is_reversed_and_the_claim_then_voided(self):
        """C4 and C5."""
        invoice = self.export()
        claim = self.lodged(invoice)
        row = receive(claim.lines.get(), D("20467.80"), self.bank, on_date=datetime.date(2026, 11, 5))
        with self.assertRaisesMessage(ValidationError, "reverse them first"):
            claim.void(reason="Wrong port", on_date=datetime.date(2026, 11, 6))
        with self.assertRaisesMessage(ValidationError, "is not reversed on 2026-11-04"):
            row.reverse(on_date=datetime.date(2026, 11, 4))
        row.reverse(on_date=datetime.date(2026, 11, 6))
        self.assertEqual((self.balance(self.refund), claim.lines.get().received()), (D("20467.80"), D("0")))
        # The refund and its reversal moved money through the bank without a Payment: a statement line is matched
        # to each, as registered (accounting.register_bank_movements); unregistered, the match was refused.
        row.refresh_from_db()
        self.assertEqual(set(bank_movements(self.bank).values_list("pk", flat=True)),
                         {row.journal_entry_id, row.reversed_entry_id})
        with self.assertRaisesMessage(ValidationError, "is reversed already"):
            row.reverse()
        claim.void(reason="Wrong port", on_date=datetime.date(2026, 11, 6))
        again = IgstRefundClaim.objects.create(claim_date=datetime.date(2026, 11, 7))
        IgstRefundClaimLine.objects.create(claim=again, shipping_bill=invoice.shipping_bill)

    def test_what_a_claim_refuses(self):
        under_lut = self.party("LUTBUYER", currency=self.usd, gst_registration="overseas", fiscal_position=self.lut)
        lut_bill = self.bill(self.export(customer=under_lut), "2222222")
        SalesSettings.objects.update(export_igst_refund_account=None)
        on_buyer_bill = self.bill(self.export(), "3333333")
        SalesSettings.objects.update(export_igst_refund_account=self.refund)
        claim = IgstRefundClaim.objects.create(claim_date=datetime.date(2026, 9, 30))
        with self.assertRaisesMessage(ValidationError, "bore no IGST"):
            IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=lut_bill)
        with self.assertRaisesMessage(ValidationError, f"is still on {self.abroad}'s account"):
            IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=on_buyer_bill)
        with self.assertRaisesMessage(ValidationError, "an empty claim claims nothing"):
            claim.lodge()
        bill = self.bill(self.export(), "4444444")
        line = IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=bill)
        other = IgstRefundClaim.objects.create(claim_date=datetime.date(2026, 9, 30))
        with self.assertRaisesMessage(ValidationError, "is on " + str(claim) + " already"):
            IgstRefundClaimLine.objects.create(claim=other, shipping_bill=bill)
        with self.assertRaisesMessage(ValidationError, "a refund is booked against a lodged claim"):
            receive(line, D("1"), self.bank, on_date=datetime.date(2026, 10, 1))
        claim.lodge()
        with self.assertRaisesMessage(ValidationError, "is not booked on 2026-09-29"):
            receive(line, D("1"), self.bank, on_date=datetime.date(2026, 9, 29))
        with self.assertRaisesMessage(ValidationError, "is not a bank, cash or card account"):
            receive(line, D("1"), self.refund, on_date=datetime.date(2026, 10, 1))
        with self.assertRaisesMessage(ValidationError, "its lines are fixed"):
            IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=self.bill(self.export(), "5555555"))
        with self.assertRaisesMessage(ValidationError, "void it instead"):
            IgstRefundClaimLine.objects.get(pk=line.pk).delete()
        with self.assertRaisesMessage(ValidationError, "void it instead"):
            IgstRefundClaim.objects.get(pk=claim.pk).delete()
        claim = IgstRefundClaim.objects.get(pk=claim.pk)
        claim.note = "edited"
        with self.assertRaisesMessage(ValidationError, "it is not edited"):
            claim.save()

    def test_what_customs_reject_is_written_off_and_the_write_off_reversed(self):
        """
        Review C: 20,467.80 claimed; customs pay 20,000.00 and reject 467.80. Written off to the loss account: the
        refund receivable 0.00, the loss 467.80, nothing left on the line or the claim; the write-off moves no money,
        so no bank statement line is matched to it. Reversed, the receivable and the line have 467.80 again. Without
        a write-off the 467.80 sat on the line and in the receivable for good: void is refused while the 20,000.00
        stands, rightly.
        """
        claim = self.lodged(self.export())
        line = claim.lines.get()
        receive(line, D("20000.00"), self.bank, on_date=datetime.date(2026, 11, 5))
        rejected = Account.objects.create(code="5910", name="IGST refunds rejected", account_type=AccountType.EXPENSE)
        # Refused first, each on its own: more than is left, a money account, the receivable itself, no reason, a
        # day before the claim.
        with self.assertRaisesMessage(ValidationError, "has 467.80 left to receive of 20467.80 claimed"):
            write_off(line, rejected, reason="Rejected", amount=D("467.81"), on_date=datetime.date(2026, 11, 6))
        with self.assertRaisesMessage(ValidationError, "holds money, and a write-off moves none"):
            write_off(line, self.bank, reason="Rejected", on_date=datetime.date(2026, 11, 6))
        with self.assertRaisesMessage(ValidationError, "is the refund receivable itself"):
            write_off(line, self.refund, reason="Rejected", on_date=datetime.date(2026, 11, 6))
        with self.assertRaisesMessage(ValidationError, "Say why customs did not refund it"):
            write_off(line, rejected, reason=" ", on_date=datetime.date(2026, 11, 6))
        with self.assertRaisesMessage(ValidationError, "is not written off on 2026-09-29"):
            write_off(line, rejected, reason="Rejected", on_date=datetime.date(2026, 9, 29))
        self.assertEqual(self.balance(self.refund), D("467.80"))

        row = write_off(line, rejected, reason="Customs rejected the rest", on_date=datetime.date(2026, 11, 6))
        self.assertEqual((row.kind, row.amount, row.bank_account, row.reason),
                         ("written_off", D("467.80"), rejected, "Customs rejected the rest"))
        line = IgstRefundClaimLine.objects.get(pk=line.pk)
        self.assertEqual((line.received(), line.written_off(), line.left()), (D("20000.00"), D("467.80"), D("0.00")))
        claim = IgstRefundClaim.objects.get(pk=claim.pk)
        self.assertEqual((claim.received(), claim.written_off(), claim.left()),
                         (D("20000.00"), D("467.80"), D("0.00")))
        self.assertEqual((self.balance(self.refund), self.balance(rejected)), (D("0.00"), D("467.80")))
        self.assertNotIn(row.journal_entry_id, set(igst_refunds_banked().values_list("pk", flat=True)))
        with self.assertRaisesMessage(ValidationError, "has nothing left to receive"):
            write_off(line, rejected, reason="Again", on_date=datetime.date(2026, 11, 6))
        with self.assertRaisesMessage(ValidationError, "has 0.00 left to receive"):
            receive(line, D("1"), self.bank, on_date=datetime.date(2026, 11, 6))
        with self.assertRaisesMessage(ValidationError, "reverse them first"):
            claim.void(reason="Customs rejected the rest", on_date=datetime.date(2026, 11, 6))

        row.reverse(on_date=datetime.date(2026, 11, 7))
        line = IgstRefundClaimLine.objects.get(pk=line.pk)
        self.assertEqual((line.written_off(), line.left()), (D("0"), D("467.80")))
        self.assertEqual((self.balance(self.refund), self.balance(rejected)), (D("467.80"), D("0.00")))

        # Part of it written off, the rest paid later: nothing left.
        write_off(line, rejected, reason="Rejected in part", amount=D("67.80"), on_date=datetime.date(2026, 11, 8))
        receive(line, D("400.00"), self.bank, on_date=datetime.date(2026, 11, 9))
        self.assertEqual((IgstRefundClaimLine.objects.get(pk=line.pk).left(), self.balance(self.refund)),
                         (D("0.00"), D("0.00")))

    def test_a_write_off_wants_a_lodged_claim(self):
        claim = IgstRefundClaim.objects.create(claim_date=datetime.date(2026, 9, 30))
        line = IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=self.bill(self.export()))
        loss = Account.objects.create(code="5910", name="IGST refunds rejected", account_type=AccountType.EXPENSE)
        with self.assertRaisesMessage(ValidationError, "is draft: what customs rejected is written off a lodged"):
            write_off(line, loss, reason="Rejected", on_date=datetime.date(2026, 10, 1))
        claim.lodge()
        claim.void(reason="Wrong port", on_date=datetime.date(2026, 10, 1))
        with self.assertRaisesMessage(ValidationError, "is void: what customs rejected is written off a lodged"):
            write_off(line, loss, reason="Rejected", on_date=datetime.date(2026, 10, 1))

    def test_the_account_is_read_as_it_stands_when_the_refund_is_booked(self):
        """
        O926: receive() and write_off() read holds_money off the account as it was loaded, outside the lock. An
        account loaded before it was unmarked as money took a refund, and one loaded before it was marked as money
        took a write-off. Each is now read as held, inside the transaction that books it.
        """
        claim = self.lodged(self.export())
        line = claim.lines.get()
        bank = Account.objects.get(pk=self.bank.pk)
        Account.objects.filter(pk=bank.pk).update(holds_money=False)  # unmarked after `bank` was read
        with self.assertRaisesMessage(ValidationError, "is not a bank, cash or card account"):
            receive(line, D("1"), bank, on_date=datetime.date(2026, 11, 5))
        Account.objects.filter(pk=bank.pk).update(holds_money=True)
        loss = Account.objects.create(code="5910", name="IGST refunds rejected", account_type=AccountType.EXPENSE)
        Account.objects.filter(pk=loss.pk).update(holds_money=True)  # marked as money after `loss` was read
        with self.assertRaisesMessage(ValidationError, "holds money, and a write-off moves none"):
            write_off(line, loss, reason="Rejected", on_date=datetime.date(2026, 11, 6))
        self.assertFalse(line.receipts.exists())
        self.assertEqual(self.balance(self.refund), D("20467.80"))

    def test_a_credit_note_after_lodging_shows_beside_what_was_claimed(self):
        invoice = self.export()
        claim = self.lodged(invoice)
        Invoice.objects.get(pk=invoice.pk).create_credit_note(quantities={invoice.lines.get(): D("500")},
                                                              on_date=datetime.date(2026, 10, 5))
        line = claim.lines.get()
        self.assertEqual((line.igst, line.igst_now()), (D("20467.80"), D("10233.90")))


class ExportApiTests(ExportTestCase):
    """Driven over the API as the people who do the work, and refused to those who do not."""

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_receivables_desk_records_the_shipping_bill_and_the_realisation(self):
        invoice = self.export()
        ar, gst, rep = self.as_("AR Manager"), self.as_("GST Officer"), self.as_("Sales Rep")
        body = {"invoice": invoice.pk, "sb_number": "1234567", "sb_date": "2026-09-14", "port_code": "innsa1"}
        self.assertEqual(gst.post("/api/sales/shipping-bills/", body, format="json").status_code, 403)
        self.assertEqual(rep.post("/api/sales/shipping-bills/", body, format="json").status_code, 403)
        made = ar.post("/api/sales/shipping-bills/", body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["port_code"], "INNSA1")
        refused = ar.post("/api/sales/shipping-bills/", {**body, "sb_date": "2026-09-09"}, format="json")
        self.assertEqual(refused.status_code, 400)
        payment = self.receipt("1370", OCT_15)
        realised = ar.post("/api/sales/export-realisations/realise/", {
            "invoice": invoice.pk, "payment": payment.pk, "amount": "1370.00", "date": "2026-10-15",
            "ebrc_number": "EBRC0001", "ebrc_date": "2026-10-20"}, format="json")
        self.assertEqual(realised.status_code, 201, realised.content)
        self.assertEqual((realised.json()["exchange_difference"], realised.json()["applied_here"]),
                         ("1507.00", True))
        self.assertEqual(gst.post("/api/sales/export-realisations/realise/", {}, format="json").status_code, 403)
        row = ar.get(f"/api/sales/export-invoices/{invoice.pk}/").json()
        self.assertEqual((row["billed"], row["realised"], row["outstanding"], row["igst_claimed_back"],
                          row["ebrcs"], row["due_by"]),
                         ("1370.00", "1370.00", "0.00", "246.60", "EBRC0001", "2027-06-14"))
        withdrawn = ar.delete(f"/api/sales/export-realisations/{realised.json()['id']}/")
        self.assertEqual(withdrawn.status_code, 204, withdrawn.content)
        self.assertEqual(ar.get(f"/api/sales/export-invoices/{invoice.pk}/").json()["outstanding"], "1370.00")

    def test_the_overdue_list_as_receivables_read_it(self):
        invoice = self.export()
        ar = self.as_("AR Manager")
        rows = ar.get("/api/sales/export-proceeds/?show=overdue&as_of=2027-06-11").json()
        self.assertEqual([(row["number"], row["days_overdue"], row["outstanding"]) for row in rows],
                         [(invoice.number, 1, "1370.00")])
        self.assertEqual(ar.get("/api/sales/export-proceeds/?show=late").status_code, 400)
        self.assertEqual(self.as_("Sales Rep").get("/api/sales/export-proceeds/").status_code, 403)

    def test_the_gst_officer_claims_and_lodges_and_receivables_book_the_refund(self):
        invoice = self.export()
        bill = self.bill(invoice)
        ar, gst = self.as_("AR Manager"), self.as_("GST Officer")
        self.assertEqual(ar.post("/api/sales/igst-refund-claims/", {"claim_date": "2026-09-30"},
                                 format="json").status_code, 403)
        claim = gst.post("/api/sales/igst-refund-claims/", {"claim_date": "2026-09-30"}, format="json").json()
        line = gst.post("/api/sales/igst-refund-claim-lines/", {"claim": claim["id"], "shipping_bill": bill.pk},
                        format="json")
        self.assertEqual(line.status_code, 201, line.content)
        self.assertEqual(line.json()["igst"], "20467.80")
        self.assertEqual(ar.post(f"/api/sales/igst-refund-claims/{claim['id']}/lodge/", {},
                                 format="json").status_code, 403)
        lodged = gst.post(f"/api/sales/igst-refund-claims/{claim['id']}/lodge/", {}, format="json")
        self.assertEqual(lodged.status_code, 200, lodged.content)
        self.assertEqual((lodged.json()["status"], lodged.json()["total"]), ("lodged", "20467.80"))
        body = {"line": line.json()["id"], "amount": "20467.80", "bank_account": self.bank.pk, "date": "2026-11-05",
                "reference": "SCROLL-11"}
        self.assertEqual(gst.post("/api/sales/igst-refund-receipts/receive/", body, format="json").status_code, 403)
        booked = ar.post("/api/sales/igst-refund-receipts/receive/", body, format="json")
        self.assertEqual(booked.status_code, 201, booked.content)
        self.assertEqual(gst.get(f"/api/sales/igst-refund-claims/{claim['id']}/").json()["left"], "0.00")
        reversed_ = ar.post(f"/api/sales/igst-refund-receipts/{booked.json()['id']}/reverse/",
                            {"date": "2026-11-06"}, format="json")
        self.assertEqual((reversed_.status_code, reversed_.json()["reversed"]), (200, True))
        voided = gst.post(f"/api/sales/igst-refund-claims/{claim['id']}/void/", {"reason": "Wrong port"},
                          format="json")
        self.assertEqual((voided.status_code, voided.json()["status"]), (200, "void"))

    def test_receivables_write_off_what_customs_reject_and_the_officer_cannot(self):
        """Review C over the API: 20,000.00 paid, 467.80 written off by the receivables desk, then reversed."""
        claim = IgstRefundClaim.objects.create(claim_date=datetime.date(2026, 9, 30))
        line = IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=self.bill(self.export()))
        claim.lodge()
        receive(line, D("20000.00"), self.bank, on_date=datetime.date(2026, 11, 5))
        loss = Account.objects.create(code="5910", name="IGST refunds rejected", account_type=AccountType.EXPENSE)
        ar, gst = self.as_("AR Manager"), self.as_("GST Officer")
        body = {"line": line.pk, "account": loss.pk, "date": "2026-11-06", "reason": "Customs rejected the rest"}
        self.assertEqual(gst.post("/api/sales/igst-refund-receipts/write_off/", body, format="json").status_code,
                         403)
        self.assertEqual(ar.post("/api/sales/igst-refund-receipts/write_off/", {**body, "bank_account": loss.pk},
                                 format="json").status_code, 400)
        done = ar.post("/api/sales/igst-refund-receipts/write_off/", body, format="json")
        self.assertEqual(done.status_code, 201, done.content)
        self.assertEqual((done.json()["kind"], done.json()["amount"], done.json()["reason"]),
                         ("written_off", "467.80", "Customs rejected the rest"))
        read = gst.get(f"/api/sales/igst-refund-claims/{claim.pk}/").json()
        self.assertEqual((read["received"], read["written_off"], read["left"]), ("20000.00", "467.80", "0.00"))
        self.assertEqual(gst.get(f"/api/sales/igst-refund-claim-lines/{line.pk}/").json()["written_off"], "467.80")
        reversed_ = ar.post(f"/api/sales/igst-refund-receipts/{done.json()['id']}/reverse/", {"date": "2026-11-07"},
                            format="json")
        self.assertEqual((reversed_.status_code, reversed_.json()["reversed"]), (200, True))
        self.assertEqual(gst.get(f"/api/sales/igst-refund-claims/{claim.pk}/").json()["left"], "467.80")

    def test_igst_left_on_the_buyer_is_moved_by_receivables(self):
        SalesSettings.objects.update(export_igst_refund_account=None)
        invoice = self.export()
        SalesSettings.objects.update(export_igst_refund_account=self.refund)
        ar = self.as_("AR Manager")
        self.assertEqual(ar.get(f"/api/sales/export-invoices/{invoice.pk}/").json()["igst_on_buyer"], "246.60")
        self.assertEqual(self.as_("GST Officer").post("/api/sales/export-igst/claim/", {"invoice": invoice.pk},
                                                      format="json").status_code, 403)
        moved = ar.post("/api/sales/export-igst/claim/", {"invoice": invoice.pk, "date": "2026-10-01"},
                        format="json")
        self.assertEqual(moved.status_code, 201, moved.content)
        self.assertEqual((moved.json()["amount"], moved.json()["base"]), ("246.60", "20467.80"))

    def test_a_debit_notes_igst_is_shown_on_the_buyer_and_not_claimed(self):
        """Review B over the API: the note reads 18.00 of IGST on the buyer, names its invoice, and is not claimed."""
        invoice = self.export()
        note = invoice.debit(D("100"), "Price rise agreed after shipment")
        ar = self.as_("AR Manager")
        row = ar.get(f"/api/sales/export-invoices/{note.pk}/").json()
        self.assertEqual((row["igst_on_buyer"], row["outstanding"], row["debits"]), ("18.00", "118.00", invoice.pk))
        refused = ar.post("/api/sales/export-igst/claim/", {"invoice": note.pk}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("no shipping bill covers it", str(refused.content))
        self.assertFalse(ExportIgst.objects.filter(invoice=note).exists())

    def test_the_papers_print_from_the_deliveries_or_say_why_not(self):
        invoice = self.export()
        ar = self.as_("AR Manager")
        refused = ar.get(f"/api/sales/export-invoices/{invoice.pk}/packing_list/")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("No posted delivery travelled under", str(refused.content))


@tag("migration")
class RealisationPeriodLoadedMigrationTests(TransactionTestCase):
    """Migration 0112 loads the FEMA period of nine months from 12 January 2016, unconfirmed, and takes it out again."""

    before = [("sales", "0111_export_papers")]
    after = [("sales", "0112_realisation_period_loaded")]

    def test_loaded_once_and_unloaded(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        try:
            executor = MigrationExecutor(connection)
            executor.migrate(self.after)
            Period = executor.loader.project_state(self.after[0]).apps.get_model("sales", "RealisationPeriod")
            self.assertEqual(list(Period.objects.values_list("shipped_from", "months", "confirmed")),
                             [(datetime.date(2016, 1, 12), 9, False)])
            self.assertIn("regulation 9(1)", Period.objects.get().citation)
            MigrationExecutor(connection).migrate(self.before)
            self.assertEqual(Period.objects.count(), 0)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


class PapersPrintedTests(SalesTestCase):
    """The packing list and certificate of origin, read from the deliveries an export's goods travelled under."""

    def setUp(self):
        super().setUp()
        from apps.accounting.models import PartyTaxProfile

        from .tests_base import a_port

        call_command("setup_roles", verbosity=0)
        PartyTaxProfile.objects.create(party=self.customer, gst_registration="overseas")
        self.order = SalesOrder.objects.create(
            customer=self.customer, order_date=datetime.date(2026, 3, 1), currency=self.usd, port_address=a_port(),
            port_of_discharge="Jebel Ali", incoterm="FOB")
        SalesOrderLine.objects.create(order=self.order, item=self.item, uom=self.uom, quantity=D("10"),
                                      unit_price=D("100"), revenue_account=self.revenue)
        self.order.confirm()

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_each_delivery_line_loaded_loose_is_a_package(self):
        from .exports_pdf import packages

        delivery = self.ship(self.order, "10")
        invoice = self.bill(self.order, on=datetime.date(2026, 3, 3))
        rows, deliveries = packages(invoice)
        self.assertEqual(deliveries, [delivery])
        self.assertEqual([(row[0], row[2], row[3], row[4]) for row in rows],
                         [(f"{delivery.number}: loose", D("10"), None, None)])
        accounts = self.as_("AR Manager")
        for paper in ("packing_list", "certificate_of_origin"):
            with self.subTest(paper):
                response = accounts.get(f"/api/sales/export-invoices/{invoice.pk}/{paper}/")
                self.assertEqual((response.status_code, response["Content-Type"]), (200, "application/pdf"))
                self.assertTrue(response.content.startswith(b"%PDF"))

    def test_an_invoice_no_delivery_travelled_under_says_so(self):
        from .exports_pdf import packages

        invoice = self.bill(self.order, on=datetime.date(2026, 3, 3))
        with self.assertRaisesMessage(ValidationError, "No posted delivery travelled under"):
            packages(invoice)


def _bale_test_case():
    from apps.manufacturing.tests_bales import BaleTestCase

    return BaleTestCase


class PackingListFromBalesTests(_bale_test_case()):
    """
    A bale on the delivery is one package: the bale fixture's two bundles of 500 bags at a 110 g target, 1,000 bags,
    110.000 kg net, and 111.400 kg on the floor scale (calc_w3-trade/l20_scenarios.py, part P).
    """

    def test_each_bale_is_a_package_with_its_bags_and_weights(self):
        from apps.accounting.models import Account, AccountType, PartyTaxProfile
        from apps.manufacturing.bales import load
        from apps.manufacturing.tests_orders import TODAY

        from .exports_pdf import packages, packing_list_pdf
        from .models import Delivery
        from .tests_base import a_port

        ar = Account.objects.create(code="1100", name="Receivable", account_type=AccountType.ASSET)
        revenue = Account.objects.create(code="4000", name="Export sales", account_type=AccountType.INCOME)
        PartyTaxProfile.objects.create(party=self.cement, gst_registration="overseas")
        bale = self.bale(gross_kg="111.4")
        order = SalesOrder.objects.create(customer=self.cement, order_date=TODAY, port_address=a_port())
        line = SalesOrderLine.objects.create(order=order, item=self.bag, uom=self.pcs, warehouse=self.plant,
                                             quantity=D("1000"), unit_price=D("12"), revenue_account=revenue)
        order.confirm()
        delivery = Delivery.objects.create(sales_order=order, delivery_date=TODAY)
        load(delivery, [bale])
        delivery.post()
        invoice = order.create_invoice(ar, invoice_date=TODAY)
        invoice.post()
        rows, _ = packages(invoice)
        self.assertEqual(rows, [(bale.number, line.label(), D("1000"), D("110.000"), D("111.400"))])
        self.assertTrue(packing_list_pdf(invoice).content.startswith(b"%PDF"))
