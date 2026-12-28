"""
Form 26AS kept and matched to the tax customers deducted (gst.form26as). Every figure is worked by hand in
/home/user/work/calc_w3-gst/part3_26as.py (the file's reading) and part3_26as_v2.py (the matches):

  The file: Ultra Cement's TAN MUMU12345E, 194Q, lines 8 (15 Jun, 1,000.00, F), 9 (10 Jul, 1,500.00, F) and 10
  (12 Aug, 1,000.00, U); Godavari Fertilisers' TAN HYDG01234B, 194C, line 13 (5 Sep, 4,000.00, F).
  The books: T1 Ultra 194Q 1,000.00 on 15 Jun; T2 1,500.00 on 12 Jul; T3 1,000.00 on 12 Aug; T4 Godavari 194C
  4,000.00 on 5 Sep; T5 2,000.00 on 20 Sep.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.gst import GstSettings
from apps.accounting.models import (Account, AccountType, FiscalPosition, FiscalPositionTaxMapping, TdsSection, Tax)
from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.sales.models import SalesOrder, SalesOrderLine
from apps.sales.tds import CustomerTds
from apps.sales.tests_base import SalesTestCase
from apps.sales.tests_tenders import person

from .form26as import DeductorTan, Form26AS, Form26ASEntry, Form26ASMatch, keep, match, match_by_hand, reconcile
from .tests import gstin

D = Decimal
YEAR = "2026-27"
HEAD = ("File Creation Date^Permanent Account Number (PAN)^Current Status of PAN^Financial Year^Assessment Year^Name "
        "of Assessee^Address Line 1^Address Line 2^Address Line 3^Address Line 4^Address Line 5^Statecode^Pin Code\n")
DEDUCTORS = ("Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)"
             "^Total TDS Deposited(Rs.)\n")
ENTRIES = ("^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks^Amount Paid / Credited(Rs.)"
           "^Tax Deducted(Rs.)^TDS Deposited(Rs.)\n")
TAIL = ("\nPART-II - Details of Tax Deducted at Source for 15G / 15H\n" + DEDUCTORS + "No Transactions Present\n"
        "PART-III - Details of Transactions under Proviso to section 194B\nNo Transactions Present\n")


def first_file(made="20-11-2026", pan="AAACN1234F", year="2026-27", line8="^1^194Q^15-Jun-2026^F^31-Jul-2026^-^"
               "1000000.00^1000.00^1000.00", ultra="1^ULTRA CEMENT LIMITED^MUMU12345E^^^^^3500000.00^3500.00^3500.00",
               line10="^3^194Q^12-Aug-2026^U^31-Oct-2026^-^1000000.00^1000.00^1000.00\n"):
    """The sample of part3_26as.py, with one line changed where a test asks (its lines keep their numbers)."""
    return (HEAD + f"{made}^{pan}^Active^{year}^2027-28^NARMADA POLYSACKS PRIVATE LIMITED^PLOT 12^MIDC^^NAGPUR^^27^"
            "440016\n\nPART-I - Details of Tax Deducted at Source\n" + DEDUCTORS + ultra + "\n" + ENTRIES + line8 + "\n"
            "^2^194Q^10-Jul-2026^F^31-Oct-2026^-^1500000.00^1500.00^1500.00\n" + line10 +
            "2^GODAVARI FERTILISERS LTD^HYDG01234B^^^^^200000.00^4000.00^4000.00\n" + ENTRIES +
            "^1^194C^05-Sep-2026^F^31-Oct-2026^-^200000.00^4000.00^4000.00\n" + TAIL)


LATER = (HEAD + "15-02-2027^AAACN1234F^Active^2026-27^2027-28^NARMADA POLYSACKS PRIVATE LIMITED^PLOT 12^MIDC^^NAGPUR^^"
         "27^440016\n\nPART-I - Details of Tax Deducted at Source\n" + DEDUCTORS +
         "1^ULTRA CEMENT LIMITED^MUMU12345E^^^^^2000000.00^2000.00^2000.00\n" + ENTRIES +
         "^1^194Q^15-Jun-2026^F^31-Jul-2026^-^1000000.00^1000.00^1000.00\n"
         "^2^194Q^12-Aug-2026^F^31-Jan-2027^-^1000000.00^1000.00^1000.00\n"
         "2^GODAVARI FERTILISERS LTD^HYDG01234B^^^^^200000.00^4000.00^4000.00\n" + ENTRIES +
         "^1^194C^05-Sep-2026^F^31-Oct-2026^-^200000.00^4000.00^4000.00\n" + TAIL)


class Form26asTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        receivable = Account.objects.create(code="1450", name="TDS receivable", account_type=AccountType.ASSET)
        self.goods = TdsSection.objects.create(code="194Q", name="Purchase of goods", mode="excess",
                                               annual_threshold=D("5000000"), receivable_account=receivable)
        self.works = TdsSection.objects.create(code="194C", name="Contractor", receivable_account=receivable)
        self.ultra = self.customer_named("C-UL", "Ultra Cement")
        self.godavari = self.customer_named("C-GO", "Godavari Fertilisers")
        ultra, godavari = self.invoice_for(self.ultra), self.invoice_for(self.godavari)
        self.t1 = ultra.record_tds(self.goods, "1000.00", on_date=datetime.date(2026, 6, 15))
        self.t2 = ultra.record_tds(self.goods, "1500.00", on_date=datetime.date(2026, 7, 12))
        self.t3 = ultra.record_tds(self.goods, "1000.00", on_date=datetime.date(2026, 8, 12))
        self.t4 = godavari.record_tds(self.works, "4000.00", on_date=datetime.date(2026, 9, 5))
        self.t5 = godavari.record_tds(self.works, "2000.00", on_date=datetime.date(2026, 9, 20))
        self.registered()

    def customer_named(self, code, name):
        party = Party.objects.create(code=code, name=name, default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.CUSTOMER)
        return party

    def invoice_for(self, customer, day=datetime.date(2026, 6, 1)):
        order = SalesOrder.objects.create(customer=customer, order_date=day, currency=self.usd)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=D("1"),
                                      unit_price=D("1500000"), revenue_account=self.revenue)
        order.confirm()
        invoice = order.create_invoice(self.ar, invoice_date=day)
        invoice.post()
        return invoice

    def registered(self):
        """The company's GST registration, 27AAACN1234F1Z?: its PAN AAACN1234F is the one its 26AS is for."""
        def tax(code, rate, head, number):
            return Tax.objects.create(code=code, name=code, rate=D(rate), gst_head=head, collected_account=Account.objects.create(
                code=f"22{number}", name=code, account_type=AccountType.LIABILITY), paid_account=Account.objects.create(
                code=f"13{number}", name=code, account_type=AccountType.ASSET))

        cgst, sgst, igst = tax("CGST9", "9", "cgst", "01"), tax("SGST9", "9", "sgst", "02"), tax("IGST18", "18", "igst", "03")
        inter = FiscalPosition.objects.create(code="INTER", name="Inter-state")
        FiscalPositionTaxMapping.objects.create(fiscal_position=inter, source_tax=cgst, target_tax=igst)
        FiscalPositionTaxMapping.objects.create(fiscal_position=inter, source_tax=sgst, target_tax=None)
        GstSettings.objects.create(gstin=gstin("27AAACN1234F1Z"), interstate_position=inter)

    def tan(self, tan, customer, name=""):
        return DeductorTan.objects.create(tan=tan, customer=customer, name=name)

    def fresh(self, row):
        return type(row).objects.get(pk=row.pk)

    def pairs(self, statement=None):
        rows = Form26ASMatch.objects.filter(undone_on__isnull=True)
        if statement is not None:
            rows = rows.filter(entry__statement=statement)
        return sorted((row.entry.line, row.deduction_id) for row in rows)


class TheFileIsRefusedTests(Form26asTestCase):
    """Refusals first: what is not Form 26AS as TRACES gives it, or not the company's for the year asked."""

    def refused(self, text, words, year=YEAR):
        with self.assertRaisesMessage(ValidationError, words):
            keep(year, text)
        self.assertFalse(Form26AS.objects.exists())

    def test_text_that_is_no_26as(self):
        self.refused("Date^Amount\n01-04-2026^100.00\n", "This is not Form 26AS as TRACES gives it")

    def test_another_pan(self):
        self.refused(first_file(pan="AAACX9999X"), "The file is for PAN AAACX9999X; the company's is AAACN1234F.")

    def test_another_year(self):
        self.refused(first_file(year="2025-26"), "The file is for 2025-26, not 2026-27.")

    def test_a_transaction_outside_the_year(self):
        self.refused(first_file(line8="^1^194Q^31-Mar-2026^F^31-Jul-2026^-^1000000.00^1000.00^1000.00"),
                     "line 8: 31-Mar-2026 is not in 2026-27.")

    def test_a_tan_that_is_no_tan(self):
        self.refused(first_file(ultra="1^ULTRA CEMENT LIMITED^MUMU1234E^^^^^3500000.00^3500.00^3500.00"),
                     "line 6: 'MUMU1234E' is not a TAN.")

    def test_an_amount_that_is_no_number(self):
        self.refused(first_file(line8="^1^194Q^15-Jun-2026^F^31-Jul-2026^-^1000000.00^1OO.00^1000.00"),
                     "line 8: '1OO.00' is not an amount.")

    def test_a_deductors_total_its_lines_do_not_make(self):
        self.refused(first_file(line10=""), "line 6: ULTRA CEMENT LIMITED's total deducted is 3500.00; its lines "
                                            "come to 2500.00.")

    def test_nothing_in_part_one(self):
        text = (HEAD + "20-11-2026^AAACN1234F^Active^2026-27^2027-28^NARMADA POLYSACKS PRIVATE LIMITED\n\n"
                "PART-I - Details of Tax Deducted at Source\n" + DEDUCTORS + "No Transactions Present\n" + TAIL)
        self.refused(text, "The file shows no tax deducted in Part I: nothing to match.")

    def test_the_same_file_twice(self):
        statement, _made = keep(YEAR, first_file())
        with self.assertRaisesMessage(ValidationError, f"This file was kept on "
                                                       f"{timezone.localtime(statement.created_at):%d %b %Y}"):
            keep(YEAR, first_file())
        self.assertEqual(Form26AS.objects.count(), 1)

    def test_one_made_before_the_current_one_supersedes_nothing(self):
        keep(YEAR, LATER)
        with self.assertRaisesMessage(ValidationError, "is kept already: one made on 20 Nov 2026 would supersede "
                                                       "nothing."):
            keep(YEAR, first_file())

    def test_the_file_is_read_as_the_calc_reads_it(self):
        statement, _made = keep(YEAR, first_file(), file_name="AAACN1234F-2027.txt")
        self.assertEqual((statement.pan, statement.financial_year, statement.made_on, statement.assessee),
                         ("AAACN1234F", YEAR, datetime.date(2026, 11, 20), "NARMADA POLYSACKS PRIVATE LIMITED"))
        self.assertEqual([(row.line, row.tan, row.section, row.transaction_date, row.status, row.deducted)
                          for row in statement.entries.all()],
                         [(8, "MUMU12345E", "194Q", datetime.date(2026, 6, 15), "F", D("1000.00")),
                          (9, "MUMU12345E", "194Q", datetime.date(2026, 7, 10), "F", D("1500.00")),
                          (10, "MUMU12345E", "194Q", datetime.date(2026, 8, 12), "U", D("1000.00")),
                          (13, "HYDG01234B", "194C", datetime.date(2026, 9, 5), "F", D("4000.00"))])
        # The same layout saved as CSV reads the same.
        csv_text = LATER.replace("^", ",")
        Form26AS.objects.all().delete()
        later, _made = keep(YEAR, csv_text)
        self.assertEqual([(row.line, row.deducted) for row in later.entries.all()],
                         [(8, D("1000.00")), (9, D("1000.00")), (12, D("4000.00"))])


class MatchedByTanSectionAndAmountTests(Form26asTestCase):
    def test_ultras_tan_matches_its_two_credited_entries_and_both_sides_are_listed(self):
        self.tan("MUMU12345E", self.ultra)
        statement, made = keep(YEAR, first_file())
        self.assertEqual(len(made), 2)
        self.assertEqual(self.pairs(), [(8, self.t1.pk), (9, self.t2.pk)])
        today = timezone.localdate()
        self.assertEqual([self.fresh(row).confirmed_on for row in (self.t1, self.t2, self.t3, self.t4, self.t5)],
                         [today, today, None, None, None])
        self.assertTrue(all(row.confirmed_here and not row.by_hand for row in Form26ASMatch.objects.all()))
        report = reconcile(YEAR)
        self.assertEqual(report["totals"], {"credited": D("6500.00"), "matched": D("2500.00"),
                                            "not_credited": D("1000.00"), "not_in_books": D("4000.00"),
                                            "not_in_26as": D("7000.00")})
        self.assertEqual([(row["entry"]["line"], row["why"]) for row in report["entries_unmatched"]], [
            (10, "Booked U (Unmatched: the deductor's challan does not match its statement: no credit until it does): "
                 "not credited, so not matched."),
            (13, "TAN HYDG01234B is no customer's yet: match it by hand, or name its customer.")])
        self.assertEqual([(row["deduction"]["id"], row["why"]) for row in report["books_unmatched"]], [
            (self.t3.pk, f"Not in the {statement}."), (self.t4.pk, f"Not in the {statement}."),
            (self.t5.pk, f"Not in the {statement}.")])

    def test_a_hand_match_learns_the_tan_and_nothing_is_claimed_twice(self):
        self.tan("MUMU12345E", self.ultra)
        statement, _made = keep(YEAR, first_file())
        line13 = statement.entries.get(line=13)
        made = match_by_hand(line13, self.t4)
        self.assertTrue(made.by_hand)
        self.assertEqual(DeductorTan.objects.get(tan="HYDG01234B").customer, self.godavari)
        self.assertEqual(DeductorTan.objects.get(tan="HYDG01234B").name, "GODAVARI FERTILISERS LTD")
        totals = reconcile(YEAR)["totals"]
        self.assertEqual((totals["matched"], totals["not_in_26as"], totals["not_in_books"]),
                         (D("6500.00"), D("3000.00"), D("0")))
        self.assertEqual(match(statement), [])
        self.assertEqual(self.pairs(), [(8, self.t1.pk), (9, self.t2.pk), (13, self.t4.pk)])
        # The database's floor: a second live match of one entry or one deduction is refused there too.
        with self.assertRaises(IntegrityError), transaction.atomic():
            Form26ASMatch.objects.create(entry=line13, deduction=self.t5, matched_on=timezone.localdate())

    def test_of_two_equal_deductions_the_nearest_day_takes_the_entry(self):
        t1b = self.fresh(self.t1).invoice.record_tds(self.goods, "1000.00", on_date=datetime.date(2026, 6, 16))
        self.tan("MUMU12345E", self.ultra)
        keep(YEAR, first_file())
        self.assertEqual(self.pairs(), [(8, self.t1.pk), (9, self.t2.pk)])
        self.assertIn(t1b.pk, [row["deduction"]["id"] for row in reconcile(YEAR)["books_unmatched"]])

    def test_a_deduction_recorded_after_the_file_is_matched_again(self):
        self.tan("MUMU12345E", self.ultra)
        self.tan("HYDG01234B", self.godavari)
        self.t4.reverse(on_date=datetime.date(2026, 9, 30))
        statement, made = keep(YEAR, first_file())
        self.assertEqual(self.pairs(), [(8, self.t1.pk), (9, self.t2.pk)])
        again = self.fresh(self.t5).invoice.record_tds(self.works, "4000.00", on_date=datetime.date(2026, 10, 1))
        (pair,) = match(statement)
        self.assertEqual((pair.entry.line, pair.deduction), (13, again))


class HandMatchRefusedTests(Form26asTestCase):
    def setUp(self):
        super().setUp()
        self.tan("MUMU12345E", self.ultra)
        self.statement, _made = keep(YEAR, first_file())

    def line(self, number):
        return self.statement.entries.get(line=number)

    def test_the_section_and_the_amount_that_differ_are_named(self):
        with self.assertRaisesMessage(ValidationError, "the entry is under 194C; the deduction under 194Q; the entry "
                                                       "deducted 4000.00; the deduction 1000.00."):
            match_by_hand(self.line(13), self.t3)
        self.assertFalse(DeductorTan.objects.filter(tan="HYDG01234B").exists())

    def test_a_tan_another_customers(self):
        t6 = self.invoice_for(self.godavari).record_tds(self.goods, "1000.00", on_date=datetime.date(2026, 6, 15))
        Form26ASMatch.objects.get(entry=self.line(8)).undo("Ultra's return was revised")
        with self.assertRaisesMessage(ValidationError, "TAN MUMU12345E is Ultra Cement's, not Godavari "
                                                       "Fertilisers's."):
            match_by_hand(self.line(8), t6)

    def test_an_entry_or_a_deduction_matched_already(self):
        with self.assertRaisesMessage(ValidationError, "The entry is matched to"):
            match_by_hand(self.line(8), self.t3)
        with self.assertRaisesMessage(ValidationError, "The deduction is matched to line 8"):
            match_by_hand(self.line(13), self.t1)

    def test_an_entry_not_credited(self):
        with self.assertRaisesMessage(ValidationError, "Line 10 is booked U (Unmatched: the deductor's challan does not "
                                                       "match its statement"):
            match_by_hand(self.line(10), self.t3)

    def test_a_deduction_reversed(self):
        self.t5.reverse(on_date=datetime.date(2026, 9, 30))
        with self.assertRaisesMessage(ValidationError, "is reversed: nothing is left to match."):
            match_by_hand(self.line(13), self.t5)


class UndoneInWordsTests(Form26asTestCase):
    def setUp(self):
        super().setUp()
        self.tan("MUMU12345E", self.ultra)
        self.tan("HYDG01234B", self.godavari)

    def test_undone_the_deduction_is_unconfirmed_and_the_entry_free_again(self):
        statement, _made = keep(YEAR, first_file())
        first = Form26ASMatch.objects.get(deduction=self.t1)
        with self.assertRaisesMessage(ValidationError, "Say why the match is undone."):
            first.undo("  ")
        first.undo("Ultra revised its return: the 1,000 was another invoice's")
        self.assertEqual((first.undone_on, self.fresh(self.t1).confirmed_on), (timezone.localdate(), None))
        with self.assertRaisesMessage(ValidationError, "This match was undone on"):
            self.fresh(first).undo("again")
        report = reconcile(YEAR)
        self.assertEqual([(row["match"], row["reason"]) for row in report["undone"]],
                         [(first.pk, "Ultra revised its return: the 1,000 was another invoice's")])
        self.assertIn(8, [row["entry"]["line"] for row in report["entries_unmatched"]])
        # Matched again: a new match; the undone one stays, undone.
        (again,) = match(statement)
        self.assertEqual((again.entry.line, again.deduction, Form26ASMatch.objects.count()), (8, self.t1, 4))

    def test_a_deduction_confirmed_by_hand_stays_confirmed_when_its_match_is_undone(self):
        self.t4.confirm(on_date=datetime.date(2026, 10, 1))
        keep(YEAR, first_file())
        pair = Form26ASMatch.objects.get(deduction=self.t4)
        self.assertFalse(pair.confirmed_here)
        pair.undo("Line 13 is another invoice's")
        self.assertEqual(self.fresh(self.t4).confirmed_on, datetime.date(2026, 10, 1))

    def test_a_deduction_matched_is_neither_unconfirmed_by_hand_nor_reversed(self):
        statement, _made = keep(YEAR, first_file())
        with self.assertRaisesMessage(ValidationError, f"is matched to line 8 of the {statement}: undo the match "
                                                       "instead, saying why."):
            self.fresh(self.t1).unconfirm()
        with self.assertRaisesMessage(ValidationError, "Form 26AS shows it"):
            self.fresh(self.t1).reverse()
        self.assertEqual(self.fresh(self.t1).confirmed_on, timezone.localdate())

    def test_a_match_is_kept_as_made(self):
        keep(YEAR, first_file())
        pair = Form26ASMatch.objects.get(deduction=self.t1)
        pair.by_hand = True
        with self.assertRaises(ValidationError):
            pair.save()
        with self.assertRaises(ValidationError):
            self.fresh(pair).delete()


class ALaterStatementTests(Form26asTestCase):
    def setUp(self):
        super().setUp()
        self.tan("MUMU12345E", self.ultra)
        self.tan("HYDG01234B", self.godavari)
        self.first, _made = keep(YEAR, first_file())

    def test_its_matches_are_carried_or_undone_in_words_and_it_is_matched(self):
        self.assertEqual(self.pairs(), [(8, self.t1.pk), (9, self.t2.pk), (13, self.t4.pk)])
        later, made = keep(YEAR, LATER)
        self.assertEqual(self.pairs(later), [(8, self.t1.pk), (9, self.t3.pk), (12, self.t4.pk)])
        self.assertEqual(self.pairs(self.first), [])
        self.assertEqual([(row.entry.line, row.deduction_id) for row in made], [(9, self.t3.pk)])
        t2 = Form26ASMatch.objects.get(deduction=self.t2)
        self.assertEqual((t2.undo_reason, t2.undone_by_statement),
                         (f"Not in the {later} (line 9 of the {self.first} was).", later))
        self.assertEqual(Form26ASMatch.objects.get(deduction=self.t1, undone_on__isnull=False).undo_reason,
                         f"Carried to line 8 of the {later}.")
        today = timezone.localdate()
        self.assertEqual([self.fresh(row).confirmed_on for row in (self.t1, self.t2, self.t3, self.t4, self.t5)],
                         [today, None, today, today, None])
        report = reconcile(YEAR)
        self.assertEqual(report["statement"]["id"], later.pk)
        self.assertEqual([row["current"] for row in report["statements"]], [True, False])
        self.assertEqual((report["totals"]["matched"], report["totals"]["not_in_26as"]), (D("6000.00"), D("3500.00")))
        self.assertIn(f"Not in the {later} (line 9 of the {self.first} was).",
                      [row["reason"] for row in report["undone"]])
        # The superseded one is matched against no more, and neither is deleted.
        with self.assertRaisesMessage(ValidationError, "is superseded by the one made on 15 Feb 2027"):
            match(self.first)
        with self.assertRaisesMessage(ValidationError, "is superseded by the one made on 15 Feb 2027"):
            match_by_hand(self.first.entries.get(line=13), self.t5)
        for statement in (self.first, later):
            with self.assertRaisesMessage(ValidationError, "has matches"):
                self.fresh(statement).delete()

class NothingMatchedTests(Form26asTestCase):
    def test_a_statement_nothing_was_matched_on_is_deleted_and_the_one_before_stands_again(self):
        first, made = keep(YEAR, first_file())
        later, made_later = keep(YEAR, LATER)
        self.assertEqual((made, made_later, Form26AS.current(YEAR)), ([], [], later))
        self.fresh(later).delete()
        self.assertFalse(Form26ASEntry.objects.filter(statement_id=later.pk).exists())
        self.assertEqual(Form26AS.current(YEAR), first)


class TheTanRegisterTests(Form26asTestCase):
    def test_a_tan_with_live_matches_is_neither_moved_nor_deleted_until_they_are_undone(self):
        ultra = self.tan("MUMU12345E", self.ultra)
        keep(YEAR, first_file())
        ultra.customer = self.godavari
        with self.assertRaisesMessage(ValidationError, "2 live match(es) of Form 26AS pair TAN MUMU12345E with Ultra "
                                                       "Cement's deductions: undo them first, and it can be moved."):
            ultra.save()
        with self.assertRaisesMessage(ValidationError, "undo them first, and it can be deleted."):
            self.fresh(ultra).delete()
        for pair in Form26ASMatch.objects.all():
            pair.undo("Wrong customer")
        self.fresh(ultra).delete()
        self.assertFalse(DeductorTan.objects.exists())

    def test_a_tan_is_a_customers_and_a_tan(self):
        with self.assertRaisesMessage(ValidationError, "is not a TAN"):
            self.tan("MUMU1234", self.ultra)
        with self.assertRaisesMessage(ValidationError, "does not have the Customer role"):
            self.tan("MUMU12345E", self.rep)


class Form26asOverTheApiTests(Form26asTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def client_for(self, role, name):
        client = APIClient()
        client.force_authenticate(person(role, name))
        return client

    def test_the_controller_keeps_matches_by_hand_and_undoes_and_the_ar_manager_reads(self):
        ar = self.client_for("AR Manager", "asha")
        answer = ar.post("/api/gst/deductor-tans/", {"tan": "MUMU12345E", "customer": self.ultra.pk,
                                                     "name": "ULTRA CEMENT LIMITED"}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        refused = ar.post("/api/gst/form26as/upload/", {"financial_year": YEAR, "text": first_file()}, format="json")
        self.assertEqual(refused.status_code, 403)
        controller = self.client_for("Controller", "meera")
        kept = controller.post("/api/gst/form26as/upload/", {"financial_year": YEAR, "text": first_file(),
                                                             "file_name": "26AS.txt"}, format="json")
        self.assertEqual(kept.status_code, 201, kept.content)
        self.assertEqual((kept.json()["matched"], kept.json()["entry_count"], kept.json()["current"]), (2, 4, True))
        report = ar.get("/api/gst/form26as/reconcile/", {"financial_year": YEAR})
        self.assertEqual(report.status_code, 200, report.content)
        self.assertEqual(report.json()["totals"], {"credited": "6500.00", "matched": "2500.00", "not_credited": "1000.00",
                                                   "not_in_books": "4000.00", "not_in_26as": "7000.00"})
        line13 = Form26ASEntry.objects.get(line=13)
        made = controller.post("/api/gst/form26as-matches/hand/", {"entry": line13.pk, "deduction": self.t4.pk},
                               format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["line"], made.json()["customer_name"], made.json()["deducted"]),
                         (13, "Godavari Fertilisers", "4000.00"))
        wrong = controller.post("/api/gst/form26as-matches/hand/", {"entry": line13.pk, "deduction": self.t5.pk},
                                format="json")
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("The entry is matched to", str(wrong.json()))
        undone = controller.post(f"/api/gst/form26as-matches/{made.json()['id']}/undo/",
                                 {"reason": "Line 13 is another invoice's"}, format="json")
        self.assertEqual(undone.status_code, 200, undone.content)
        self.assertEqual(undone.json()["undo_reason"], "Line 13 is another invoice's")
        self.assertIsNone(self.fresh(self.t4).confirmed_on)
        # A matched deduction's confirmation is not taken back over the API either.
        unconfirm = controller.post(f"/api/sales/customer-tds/{self.t1.pk}/unconfirm/", {}, format="json")
        self.assertEqual(unconfirm.status_code, 400)
        self.assertIn("undo the match instead", str(unconfirm.json()))
        # The AR Manager reads but does not undo.
        pair = Form26ASMatch.objects.filter(undone_on__isnull=True).first()
        self.assertEqual(ar.post(f"/api/gst/form26as-matches/{pair.pk}/undo/", {"reason": "x"},
                                 format="json").status_code, 403)

    def test_a_sales_rep_reads_none_of_it(self):
        rep = self.client_for("Sales Rep", "rita")
        self.assertEqual(rep.get("/api/gst/form26as/reconcile/", {"financial_year": YEAR}).status_code, 403)
        self.assertEqual(rep.get("/api/gst/deductor-tans/").status_code, 403)
