"""
Credit taken back and given back (reversals.py). Figures from /home/user/work/calc_w1-gst/rule37.py.
"""

import datetime
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, JournalLine, Payment, PaymentDirection
from apps.purchasing.models import BillPayment

from .models import GstLedgers
from .returns import gstr3b, month
from .reversals import CreditReversal, review
from .tests import D
from .tests_itc import LedgerTestCase

MAY_BILL = datetime.date(2026, 5, 10)


def on(day):
    return mock.patch("django.utils.timezone.localdate", return_value=day)


class CreditLedgerTestCase(LedgerTestCase):
    def setUp(self):
        super().setUp()

        def account(code, kind, **more):
            return Account.objects.create(code=code, name=code, account_type=kind, **more)

        self.bank = account("1010", AccountType.ASSET, holds_money=True)
        self.ledgers = GstLedgers.objects.create(
            input_igst=self.igst.paid_account, input_cgst=self.cgst.paid_account, input_sgst=self.sgst.paid_account,
            output_igst=self.igst.collected_account, output_cgst=self.cgst.collected_account,
            output_sgst=self.sgst.collected_account, cash_ledger=account("1395", AccountType.ASSET),
            credit_on_hold=account("1396", AccountType.ASSET), blocked_credit=account("5810", AccountType.EXPENSE),
            lapsed_credit=account("5811", AccountType.EXPENSE), interest=account("5820", AccountType.EXPENSE),
            late_fee=account("5821", AccountType.EXPENSE))

    def balance(self, account):
        lines = JournalLine.objects.filter(account=account, entry__posted=True)
        return sum((line.debit - line.credit for line in lines), D("0"))

    def claimed_bill(self, day=MAY_BILL, price="10000"):
        """A bill whose credit May's filed GSTR-3B claimed."""
        bill = self.bill_on(self.vendor, price, day)
        period = f"{day:%Y-%m}"
        self.show_in_2b(period, bill)
        with on(month(period)[1] + datetime.timedelta(days=20)):
            self.file(period)
        return bill

    def pay(self, bill, amount, day):
        payment = Payment.objects.create(party=bill.vendor, direction=PaymentDirection.DISBURSEMENT,
                                         payment_date=day, amount=D(amount), bank_account=self.bank,
                                         counterpart_account=self.ap)
        payment.post()
        BillPayment.objects.create(bill=bill, payment=payment, amount=D(amount))
        return Payment.objects.get(pk=payment.pk)


class Rule37Tests(CreditLedgerTestCase):
    """Rule 37: credit on what is unpaid 180 days after the invoice is reversed; paid, it is reclaimed."""

    def test_nothing_is_reversed_until_180_days_have_passed(self):
        self.claimed_bill()
        with on(datetime.date(2026, 11, 6)):  # day 180
            self.assertEqual(review(), [])

    def test_unpaid_after_180_days_the_credit_is_reversed_in_the_next_open_return(self):
        bill = self.claimed_bill()
        with on(datetime.date(2026, 11, 15)):
            (row,) = review()
            self.assertEqual((row.bill, row.kind, row.period, row.cgst, row.sgst, row.igst),
                             (bill, "rule37", "2026-11", D("900.00"), D("900.00"), D("0")))
            november = gstr3b(*month("2026-11"))
        self.assertEqual(november["4B2"], {"igst": D("0"), "cgst": D("900.00"), "sgst": D("900.00"), "cess": D("0")})
        self.assertEqual(november["4C"]["cgst"], D("-900.00"))
        # Dr credit on hold / Cr each input account.
        self.assertEqual(self.balance(self.ledgers.credit_on_hold), D("1800.00"))
        self.assertEqual(self.balance(self.cgst.paid_account), D("0.00"))
        # Booked once: a second review finds nothing more.
        with on(datetime.date(2026, 11, 16)):
            self.assertEqual(review(), [])

    def test_a_part_payment_reclaims_its_share_and_a_voided_payment_reverses_it_again(self):
        bill = self.claimed_bill()
        with on(datetime.date(2026, 11, 15)):
            review()
        payment = self.pay(bill, "5900", datetime.date(2026, 11, 20))
        with on(datetime.date(2026, 11, 20)):
            (back,) = review()
            self.assertEqual((back.kind, back.cgst, back.sgst, back.period),
                             ("rule37_reclaim", D("450.00"), D("450.00"), "2026-11"))
            november = gstr3b(*month("2026-11"))
        self.assertEqual(november["4D1"]["cgst"], D("450.00"))
        self.assertEqual(november["4A5"]["cgst"], D("450.00"))  # claimed again in 4(A)(5)
        self.assertEqual(self.balance(self.ledgers.credit_on_hold), D("900.00"))

        self.pay(bill, "3000", datetime.date(2026, 11, 25))
        with on(datetime.date(2026, 11, 25)):
            (back,) = review()
        self.assertEqual((back.kind, back.cgst), ("rule37_reclaim", D("228.81")))

        # The cheque for 5,900 bounces: what it paid is unpaid again, and reversed again.
        payment.void(on_date=datetime.date(2026, 11, 28))
        with on(datetime.date(2026, 11, 28)):
            (again,) = review()
        self.assertEqual((again.kind, again.cgst, again.sgst), ("rule37", D("450.00"), D("450.00")))
        self.assertEqual(self.balance(self.ledgers.credit_on_hold), D("1342.38"))

    def test_a_reversal_is_never_edited_or_deleted(self):
        self.claimed_bill()
        with on(datetime.date(2026, 11, 15)):
            (row,) = review()
        row.cgst = D("1")
        with self.assertRaisesMessage(ValidationError, "fact of its day"):
            row.save()
        with self.assertRaisesMessage(ValidationError, "fact of its day"):
            row.delete()

    def test_the_return_warns_of_a_review_not_run(self):
        self.claimed_bill()
        with on(datetime.date(2026, 11, 15)):
            warnings = " ".join(gstr3b(*month("2026-11"))["warnings"])
        self.assertIn("The credit review has 1 reversal(s) or reclaim(s) not booked yet", warnings)


class ReviewThroughTheApiTests(CreditLedgerTestCase):
    def as_(self, role):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(role.replace(" ", ""), password="x")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_gst_officer_runs_the_review_and_a_clerk_may_not(self):
        bill = self.claimed_bill()
        officer = self.as_("GST Officer")
        with on(datetime.date(2026, 11, 15)):
            due = officer.get("/api/gst/credit-reversals/due/")
            self.assertEqual(due.status_code, 200, due.content)
            self.assertEqual([(row["bill"], row["kind"], row["cgst"]) for row in due.json()],
                             [(bill.pk, "rule37", "900.00")])
            self.assertEqual(self.as_("Purchasing Clerk").post("/api/gst/credit-reversals/review/", {}).status_code,
                             403)
            done = officer.post("/api/gst/credit-reversals/review/", {}, format="json")
        self.assertEqual(done.status_code, 201, done.content)
        self.assertEqual([(row["bill_number"], row["kind"], row["period"], row["sgst"]) for row in done.json()],
                         [(bill.number, "rule37", "2026-11", "900.00")])
        listed = officer.get("/api/gst/credit-reversals/?period=2026-11")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(CreditReversal.objects.count(), 1)

    def test_the_controller_sets_the_ledger_accounts_and_the_officer_only_reads_them(self):
        self.ledgers.delete()  # an AuditModel with no posted state: set up again through the API
        payload = {field: getattr(self.ledgers, f"{field}_id") for field in (
            "input_igst", "input_cgst", "input_sgst", "output_igst", "output_cgst", "output_sgst", "cash_ledger",
            "credit_on_hold", "blocked_credit", "lapsed_credit", "interest", "late_fee")}
        officer = self.as_("GST Officer")
        self.assertEqual(officer.post("/api/gst/ledger-accounts/", payload, format="json").status_code, 403)
        controller = self.as_("Controller")
        made = controller.post("/api/gst/ledger-accounts/", {**payload, "opening_cgst": "1500.00"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["opening_cgst"], "1500.00")
        # Once only; an output account that no tax books to is refused beside its field.
        again = controller.post("/api/gst/ledger-accounts/", payload, format="json")
        self.assertEqual(again.status_code, 400, again.content)
        wrong = controller.patch(f"/api/gst/ledger-accounts/{made.json()['id']}/",
                                 {"output_cgst": self.bank.pk}, format="json")
        self.assertEqual(wrong.status_code, 400, wrong.content)
        self.assertIn("output_cgst", wrong.json())
        self.assertEqual(officer.get("/api/gst/ledger-accounts/").status_code, 200)
        self.assertEqual(self.as_("Purchasing Clerk").get("/api/gst/ledger-accounts/").status_code, 403)
