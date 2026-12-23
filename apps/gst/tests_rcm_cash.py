"""
Reverse charge after the books: the self-invoice (s.31(3)(f), Rule 47A), the payment voucher
(s.31(3)(g)), the tax paid in cash (s.2(82), s.49(4)) and GSTR-3B 6.1. Figures worked in
/home/user/work/calc_fix_rcm/rcm.py:

  unregistered trucker, freight 10,000 on 10 Sep 2026, IGST 5% under reverse charge = 500
  self-invoice due within 30 days of receipt: 10 Oct 2026 is the last day, 11 Oct refused
  local unregistered supplier 4,000 at CGST 2.5% + SGST 2.5% = 100 + 100
  September challan: deposit 700 (IGST 500, CGST 100, SGST 100), set off 700; bank -700, payable 0
  3.1(d) 14,000 and 500/100/100; 4(A)(3) 0 before the challan, 500/100/100 after; 6.1 cash 500/100/100
  half the freight debited back in September first: IGST 250, challan 450
  voucher on a payment of 4,000 of the 10,000 bill: IGST 200; of 3,333: 166.65
"""

import itertools
import re
from unittest import mock

import datetime
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import tag
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.gst import GstSettings
from apps.accounting.models import Account, AccountType, Payment, PaymentDirection, Tax, TaxScope
from apps.core.models import Address, Company, PartyRole
from apps.purchasing.models import Bill, BillLine, BillPayment
from apps.web.health import _gst_cash_ledger, _payment_vouchers, _self_invoices

from .returns import gstr3b
from .reverse_charge_documents import render_payment_voucher_pdf, render_self_invoice_pdf
from .reverse_charge import (GstCashPayment, PaymentVoucher, SelfInvoice, awaiting_payment_voucher,
                             awaiting_self_invoice, cash_ledger)
from .tests import DAY, GstReturnTestCase, gstin

SEPTEMBER = (DAY.replace(day=1), DAY.replace(day=30))
OCTOBER = (datetime.date(2026, 10, 1), datetime.date(2026, 10, 31))


# A regular registrant's bill carries its invoice number (O396); one each, as the duplicate check asks.
INVOICE_NUMBERS = itertools.count(1)

class ReverseChargeCashTestCase(GstReturnTestCase):
    def setUp(self):
        super().setUp()

        def account(code, kind, **more):
            return Account.objects.create(code=code, name=code, account_type=kind, **more)

        self.rcm_igst = account("2291", AccountType.LIABILITY)
        self.rcm_local = account("2292", AccountType.LIABILITY)
        self.itc = account("1390", AccountType.ASSET)
        self.waiting = account("1391", AccountType.ASSET)
        self.bank = account("1010", AccountType.ASSET, holds_money=True)
        self.ecl = account("1395", AccountType.ASSET)

        def rcm(code, rate, head, owed):
            return Tax.objects.create(code=code, name=code, rate=D(rate), gst_head=head, scope=TaxScope.PURCHASE,
                                      paid_account=self.itc, reverse_charge=True, reverse_charge_account=owed,
                                      reverse_charge_waiting_account=self.waiting)

        self.igst5 = rcm("IGST5RC", "5", "igst", self.rcm_igst)
        self.cgst25 = rcm("CGST25RC", "2.5", "cgst", self.rcm_local)
        self.sgst25 = rcm("SGST25RC", "2.5", "sgst", self.rcm_local)
        self.trucker = self.party("TRUCKER", role=PartyRole.VENDOR, gst_state="29", gst_registration="unregistered")
        self.local = self.party("LOCAL", role=PartyRole.VENDOR, gst_state="27", gst_registration="unregistered")
        self.gta = self.party("GTA", role=PartyRole.VENDOR, gstin=gstin("29AABCV4444D1Z"))

    def bill(self, vendor, amount, taxes, day=DAY):
        bill = Bill.objects.create(vendor=vendor, bill_date=day, payable_account=self.ap,
                                   reference=f"INV/{next(INVOICE_NUMBERS)}")
        line = BillLine.objects.create(bill=bill, charge=self.freight, quantity=D("1"), unit_price=D(amount),
                                       expense_account=self.expense)
        line.taxes.set(taxes)
        bill.post()
        return Bill.objects.get(pk=bill.pk)

    def freight_bill(self, vendor=None, day=DAY):
        return self.bill(vendor or self.trucker, "10000", [self.igst5], day)

    def local_bill(self):
        return self.bill(self.local, "4000", [self.cgst25, self.sgst25])

    def pay(self, cpin="12345678901234", day=datetime.date(2026, 10, 15), month="2026-09"):
        return GstCashPayment.pay(month, day, self.bank, self.ecl, cpin)

    def paid_supplier(self, bill, amount, day=datetime.date(2026, 9, 15)):
        payment = Payment.objects.create(party=bill.vendor, direction=PaymentDirection.DISBURSEMENT,
                                         payment_date=day, amount=D(amount), bank_account=self.bank,
                                         counterpart_account=self.ap)
        payment.post()
        BillPayment.objects.create(bill=bill, payment=payment, amount=D(amount))
        return Payment.objects.get(pk=payment.pk)


class SelfInvoiceTests(ReverseChargeCashTestCase):
    def test_issued_from_the_bill_in_its_own_series(self):
        bill = self.freight_bill()
        made = SelfInvoice.issue(bill, on_date=DAY)
        self.assertEqual((made.number, made.received_on, made.taxable, made.igst, made.cgst),
                         ("SI-2026-00001", DAY, D("10000.00"), D("500.00"), D("0.00")))
        second = SelfInvoice.issue(self.local_bill(), on_date=DAY)
        self.assertEqual((second.number, second.cgst, second.sgst), ("SI-2026-00002", D("100.00"), D("100.00")))

    def test_the_thirtieth_day_is_the_last(self):
        bill = self.freight_bill()
        with self.assertRaisesMessage(ValidationError, "by 10 Oct 2026 (CGST Rule 47A)"):
            SelfInvoice.issue(bill, on_date=datetime.date(2026, 10, 11))
        self.assertEqual(SelfInvoice.issue(bill, on_date=datetime.date(2026, 10, 10)).number, "SI-2026-00001")

    def test_refusals(self):
        with self.assertRaisesMessage(ValidationError, "the supplier's own tax invoice is the document"):
            SelfInvoice.issue(self.freight_bill(vendor=self.gta), on_date=DAY)
        bill = self.freight_bill()
        with self.assertRaisesMessage(ValidationError, "the supply was received on 2026-09-10"):
            SelfInvoice.issue(bill, on_date=datetime.date(2026, 9, 9))
        SelfInvoice.issue(bill, on_date=DAY)
        with self.assertRaisesMessage(ValidationError, "has a self-invoice standing"):
            SelfInvoice.issue(bill, on_date=DAY)
        plain = self.bill(self.trucker, "500", [])
        with self.assertRaisesMessage(ValidationError, "bears no tax under reverse charge"):
            SelfInvoice.issue(plain, on_date=DAY)

    def test_cancelled_never_edited_or_deleted(self):
        made = SelfInvoice.issue(self.freight_bill(), on_date=DAY)
        made.igst = D("1")
        with self.assertRaisesMessage(ValidationError, "cancel it and issue another"):
            made.save()
        with self.assertRaisesMessage(ValidationError, "cancel it"):
            SelfInvoice.objects.get(pk=made.pk).delete()
        made = SelfInvoice.objects.get(pk=made.pk)
        with self.assertRaisesMessage(ValidationError, "is not cancelled on 2026-09-09: it was issued on 2026-09-10"):
            made.cancel("wrong supplier", on_date=datetime.date(2026, 9, 9))
        with self.assertRaisesMessage(ValidationError, "Say why"):
            made.cancel("", on_date=DAY)
        made.cancel("wrong figures", on_date=datetime.date(2026, 9, 12))
        self.assertEqual(SelfInvoice.objects.get(pk=made.pk).cancelled_on, datetime.date(2026, 9, 12))
        again = SelfInvoice.issue(made.bill, on_date=datetime.date(2026, 9, 12))
        self.assertEqual(again.number, "SI-2026-00002")

    def test_the_health_line_lists_every_supply_without_one(self):
        bill = self.freight_bill()
        self.freight_bill(vendor=self.gta)  # registered: its own invoice is the document
        self.assertEqual([(found.number, last) for found, _, last in awaiting_self_invoice()],
                         [(bill.number, datetime.date(2026, 10, 10))])
        finding = _self_invoices(datetime.date(2026, 10, 26))
        self.assertEqual((finding["ok"], finding["count"]), (False, 1))
        self.assertIn("(overdue)", finding["rows"][0]["label"])
        SelfInvoice.issue(bill, on_date=DAY)
        self.assertEqual(_self_invoices(DAY)["ok"], True)

    def test_a_whole_debit_note_cancels_it_and_a_part_one_does_not(self):
        bill = self.freight_bill()
        made = SelfInvoice.issue(bill, on_date=DAY)
        half = bill.create_debit_note(quantities={bill.lines.get(): D("0.5")})
        Bill.objects.filter(pk=half.pk).update(bill_date=datetime.date(2026, 9, 20), reported_in="2026-09")
        self.assertIsNone(SelfInvoice.objects.get(pk=made.pk).cancelled_on)
        rest = bill.create_debit_note(quantities={bill.lines.get(): D("0.5")})
        made = SelfInvoice.objects.get(pk=made.pk)
        self.assertEqual(made.cancelled_on, max(rest.bill_date, DAY))
        self.assertIn(rest.number, made.cancellation_reason)
        self.assertEqual(awaiting_self_invoice(), [])
        with self.assertRaisesMessage(ValidationError, "took back all of"):
            SelfInvoice.issue(bill, on_date=DAY)

    def test_a_supplier_who_registers_mid_month(self):
        before = self.freight_bill(day=datetime.date(2026, 9, 5))
        profile = self.trucker.tax_profile
        profile.gstin, profile.gst_registration = gstin("29AABCT5555E1Z"), "regular"
        profile.save()
        after = self.freight_bill(day=datetime.date(2026, 9, 20))
        self.assertEqual([bill.pk for bill, _, _ in awaiting_self_invoice()], [before.pk])
        with self.assertRaisesMessage(ValidationError, "was registered"):
            SelfInvoice.issue(after, on_date=datetime.date(2026, 9, 20))
        self.assertEqual(SelfInvoice.issue(before, on_date=datetime.date(2026, 9, 20)).igst, D("500.00"))


class CashPaymentTests(ReverseChargeCashTestCase):
    def test_paid_in_cash_through_the_cash_ledger_and_then_claimed(self):
        # Both suppliers unregistered: the credit rests on the self-invoices as well (review_rcm F2).
        SelfInvoice.issue(self.freight_bill(), on_date=DAY)
        SelfInvoice.issue(self.local_bill(), on_date=DAY)
        before = gstr3b(*SEPTEMBER)
        self.assertEqual(before["4A3"], {"igst": D("0"), "cgst": D("0"), "sgst": D("0"), "cess": D("0")})
        self.assertEqual(len([w for w in before["warnings"] if w.startswith("Reverse charge")]), 3)
        payment = self.pay()
        self.assertEqual((payment.igst, payment.cgst, payment.sgst, payment.total()),
                         (D("500.00"), D("100.00"), D("100.00"), D("700.00")))
        self.assertEqual((self.ledger("2291"), self.ledger("2292"), self.ledger("1010"), self.ledger("1395")),
                         (D("0.00"), D("0.00"), D("700.00"), D("0.00")))
        result = gstr3b(*SEPTEMBER)
        self.assertEqual(result["3.1d"], {"taxable": D("14000.00"), "igst": D("500.00"), "cgst": D("100.00"),
                                          "sgst": D("100.00"), "cess": D("0")})
        paid = {"igst": D("500.00"), "cgst": D("100.00"), "sgst": D("100.00"), "cess": D("0")}
        self.assertEqual(result["4A3"], paid)
        self.assertEqual(result["6.1"]["reverse_charge"]["paid_in_cash"], paid)
        self.assertEqual(result["6.1"]["reverse_charge"]["paid_through_itc"]["igst"], D("0"))
        self.assertEqual([w for w in result["warnings"] if w.startswith("Reverse charge")], [])
        ledger = cash_ledger(self.ecl)
        self.assertEqual((ledger["heads"]["igst"]["deposited"], ledger["heads"]["igst"]["set_off"],
                          ledger["ledger"], ledger["difference"]), (D("500.00"), D("500.00"), D("0.00"), D("0.00")))
        self.assertTrue(_gst_cash_ledger(DAY)["ok"])
        with self.assertRaisesMessage(ValidationError, "No reverse-charge tax of September 2026 is waiting"):
            self.pay(cpin="12345678901235")

    def test_refusals(self):
        self.freight_bill()
        with self.assertRaisesMessage(ValidationError, "14 digits"):
            self.pay(cpin="1234")
        with self.assertRaisesMessage(ValidationError, "not a bank, cash or card account"):
            GstCashPayment.pay("2026-09", datetime.date(2026, 10, 15), self.ecl, self.itc, "12345678901234")
        with self.assertRaisesMessage(ValidationError, "an asset account of its own"):
            GstCashPayment.pay("2026-09", datetime.date(2026, 10, 15), self.bank, self.rcm_igst, "12345678901234")
        with self.assertRaisesMessage(ValidationError, "the last of it is dated 10 Sep 2026"):
            self.pay(day=datetime.date(2026, 9, 9))
        with self.assertRaisesMessage(ValidationError, "No reverse-charge tax of October 2026"):
            self.pay(month="2026-10")

    def test_voided_the_tax_is_owed_again_and_the_credit_goes(self):
        self.freight_bill()
        payment = self.pay()
        with self.assertRaisesMessage(ValidationError, "it was paid on 2026-10-15"):
            payment.void(on_date=datetime.date(2026, 10, 14))
        payment.void(on_date=datetime.date(2026, 10, 20))
        self.assertEqual((self.ledger("2291"), self.ledger("1010"), self.ledger("1395")),
                         (D("500.00"), D("0.00"), D("0.00")))
        result = gstr3b(*SEPTEMBER)
        self.assertEqual((result["4A3"]["igst"], result["6.1"]["reverse_charge"]["paid_in_cash"]["igst"]),
                         (D("0"), D("0")))
        with self.assertRaisesMessage(ValidationError, "already been voided"):
            GstCashPayment.objects.get(pk=payment.pk).void()
        again = self.pay(cpin="12345678901299", day=datetime.date(2026, 10, 21))
        self.assertEqual(again.igst, D("500.00"))
        self.assertTrue(_gst_cash_ledger(DAY)["ok"])
        payment.cpin = "99999999999999"
        with self.assertRaisesMessage(ValidationError, "would change its cpin: a wrong one is voided"):
            payment.save()

    def test_a_debit_note_before_the_challan_pays_less_and_after_it_is_not_paid_back(self):
        bill = self.freight_bill()
        self.local_bill()
        note = bill.create_debit_note(quantities={bill.lines.get(): D("0.5")})
        Bill.objects.filter(pk=note.pk).update(bill_date=datetime.date(2026, 9, 20), reported_in="2026-09")
        payment = self.pay()
        self.assertEqual((payment.igst, payment.total()), (D("250.00"), D("450.00")))
        self.assertEqual((self.ledger("2291"), self.ledger("2292")), (D("0.00"), D("0.00")))
        later = self.freight_bill(day=datetime.date(2026, 9, 25))
        self.pay(cpin="12345678901236", day=datetime.date(2026, 10, 15))
        back = later.create_debit_note(quantities={later.lines.get(): D("1")})
        Bill.objects.filter(pk=back.pk).update(bill_date=datetime.date(2026, 10, 5), reported_in="2026-10")
        with self.assertRaisesMessage(ValidationError, "nets to IGST -500.00"):
            self.pay(cpin="12345678901237", day=datetime.date(2026, 10, 20), month="2026-10")
        self.assertEqual(gstr3b(*OCTOBER)["3.1d"]["igst"], D("-500.00"))

    def test_it_clears_the_account_the_tax_was_owed_into_not_the_one_named_now(self):
        self.freight_bill()
        moved = Account.objects.create(code="2299", name="moved", account_type=AccountType.LIABILITY)
        self.igst5.reverse_charge_account = moved
        self.igst5.save()
        self.pay()
        self.assertEqual((self.ledger("2291"), self.ledger("2299")), (D("0.00"), D("0.00")))


class PaymentVoucherTests(ReverseChargeCashTestCase):
    def test_issued_with_the_payment_at_its_share_of_the_tax_and_cancelled_with_its_void(self):
        bill = self.freight_bill(vendor=self.gta)
        payment = self.paid_supplier(bill, "4000")
        self.assertEqual(_payment_vouchers(DAY)["count"], 1)
        [voucher] = PaymentVoucher.issue_for(payment)
        self.assertEqual((voucher.number, voucher.date, voucher.amount, voucher.igst),
                         ("PV-2026-00001", datetime.date(2026, 9, 15), D("4000.00"), D("200.00")))
        self.assertTrue(_payment_vouchers(DAY)["ok"])
        with self.assertRaisesMessage(ValidationError, "without a voucher"):
            PaymentVoucher.issue_for(payment)
        other = self.paid_supplier(bill, "3333")
        self.assertEqual(PaymentVoucher.issue_for(other)[0].igst, D("166.65"))
        payment.void(on_date=datetime.date(2026, 9, 18))
        self.assertEqual(PaymentVoucher.objects.get(pk=voucher.pk).cancelled_on, datetime.date(2026, 9, 18))
        self.assertTrue(_payment_vouchers(DAY)["ok"])
        with self.assertRaisesMessage(ValidationError, "not a posted payment standing"):
            PaymentVoucher.issue_for(Payment.objects.get(pk=payment.pk))


def text_of(pdf):
    found = re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", pdf)
    return " ".join(re.sub(rb"\\(.)", rb"\1", t).decode("cp1252", "replace") for t in found)


class IssuedThenMoved(ReverseChargeCashTestCase):
    """A self-invoice and a payment voucher issued, then the plant renamed, moved and re-registered (O552)."""

    def issued(self):
        Company.objects.update(legal_name="Deccan Polysacks Private Limited", tax_id=self.settings.gstin,
                               address=Address.objects.create(line1="Plot 14, MIDC", city="Aurangabad"),
                               phone="0240 248 1100")
        made = SelfInvoice.issue(self.freight_bill(), on_date=DAY)
        [voucher] = PaymentVoucher.issue_for(self.paid_supplier(self.freight_bill(vendor=self.gta), "4000"))
        return made, voucher

    def moved(self):
        """Renamed, moved and re-registered after both were issued."""
        new = gstin("27AABCD9999E1Z")
        Company.objects.update(name="Deccan Packaging", legal_name="Deccan Packaging Limited", tax_id=new,
                               address=Address.objects.create(line1="Gut 210, Waluj", city="Aurangabad"),
                               phone="0240 255 0000")
        GstSettings.objects.update(gstin=new)
        return new


class WhatWasIssuedIsWhatReprints(IssuedThenMoved):
    """
    O552: a self-invoice and a payment voucher printed the plant's GSTIN (GstSettings.active()) and letterhead (the
    company) as they stood on the day of printing, so SI-2026-00001 reprinted after a re-registration carried the
    new GSTIN. Each keeps both as issued, and the printout reads only what is kept.
    """

    def test_a_reprint_after_a_new_gstin_and_name_says_what_was_issued(self):
        made, voucher = self.issued()
        old = self.settings.gstin
        letterhead = {"name": "Deccan Polysacks", "legal_name": "Deccan Polysacks Private Limited",
                      "address": ["Plot 14, MIDC", "Aurangabad"], "tax_id": old, "tax_label": "GSTIN",
                      "contacts": ["0240 248 1100"]}
        for document in (made, voucher):
            document.refresh_from_db()
            self.assertEqual((document.recipient_gstin, document.letterhead), (old, letterhead))
        new = self.moved()
        for render, document in ((render_self_invoice_pdf, made), (render_payment_voucher_pdf, voucher)):
            with self.subTest(document.number), mock.patch("reportlab.rl_config.pageCompression", 0):
                printed = text_of(render(type(document).objects.get(pk=document.pk)))
                self.assertIn(old, printed)
                self.assertIn("Deccan Polysacks", printed)
                self.assertIn("Plot 14, MIDC", printed)
                self.assertNotIn(new, printed)
                self.assertNotIn("Deccan Packaging", printed)
                self.assertNotIn("Waluj", printed)
                # The foot closes with the phone it was issued with, not today's (O566).
                self.assertIn("0240 248 1100", printed)
                self.assertNotIn("0240 255 0000", printed)
        # Kept, it is fixed with the rest of what was issued.
        made.recipient_gstin = new
        with self.assertRaisesMessage(ValidationError, "cancel it and issue another"):
            made.save()

    def test_the_audit_sees_a_printout_read_todays_settings(self):
        from apps.core.management.commands.audit_invariants import Command, app_sources

        def findings(old, new):
            sources = app_sources()
            sources["gst"] = {path: text.replace(old, new) if path.name == "reverse_charge_documents.py" else text
                              for path, text in sources["gst"].items()}
            return [text for _, text in Command().kept_settings_read_live(["gst"], sources) if " prints " in text]

        self.assertEqual(findings("", ""), [])
        planted = findings("[\"Recipient's GSTIN\", document.recipient_gstin]",
                           "[\"Recipient's GSTIN\", GstSettings.active().gstin]")
        self.assertEqual(len(planted), 2, planted)
        self.assertTrue(all("prints `GstSettings.active()` as it stands" in text for text in planted), planted)
        signed = findings('signatory=document.letterhead.get("name", "")', "signatory=Company.get().name")
        self.assertEqual(len(signed), 2, signed)


@tag("migration")
class KeptAsIssuedMigrationTests(IssuedThenMoved):
    """gst 0012 run as it runs: a row issued before it keeps the settings as they stand on the day it runs."""

    @classmethod
    def _databases_support_transactions(cls):
        return False  # a TransactionTestCase: the executor changes the schema

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate(target)

    def test_rows_issued_before_are_filled_from_the_settings_on_the_day_it_runs(self):
        made, voucher = self.issued()
        self.migrate([("gst", "0011_where_goods_went")])
        new = self.moved()
        self.migrate([("gst", "0012_kept_as_issued")])
        for model, pk in ((SelfInvoice, made.pk), (PaymentVoucher, voucher.pk)):
            row = model.objects.get(pk=pk)
            self.assertEqual(row.recipient_gstin, new)
            self.assertEqual(row.letterhead, {"name": "Deccan Packaging", "legal_name": "Deccan Packaging Limited",
                                              "address": ["Gut 210, Waluj", "Aurangabad"], "tax_id": new})

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()


class ReverseChargeApiTests(ReverseChargeCashTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_officer_issues_and_cancels_the_ap_manager_pays(self):
        bill = self.freight_bill()
        officer, ap, clerk = self.as_("GST Officer"), self.as_("AP Manager"), self.as_("Purchasing Clerk")
        self.assertEqual(clerk.post("/api/gst/self-invoices/", {"bill": bill.pk}, format="json").status_code, 403)
        response = officer.post("/api/gst/self-invoices/", {"bill": bill.pk, "date": "2026-09-10"}, format="json")
        self.assertEqual((response.status_code, response.data["number"], response.data["igst"]),
                         (201, "SI-2026-00001", "500.00"))
        late = officer.post("/api/gst/self-invoices/", {"bill": self.freight_bill().pk, "date": "2026-10-11"},
                            format="json")
        self.assertEqual(late.status_code, 400)
        self.assertIn("Rule 47A", str(late.data))
        self.assertEqual(len(officer.get("/api/gst/self-invoices/awaiting/").data), 1)
        cancel = officer.post(f"/api/gst/self-invoices/{response.data['id']}/cancel/",
                              {"reason": "typed twice", "date": "2026-09-11"}, format="json")
        self.assertEqual((cancel.status_code, cancel.data["cancelled_on"]), (200, "2026-09-11"))
        data = {"month": "2026-09", "date": "2026-10-15", "bank_account": self.bank.pk,
                "cash_ledger_account": self.ecl.pk, "cpin": "12345678901234"}
        self.assertEqual(officer.post("/api/gst/cash-payments/pay/", data, format="json").status_code, 403)
        paid = ap.post("/api/gst/cash-payments/pay/", data, format="json")
        self.assertEqual((paid.status_code, paid.data["igst"]), (201, "1000.00"))
        self.assertEqual(officer.get("/api/gst/gstr3b/?period=2026-09").data["6.1"]["reverse_charge"]
                         ["paid_in_cash"]["igst"], D("1000.00"))
        ledger = officer.get(f"/api/gst/cash-payments/cash_ledger/?account={self.ecl.pk}")
        self.assertEqual((ledger.status_code, ledger.data["difference"]), (200, D("0.00")))
        voided = ap.post(f"/api/gst/cash-payments/{paid.data['id']}/void/", {"date": "2026-10-16"}, format="json")
        self.assertEqual((voided.status_code, voided.data["voided"]), (200, True))


class NothingSentIsDroppedTests(ReverseChargeApiTests):
    """
    O574: the self-invoice and payment voucher creates read request.data themselves and dropped a key they do
    not take. Asked as the people who issue each, a key it does not take is refused beside it, and nothing is made.
    """

    def test_the_self_invoice_refuses_a_key_it_does_not_take(self):
        bill = self.freight_bill()
        officer = self.as_("GST Officer")
        # `issued_on` for `date`: dropped, the self-invoice dated today, and refused as late under Rule 47A.
        refused = officer.post("/api/gst/self-invoices/", {"bill": bill.pk, "issued_on": "2026-09-10"}, format="json")
        self.assertEqual((refused.status_code, list(refused.data)), (400, ["issued_on"]), refused.content)
        self.assertEqual([str(words) for words in refused.data["issued_on"]],
                         ["This does not take `issued_on`, and would drop it without a word; it takes `bill`, `date`."])
        self.assertFalse(SelfInvoice.objects.exists())
        made = officer.post("/api/gst/self-invoices/", {"bill": bill.pk, "date": "2026-09-10"}, format="json")
        self.assertEqual((made.status_code, made.data["date"]), (201, "2026-09-10"))

    def test_the_payment_voucher_refuses_a_key_it_does_not_take(self):
        payment = self.paid_supplier(self.freight_bill(vendor=self.gta), "4000")
        ap = self.as_("AP Manager")
        # A voucher is dated by its payment; a `date` sent was dropped, and the voucher dated otherwise.
        refused = ap.post("/api/gst/payment-vouchers/", {"payment": payment.pk, "date": "2026-09-20"}, format="json")
        self.assertEqual((refused.status_code, list(refused.data)), (400, ["date"]), refused.content)
        self.assertIn("it takes `payment`.", str(refused.data["date"][0]))
        self.assertFalse(PaymentVoucher.objects.exists())
        self.assertEqual(ap.post("/api/gst/payment-vouchers/", {"payment": payment.pk}, format="json").status_code, 201)


class KeptAccountAndRoundingTests(ReverseChargeCashTestCase):
    """
    The debit note gives back into the account its bill owed into, and every side books each tax in base,
    rounded, as the challan pays it (/home/user/work/calc_fix_rcm/fx_drift.py):
      0.37 + 0.37 USD at 83.3367: rows 30.83 + 30.83 = 61.66; summed first, 61.67, and a paisa left for good.
    """

    def test_a_debit_note_gives_back_into_the_bills_account_after_the_tax_moved(self):
        bill = self.freight_bill()
        moved = Account.objects.create(code="2299", name="moved", account_type=AccountType.LIABILITY)
        self.igst5.reverse_charge_account = moved
        self.igst5.save()
        note = bill.create_debit_note(quantities={bill.lines.get(): D("0.5")})
        Bill.objects.filter(pk=note.pk).update(bill_date=datetime.date(2026, 9, 20), reported_in="2026-09")
        self.assertEqual((self.ledger("2291"), self.ledger("2299")), (D("250.00"), D("0.00")))
        self.pay()
        self.assertEqual((self.ledger("2291"), self.ledger("2299"), self.ledger("1395")),
                         (D("0.00"), D("0.00"), D("0.00")))

    def test_a_rate_that_does_not_come_out_even_foots_to_the_paisa(self):
        from apps.core.models import ExchangeRate

        ExchangeRate.objects.create(currency=self.usd, rate=D("83.3367"), valid_from=datetime.date(2026, 9, 1))
        abroad = self.party("ABROAD", role=PartyRole.VENDOR, currency=self.usd, gst_registration="overseas")
        bill = Bill.objects.create(vendor=abroad, bill_date=DAY, payable_account=self.ap, currency=self.usd)
        for _ in range(2):
            line = BillLine.objects.create(bill=bill, charge=self.freight, quantity=D("1"), unit_price=D("7.40"),
                                           expense_account=self.expense)
            line.taxes.set([self.igst5])
        bill.post()
        self.assertEqual((self.ledger("2291"), self.ledger("2000")), (D("61.66"), D("1233.38")))
        self.assertEqual(gstr3b(*SEPTEMBER)["3.1d"]["igst"], D("61.66"))
        payment = self.pay()
        self.assertEqual(payment.igst, D("61.66"))
        self.assertEqual((self.ledger("2291"), self.ledger("1395"), self.ledger("1010")),
                         (D("0.00"), D("0.00"), D("61.66")))
        self.assertTrue(_gst_cash_ledger(DAY)["ok"])

    def test_the_audit_sees_the_account_read_through_the_tax(self):
        from apps.core.management.commands.audit_invariants import Command, app_sources

        def findings(old, new):
            sources = app_sources()
            sources["purchasing"] = {path: text.replace(old, new) if path.name == "models.py" else text
                                     for path, text in sources["purchasing"].items()}
            return [text for _, text in Command().kept_settings_read_live(["purchasing"], sources)
                    if "reverse_charge_account" in text]

        self.assertEqual(findings("", ""), [])
        planted = findings("owed, waiting, _ = reverse_charge_accounts_at_posting(line, tax)",
                           "owed, waiting = tax.reverse_charge_account, tax.reverse_charge_waiting_account")
        self.assertTrue(planted)
        self.assertTrue(all("_build_journal_entry reads `tax.reverse_charge" in text for text in planted), planted)
        keyed = findings("reverse_charge_accounts_at_posting(self.line, self.tax)",
                         "(self.tax.reverse_charge_account_id, None, None)")
        self.assertTrue(any("self.tax.reverse_charge_account_id" in text for text in keyed), keyed)


class CashLedgerReadTests(ReverseChargeApiTests):
    """review_rcm F1: the cash-ledger view answers for the cash ledger and the reverse-charge payables only."""

    def test_only_its_own_accounts_and_only_for_those_who_may(self):
        self.freight_bill()
        self.pay()
        officer, clerk = self.as_("GST Officer"), self.as_("Purchasing Clerk")
        url = "/api/gst/cash-payments/cash_ledger/?account="
        self.assertEqual(officer.get(f"{url}{self.ecl.pk}").status_code, 200)
        self.assertEqual(officer.get(f"{url}{self.rcm_igst.pk}").status_code, 200)
        refused = officer.get(f"{url}{self.ap.pk}")
        self.assertEqual(refused.status_code, 400)
        self.assertNotIn("ledger", refused.data)
        self.assertEqual(officer.get(f"{url}{self.bank.pk}").status_code, 400)
        self.assertEqual(clerk.get(f"{url}{self.ecl.pk}").status_code, 403)


class ReceivedOnTests(ReverseChargeCashTestCase):
    """review_rcm F3: a service with no receipt document is received on its bill's date."""

    def test_a_service_is_received_on_its_bills_date(self):
        from .reverse_charge import received_on

        bill = self.freight_bill(day=datetime.date(2026, 9, 3))
        self.assertEqual(received_on(bill), datetime.date(2026, 9, 3))
        self.assertEqual(SelfInvoice.issue(bill, on_date=datetime.date(2026, 10, 3)).received_on,
                         datetime.date(2026, 9, 3))


class VoucherRemainderTests(ReverseChargeCashTestCase):
    """
    review_rcm F4: 3333.33 + 3333.33 + 3333.34 of 10,000 at IGST 500 voucher 500.00 in all, not 500.01. Each
    takes what the payments so far carry, rounded once, less what went before (O677): 500 x 3333.33 / 10,000 =
    166.6665, 166.67; through 6666.66, 333.333, 333.33, so 166.66; the third settles the bill and takes the
    166.67 left. Rounded payment by payment it was 166.67, 166.67 and 166.66.
    """

    def test_the_payment_that_settles_the_bill_takes_the_remainder(self):
        bill = self.freight_bill(vendor=self.gta)
        made = [PaymentVoucher.issue_for(self.paid_supplier(bill, part))[0].igst
                for part in ("3333.33", "3333.33", "3333.34")]
        self.assertEqual(made, [D("166.67"), D("166.66"), D("166.67")])

    def test_a_last_payment_of_a_paisa_takes_no_less_than_nothing(self):
        """
        O677, probe g91: 1,000.20 at CGST and SGST 2.5% each, 25.01 a head, paid 333.40, 333.40, 333.39
        and 0.01. Rounded payment by payment each of the first three took 8.34 (25.01 x 333.40 / 1,000.20 =
        8.3367; x 333.39 / 1,000.20 = 8.3364), 25.02 in all, and the last -0.01. Through the payments so far:
        8.3367, 8.34; 16.6733, 16.67, so 8.33; 25.0098, 25.01, so 8.34; the last 0.00.
        """
        bill = self.bill(self.local, "1000.20", [self.cgst25, self.sgst25])
        made = [PaymentVoucher.issue_for(self.paid_supplier(bill, part))[0]
                for part in ("333.40", "333.40", "333.39", "0.01")]
        self.assertEqual([(voucher.cgst, voucher.sgst) for voucher in made],
                         [(D("8.34"), D("8.34")), (D("8.33"), D("8.33")), (D("8.34"), D("8.34")),
                          (D("0.00"), D("0.00"))])

    def test_after_a_debit_note_the_vouchers_take_what_is_left(self):
        """
        O677, probe g91: 1,000.20 at 25.01 a head; a debit note of half takes 12.51 a head back (25.01 / 2 =
        12.505), so 12.50 is left on 500.10. Paid as three of 166.70, each measured against the bill as posted
        took 25.01 x 166.70 / 1,000.20 = 4.1683, 4.17, and none settled it: 12.51 vouchered. Against the 500.10
        left: 12.50 x 166.70 / 500.10 = 4.1667, 4.17; through 333.40, 8.3333, 8.33, so 4.16; the third settles
        it and takes the 4.17 left.
        """
        bill = self.bill(self.local, "1000.20", [self.cgst25, self.sgst25])
        bill.create_debit_note(quantities={bill.lines.get(): D("0.5")})
        made = [PaymentVoucher.issue_for(self.paid_supplier(bill, "166.70"))[0] for _ in range(3)]
        self.assertEqual([voucher.cgst for voucher in made], [D("4.17"), D("4.16"), D("4.17")])
        self.assertEqual([voucher.sgst for voucher in made], [D("4.17"), D("4.16"), D("4.17")])


class VoucherFollowsItsAllocationTests(ReverseChargeCashTestCase):
    """
    O678, probe g92: a voucher says what its payment paid of its bill, so the allocation it was issued for
    deleted, re-sized or re-pointed cancels it, and the allocation as it then stands awaits its own. 1,000.20
    at CGST and SGST 2.5% each, 25.01 a head: 600.00 applied vouchers 25.01 x 600 / 1,000.20 = 15.0030, 15.00.
    Left standing, the whole bill then paid by another payment was vouchered 10.01 a head (25.01 less the
    15.00 standing). Re-sized to 300.00: 7.5015, 7.50; the 700.20 after it settles the bill and takes 25.01
    less 7.50 = 17.51, where 10.01 was vouchered with the old voucher standing.
    """

    def setUp(self):
        super().setUp()
        self.bill_x = self.bill(self.local, "1000.20", [self.cgst25, self.sgst25])
        self.payment = self.paid_supplier(self.bill_x, "600.00")
        self.voucher = PaymentVoucher.issue_for(self.payment)[0]
        self.allocation = BillPayment.objects.get(payment=self.payment, bill=self.bill_x)

    def heads(self, voucher):
        return (voucher.amount, voucher.cgst, voucher.sgst)

    def test_deleted_its_voucher_is_cancelled(self):
        self.assertEqual(self.heads(self.voucher), (D("600.00"), D("15.00"), D("15.00")))
        self.allocation.delete()
        self.voucher.refresh_from_db()
        self.assertEqual(self.voucher.cancelled_on, timezone.localdate())
        whole = self.paid_supplier(self.bill_x, "1000.20", day=datetime.date(2026, 9, 16))
        self.assertEqual([self.heads(voucher) for voucher in PaymentVoucher.issue_for(whole)],
                         [(D("1000.20"), D("25.01"), D("25.01"))])

    def test_re_sized_it_is_vouchered_again_for_what_it_applies(self):
        self.allocation.amount = D("300.00")
        self.allocation.save()
        self.voucher.refresh_from_db()
        self.assertEqual(self.voucher.cancelled_on, self.allocation.date)
        self.assertEqual([row.pk for row in awaiting_payment_voucher()], [self.allocation.pk])
        self.assertEqual([self.heads(voucher) for voucher in PaymentVoucher.issue_for(self.payment)],
                         [(D("300.00"), D("7.50"), D("7.50"))])
        rest = self.paid_supplier(self.bill_x, "700.20", day=datetime.date(2026, 9, 16))
        self.assertEqual([self.heads(voucher) for voucher in PaymentVoucher.issue_for(rest)],
                         [(D("700.20"), D("17.51"), D("17.51"))])

    def test_re_pointed_its_voucher_goes_with_it(self):
        bill_y = self.bill(self.local, "1000.20", [self.cgst25, self.sgst25])
        self.allocation.bill = bill_y
        self.allocation.save()
        self.voucher.refresh_from_db()
        self.assertIsNotNone(self.voucher.cancelled_on)
        made = PaymentVoucher.issue_for(self.payment)
        self.assertEqual([(voucher.bill_id, *self.heads(voucher)) for voucher in made],
                         [(bill_y.pk, D("600.00"), D("15.00"), D("15.00"))])
        self.assertFalse(PaymentVoucher.objects.filter(bill=self.bill_x, cancelled_on__isnull=True).exists())

    def test_re_dated_alone_it_still_says_what_was_paid(self):
        payment = self.paid_supplier(self.bill(self.local, "1000.20", [self.cgst25, self.sgst25]), "600.00")
        allocation = BillPayment.objects.get(payment=payment)
        BillPayment.objects.filter(pk=allocation.pk).update(date=datetime.date(2026, 9, 15))
        voucher = PaymentVoucher.issue_for(payment)[0]
        allocation.refresh_from_db()
        allocation.date = datetime.date(2026, 9, 20)
        allocation.save()
        voucher.refresh_from_db()
        self.assertEqual((allocation.date, voucher.cancelled_on), (datetime.date(2026, 9, 20), None))

    def test_deleted_over_the_api_by_the_ap_manager(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap")
        user.groups.add(Group.objects.get(name="AP Manager"))
        client = APIClient()
        client.force_authenticate(user)
        response = client.delete(f"/api/purchasing/bill-payments/{self.allocation.pk}/")
        self.assertEqual(response.status_code, 204, response.content)
        self.voucher.refresh_from_db()
        self.assertEqual(self.voucher.cancelled_on, timezone.localdate())


class CreditOnItsDocumentTests(ReverseChargeCashTestCase):
    """
    review_rcm F2 (s.16(2)(a), Rule 36(1)(b)): credit on reverse charge once the tax is paid in cash and its
    document stands. Freight 10,000 from an unregistered trucker, IGST 500:
      paid, no self-invoice: 4(A)(3) 0, 500 waits in 1391; self-invoice issued 20 Oct: 500 to 1390, 4(A)(3) 500
      self-invoice cancelled 22 Oct: 500 back to 1391, 4(A)(3) 0; challan voided: nothing more to take back
      a registered GTA's bill is its own document: claimed with the challan
    """

    def test_it_waits_for_the_self_invoice_and_goes_back_with_it(self):
        bill = self.freight_bill()
        self.pay()
        self.assertEqual((self.ledger("1391"), self.ledger("1390"), gstr3b(*SEPTEMBER)["4A3"]["igst"]),
                         (D("-500.00"), D("0"), D("0")))
        made = SelfInvoice.issue(bill, on_date=datetime.date(2026, 10, 10))
        self.assertEqual((self.ledger("1391"), self.ledger("1390"), gstr3b(*SEPTEMBER)["4A3"]["igst"]),
                         (D("0.00"), D("-500.00"), D("500.00")))
        made.cancel("issued to the wrong supplier", on_date=datetime.date(2026, 10, 22))
        self.assertEqual((self.ledger("1391"), self.ledger("1390"), gstr3b(*SEPTEMBER)["4A3"]["igst"]),
                         (D("-500.00"), D("0.00"), D("0")))
        GstCashPayment.objects.get().void(on_date=datetime.date(2026, 10, 23))
        self.assertEqual((self.ledger("1391"), self.ledger("1390"), self.ledger("2291")),
                         (D("-500.00"), D("0.00"), D("500.00")))

    def test_a_registered_agencys_bill_is_its_document_and_a_void_takes_the_credit_back(self):
        self.freight_bill(vendor=self.gta)
        payment = self.pay()
        self.assertEqual((self.ledger("1390"), gstr3b(*SEPTEMBER)["4A3"]["igst"]), (D("-500.00"), D("500.00")))
        payment.void(on_date=datetime.date(2026, 10, 20))
        self.assertEqual((self.ledger("1391"), self.ledger("1390"), gstr3b(*SEPTEMBER)["4A3"]["igst"]),
                         (D("-500.00"), D("0.00"), D("0")))
