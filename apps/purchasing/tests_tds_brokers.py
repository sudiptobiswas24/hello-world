"""
O833: the 194H deducted on a broker's bill (sales.brokers.BrokerBill) is paid over by the month's 194H challan, listed
in the quarter's 26Q, and holds the month's close until it is (purchasing/tds.py). Numbers from the review probe
(calc_review_w2-sal/probe_w2sal.py test_K), worked in calc_w3-gst/part3_o833.py: commission of 22,000 billed on
10 June 2026 deducts 2% = 440.00; a vendor's commission bill of 25,000 in the same month deducts 500.00; June's
challan pays 940.00.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import Sum
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountingPeriod, AccountType, JournalLine, PartyTaxProfile
from apps.core.models import Company, Party, PartyRole, PartyRoleAssignment
from apps.sales.brokers import BrokerBasis, BrokerBill
from apps.sales.models import SalesOrder, SalesOrderLine
from apps.sales.tests_brokers import BrokerTestCase

from .models import Bill, BillLine
from .tds import BrokerBillDeposit, ChargeKind, TdsChallan, TdsCharge, book_interest, charges_owed, tds_return

JUNE = datetime.date(2026, 6, 1)
PAID = datetime.date(2026, 7, 5)
APR, JUN30, JUL, SEP30 = (datetime.date(2026, 4, 1), datetime.date(2026, 6, 30), datetime.date(2026, 7, 1),
                          datetime.date(2026, 9, 30))


class BrokerTdsTestCase(BrokerTestCase):
    def setUp(self):
        super().setUp()
        Company.objects.filter(pk=Company.get().pk).update(tan="CALA12345B")
        self.expense = Account.objects.create(code="5610", name="Commission", account_type=AccountType.EXPENSE)
        self.ap = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)

    def broker_invoice(self, amount, day):
        """The probe's: an order of one unit at `amount`, the broker's rate 100% of the goods, invoiced on `day`."""
        order = SalesOrder.objects.create(customer=self.customer, order_date=day, currency=self.usd,
                                          broker=self.broker, broker_basis=BrokerBasis.PERCENT,
                                          broker_rate=Decimal("100"))
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("1"),
                                      unit_price=Decimal(amount), revenue_account=self.revenue)
        order.confirm()
        invoice = order.create_invoice(self.ar, invoice_date=day)
        invoice.post()
        return invoice

    def broker_bill(self):
        self.broker_invoice("22000", datetime.date(2026, 6, 5))
        return BrokerBill.bill(self.broker, datetime.date(2026, 6, 10))

    def vendor_bill(self, amount="25000", day=datetime.date(2026, 6, 20)):
        vendor = Party.objects.create(code="V-K", name="Kothari Agencies")
        PartyRoleAssignment.objects.create(party=vendor, role=PartyRole.VENDOR)
        PartyTaxProfile.objects.create(party=vendor, pan="AAAFK1234L", tds_section=self.section)
        bill = Bill.objects.create(vendor=vendor, bill_date=day, payable_account=self.ap)
        BillLine.objects.create(bill=bill, description="Commission on yarn sold", quantity=Decimal("1"),
                                unit_price=Decimal(amount), expense_account=self.expense)
        bill.post()
        return Bill.objects.get(pk=bill.pk).deduct_tds()

    def pay(self, number="00001", amount=None):
        return TdsChallan.pay(self.section, JUNE, PAID, self.bank, number, "0510001", amount=amount)

    def held(self, account):
        rows = JournalLine.objects.filter(account=account, entry__posted=True).aggregate(d=Sum("debit"), c=Sum("credit"))
        return (rows["c"] or Decimal("0")) - (rows["d"] or Decimal("0"))


class BrokerTdsRefusalTests(BrokerTdsTestCase):
    def test_nothing_waits_once_the_bill_is_voided(self):
        bill = self.broker_bill()
        bill.void("Billed on the wrong order", on_date=datetime.date(2026, 6, 12))
        with self.assertRaisesMessage(ValidationError, "Nothing deducted under 194H in June 2026 is waiting to be "
                                                       "paid over."):
            self.pay()

    def test_a_bill_paid_over_is_not_voided_until_its_challan_is(self):
        bill = self.broker_bill()
        challan = self.pay()
        with self.assertRaisesMessage(ValidationError, f"Challan {challan} has paid {bill}'s TDS of 440.00 over; void "
                                                       "the challan first."):
            BrokerBill.objects.get(pk=bill.pk).void("Wrong broker", on_date=PAID)
        bill.refresh_from_db()
        self.assertIsNone(bill.voided_entry_id)
        # Its entry's reversal went with the refusal: TDS payable still holds what the challan cleared, nothing.
        self.assertEqual(self.held(self.tds_payable), Decimal("0.00"))
        challan.void()
        BrokerBill.objects.get(pk=bill.pk).void("Wrong broker", on_date=PAID)
        self.assertEqual(self.held(self.tds_payable), Decimal("0.00"))

    def test_the_counterfoil_names_what_waits(self):
        self.broker_bill()
        self.vendor_bill()
        with self.assertRaisesMessage(ValidationError, "The counterfoil says 440 was paid; what is deducted under "
                                                       "194H in June 2026 comes to 940"):
            self.pay(amount=Decimal("440.00"))


class BrokerTdsPaidOverTests(BrokerTdsTestCase):
    def test_the_probe_june_challan_pays_the_440_over_and_the_quarter_lists_it(self):
        bill = self.broker_bill()
        self.assertEqual(bill.tds_amount, Decimal("440.00"))
        self.assertEqual(self.held(self.tds_payable), Decimal("440.00"))
        rows = tds_return(APR, JUN30)
        self.assertEqual([(row["key"], row["section"], row["vendor"], row["pan"], row["bill"], row["base"],
                           row["amount"], row["challan"]) for row in rows],
                         [(f"broker-bill-{bill.pk}", "194H", "Shah Brokers", "AAAPS1234K", bill.number,
                           Decimal("22000.00"), Decimal("440.00"), "")])
        challan = self.pay(amount=Decimal("440.00"))
        self.assertEqual(challan.amount, Decimal("440.00"))
        self.assertEqual(self.held(self.tds_payable), Decimal("0.00"))
        self.assertEqual([(row.broker_bill_id, row.challan_id) for row in BrokerBillDeposit.objects.all()],
                         [(bill.pk, challan.pk)])
        [row] = tds_return(APR, JUN30)
        self.assertEqual((row["challan"], row["paid_on"]), ("0510001/00001", PAID))
        # Nothing waits after it, and voiding it puts the bill back.
        with self.assertRaisesMessage(ValidationError, "Nothing deducted under 194H in June 2026"):
            self.pay(number="00002")
        challan.void()
        [row] = tds_return(APR, JUN30)
        self.assertEqual(row["challan"], "")
        again = self.pay(number="00002")
        self.assertEqual(again.amount, Decimal("440.00"))
        self.assertEqual(BrokerBillDeposit.objects.count(), 2)
        self.assertEqual(tds_return(APR, JUN30)[0]["challan"], "0510001/00002")

    def test_one_challan_pays_a_brokers_bill_and_a_vendors_bill(self):
        bill = self.broker_bill()
        deduction = self.vendor_bill()
        self.assertEqual(deduction.amount, Decimal("500.00"))
        challan = self.pay(amount=Decimal("940.00"))
        self.assertEqual(challan.amount, Decimal("940.00"))
        deduction.refresh_from_db()
        self.assertEqual(deduction.challan_id, challan.pk)
        self.assertEqual(BrokerBillDeposit.objects.get().broker_bill_id, bill.pk)
        self.assertEqual(self.held(self.tds_payable), Decimal("0.00"))
        self.assertEqual([(row["bill"], row["amount"], row["challan"]) for row in tds_return(APR, JUN30)],
                         [(bill.number, Decimal("440.00"), "0510001/00001"),
                          (deduction.bill.number, Decimal("500.00"), "0510001/00001")])

    def test_a_bill_voided_after_its_quarter_is_listed_then_taken_back(self):
        bill = self.broker_bill()
        BrokerBill.objects.get(pk=bill.pk).void("Commission agreed lower", on_date=datetime.date(2026, 7, 5))
        self.assertEqual([row["amount"] for row in tds_return(APR, JUN30)], [Decimal("440.00")])
        [back] = tds_return(JUL, SEP30)
        self.assertEqual((back["key"], back["amount"], back["base"], back["date"], back["reverses"], back["challan"]),
                         (f"broker-bill-{bill.pk}-voided", Decimal("-440.00"), Decimal("-22000.00"),
                          datetime.date(2026, 7, 5), datetime.date(2026, 6, 10), ""))

    def test_a_bill_voided_in_its_own_quarter_is_not_listed(self):
        self.broker_bill().void("Wrong broker", on_date=datetime.date(2026, 6, 15))
        self.assertEqual((tds_return(APR, JUN30), tds_return(JUL, SEP30)), ([], []))

    def test_the_26q_fee_ceiling_counts_the_brokers_tax(self):
        from apps.accounting.tds import statement_tax

        self.broker_bill()
        self.vendor_bill()
        self.assertEqual(statement_tax("26Q", APR, JUN30), Decimal("940.00"))
        # The quarter is listed for its fee from the first deduction kept, the broker's bill among them.
        self.assertIn(APR, [row["quarter_start"] for row in charges_owed(datetime.date(2026, 8, 5))["fees"]])


class BrokerTdsBeforeTheCloseTests(BrokerTdsTestCase):
    def setUp(self):
        super().setUp()
        self.june = AccountingPeriod.objects.create(name="Jun 2026", start_date=JUNE, end_date=JUN30)

    def test_undeposited_holds_the_close_and_a_challan_frees_it(self):
        self.broker_bill()
        with mock.patch("django.utils.timezone.localdate", return_value=datetime.date(2026, 7, 7)):
            self.june.close()
            self.june.reopen()
        with mock.patch("django.utils.timezone.localdate", return_value=datetime.date(2026, 7, 8)):
            with self.assertRaisesMessage(ValidationError, "TDS deducted in it is past its deposit day and not "
                                                           "deposited: 194H 440 due 07 Jul 2026."):
                self.june.close()
            challan = self.pay()
            self.june.close()
            self.june.reopen()
            challan.void()
            with self.assertRaisesMessage(ValidationError, "194H 440 due 07 Jul 2026"):
                self.june.close()


class BrokerTdsOverTheApiTests(BrokerTdsTestCase):
    def as_(self, role, name):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(name)
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(User.objects.get(pk=user.pk))
        return client

    def test_the_ap_manager_pays_it_and_the_controller_reads_the_return(self):
        bill = self.broker_bill()
        ap = self.as_("AP Manager", "ravi")
        answer = ap.post("/api/purchasing/tds-challans/pay/", {
            "section": self.section.pk, "month": "2026-06-01", "date": "2026-07-05", "bank_account": self.bank.pk,
            "challan_number": "00001", "bsr_code": "0510001", "amount": "440.00"}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content[:400])
        self.assertEqual(answer.json()["amount"], "440.00")
        controller = self.as_("Controller", "meera")
        answer = controller.get("/api/purchasing/tds-deductions/quarter/", {"from": "2026-04-01", "to": "2026-06-30"})
        self.assertEqual(answer.status_code, 200, answer.content[:400])
        self.assertEqual([(row["key"], row["bill"], row["amount"], row["challan"]) for row in answer.json()["rows"]],
                         [(f"broker-bill-{bill.pk}", bill.number, "440.00", "0510001/00001")])


class BrokerTdsOnTheCalendarTests(BrokerTdsTestCase):
    def test_julys_tds_deposit_counts_the_brokers_bill_until_it_is_paid(self):
        from apps.gst.duedates import calendar

        self.broker_bill()
        self.vendor_bill()
        read_on = datetime.date(2026, 7, 10)

        def deposit():
            [row] = [row for row in calendar(datetime.date(2026, 7, 1), datetime.date(2026, 7, 31), as_of=read_on)
                     if row["obligation"] == "tds_deposit"]
            return row["state"], row["detail"], row["outstanding"]

        self.assertEqual(deposit(), ("late", "2 of 2 deduction(s) from bills not paid over: 940.00; 3 day(s) past its "
                                             "due date", Decimal("940.00")))
        challan = self.pay()
        self.assertEqual(deposit(), ("done", "All 2 deduction(s) from bills paid over", Decimal("0")))
        challan.void(on_date=PAID)
        self.assertEqual(deposit()[2], Decimal("940.00"))


def on(day):
    return mock.patch("django.utils.timezone.localdate", return_value=day)


class BrokerTdsAtTheDatedThresholdsTests(BrokerTdsTestCase):
    """
    L14 for brokers (review of w3-gst, probe D, calc_w3-gst/review_fix.py F3): a 194H rate row from 1 Apr 2027 with a
    year's threshold of 25,000, the section's template still 20,000. A broker's bill of 22,000 on 10 May 2027 is under
    the row's 25,000 and deducts nothing; 5,000 more on 20 May takes the year to 27,000 and deducts 2% of it, 540.
    """

    def setUp(self):
        super().setUp()
        from apps.accounting.tds import TdsRate

        self.row = TdsRate.objects.create(
            section=self.section, applies_from=datetime.date(2027, 4, 1), rate_percent=Decimal("2"),
            no_pan_rate_percent=Decimal("20"), single_threshold=None, annual_threshold=Decimal("25000"),
            confirmed_on=datetime.date(2027, 3, 1))

    def test_a_broker_bill_reads_the_row_standing_on_its_day(self):
        self.assertEqual((self.section.annual_threshold, self.section.thresholds_on(datetime.date(2027, 5, 10))),
                         (Decimal("20000"), (None, Decimal("25000"))))
        with on(datetime.date(2027, 5, 12)):
            self.broker_invoice("22000", datetime.date(2027, 5, 5))
            first = BrokerBill.bill(self.broker, datetime.date(2027, 5, 10))
        self.assertEqual((first.amount, first.tds_base, first.tds_amount, first.rate_row),
                         (Decimal("22000.00"), Decimal("0"), Decimal("0"), self.row))
        self.assertEqual(tds_return(datetime.date(2027, 4, 1), datetime.date(2027, 6, 30)), [])
        with on(datetime.date(2027, 5, 21)):
            self.broker_invoice("5000", datetime.date(2027, 5, 15))
            second = BrokerBill.bill(self.broker, datetime.date(2027, 5, 20))
        self.assertEqual((second.tds_base, second.tds_amount), (Decimal("27000.00"), Decimal("540.00")))
        first.refresh_from_db()
        self.assertEqual(first.caught_up_by, second)

    def test_a_bill_before_the_row_reads_the_thresholds_standing_then(self):
        # 10 June 2026 is before the row: the section's 20,000 stands, and 22,000 deducts 440 (the O833 probe's).
        self.assertEqual(self.broker_bill().tds_amount, Decimal("440.00"))

    def test_the_row_a_brokers_bill_was_worked_at_keeps_its_thresholds(self):
        with on(datetime.date(2027, 5, 12)):
            self.broker_invoice("22000", datetime.date(2027, 5, 5))
            bill = BrokerBill.bill(self.broker, datetime.date(2027, 5, 10))
        self.row.refresh_from_db()
        self.row.annual_threshold = Decimal("30000")
        with self.assertRaises(ValidationError):
            self.row.save()
        # Voided, the bill no longer holds the row's figures.
        with on(datetime.date(2027, 5, 12)):
            bill.void(reason="Billed twice", on_date=datetime.date(2027, 5, 12))
        self.row.refresh_from_db()
        self.row.annual_threshold = Decimal("30000")
        self.row.save()
        self.assertEqual(self.section.thresholds_on(datetime.date(2027, 5, 10)), (None, Decimal("30000")))


class BrokerTdsInterestTests(BrokerTdsTestCase):
    """
    s.201(1A) on the 194H deducted on a broker's bill (review of w3-gst, probe B; calc_w3-gst/review_fix.py F2):
    22,000 billed on 10 June 2026 deducts 440.00, due by 7 July. Paid on 8 July it owes 1.5% a month or part from
    10 June to 8 July, one month, on 440 rounded down to 400 (rule 119A): 6.00, booked and paid over by challan as the
    deductions' interest is.
    """

    def setUp(self):
        super().setUp()
        self.interest = Account.objects.create(code="5891", name="Interest on TDS", account_type=AccountType.EXPENSE)

    def paid_on(self, day, number="00001"):
        return TdsChallan.pay(self.section, JUNE, day, self.bank, number, "0510001")

    def owed(self, bill, as_of):
        return [row for row in charges_owed(as_of=as_of)["interest"] if row["broker_bill"] == bill.pk]

    def test_paid_on_its_due_day_owes_nothing(self):
        bill = self.broker_bill()
        self.paid_on(datetime.date(2026, 7, 7))
        self.assertEqual(self.owed(bill, datetime.date(2026, 7, 10)), [])
        with self.assertRaisesMessage(ValidationError, "it was deposited by its due date"):
            book_interest(bill, ChargeKind.LATE_DEPOSIT, self.interest, on_date=datetime.date(2026, 7, 10))

    def test_never_deducted_late_it_is_deducted_as_it_is_credited(self):
        bill = self.broker_bill()
        self.paid_on(datetime.date(2026, 7, 8))
        with self.assertRaisesMessage(ValidationError, "it was deducted on the day it was credited"):
            book_interest(bill, ChargeKind.LATE_DEDUCTION, self.interest, on_date=datetime.date(2026, 7, 10))

    def test_unpaid_it_runs_and_is_shown_but_not_booked(self):
        bill = self.broker_bill()
        [row] = self.owed(bill, datetime.date(2026, 7, 10))
        self.assertEqual((row["kind"], row["worked_to"], row["worked"], row["bookable"], row["to_book"]),
                         (ChargeKind.LATE_DEPOSIT, datetime.date(2026, 7, 10), Decimal("6.00"), False, Decimal("0")))
        with self.assertRaisesMessage(ValidationError, "Not deposited: interest runs from 10 Jun 2026"):
            book_interest(bill, ChargeKind.LATE_DEPOSIT, self.interest, on_date=datetime.date(2026, 7, 10))

    def test_the_probe_paid_a_day_late_owes_6_booked_and_paid_over(self):
        bill = self.broker_bill()
        self.paid_on(datetime.date(2026, 7, 8))
        [row] = self.owed(bill, datetime.date(2026, 7, 10))
        self.assertEqual((row["kind"], row["deduction"], row["section_code"], row["vendor"], row["bill"],
                          row["worked_from"], row["worked_to"], row["due_on"], row["months"], row["base"],
                          row["worked"], row["to_book"]),
                         (ChargeKind.LATE_DEPOSIT, None, "194H", "Shah Brokers", bill.number,
                          datetime.date(2026, 6, 10), datetime.date(2026, 7, 8), datetime.date(2026, 7, 7), 1,
                          Decimal("400"), Decimal("6.00"), Decimal("6.00")))
        charge = book_interest(bill, ChargeKind.LATE_DEPOSIT, self.interest, on_date=datetime.date(2026, 7, 10))
        self.assertEqual((charge.broker_bill, charge.deduction, charge.amount, charge.months, charge.base),
                         (bill, None, Decimal("6.00"), 1, Decimal("400.00")))
        self.assertEqual(self.held(self.tds_payable), Decimal("6.00"))
        [row] = self.owed(bill, datetime.date(2026, 7, 10))
        self.assertEqual((row["booked"], row["to_book"]), (Decimal("6.00"), Decimal("0.00")))
        with self.assertRaisesMessage(ValidationError, "Nothing more is owed"):
            book_interest(bill, ChargeKind.LATE_DEPOSIT, self.interest, on_date=datetime.date(2026, 7, 10))
        challan = TdsChallan.pay_charges(self.section, datetime.date(2026, 7, 12), self.bank, "00002", "0510001",
                                         amount=Decimal("6.00"))
        self.assertEqual((challan.amount, TdsCharge.objects.get(pk=charge.pk).challan), (Decimal("6.00"), challan))
        self.assertEqual(self.held(self.tds_payable), Decimal("0.00"))

    def test_the_bill_is_not_voided_while_interest_booked_on_it_stands(self):
        bill = self.broker_bill()
        tax = self.paid_on(datetime.date(2026, 7, 8))
        charge = book_interest(bill, ChargeKind.LATE_DEPOSIT, self.interest, on_date=datetime.date(2026, 7, 10))
        tax.void(on_date=datetime.date(2026, 7, 10))
        with self.assertRaisesMessage(ValidationError, "Interest is booked on"):
            BrokerBill.objects.get(pk=bill.pk).void(reason="Billed twice", on_date=datetime.date(2026, 7, 10))
        charge.reverse(on_date=datetime.date(2026, 7, 10))
        BrokerBill.objects.get(pk=bill.pk).void(reason="Billed twice", on_date=datetime.date(2026, 7, 10))
        self.assertEqual(self.owed(bill, datetime.date(2026, 7, 10)), [])

    def test_the_ap_manager_books_it_over_the_api_and_a_sales_rep_may_not(self):
        bill = self.broker_bill()
        self.paid_on(datetime.date(2026, 7, 8))
        ap = BrokerTdsOverTheApiTests.as_(self, "AP Manager", "ravi")
        owed = ap.get("/api/gst/tds-charges/owed/", {"as_of": "2026-07-10"})
        self.assertEqual(owed.status_code, 200, owed.content[:400])
        self.assertEqual([(row["broker_bill"], Decimal(row["worked"])) for row in owed.json()["interest"]],
                         [(bill.pk, Decimal("6.00"))])
        both = ap.post("/api/gst/tds-charges/book/", {
            "kind": "late_deposit", "broker_bill": bill.pk, "deduction": 1, "expense_account": self.interest.pk,
            "date": "2026-07-10"}, format="json")
        self.assertEqual(both.status_code, 400, both.content[:400])
        rep = BrokerTdsOverTheApiTests.as_(self, "Sales Rep", "rita")
        self.assertEqual(rep.post("/api/gst/tds-charges/book/", {
            "kind": "late_deposit", "broker_bill": bill.pk, "expense_account": self.interest.pk,
            "date": "2026-07-10"}, format="json").status_code, 403)
        booked = ap.post("/api/gst/tds-charges/book/", {
            "kind": "late_deposit", "broker_bill": bill.pk, "expense_account": self.interest.pk,
            "date": "2026-07-10"}, format="json")
        self.assertEqual(booked.status_code, 201, booked.content[:400])
        self.assertEqual((booked.json()["broker_bill"], booked.json()["deduction"], booked.json()["amount"],
                          booked.json()["on"]), (bill.pk, None, "6.00", f"{bill.number}, Shah Brokers"))
