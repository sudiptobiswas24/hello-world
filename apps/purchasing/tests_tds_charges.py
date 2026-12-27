"""
Interest on TDS deducted or deposited late (s.201(1A)) and the fee on a statement filed late (s.234E), booked as a
charge and paid over by challan through the one challan path. Every figure from calc_w3-gst/part2.py:

  late deposit, 1.5% a month or part, on the tax rounded down to 100 (rule 119A(c)):
    1,234 deducted 31 Jan 2026 (February: 28 days), due 7 Feb: paid 7 Feb -> 0; 8 Feb -> 1 month, 18 (TRACES 36);
      1 Mar -> 2 months, 36
    5,000 deducted 30 Apr 2026 (May: 31 days, April 30), due 7 May: 8 May -> 75; 31 May -> 2 months, 150
    2,050 deducted 31 May 2026, due 7 Jun (June: 30 days): 30 Jun -> 30; 1 Jul -> 60
    10,000 deducted 31 Mar 2026, due 30 Apr: 30 Apr -> 0; 1 May -> 2 months, 300
  late deduction, 1%: bill 10 Jun 2026, deducted 20 Aug 2026, 3,000 -> 3 months, 90
  s.234E, 200 a day to the statement's tax: Q1 2026-27 26Q, 10,000 deducted, due 31 Jul 2026:
    filed 31 Jul -> 0; 1 Aug -> 200; 30 Sep -> 61 days, 12,200, capped at 10,000;
    booked to 1 Aug unfiled (200), filed 3 Aug -> 600, 400 more

Refusals first, then the forward path, its reverse (a charge reversed, a challan voided) and the edit path (a figure
or due date read by a charge is not edited).
"""

import datetime
import unittest
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import tag
from django.contrib.auth.models import Group, User
from rest_framework.test import APIClient

from apps.accounting.dated_rates import DueDateRule, statutory_due
from apps.accounting.models import Account, AccountType, JournalEntry
from apps.accounting.tds import TdsFigure, TdsStatement, months_or_part
from apps.e2e.tests_races import RaceCase, fixture, race

from .tds import ChargeKind, TdsChallan, TdsCharge, book_fee, book_interest, charges_owed, fee_owed, interest_owed
from .tests_tds import TdsTestCase

D = datetime.date
LATE_DEPOSIT, LATE_DEDUCTION, LATE_FILING = ChargeKind.LATE_DEPOSIT, ChargeKind.LATE_DEDUCTION, ChargeKind.LATE_FILING


class ChargesCase(TdsTestCase):
    def setUp(self):
        super().setUp()
        self.interest = Account.objects.create(code="6810", name="Interest on TDS", account_type=AccountType.EXPENSE)
        self.contractor_party = self.contractor(pan="AAAPL1234C")
        self.challans = 0

    def deducted(self, tax, day, deducted_on=None):
        """A contractor's bill at 2% whose tax is `tax`, deducted on `deducted_on` (the bill's own day by default)."""
        bill = self.bill(str(Decimal(tax) * 50), day=day, vendor=self.contractor_party)
        deduction = bill.deduct_tds(on_date=deducted_on)
        self.assertEqual(deduction.amount, Decimal(tax))
        return deduction

    def pay(self, deduction, day):
        self.challans += 1
        return TdsChallan.pay(self.contract, deduction.date, day, self.bank, f"{self.challans:05d}", "0510001")

    def owed(self, deduction, kind=LATE_DEPOSIT, as_of=None):
        rows = [row for row in interest_owed(type(deduction).objects.get(pk=deduction.pk), as_of) if row["kind"] == kind]
        return rows[0] if rows else None


class RefusalTests(ChargesCase):
    def test_paid_on_its_due_day_owes_nothing(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 7))
        self.assertIsNone(self.owed(deduction))
        with self.assertRaisesMessage(ValidationError, "it was deposited by its due date"):
            book_interest(deduction, LATE_DEPOSIT, self.interest)

    def test_march_paid_on_30_april_owes_nothing(self):
        deduction = self.deducted("10000", D(2026, 3, 31))
        self.pay(deduction, D(2026, 4, 30))
        self.assertIsNone(self.owed(deduction))

    def test_deducted_on_the_bills_day_owes_no_late_deduction_interest(self):
        deduction = self.deducted("3000", D(2026, 6, 10))
        with self.assertRaisesMessage(ValidationError, "it was deducted on the day it was credited"):
            book_interest(deduction, LATE_DEDUCTION, self.interest)

    def test_unpaid_past_its_day_runs_but_is_not_booked(self):
        deduction = self.deducted("4000", D(2026, 10, 15))
        row = self.owed(deduction, as_of=D(2026, 12, 26))
        self.assertEqual((row["months"], row["worked"], row["bookable"], row["to_book"]),
                         (3, Decimal("180"), False, Decimal("0")))
        with self.assertRaisesMessage(ValidationError, "Not deposited: interest runs from 15 Oct 2026"):
            book_interest(deduction, LATE_DEPOSIT, self.interest, on_date=D(2026, 12, 26))

    def test_booked_twice(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 8))
        book_interest(deduction, LATE_DEPOSIT, self.interest)
        with self.assertRaisesMessage(ValidationError, "Nothing more is owed: 18.00 is booked already"):
            book_interest(deduction, LATE_DEPOSIT, self.interest)

    def test_booked_to_anything_but_an_expense(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 8))
        with self.assertRaisesMessage(ValidationError, "booked to an expense account"):
            book_interest(deduction, LATE_DEPOSIT, self.bank)

    def test_a_reversed_deduction_owes_none(self):
        deduction = self.deducted("4000", D(2026, 10, 15))
        deduction.reverse()
        self.assertEqual(interest_owed(type(deduction).objects.get(pk=deduction.pk), D(2026, 12, 26)), [])

    def test_a_charge_is_never_edited_or_deleted(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 8))
        charge = book_interest(deduction, LATE_DEPOSIT, self.interest)
        charge.amount = Decimal("1")
        with self.assertRaisesMessage(ValidationError, "kept as it was booked"):
            charge.save()
        with self.assertRaisesMessage(ValidationError, "kept as it was booked"):
            TdsCharge.objects.get(pk=charge.pk).delete()

    def test_a_deduction_with_interest_booked_is_not_reversed_before_it(self):
        deduction = self.deducted("1234", D(2026, 1, 31), deducted_on=D(2026, 2, 3))
        book_interest(deduction, LATE_DEDUCTION, self.interest)
        with self.assertRaisesMessage(ValidationError, "reverse it first"):
            type(deduction).objects.get(pk=deduction.pk).reverse()

    def test_a_paid_charge_is_not_reversed(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 8))
        charge = book_interest(deduction, LATE_DEPOSIT, self.interest, on_date=D(2026, 2, 9))
        TdsChallan.pay_charges(self.contract, D(2026, 2, 10), self.bank, "00099", "0510001", amount=Decimal("18"))
        with self.assertRaisesMessage(ValidationError, "has paid this over; void the challan first"):
            TdsCharge.objects.get(pk=charge.pk).reverse()

    def test_a_charges_challan_at_another_amount(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 8))
        book_interest(deduction, LATE_DEPOSIT, self.interest, on_date=D(2026, 2, 9))
        with self.assertRaisesMessage(ValidationError, "20"):
            TdsChallan.pay_charges(self.contract, D(2026, 2, 10), self.bank, "00099", "0510001", amount=Decimal("20"))
        self.assertFalse(TdsChallan.objects.filter(challan_number="00099").exists())

    def test_a_fee_on_a_statement_filed_on_its_due_day(self):
        self.deducted("10000", D(2026, 5, 20))
        TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 7, 31))
        self.assertEqual(fee_owed("26Q", D(2026, 4, 1))["worked"], Decimal("0"))
        with self.assertRaisesMessage(ValidationError, "it was paid or filed by its due date"):
            book_fee("26Q", D(2026, 4, 1), self.contract, self.interest)

    def test_a_statement_recorded_twice_early_edited_or_deleted(self):
        TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 7, 31))
        with self.assertRaises(IntegrityError), transaction.atomic():
            TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 8, 1))

    def test_a_statement_before_its_quarter_ends_or_on_a_day_to_come(self):
        with self.assertRaisesMessage(ValidationError, "is filed after it ends"):
            TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 6, 30))
        with self.assertRaisesMessage(ValidationError, "That day has not come"):
            TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 10, 1), filed_on=D(2099, 1, 1))
        with self.assertRaisesMessage(ValidationError, "A quarter's first day"):
            TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 5, 1), filed_on=D(2026, 8, 1))
        statement = TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 8, 1))
        statement.receipt = "123456789012345"
        with self.assertRaisesMessage(ValidationError, "not edited here"):
            statement.save()
        with self.assertRaisesMessage(ValidationError, "stays filed"):
            statement.delete()

    def test_a_figure_a_charge_was_worked_at_is_not_edited(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 8))
        charge = book_interest(deduction, LATE_DEPOSIT, self.interest)
        figure = TdsFigure.objects.get(pk=charge.figure_id)
        figure.value = Decimal("2")
        with self.assertRaisesMessage(ValidationError, "Interest or a fee was booked at this rate"):
            figure.save()
        rule = DueDateRule.objects.get(pk=charge.due_rule_id)
        rule.day = 10
        with self.assertRaisesMessage(ValidationError, "A charge or set-off was worked from this due date"):
            rule.save()

    def test_a_due_date_changed_waits_for_confirming_again(self):
        statutory_due("gstr1", D(2026, 11, 1))
        rule = DueDateRule.objects.get(obligation="gstr1")
        rule.day = 13
        rule.save()
        with self.assertRaisesMessage(ValidationError, "is not confirmed by the accountant"):
            statutory_due("gstr1", D(2026, 11, 1))
        DueDateRule.objects.get(pk=rule.pk).confirm(None)
        self.assertEqual(statutory_due("gstr1", D(2026, 11, 1)), D(2026, 12, 13))


class LateDepositTests(ChargesCase):
    def check(self, tax, deducted, paid, months, worked, traces=None):
        deduction = self.deducted(tax, deducted)
        self.pay(deduction, paid)
        row = self.owed(deduction)
        self.assertEqual((row["months"], row["worked"], row["to_book"]), (months, Decimal(worked), Decimal(worked)))
        self.assertEqual(row["traces"], None if traces is None else Decimal(traces))
        return deduction, row

    def test_february_of_28_days_one_day_late(self):
        deduction, row = self.check("1234", D(2026, 1, 31), D(2026, 2, 8), 1, "18", traces="36")
        self.assertEqual((row["base"], row["due_on"], row["rate"]), (Decimal("1200"), D(2026, 2, 7), Decimal("1.5")))

    def test_february_into_march(self):
        self.check("1234", D(2026, 1, 31), D(2026, 3, 1), 2, "36", traces="54")

    def test_a_month_of_30_days(self):
        self.check("5000", D(2026, 4, 30), D(2026, 5, 8), 1, "75", traces="150")

    def test_a_month_of_31_days_to_its_last_day(self):
        self.check("5000", D(2026, 4, 30), D(2026, 5, 31), 2, "150")

    def test_june_of_30_days(self):
        self.check("2050", D(2026, 5, 31), D(2026, 6, 30), 1, "30", traces="60")

    def test_june_into_july(self):
        self.check("2050", D(2026, 5, 31), D(2026, 7, 1), 2, "60", traces="90")

    def test_march_one_day_late(self):
        self.check("10000", D(2026, 3, 31), D(2026, 5, 1), 2, "300", traces="450")

    def test_months_or_part_at_each_month_end(self):
        self.assertEqual([months_or_part(D(2026, 1, 31), end) for end in
                          (D(2026, 1, 31), D(2026, 2, 28), D(2026, 3, 1), D(2026, 3, 31), D(2026, 4, 1))],
                         [0, 1, 2, 2, 3])

    def test_booked_paid_and_the_ledger_nets_to_nothing(self):
        deduction, _row = self.check("1234", D(2026, 1, 31), D(2026, 2, 8), 1, "18", traces="36")
        charge = book_interest(deduction, LATE_DEPOSIT, self.interest, on_date=D(2026, 2, 9))
        self.assertEqual((charge.amount, charge.months, charge.worked_from, charge.worked_to, charge.date,
                          charge.posted_account_id, charge.due_on),
                         (Decimal("18"), 1, D(2026, 1, 31), D(2026, 2, 8), D(2026, 2, 9), self.tds_payable.pk,
                          D(2026, 2, 7)))
        self.assertEqual(self.balance(self.interest), Decimal("18"))
        self.assertEqual(self.balance(self.tds_payable), Decimal("-18"))
        challan = TdsChallan.pay_charges(self.contract, D(2026, 2, 10), self.bank, "00099", "0510001",
                                         amount=Decimal("18"))
        self.assertEqual((challan.amount, challan.pays()), (Decimal("18.00"), "charges"))
        self.assertEqual(self.balance(self.tds_payable), Decimal("0"))
        self.assertEqual(self.owed(deduction)["to_book"], Decimal("0"))
        # Reverse: the challan did not go through, so the charge is owed again and may then be taken back.
        challan.void()
        charge = TdsCharge.objects.get(pk=charge.pk)
        self.assertFalse(charge.is_paid_over())
        charge.reverse(on_date=D(2026, 2, 11))
        self.assertEqual(self.balance(self.interest), Decimal("0"))
        self.assertEqual(self.balance(self.tds_payable), Decimal("0"))
        # Taken back, it is owed again in full and may be booked again.
        self.assertEqual(self.owed(deduction)["to_book"], Decimal("18"))

    def test_a_figure_changed_later_moves_nothing_booked(self):
        deduction, _row = self.check("1234", D(2026, 1, 31), D(2026, 2, 8), 1, "18", traces="36")
        charge = book_interest(deduction, LATE_DEPOSIT, self.interest)
        TdsFigure.objects.create(kind="late_deposit_interest", applies_from=D(2026, 1, 1), value=Decimal("2"),
                                 confirmed_on=D(2026, 2, 1))
        self.assertEqual(TdsCharge.objects.get(pk=charge.pk).amount, Decimal("18"))
        self.assertEqual(TdsCharge.objects.get(pk=charge.pk).rate, Decimal("1.5"))


class LateDeductionTests(ChargesCase):
    def test_deducted_at_payment_two_months_later(self):
        deduction = self.deducted("3000", D(2026, 6, 10), deducted_on=D(2026, 8, 20))
        row = self.owed(deduction, LATE_DEDUCTION)
        self.assertEqual((row["months"], row["worked"], row["rate"], row["worked_from"], row["worked_to"]),
                         (3, Decimal("90"), Decimal("1"), D(2026, 6, 10), D(2026, 8, 20)))
        charge = book_interest(deduction, LATE_DEDUCTION, self.interest)
        self.assertEqual((charge.amount, charge.due_rule_id), (Decimal("90"), None))
        # Paid by 7 September, the month after it was deducted: no interest on the deposit.
        self.pay(deduction, D(2026, 9, 7))
        self.assertIsNone(self.owed(deduction))


class LateFilingTests(ChargesCase):
    def setUp(self):
        super().setUp()
        self.deduction = self.deducted("10000", D(2026, 5, 20))
        self.pay(self.deduction, D(2026, 6, 5))

    def test_one_day_late(self):
        TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 8, 1))
        row = fee_owed("26Q", D(2026, 4, 1))
        self.assertEqual((row["due_on"], row["days"], row["worked"], row["base"]),
                         (D(2026, 7, 31), 1, Decimal("200.00"), Decimal("10000.00")))

    def test_capped_at_the_statements_tax(self):
        TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 9, 30))
        row = fee_owed("26Q", D(2026, 4, 1))
        self.assertEqual((row["days"], row["worked"]), (61, Decimal("10000.00")))

    def test_booked_unfiled_then_topped_up_once_filed(self):
        first = book_fee("26Q", D(2026, 4, 1), self.contract, self.interest, on_date=D(2026, 8, 1))
        self.assertEqual((first.amount, first.days, first.worked_from, first.worked_to),
                         (Decimal("200.00"), 1, D(2026, 7, 31), D(2026, 8, 1)))
        TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 8, 3))
        second = book_fee("26Q", D(2026, 4, 1), self.contract, self.interest, on_date=D(2026, 8, 4))
        self.assertEqual((second.amount, second.days, second.worked), (Decimal("400.00"), 3, Decimal("600.00")))
        listed = [row for row in charges_owed(D(2026, 8, 4))["fees"] if row["quarter_start"] == D(2026, 4, 1)]
        self.assertEqual((listed[0]["worked"], listed[0]["booked"], listed[0]["to_book"]),
                         (Decimal("600.00"), Decimal("600.00"), Decimal("0.00")))
        challan = TdsChallan.pay_charges(self.contract, D(2026, 8, 5), self.bank, "00098", "0510001",
                                         amount=Decimal("600"))
        self.assertEqual(set(challan.charges.values_list("pk", flat=True)), {first.pk, second.pk})


class DueDateTests(ChargesCase):
    def test_november_2026s_dues(self):
        november = D(2026, 11, 1)
        self.assertEqual([statutory_due(name, november) for name in ("gstr1", "gstr3b", "tds_deposit", "tcs_deposit", "pf",
                                                              "esi")],
                         [D(2026, 12, 11), D(2026, 12, 20), D(2026, 12, 7), D(2026, 12, 7), D(2026, 12, 15),
                          D(2026, 12, 15)])
        self.assertEqual(statutory_due("pt", november, region="MH"), D(2026, 11, 30))

    def test_march_tds_by_30_april_and_march_tcs_by_7_april(self):
        self.assertEqual(statutory_due("tds_deposit", D(2027, 3, 15)), D(2027, 4, 30))
        self.assertEqual(statutory_due("tcs_deposit", D(2027, 3, 15)), D(2027, 4, 7))

    def test_the_statements_of_each_quarter(self):
        self.assertEqual([statutory_due("26q", day) for day in (D(2026, 4, 1), D(2026, 7, 1), D(2026, 10, 1), D(2027, 1, 1))],
                         [D(2026, 7, 31), D(2026, 10, 31), D(2027, 1, 31), D(2027, 5, 31)])
        self.assertEqual(statutory_due("24q", D(2027, 2, 1)), D(2027, 5, 31))
        self.assertEqual([statutory_due("27eq", day) for day in (D(2026, 4, 1), D(2027, 1, 1))],
                         [D(2026, 7, 15), D(2027, 5, 15)])

    def test_advance_tax_and_the_annual_return(self):
        self.assertEqual([statutory_due("advance_tax", day) for day in (D(2026, 5, 1), D(2026, 8, 1), D(2026, 11, 1),
                                                                  D(2027, 2, 1))],
                         [D(2026, 6, 15), D(2026, 9, 15), D(2026, 12, 15), D(2027, 3, 15)])
        self.assertEqual(statutory_due("gstr9", D(2025, 4, 1)), D(2026, 12, 31))


class ApiAsTheRoleTests(ChargesCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_ap_manager_books_and_pays_and_the_officer_may_not(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 8))
        officer, manager = self.as_("GST Officer"), self.as_("AP Manager")
        body = {"kind": "late_deposit", "deduction": deduction.pk, "expense_account": self.interest.pk,
                "date": "2026-02-09"}
        self.assertEqual(officer.post("/api/gst/tds-charges/book/", body, format="json").status_code, 403)
        owed = manager.get("/api/gst/tds-charges/owed/", {"as_of": "2026-02-09"})
        self.assertEqual(owed.status_code, 200)
        self.assertEqual([(row["kind"], row["worked"], row["to_book"]) for row in owed.data["interest"]],
                         [("late_deposit", Decimal("18"), Decimal("18"))])
        response = manager.post("/api/gst/tds-charges/book/", body, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.json()["amount"], "18.00")
        twice = manager.post("/api/gst/tds-charges/book/", body, format="json")
        self.assertEqual(twice.status_code, 400)
        self.assertIn("18.00 is booked already", str(twice.data))
        paid = manager.post("/api/gst/tds-charges/pay/", {
            "section": self.contract.pk, "date": "2026-02-10", "bank_account": self.bank.pk,
            "challan_number": "00099", "bsr_code": "0510001", "amount": "18"}, format="json")
        self.assertEqual(paid.status_code, 201, paid.data)
        self.assertEqual(paid.json()["amount"], "18.00")
        charge = TdsCharge.objects.get()
        self.assertEqual(manager.get(f"/api/gst/tds-charges/{charge.pk}/").json()["challan_label"],
                         "0510001/00099 194C")
        refused = manager.post(f"/api/gst/tds-charges/{charge.pk}/reverse/", {}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("void the challan first", str(refused.data))

    def test_the_statement_recorded_once_and_its_fee_booked(self):
        self.deducted("10000", D(2026, 5, 20))
        manager = self.as_("AP Manager")
        made = manager.post("/api/gst/tds-statements/", {"form": "26Q", "quarter_start": "2026-04-01",
                                                         "filed_on": "2026-08-01", "receipt": "123456789012345"},
                            format="json")
        self.assertEqual(made.status_code, 201, made.data)
        self.assertEqual((made.json()["due_on"], made.json()["late_days"]), ("2026-07-31", 1))
        # April to June 2026 is the 2025 Act's: the statement reads as Form 140, never 26Q (O967).
        self.assertEqual(made.json()["form_label"], "Form 140, tax deducted from residents")
        statement = made.json()["id"]
        # Neither offered nor permitted: a statement is corrected on the portal, never here.
        self.assertIn(manager.patch(f"/api/gst/tds-statements/{statement}/", {"receipt": "1"},
                                    format="json").status_code, (403, 405))
        self.assertIn(manager.delete(f"/api/gst/tds-statements/{statement}/").status_code, (403, 405))
        self.assertEqual(TdsStatement.objects.get(pk=statement).receipt, "123456789012345")
        booked = manager.post("/api/gst/tds-charges/book/", {
            "kind": "late_filing", "form": "26Q", "quarter_start": "2026-04-01", "section": self.contract.pk,
            "expense_account": self.interest.pk, "date": "2026-08-02"}, format="json")
        self.assertEqual(booked.status_code, 201, booked.data)
        self.assertEqual((booked.json()["amount"], booked.json()["on"]), ("200.00", "Form 140, Apr 2026 to Jun 2026"))
        self.assertEqual(TdsCharge.objects.get().journal_entry.memo,
                         "Fee under s.234E, Form 140 for the quarter from Apr 2026")

    def test_each_statement_is_named_for_its_quarter(self):
        # O967. The choices a screen offers are the server's, by what each statement reports, never a form's number.
        manager = self.as_("AP Manager")
        expected = [{"form": "24Q", "label": "Tax deducted from salary"},
                    {"form": "26Q", "label": "Tax deducted from residents"},
                    {"form": "27Q", "label": "Tax deducted from non-residents"},
                    {"form": "27EQ", "label": "Tax collected"}]
        for path in ("/api/gst/tds-statements/forms/", "/api/gst/tds-charges/forms/"):
            answer = manager.get(path)
            self.assertEqual((answer.status_code, answer.json()), (200, expected), path)
        obligations = self.as_("GST Officer").get("/api/gst/due-dates/obligations/")
        self.assertEqual(obligations.status_code, 200)
        self.assertIn({"obligation": "26q", "label": "Quarterly statement, tax deducted from residents"},
                      obligations.json())
        self.assertEqual(len(obligations.json()), 14)

        # January to March 2026 is the 1961 Act's quarter: 26Q and 27Q, by their names then.
        for form, label in (("26Q", "Form 26Q, tax deducted from residents"),
                            ("27Q", "Form 27Q, tax deducted from non-residents")):
            made = manager.post("/api/gst/tds-statements/", {"form": form, "quarter_start": "2026-01-01",
                                                             "filed_on": "2026-05-10"}, format="json")
            self.assertEqual((made.status_code, made.json()["form_label"]), (201, label), made.data)
        # From April 2026 the 2025 Act's: 24Q is Form 138 and 27EQ Form 143; 27Q's form is not named yet, so a 27Q
        # statement is refused rather than recorded and shown under the 1961 Act's name.
        made = manager.post("/api/gst/tds-statements/", {"form": "24Q", "quarter_start": "2026-04-01",
                                                         "filed_on": "2026-07-20"}, format="json")
        self.assertEqual((made.status_code, made.json()["form_label"]), (201, "Form 138, tax deducted from salary"))
        refused = manager.post("/api/gst/tds-statements/", {"form": "27Q", "quarter_start": "2026-04-01",
                                                            "filed_on": "2026-07-20"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("names no nonresident tds return under the Income-tax Act 2025 yet", str(refused.data["form"]))
        self.assertFalse(TdsStatement.objects.filter(form="27Q", quarter_start=D(2026, 4, 1)).exists())
        self.assertEqual(sorted(row["form_label"] for row in manager.get("/api/gst/tds-statements/").json()),
                         ["Form 138, tax deducted from salary", "Form 26Q, tax deducted from residents",
                          "Form 27Q, tax deducted from non-residents"])

        # The fee owed on a statement of April to June 2026 is on Form 140.
        self.deducted("10000", D(2026, 5, 20))
        owed = manager.get("/api/gst/tds-charges/owed/", {"as_of": "2026-08-03"})
        self.assertEqual([(row["form"], row["form_label"]) for row in owed.json()["fees"]],
                         [("26Q", "Form 140, tax deducted from residents")])

    def test_the_controller_confirms_a_due_date_and_the_officer_reads_it(self):
        controller, officer = self.as_("Controller"), self.as_("GST Officer")
        listed = officer.get("/api/gst/due-dates/", {"obligation": "gstr1"})
        self.assertEqual(listed.status_code, 200)
        made = controller.post("/api/gst/due-dates/", {
            "obligation": "gstr1", "applies_from": "2027-04-01", "months_after": 1, "day": 13,
            "authority": "test notification"}, format="json")
        self.assertEqual(made.status_code, 201, made.data)
        row = made.json()
        self.assertEqual(officer.post(f"/api/gst/due-dates/{row['id']}/confirm/", {}, format="json").status_code, 403)
        confirmed = controller.post(f"/api/gst/due-dates/{row['id']}/confirm/", {
            "obligation": "gstr1", "region": "", "applies_from": "2027-04-01", "period_end_month": 0,
            "months_after": 1, "day": 13, "portion_percent": None}, format="json")
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        self.assertEqual(statutory_due("gstr1", D(2027, 4, 1)), D(2027, 5, 13))
        self.assertEqual(statutory_due("gstr1", D(2027, 3, 1)), D(2027, 4, 11))


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class ChargeRaceTests(RaceCase):
    """
    10,000 deducted under 194C on 20 May 2026 and paid over on 5 June; 26Q for April to June filed on 2 August, two
    days late: 400.00 owed (calc_w3-gst/part2.py). Each booking locks the section, then reads what stands booked;
    a reversal locks its charge and a challan the charges it pays, each re-reading them.
    """

    def owing(self):
        books = fixture(self, ChargesCase)
        books.pay(books.deducted("10000", D(2026, 5, 20)), D(2026, 6, 5))
        TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 8, 2))
        # Read once before the race: the first read of 26Q's due dates and the fee's figure seeds them under the
        # company's numbering row, which would hold the second booking back whether book_fee locked or not.
        self.assertEqual(fee_owed("26Q", D(2026, 4, 1), D(2026, 8, 3))["worked"], Decimal("400.00"))
        return books

    def test_a_fee_booked_twice_at_once_is_booked_once(self):
        books = self.owing()
        outcomes = race(TdsCharge, *[
            lambda: book_fee("26Q", D(2026, 4, 1), books.contract, books.interest, on_date=D(2026, 8, 3))
            for _ in range(2)])
        self.once(outcomes)
        self.assertEqual(list(TdsCharge.objects.values_list("amount", flat=True)), [Decimal("400.00")], outcomes)
        self.assertEqual(books.balance(books.interest), Decimal("400.00"), outcomes)

    def test_a_charge_is_not_reversed_while_a_challan_pays_it_over(self):
        books = self.owing()
        charge = book_fee("26Q", D(2026, 4, 1), books.contract, books.interest, on_date=D(2026, 8, 3))
        outcomes = race(JournalEntry,
                        lambda: TdsCharge.objects.get(pk=charge.pk).reverse(on_date=D(2026, 8, 4)),
                        lambda: TdsChallan.pay_charges(books.contract, D(2026, 8, 4), books.bank, "00099", "0510001",
                                                       amount=Decimal("400")))
        self.once(outcomes)
        # Reversed, or paid over: the payable is square either way. Both would leave 400 paid for nothing.
        self.assertEqual(books.balance(books.tds_payable), Decimal("0"), outcomes)
