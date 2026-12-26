"""
Vendor payments by bank file (accounting.bank_file). Figures from calc_w3-acct/vendor_bank_file.py: Kosi Polymers
2,36,000.00 and Ganga Sacks 59,000.00 by NEFT on 7 Oct 2026 (2,95,000.00); Kosi's sent back on 9 Oct with 250.00
charged leaves the bank at -59,250.00 and Kosi's bill owing 2,36,000.00 again. Refusals F1 to F19 first.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Currency, Party, PartyBankAccount, PartyRole, PartyRoleAssignment
from apps.purchasing.models import Bill, BillLine, BillPayment
from apps.sales.tests_base import SalesTestCase

from .bank_file import TransferMode, VendorTransfer, VendorTransferFile, rtgs_floor
from .models import Account, AccountType, Instrument, JournalLine, Payment, PaymentDirection

D = datetime.date
OCT6, OCT7, OCT8, OCT9 = D(2026, 10, 6), D(2026, 10, 7), D(2026, 10, 8), D(2026, 10, 9)


def on(day):
    return mock.patch("django.utils.timezone.localdate", return_value=day)


class VendorBankFileTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.payable = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)
        self.expense = Account.objects.create(code="6000", name="Granules", account_type=AccountType.EXPENSE)
        self.charges = Account.objects.create(code="5600", name="Bank charges", account_type=AccountType.EXPENSE)
        self.bank.number_at_bank = "00601234567890"
        self.bank.save()
        self.accountant = User.objects.create_superuser("accountant", "", "x")
        self.kosi = self.vendor("V-KOSI", "Kosi Polymers", "50100012345678", "HDFC0000123")
        self.ganga = self.vendor("V-GANGA", "Ganga Sacks", "30098765432", "SBIN0001234")
        self.kosi_bill = self.bill(self.kosi, "KP/71", "236000")
        self.ganga_bill = self.bill(self.ganga, "GS/12", "59000")

    def vendor(self, code, name, number=None, ifsc=None, confirmed=True):
        party = Party.objects.create(code=code, name=name)
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.VENDOR)
        if number:
            account = PartyBankAccount.objects.create(party=party, account_name=name, bank_name="Bank",
                                                      account_number=number, ifsc=ifsc, is_primary=True)
            if confirmed:
                # Confirmed by a second person, the accountant, who did not enter it (g98).
                account.confirm(by=self.accountant)
        return party

    def bill(self, vendor, reference, amount):
        made = Bill.objects.create(vendor=vendor, bill_date=D(2026, 10, 1), payable_account=self.payable,
                                   reference=reference)
        BillLine.objects.create(bill=made, description="Granules", quantity=Decimal("1"), unit_price=Decimal(amount),
                                expense_account=self.expense)
        made.post()
        return made

    def draft(self, vendor, amount, **more):
        return Payment.objects.create(**{
            "party": vendor, "direction": PaymentDirection.DISBURSEMENT, "payment_date": OCT7,
            "amount": Decimal(amount), "bank_account": self.bank, "counterpart_account": self.payable, **more})

    def write(self, payments, mode=TransferMode.NEFT, value_date=OCT7, **more):
        with on(OCT7):
            return VendorTransferFile.prepare(payments, bank_account=self.bank, mode=mode, value_date=value_date,
                                              **more)

    def balance(self, account, party=None):
        rows = JournalLine.objects.filter(account=account, entry__posted=True)
        if party is not None:
            rows = rows.filter(party=party)
        return sum((row.debit - row.credit for row in rows), Decimal("0"))


class RefusedFiles(VendorBankFileTestCase):
    def test_F1_a_file_of_no_payments(self):
        with self.assertRaisesMessage(ValidationError, "Choose the payments the file pays"):
            self.write([])

    def test_F2_to_F6_what_a_bank_file_does_not_pay(self):
        posted = self.draft(self.kosi, "1000")
        posted.post()
        with self.assertRaisesMessage(ValidationError, "posted already: that money has left the bank"):
            self.write([posted])
        receipt = self.draft(self.kosi, "1000", direction=PaymentDirection.RECEIPT)
        with self.assertRaisesMessage(ValidationError, "money in: a bank file pays money out"):
            self.write([receipt])
        cheque = self.draft(self.ganga, "1000", instrument=Instrument.CHEQUE, cheque_number="000101",
                            cheque_date=OCT7)
        with self.assertRaisesMessage(ValidationError, "paid by cheque, cash or draft, on paper"):
            self.write([cheque])
        other = Account.objects.create(code="1020", name="Other bank", account_type=AccountType.ASSET,
                                       holds_money=True, number_at_bank="111")
        elsewhere = self.draft(self.ganga, "1000", bank_account=other)
        with self.assertRaisesMessage(ValidationError, "paid through another account than"):
            self.write([elsewhere])
        euro = Currency.objects.create(code="EUR", name="Euro")
        foreign = self.draft(self.ganga, "1000", currency=euro)
        with self.assertRaisesMessage(ValidationError, "in a foreign currency: NEFT and RTGS move rupees"):
            self.write([foreign])

    def test_F7_a_payment_on_another_file(self):
        payment = self.draft(self.kosi, "236000")
        made = self.write([payment])
        with self.assertRaisesMessage(ValidationError, f"V-KOSI 236000.00 is on {made.number} already"):
            self.write([Payment.objects.get(pk=payment.pk)])

    def test_F8_to_F11_the_account_it_goes_to(self):
        nobody = self.vendor("V-NONE", "No Account Ltd")
        with self.assertRaisesMessage(ValidationError, "No bank account on V-NONE: the bank pays an account"):
            self.write([self.draft(nobody, "100")])
        waiting = self.vendor("V-WAIT", "Waiting Ltd", "123456789", "UTIB0000001", confirmed=False)
        with self.assertRaisesMessage(ValidationError, "The bank account of V-WAIT is not confirmed: someone other "
                                                       "than whoever entered or changed it confirms it on the party's "
                                                       "page"):
            self.write([self.draft(waiting, "100")])
        old = PartyBankAccount.objects.create(party=self.ganga, account_name="Ganga Sacks", account_number="999",
                                              ifsc="SBIN0001234", is_active=False)
        with self.assertRaisesMessage(ValidationError, "The account named for V-GANGA is archived"):
            self.write([self.draft(self.ganga, "100", paid_to=old)])
        abroad = self.vendor("V-ABRD", "Abroad GmbH")
        iban = PartyBankAccount.objects.create(party=abroad, account_name="Abroad GmbH",
                                               iban="DE89370400440532013000", is_primary=True)
        iban.confirm(by=self.accountant)
        with self.assertRaisesMessage(ValidationError, "The account of V-ABRD has no IFSC"):
            self.write([self.draft(abroad, "100")])

    def test_F12_rtgs_under_its_floor_and_the_floor_dated(self):
        self.assertEqual(rtgs_floor(OCT7)[0], Decimal("200000.00"))
        self.assertIn("RTGS System Regulations", rtgs_floor(OCT7)[1])
        with self.assertRaisesMessage(ValidationError, "RTGS moves 200,000.00 and above (Reserve Bank of India, RTGS "
                                                       "System Regulations, 2013: minimum amount 2,00,000 rupees); "
                                                       "V-GANGA 59000.00 is less. Send it by NEFT."):
            self.write([self.draft(self.kosi, "236000"), self.draft(self.ganga, "59000")], mode=TransferMode.RTGS)
        made = self.write([self.draft(self.kosi, "236000")], mode=TransferMode.RTGS)
        self.assertIn("\r\nRTGS,07/10/2026,", made.text)

    def test_F13_a_value_date_gone_and_a_bank_with_no_number(self):
        with self.assertRaisesMessage(ValidationError, "not on 06 Oct 2026, which has gone"):
            self.write([self.draft(self.kosi, "236000")], value_date=OCT6)
        self.bank.number_at_bank = ""
        self.bank.save()
        with self.assertRaisesMessage(ValidationError, "has no account number at the bank"):
            self.write([self.draft(self.kosi, "236000")])


class TheFile(VendorBankFileTestCase):
    def test_written_in_the_banks_layout_each_row_as_written(self):
        kosi, ganga = self.draft(self.kosi, "236000"), self.draft(self.ganga, "59000")
        made = self.write([ganga, kosi])  # rows in the order the payments were made, whatever order chosen
        number = made.number
        self.assertEqual(made.total, Decimal("295000.00"))
        self.assertEqual(made.text, "\r\n".join([
            "Payment type,Value date,Debit account,Beneficiary name,Account number,IFSC,Amount,Reference,Narration",
            f"NEFT,07/10/2026,00601234567890,Kosi Polymers,50100012345678,HDFC0000123,236000.00,{number}-1,"
            "Payment from Test Co",
            f"NEFT,07/10/2026,00601234567890,Ganga Sacks,30098765432,SBIN0001234,59000.00,{number}-2,"
            "Payment from Test Co",
            "Total,,,,,,295000.00,,2 transfers", ""]))
        kosi.refresh_from_db()
        # The draft names what the file says: the account, the transfer, the value date.
        self.assertEqual((kosi.paid_to, kosi.instrument, kosi.payment_date, kosi.posted),
                         (self.kosi.bank_accounts.get(), Instrument.TRANSFER, OCT7, False))
        row = made.rows.get(payment=kosi)
        account = self.kosi.bank_accounts.get()
        account.account_number = "50100099999999"
        account.save()
        row.refresh_from_db()
        self.assertEqual(row.account_number, "50100012345678")  # the file is what the bank was sent

    def test_a_name_that_reads_as_a_formula_is_written_as_text(self):
        party = self.vendor("V-EQ", "=Sum Traders", "4455667788", "ICIC0000001")
        made = self.write([self.draft(party, "1000")])
        self.assertIn(",'=Sum Traders,", made.text)

    def test_F14_a_payment_on_a_file_not_sent_keeps_to_it(self):
        payment = self.draft(self.kosi, "236000")
        made = self.write([payment])
        payment = Payment.objects.get(pk=payment.pk)
        with on(OCT7), self.assertRaisesMessage(ValidationError, f"is on {made.number}, written for the bank: it posts "
                                                                 "when the file is marked sent"):
            payment.post()
        payment = Payment.objects.get(pk=payment.pk)
        payment.amount = Decimal("230000")
        with self.assertRaisesMessage(ValidationError, "Delete the file to change it, and write it again"):
            payment.save()
        payment = Payment.objects.get(pk=payment.pk)
        payment.memo = "October granules"
        payment.save()  # a memo is not what the file was written with
        with self.assertRaisesMessage(ValidationError, "Delete the file first; the payment is a draft again then"):
            Payment.objects.get(pk=payment.pk).delete()
        # The reverse: the file deleted, the payment is a draft of its own again, posted alone.
        made.delete()
        self.assertFalse(VendorTransfer.objects.exists())
        with on(OCT7):
            Payment.objects.get(pk=payment.pk).post()
        self.assertTrue(Payment.objects.get(pk=payment.pk).posted)


class SendingAndReturning(VendorBankFileTestCase):
    def test_F15_not_before_its_value_date_nor_after_an_account_changed(self):
        made = self.write([self.draft(self.kosi, "236000")], value_date=OCT8)
        with on(OCT7), self.assertRaisesMessage(ValidationError, "is to be paid on 08 Oct 2026; mark it sent on the "
                                                                 "day the bank pays it"):
            made.send()
        account = self.kosi.bank_accounts.get()
        account.ifsc = "HDFC0000999"
        account.save()
        account.confirm(by=self.accountant)
        with on(OCT8), self.assertRaisesMessage(ValidationError, "The account of Kosi Polymers changed since"):
            VendorTransferFile.objects.get(pk=made.pk).send()

    def test_sent_every_payment_posts_on_the_value_date_and_the_file_stays(self):
        kosi, ganga = self.draft(self.kosi, "236000"), self.draft(self.ganga, "59000")
        made = self.write([kosi, ganga])
        with on(OCT7):
            made.send()
        kosi, ganga = Payment.objects.get(pk=kosi.pk), Payment.objects.get(pk=ganga.pk)
        self.assertEqual((kosi.posted, kosi.payment_date, kosi.reference, ganga.posted),
                         (True, OCT7, f"{made.number}-1", True))
        self.assertEqual(kosi.paid_to_particulars, "Bank, A/c 50100012345678, IFSC HDFC0000123")
        self.assertEqual(self.balance(self.bank), Decimal("-295000.00"))
        with on(OCT7), self.assertRaisesMessage(ValidationError, "was marked sent on"):
            VendorTransferFile.objects.get(pk=made.pk).send()
        with self.assertRaisesMessage(ValidationError, "has been sent; a transfer the bank sends back is returned"):
            VendorTransferFile.objects.get(pk=made.pk).delete()

    def test_a_row_sent_back_is_returned_as_a_bounce_and_its_bill_is_owed_again(self):
        kosi, ganga = self.draft(self.kosi, "236000"), self.draft(self.ganga, "59000")
        made = self.write([kosi, ganga])
        row = made.rows.get(payment=kosi)
        with on(OCT7), self.assertRaisesMessage(ValidationError, f"{made.number} has not been sent; nothing was sent "
                                                                 "to return"):
            row.return_unpaid()
        with on(OCT7):
            made.send()
        kosi = Payment.objects.get(pk=kosi.pk)
        BillPayment.objects.create(bill=self.kosi_bill, payment=kosi, amount=Decimal("236000"), date=OCT7)
        self.assertEqual(Bill.objects.get(pk=self.kosi_bill.pk).amount_due(), Decimal("0"))
        row = VendorTransfer.objects.get(pk=row.pk)
        with on(OCT9), self.assertRaisesMessage(ValidationError, "is not returned on 2026-10-06: it was paid on "
                                                                 "2026-10-07"):
            row.return_unpaid(on_date=OCT6)
        with on(OCT8), self.assertRaisesMessage(ValidationError, "that day has not come"):
            row.return_unpaid(on_date=OCT9)
        with on(OCT9):
            row.return_unpaid(charges=Decimal("250.00"), charges_account=self.charges, reason="Account closed")
        kosi = Payment.objects.get(pk=kosi.pk)
        self.assertTrue(kosi.is_voided())
        self.assertEqual((kosi.bounced_on, kosi.bounce_charges, kosi.voided_entry.date, kosi.voided_entry.memo),
                         (OCT9, Decimal("250.00"), OCT9, f"Transfer {row.reference} returned unpaid: Account closed"))
        self.assertEqual(self.balance(self.bank), Decimal("-59250.00"))
        self.assertEqual(self.balance(self.charges), Decimal("250.00"))
        # Its allocation stands as history, and stops counting: the bill is owed again (mistake 1).
        self.assertEqual(Bill.objects.get(pk=self.kosi_bill.pk).amount_due(), Decimal("236000.00"))
        self.assertEqual(self.balance(self.payable, self.kosi), Decimal("-236000.00"))
        row = VendorTransfer.objects.get(pk=row.pk)
        self.assertEqual((row.is_returned(), row.returned_on()), (True, OCT9))
        self.assertFalse(VendorTransfer.objects.get(payment=ganga).is_returned())
        with on(OCT9), self.assertRaisesMessage(ValidationError, "has already been returned"):
            row.return_unpaid()

    def test_a_transfer_recalled_is_voided_not_returned_and_is_not_returned_after(self):
        """
        The other reverse of a sent row: recalled before the bank pays, voided from its payment. It paid nobody,
        but the bank did not send it back: no bounce date, no charges, and the file says voided, not returned.
        """
        kosi = self.draft(self.kosi, "236000")
        made = self.write([kosi])
        with on(OCT7):
            made.send()
            Payment.objects.get(pk=kosi.pk).void(memo="Recalled: wrong vendor")
        row = VendorTransfer.objects.get(file=made)
        self.assertEqual((row.is_returned(), row.returned_on(), row.payment.is_voided(), row.payment.bounced_on),
                         (False, None, True, None))
        self.assertEqual(self.balance(self.bank), Decimal("0.00"))
        with on(OCT9), self.assertRaisesMessage(ValidationError, "recalled: the bank paid nothing and has nothing "
                                                                 "to send back"):
            row.return_unpaid()


class OverTheApi(VendorBankFileTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_ap_manager_writes_sends_and_returns_and_a_clerk_does_not(self):
        kosi, ganga = self.draft(self.kosi, "236000"), self.draft(self.ganga, "59000")
        clerk = self.as_("Purchasing Clerk")
        self.assertEqual(clerk.get("/api/accounting/vendor-transfer-files/").status_code, 403)
        self.assertEqual(clerk.post("/api/accounting/vendor-transfer-files/", {
            "payments": [kosi.pk], "bank_account": self.bank.pk, "mode": "neft", "value_date": "2026-10-07"},
            format="json").status_code, 403)
        ap = self.as_("AP Manager")
        with on(OCT7):
            made = ap.post("/api/accounting/vendor-transfer-files/", {
                "payments": [kosi.pk, ganga.pk], "bank_account": self.bank.pk, "mode": "neft",
                "value_date": "2026-10-07"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        body = made.json()
        self.assertEqual((body["total"], body["sent"], len(body["rows"]), body["rows"][0]["party"]),
                         ("295000.00", False, 2, "V-KOSI"))
        csv = ap.get(f"/api/accounting/vendor-transfer-files/{body['id']}/csv/")
        self.assertEqual((csv.status_code, csv["X-Total-Amount"]), (200, "295000.00"))
        self.assertIn(b"Kosi Polymers,50100012345678,HDFC0000123,236000.00", csv.content)
        with on(OCT7):
            sent = ap.post(f"/api/accounting/vendor-transfer-files/{body['id']}/send/", {}, format="json")
        self.assertEqual((sent.status_code, sent.json()["sent"]), (200, True), sent.content)
        row = body["rows"][0]["id"]
        self.assertEqual(clerk.post(f"/api/accounting/vendor-transfers/{row}/return_unpaid/", {},
                                    format="json").status_code, 403)
        with on(OCT9):
            back = ap.post(f"/api/accounting/vendor-transfers/{row}/return_unpaid/", {
                "date": "2026-10-09", "charges": "250.00", "charges_account": self.charges.pk,
                "reason": "Account closed"}, format="json")
        self.assertEqual(back.status_code, 200, back.content)
        self.assertEqual((back.json()["returned"], back.json()["returned_on"]), (True, "2026-10-09"))
        again = ap.get(f"/api/accounting/vendor-transfer-files/{body['id']}/").json()
        self.assertEqual(again["returned_total"], "236000.00")
        # A file is written once: to change one not sent, delete it and write another.
        self.assertIn(ap.patch(f"/api/accounting/vendor-transfer-files/{body['id']}/", {"narration": "x"},
                               format="json").status_code, (403, 405))
        self.assertEqual(VendorTransferFile.objects.get(pk=body["id"]).narration, "Payment from Test Co")
