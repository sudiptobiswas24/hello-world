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
from .reversals import BlockedCredit, CreditReversal, review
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

    def test_an_opening_credit_cleared_is_nil_on_a_new_record_and_a_saved_one(self):
        # gst6: a cleared box sends null; refused on a saved record ('This cannot be left empty.'), though the
        # opening's default is 0 and the same box left empty on a new record took it.
        self.ledgers.delete()
        payload = {field: getattr(self.ledgers, f"{field}_id") for field in (
            "input_igst", "input_cgst", "input_sgst", "output_igst", "output_cgst", "output_sgst", "cash_ledger",
            "credit_on_hold", "blocked_credit", "lapsed_credit", "interest", "late_fee")}
        controller = self.as_("Controller")
        made = controller.post("/api/gst/ledger-accounts/", {**payload, "opening_cgst": "1500.00",
                                                              "opening_cess": None, "opening_igst": ""},
                               format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["opening_cess"], made.json()["opening_igst"]), ("0.00", "0.00"))
        url = f"/api/gst/ledger-accounts/{made.json()['id']}/"
        self.assertEqual(controller.patch(url, {"opening_cess": "250.00"}, format="json").json()["opening_cess"],
                         "250.00")
        cleared = controller.patch(url, {"opening_cess": None, "opening_cgst": None}, format="json")
        self.assertEqual(cleared.status_code, 200, cleared.content)
        self.assertEqual((cleared.json()["opening_cess"], cleared.json()["opening_cgst"]), ("0.00", "0.00"))
        self.assertEqual(GstLedgers.objects.get().opening(), {"igst": D("0"), "cgst": D("0"), "sgst": D("0"),
                                                              "cess": D("0")})
        # A figure that is not one is still refused, beside its field.
        self.assertIn("opening_cess", controller.patch(url, {"opening_cess": "abc"}, format="json").json())


class BlockedCreditTests(CreditLedgerTestCase):
    """Section 17(5), figures from /home/user/work/calc_w1-gst/s17_5_s16_4.py."""

    def two_line_bill(self, day):
        from apps.purchasing.models import Bill, BillLine

        from .tests import INVOICE_NUMBERS

        bill = Bill.objects.create(vendor=self.vendor, bill_date=day, payable_account=self.ap,
                                   reference=f"INV/{next(INVOICE_NUMBERS)}")
        ordinary = BillLine.objects.create(bill=bill, item=self.sack, quantity=D("1"), unit_price=D("10000"),
                                           expense_account=self.expense)
        food = BillLine.objects.create(bill=bill, item=self.sack, quantity=D("1"), unit_price=D("2000"),
                                       expense_account=self.expense)
        for line in (ordinary, food):
            line.taxes.set(self.pair)
        BlockedCredit.objects.create(bill_line=food, clause="b", reason="Canteen meals")
        bill.post()
        return bill, food

    def test_blocked_tax_is_claimed_and_taken_back_in_the_same_return_and_booked_as_filed(self):
        bill, food = self.two_line_bill(datetime.date(2026, 9, 10))
        self.show_in_2b("2026-09", bill)
        september = gstr3b(*month("2026-09"))
        self.assertEqual(september["4A5"]["cgst"], D("1080.00"))
        self.assertEqual(september["4B1"], {"igst": D("0"), "cgst": D("180.00"), "sgst": D("180.00"), "cess": D("0")})
        self.assertEqual(september["4C"]["sgst"], D("900.00"))
        with on(datetime.date(2026, 10, 25)):
            self.file("2026-09")
        (row,) = CreditReversal.objects.all()
        self.assertEqual((row.kind, row.period, row.cgst, row.sgst), ("s17_5", "2026-09", D("180.00"), D("180.00")))
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("360.00"))
        # Read back as filed: the same 4(B)(1), not counted twice.
        again = gstr3b(*month("2026-09"))
        self.assertEqual((again["4B1"]["cgst"], again["4C"]["cgst"]), (D("180.00"), D("900.00")))
        # The flag stands once a filed return reported its bill.
        with self.assertRaisesMessage(ValidationError, "The flag stays"):
            food.blocked_credit.delete()

        # A debit note for half the meals gives back the blocked tax it takes off, in its own return.
        note = bill.create_debit_note(quantities={food: D("0.5")}, on_date=datetime.date(2026, 10, 12))
        note = type(note).objects.get(pk=note.pk)
        october = gstr3b(*month("2026-10"))
        self.assertEqual((october["4A5"]["cgst"], october["4B1"]["cgst"], october["4C"]["cgst"]),
                         (D("-90.00"), D("-90.00"), D("0.00")))
        with on(datetime.date(2026, 11, 25)):
            self.file("2026-10")
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("180.00"))
        self.assertEqual(CreditReversal.objects.filter(bill=note).get().kind, "s17_5_reclaim")

    def test_a_line_flagged_after_its_claim_was_filed_is_taken_back_by_the_review(self):
        bill = self.claimed_bill(day=datetime.date(2026, 9, 10))
        BlockedCredit.objects.create(bill_line=bill.lines.get(), clause="a", reason="The director's car")
        with on(datetime.date(2026, 10, 15)):
            (row,) = review()
            october = gstr3b(*month("2026-10"))
        self.assertEqual((row.kind, row.period, row.cgst), ("s17_5", "2026-10", D("900.00")))
        self.assertEqual((october["4B1"]["cgst"], october["4C"]["cgst"]), (D("900.00"), D("-900.00")))
        with on(datetime.date(2026, 10, 16)):
            self.assertEqual(review(), [])

    def test_rule_37_reverses_only_the_credit_17_5_left(self):
        bill, _ = self.two_line_bill(MAY_BILL)
        self.show_in_2b("2026-05", bill)
        with on(datetime.date(2026, 6, 20)):
            self.file("2026-05")
        with on(datetime.date(2026, 11, 15)):
            (row,) = review()
        self.assertEqual((row.kind, row.cgst, row.sgst), ("rule37", D("900.00"), D("900.00")))

    def test_a_flag_goes_on_the_bills_own_line_not_a_debit_notes(self):
        bill, food = self.two_line_bill(datetime.date(2026, 9, 10))
        note = bill.create_debit_note(quantities={food: D("0.5")})
        with self.assertRaises(ValidationError):
            BlockedCredit.objects.create(bill_line=note.lines.get(), clause="b")


class LapsedCreditTests(CreditLedgerTestCase):
    """Section 16(4), figures from /home/user/work/calc_w1-gst/s17_5_s16_4.py."""

    def test_credit_not_claimed_by_30_november_is_written_off_and_a_debit_note_gives_it_back(self):
        bill = self.bill_on(self.vendor, "10000", datetime.date(2026, 3, 10))  # never in any 2B
        with on(datetime.date(2026, 11, 20)):
            self.assertEqual(review(), [])
        with on(datetime.date(2026, 12, 5)):
            december = gstr3b(*month("2026-12"))
            self.assertEqual([row["bill"] for row in december["itc_lapsed"]], [bill.pk])
            (row,) = review()
            december = gstr3b(*month("2026-12"))
        self.assertEqual((row.kind, row.period, row.cgst, row.sgst), ("s16_4", "2026-12", D("900.00"), D("900.00")))
        self.assertEqual(december["4D2"]["cgst"], D("900.00"))
        self.assertEqual(december["4C"]["cgst"], D("0"))
        self.assertEqual(december["itc_lapsed"], [])
        self.assertEqual(self.balance(self.ledgers.lapsed_credit), D("1800.00"))
        # The goods go back in full: the note takes the input tax off, so the write-off is given back.
        bill.create_debit_note(quantities={bill.lines.get(): D("1")}, on_date=datetime.date(2026, 12, 10))
        with on(datetime.date(2026, 12, 10)):
            (back,) = review()
        self.assertEqual((back.kind, back.cgst), ("s16_4_reclaim", D("900.00")))
        self.assertEqual(self.balance(self.ledgers.lapsed_credit), D("0.00"))
        self.assertEqual(self.balance(self.cgst.paid_account), D("0.00"))


class BlockedCreditThroughTheApiTests(ReviewThroughTheApiTests):
    def test_the_gst_officer_flags_a_line_and_a_clerk_may_not(self):
        from apps.purchasing.models import Bill, BillLine

        bill = Bill.objects.create(vendor=self.vendor, bill_date=datetime.date(2026, 9, 10), payable_account=self.ap,
                                   reference="INV/CAR-1")
        line = BillLine.objects.create(bill=bill, item=self.sack, quantity=D("1"), unit_price=D("10000"),
                                       expense_account=self.expense)
        line.taxes.set(self.pair)
        bill.post()
        clerk = self.as_("Purchasing Clerk")
        self.assertEqual(clerk.post("/api/gst/blocked-credits/", {"bill_line": line.pk, "clause": "a"},
                                    format="json").status_code, 403)
        officer = self.as_("GST Officer")
        made = officer.post("/api/gst/blocked-credits/", {"bill_line": line.pk, "clause": "a",
                                                          "reason": "The director's car"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["bill_number"], made.json()["clause_label"].split(":")[0]),
                         (bill.number, "17(5)(a)"))
        self.show_in_2b("2026-09", bill)
        self.assertEqual(officer.get("/api/gst/gstr3b/", {"period": "2026-09"}).json()["4B1"]["cgst"], "900.00")
        with on(datetime.date(2026, 10, 25)):
            self.file("2026-09")
        gone = officer.delete(f"/api/gst/blocked-credits/{made.json()['id']}/")
        self.assertEqual(gone.status_code, 400, gone.content)
        self.assertIn("GSTR-3B 2026-09 reported", str(gone.json()))


class BlockedTaxOfALapsedBillTests(CreditLedgerTestCase):
    """17(5) tax on a bill no return claimed: once its credit lapses it goes to the blocked-credit expense.
    Figures from /home/user/work/calc_w1-gst/review_fixes.py (F1)."""

    def test_blocked_tax_never_claimed_leaves_the_input_account_when_the_credit_lapses(self):
        bill = self.bill_on(self.vendor, "10000", datetime.date(2026, 3, 10))  # never in any 2B
        BlockedCredit.objects.create(bill_line=bill.lines.get(), clause="b", reason="Meals")
        with on(datetime.date(2026, 12, 5)):
            self.assertEqual([row["bill"] for row in gstr3b(*month("2026-12"))["itc_lapsed"]], [bill.pk])
            (row,) = review()
            december = gstr3b(*month("2026-12"))
        self.assertEqual((row.kind, row.period, row.cgst, row.sgst), ("s16_4b", "2026-12", D("900.00"), D("900.00")))
        self.assertEqual(self.balance(self.cgst.paid_account), D("0.00"))
        self.assertEqual(self.balance(self.sgst.paid_account), D("0.00"))
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("1800.00"))
        self.assertEqual(self.balance(self.ledgers.lapsed_credit), D("0"))
        # Never in the portal's ledger: reported in 4(D)(2), not taken back in 4(B)(1).
        self.assertEqual((december["4D2"]["cgst"], december["4B1"]["cgst"], december["4C"]["cgst"]),
                         (D("900.00"), D("0"), D("0")))
        self.assertEqual(december["itc_lapsed"], [])
        with on(datetime.date(2026, 12, 6)):
            self.assertEqual(review(), [])
        # The meals go back in full: the debit note takes the tax off, so the write-off is given back.
        bill.create_debit_note(quantities={bill.lines.get(): D("1")}, on_date=datetime.date(2026, 12, 10))
        with on(datetime.date(2026, 12, 10)):
            (back,) = review()
        self.assertEqual((back.kind, back.cgst, back.sgst), ("s16_4b_reclaim", D("900.00"), D("900.00")))
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("0.00"))
        self.assertEqual(self.balance(self.cgst.paid_account), D("0.00"))

    def test_a_line_flagged_after_the_write_off_moves_its_tax_to_the_blocked_expense(self):
        from apps.purchasing.models import Bill, BillLine

        from .tests import INVOICE_NUMBERS

        bill = Bill.objects.create(vendor=self.vendor, bill_date=datetime.date(2026, 3, 10), payable_account=self.ap,
                                   reference=f"INV/{next(INVOICE_NUMBERS)}")
        lines = [BillLine.objects.create(bill=bill, item=self.sack, quantity=D("1"), unit_price=D(price),
                                         expense_account=self.expense) for price in ("10000", "2000")]
        for line in lines:
            line.taxes.set(self.pair)
        bill.post()
        with on(datetime.date(2026, 12, 5)):
            (lapsed,) = review()
        self.assertEqual((lapsed.kind, lapsed.cgst), ("s16_4", D("1080.00")))
        self.assertEqual(self.balance(self.ledgers.lapsed_credit), D("2160.00"))
        flag = BlockedCredit.objects.create(bill_line=lines[1], clause="b", reason="Canteen meals")
        with on(datetime.date(2026, 12, 8)):
            done = review()
        self.assertEqual(sorted((row.kind, row.cgst) for row in done),
                         [("s16_4_reclaim", D("180.00")), ("s16_4b", D("180.00"))])
        self.assertEqual(self.balance(self.ledgers.lapsed_credit), D("1800.00"))
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("360.00"))
        self.assertEqual(self.balance(self.cgst.paid_account), D("0.00"))
        # The flag taken off again (no return claimed the bill): back to the lapsed-credit expense.
        flag.delete()
        with on(datetime.date(2026, 12, 9)):
            done = review()
        self.assertEqual(sorted((row.kind, row.cgst) for row in done),
                         [("s16_4", D("180.00")), ("s16_4b_reclaim", D("180.00"))])
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("0.00"))
        self.assertEqual(self.balance(self.ledgers.lapsed_credit), D("2160.00"))
