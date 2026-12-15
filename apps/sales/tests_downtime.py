"""
When the server is down (g117): a desk writes invoices on paper from a book of numbers set aside beforehand, in the
downtime series INV-D-, and enters each back with the number it carries and the day it was written. The ordinary
series goes on untouched; a leaf spoiled on paper is counted cancelled in GSTR-1's documents issued.

Books are issued on 1 March 2026, the year their numbers carry; the invoices are of 10 x 10 = 100.00, dated
1 March 2026 as written.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.downtime import DowntimeBook, SpoiledLeaf
from apps.core.models import DocumentSequence
from apps.gst.returns import _documents_issued

from .models import Invoice
from .tests_documents import SalesDocumentTestCase

MARCH_1 = datetime.date(2026, 3, 1)


class DowntimeTestCase(SalesDocumentTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.controller = self.login("controller", "Controller")
        self.accounts = self.login("accounts", "AR Manager")

    def login(self, name, role):
        user = User.objects.create_user(name)
        user.groups.add(Group.objects.get(name=role))
        return User.objects.get(pk=user.pk)

    def book(self, count=3):
        return DowntimeBook.issue("sales.invoice", count, self.controller, note="Dispatch office drawer",
                                  on_date=MARCH_1)

    def paper(self, invoice_date=MARCH_1):
        return self.make_invoice(post=False, invoice_date=invoice_date)


class IssuingABookTests(DowntimeTestCase):
    # -- refusals first --------------------------------------------------------------------------------

    def test_a_book_is_set_aside_by_someone_who_may_of_a_kind_written_on_paper_and_a_size_that_makes_sense(self):
        with self.assertRaisesMessage(ValidationError, "for someone who may"):
            DowntimeBook.issue("sales.invoice", 10, self.accounts, on_date=MARCH_1)
        with self.assertRaisesMessage(ValidationError, "Nothing is written from a book as sales.credit_note"):
            DowntimeBook.issue("sales.credit_note", 10, self.controller, on_date=MARCH_1)
        for count in (0, 201, "many", None):
            with self.assertRaises(ValidationError):
                DowntimeBook.issue("sales.invoice", count, self.controller, on_date=MARCH_1)
        self.assertFalse(DowntimeBook.objects.exists())

    # -- what it does ----------------------------------------------------------------------------------

    def test_books_follow_each_other_in_their_own_series_and_the_ordinary_one_is_untouched(self):
        first, second = self.book(3), self.book(2)
        self.assertEqual(first.numbers(), ["INV-D-2026-00001", "INV-D-2026-00002", "INV-D-2026-00003"])
        self.assertEqual(second.numbers(), ["INV-D-2026-00004", "INV-D-2026-00005"])
        self.assertEqual((str(first), first.note), ("INV-D-2026-00001 to INV-D-2026-00003", "Dispatch office drawer"))
        ordinary = self.make_invoice()
        self.assertEqual(ordinary.number, "INV-2026-00001")

    def test_the_controller_issues_one_over_the_api_and_accounts_may_not(self):
        api = APIClient()
        api.force_authenticate(self.accounts)
        self.assertEqual(api.post("/api/core/downtime-books/issue/", {"count": 5}, format="json").status_code, 403)
        api.force_authenticate(self.controller)
        made = api.post("/api/core/downtime-books/issue/", {"count": 5, "note": "Gate office"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.data["count"] if "count" in made.data else None, made.data["note"]), (None, "Gate office"))
        self.assertEqual(made.data["last"] - made.data["first"], 4)


class EnteringBackTests(DowntimeTestCase):
    # -- refusals first --------------------------------------------------------------------------------

    def test_only_a_number_set_aside_of_the_invoices_year_by_someone_who_may_post_and_only_once(self):
        book = self.book(3)
        with self.assertRaisesMessage(ValidationError, "for someone who may post one"):
            self.paper().enter_back("INV-D-2026-00001", User.objects.create_user("nobody"))
        for number in ("INV-D-2026-00099", "INV-2026-00001", "INV-D-2026-1", "", "anything"):
            with self.assertRaisesMessage(ValidationError, "in no book set aside"):
                self.paper().enter_back(number, self.accounts)
        with self.assertRaisesMessage(ValidationError, "carries the year 2026; the invoice is dated 31 Dec 2025"):
            self.paper(invoice_date=datetime.date(2025, 12, 31)).enter_back("INV-D-2026-00001", self.accounts)
        self.paper().enter_back("INV-D-2026-00001", self.accounts)
        with self.assertRaisesMessage(ValidationError, "INV-D-2026-00001 is entered back already"):
            self.paper().enter_back("INV-D-2026-00001", self.accounts)
        book.spoil("INV-D-2026-00002", self.accounts, MARCH_1, "Ink spilt")
        with self.assertRaisesMessage(ValidationError, "INV-D-2026-00002 was spoiled"):
            self.paper().enter_back("INV-D-2026-00002", self.accounts)
        posted = Invoice.objects.get(number="INV-D-2026-00001")
        with self.assertRaisesMessage(ValidationError, "is posted already"):
            posted.enter_back("INV-D-2026-00003", self.accounts)

    def test_a_note_is_not_written_from_the_book(self):
        self.book(3)
        invoice = self.make_invoice()
        note = Invoice.objects.create(customer=self.customer, invoice_date=MARCH_1, receivable_account=self.ar,
                                      credits=invoice)
        with self.assertRaisesMessage(ValidationError, "Only an invoice for goods is written from a downtime book"):
            note.enter_back("INV-D-2026-00001", self.accounts)

    # -- what it does ----------------------------------------------------------------------------------

    def test_a_paper_invoice_is_posted_with_its_number_and_day_and_the_ordinary_series_goes_on(self):
        book = self.book(3)
        sequence_before = DocumentSequence.objects.filter(code="sales.invoice").first()
        paper = self.paper()
        paper.enter_back(" INV-D-2026-00002 ", self.accounts)
        paper = Invoice.objects.get(pk=paper.pk)
        self.assertEqual((paper.posted, paper.number, paper.invoice_date, paper.entered_back_from_id, paper.total()),
                         (True, "INV-D-2026-00002", MARCH_1, book.pk, Decimal("100.00")))
        self.assertIsNone(sequence_before)  # no ordinary number was drawn
        self.assertEqual(self.make_invoice().number, "INV-2026-00001")

    def test_accounts_enter_one_back_over_the_api(self):
        self.book(3)
        paper = self.paper()
        api = APIClient()
        api.force_authenticate(self.accounts)
        answer = api.post(f"/api/sales/invoices/{paper.pk}/enter_back/", {"number": "INV-D-2026-00003"}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual((answer.data["number"], answer.data["posted"]), ("INV-D-2026-00003", True))
        refused = api.post(f"/api/sales/invoices/{self.paper().pk}/enter_back/", {"number": "INV-D-2026-00003"},
                           format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("entered back already", str(refused.data))


class SpoiledLeafTests(DowntimeTestCase):
    def test_a_leaf_is_spoiled_once_with_why_and_when_in_its_own_book_and_year(self):
        first, second = self.book(3), self.book(2)
        with self.assertRaisesMessage(ValidationError, "for someone who enters the book back"):
            first.spoil("INV-D-2026-00001", User.objects.create_user("nobody"), MARCH_1, "Torn")
        with self.assertRaisesMessage(ValidationError, "Say how the leaf was spoiled"):
            first.spoil("INV-D-2026-00001", self.accounts, MARCH_1, "  ")
        with self.assertRaisesMessage(ValidationError, "Say the day"):
            first.spoil("INV-D-2026-00001", self.accounts, None, "Torn")
        with self.assertRaisesMessage(ValidationError, "is spoiled in that year"):
            first.spoil("INV-D-2026-00001", self.accounts, datetime.date(2027, 1, 2), "Torn")
        with self.assertRaisesMessage(ValidationError, "is in another book"):
            first.spoil("INV-D-2026-00004", self.accounts, MARCH_1, "Torn")
        self.paper().enter_back("INV-D-2026-00001", self.accounts)
        with self.assertRaisesMessage(ValidationError, "entered back already"):
            first.spoil("INV-D-2026-00001", self.accounts, MARCH_1, "Torn")
        leaf = first.spoil("INV-D-2026-00002", self.accounts, MARCH_1, "Torn  in the printer")
        self.assertEqual((leaf.number, leaf.reason), ("INV-D-2026-00002", "Torn in the printer"))
        with self.assertRaisesMessage(ValidationError, "was spoiled"):
            first.spoil("INV-D-2026-00002", self.accounts, MARCH_1, "Again")
        with self.assertRaisesMessage(ValidationError, "kept as it was"):
            leaf.save()
        with self.assertRaisesMessage(ValidationError, "is kept"):
            leaf.delete()
        self.assertEqual(second.spoiled.count(), 0)

    def test_gstr1_lists_the_downtime_series_with_a_spoiled_leaf_cancelled(self):
        book = self.book(3)
        self.paper().enter_back("INV-D-2026-00001", self.accounts)
        book.spoil("INV-D-2026-00002", self.accounts, MARCH_1, "Torn")
        self.paper().enter_back("INV-D-2026-00003", self.accounts)
        self.make_invoice()  # the ordinary series, its own row
        rows = _documents_issued(datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
        self.assertIn({"kind": "invoices", "from": "INV-D-2026-00001", "to": "INV-D-2026-00003", "total": 3,
                       "cancelled": 1}, rows)
        self.assertIn({"kind": "invoices", "from": "INV-2026-00001", "to": "INV-2026-00001", "total": 1,
                       "cancelled": 0}, rows)
        self.assertEqual(SpoiledLeaf.objects.count(), 1)
