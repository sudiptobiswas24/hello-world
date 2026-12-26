"""
Setting one field on many rows of a list (apps/web/bulk.py): only what the list's allow-list names, each row as one
edit of it, under the same permission and refusals, the refused listed in words, one history line a changed row.
The scenarios are B1 to B9 in calc_w2-plat/part2/scenarios.py.
"""

import datetime

from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.history import EventKind, RecordEvent
from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.core.settable import SETTABLE, fields_of, model_of
from apps.core.endpoints import served
from apps.sales.models import Invoice
from apps.sales.tests_base import SalesTestCase

BULK = "/api/web/bulk/"
INVOICES = "/api/sales/invoices/"


class BulkTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.rep2 = Party.objects.create(code="E-2", name="Imran")
        PartyRoleAssignment.objects.create(party=self.rep2, role=PartyRole.EMPLOYEE)
        on = datetime.date(2026, 3, 2)
        self.draft_a = self.make_order().create_invoice(self.ar, invoice_date=on)
        self.draft_b = self.make_order().create_invoice(self.ar, invoice_date=on)
        self.posted = self.bill(self.make_order(), on=on)

    def login(self, role):
        user = User.objects.create_user(role.lower().replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def lines_for(self, invoice):
        kind = ContentType.objects.get_for_model(Invoice)
        return list(RecordEvent.objects.filter(content_type=kind, object_id=invoice.pk, kind=EventKind.UPDATED,
                                               changes__has_key="sales_rep").values_list("through", flat=True))


class TheAllowListTests(BulkTestCase):
    def test_every_list_named_serves_its_model_and_takes_each_field(self):
        from django.urls import resolve

        for endpoint, (label, names) in SETTABLE.items():
            with self.subTest(endpoint=endpoint):
                self.assertEqual(served()[0].get(endpoint), label)
                serializer = resolve(endpoint).func.cls.serializer_class()
                for name in names:
                    field = serializer.fields.get(name)
                    self.assertIsNotNone(field, name)
                    self.assertFalse(field.read_only, name)
                self.assertEqual(model_of(endpoint)._meta.label_lower, label)

    def test_a_list_says_what_it_offers_and_only_to_whoever_may_change_its_records(self):
        manager = self.login("AR Manager")
        offered = manager.get(BULK, {"endpoint": INVOICES}).data["fields"]
        self.assertEqual([field["key"] for field in offered], list(fields_of(INVOICES)))
        rep = offered[0]
        self.assertEqual((rep["kind"], rep["ref"]["endpoint"], rep["ref"]["query"]),
                         ("ref", "/api/core/parties/", {"role_assignments__role": "employee"}))
        self.assertEqual(self.login("Auditor").get(BULK, {"endpoint": INVOICES}).data, {"fields": []})
        self.assertEqual(manager.get(BULK, {"endpoint": "/api/core/countries/"}).data, {"fields": []})


class RefusedWholeTests(BulkTestCase):
    def test_b1_a_field_the_list_does_not_name(self):
        answer = self.login("AR Manager").post(BULK, {"endpoint": INVOICES, "ids": [self.draft_a.pk],
                                                      "field": "invoice_date", "value": "2026-03-05"}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.data["field"], ["'invoice_date' is not set on many rows from this list; it sets "
                                                "sales_rep, reference."])
        self.draft_a.refresh_from_db()
        self.assertEqual(self.draft_a.invoice_date, datetime.date(2026, 3, 2))

    def test_b2_no_rows_and_too_many(self):
        client = self.login("AR Manager")
        for ids, words in (([], "Choose the rows: a list of their ids."),
                           (["7"], "Choose the rows: a list of their ids."),
                           # O865: a request takes 25 rows; the screen sends a longer choice in turns.
                           (list(range(1, 27)), "26 rows in one request is more than one takes (25); send them 25 at a "
                                                "time, so each answer says which were changed.")):
            with self.subTest(ids=ids[:2]):
                answer = client.post(BULK, {"endpoint": INVOICES, "ids": ids, "field": "reference", "value": "X"},
                                     format="json")
                self.assertEqual((answer.status_code, answer.data["ids"]), (400, [words]))

    def test_b3_a_list_that_names_nothing(self):
        answer = self.login("AR Manager").post(BULK, {"endpoint": "/api/core/countries/", "ids": [1],
                                                      "field": "name", "value": "X"}, format="json")
        self.assertEqual(answer.data["endpoint"], ["Nothing on this list is set on many rows at once."])


class RowByRowTests(BulkTestCase):
    def test_b7_b8_drafts_changed_the_posted_refused_in_its_own_words_one_line_each(self):
        answer = self.login("AR Manager").post(BULK, {
            "endpoint": INVOICES, "ids": [self.posted.pk, self.draft_b.pk, self.draft_a.pk],
            "field": "sales_rep", "value": self.rep2.pk}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(answer.data["changed"], sorted([self.draft_a.pk, self.draft_b.pk]))
        self.assertEqual(answer.data["refused"], [{
            "id": self.posted.pk, "words": ["This invoice is posted and immutable. Issue a credit note instead."]}])
        for invoice in (self.draft_a, self.draft_b):
            invoice.refresh_from_db()
            self.assertEqual(invoice.sales_rep_id, self.rep2.pk)
            self.assertEqual(self.lines_for(invoice), ["api: bulk"])
        self.posted.refresh_from_db()
        self.assertIsNone(self.posted.sales_rep_id)
        self.assertEqual(self.lines_for(self.posted), [])

    def test_b9_the_reverse_sets_it_back_with_a_line_more_each(self):
        client = self.login("AR Manager")
        ids = [self.draft_a.pk, self.draft_b.pk]
        client.post(BULK, {"endpoint": INVOICES, "ids": ids, "field": "sales_rep", "value": self.rep2.pk}, format="json")
        back = client.post(BULK, {"endpoint": INVOICES, "ids": ids, "field": "sales_rep", "value": None}, format="json")
        self.assertEqual((back.data["changed"], back.data["refused"]), (ids, []))
        for invoice in (self.draft_a, self.draft_b):
            invoice.refresh_from_db()
            self.assertIsNone(invoice.sales_rep_id)
            self.assertEqual(self.lines_for(invoice), ["api: bulk", "api: bulk"])

    def test_b4_a_person_who_may_not_change_invoices_changes_none(self):
        answer = self.login("Auditor").post(BULK, {"endpoint": INVOICES, "ids": [self.draft_a.pk],
                                                   "field": "reference", "value": "PO-9"}, format="json")
        self.assertEqual(answer.data["changed"], [])
        self.assertEqual(len(answer.data["refused"]), 1)
        self.draft_a.refresh_from_db()
        self.assertEqual(self.draft_a.reference, "")

    def test_b5_a_row_the_person_may_not_read_is_not_found(self):
        # A Sales Rep changes their own customers' invoices; another rep's is not theirs to find.
        answer = self.login("Sales Rep").post(BULK, {"endpoint": INVOICES, "ids": [self.draft_a.pk],
                                                     "field": "reference", "value": "PO-9"}, format="json")
        self.assertEqual(answer.data["refused"], [{"id": self.draft_a.pk, "words": ["Not found, or not one you may change."]}])

    def test_b6_a_value_the_serializer_refuses_is_refused_on_each_row(self):
        answer = self.login("AR Manager").post(BULK, {"endpoint": INVOICES, "ids": [self.draft_a.pk, self.draft_b.pk],
                                                      "field": "sales_rep", "value": 999999}, format="json")
        self.assertEqual(answer.data["changed"], [])
        self.assertEqual([row["id"] for row in answer.data["refused"]], [self.draft_a.pk, self.draft_b.pk])
        self.assertTrue(all(row["words"][0].startswith("sales_rep: ") for row in answer.data["refused"]),
                        answer.data["refused"])
