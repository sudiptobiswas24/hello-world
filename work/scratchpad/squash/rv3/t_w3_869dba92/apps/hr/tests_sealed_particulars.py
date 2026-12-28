"""
A person's particulars are sealed in the database (O686): PAN, bank account number, date of birth, UAN, ESI
number, and the account numbers a salary file wrote. A copy of the database, a backup included, holds none of
them in plain; the model, the API and the screens read them as they were typed. The change log keeps only that
one changed. The review panel's security seat: payroll for 150-400 people is the prize.
"""

import base64
import datetime

from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase, tag

from apps.core.history import RecordEvent
from apps.core.sealed import FERNET_MARK, SealedValueLookup, Unreadable

from .models import Employee
from .pay_details import EmployeePayDetails
from .tests import make_employee_party

OLD_KEY = base64.urlsafe_b64encode(b"o" * 32).decode()
NEW_KEY = base64.urlsafe_b64encode(b"n" * 32).decode()


def column(model, field, pk):
    """What the database itself holds: the raw column, not read through the model."""
    meta = model._meta
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT "{meta.get_field(field).column}" FROM "{meta.db_table}" WHERE id = %s', [pk])
        return cursor.fetchone()[0]


class APersonsParticularsAreSealedTests(TestCase):
    def setUp(self):
        self.employee = Employee.objects.create(party=make_employee_party("E-1", "Asha Patil"), employee_number="E-1",
                                                hire_date=datetime.date(2020, 1, 1), uan="100200300400",
                                                esi_number="3100123456")
        self.details = EmployeePayDetails.objects.create(
            employee=self.employee, account_holder="Asha Patil", account_number="30012345678", ifsc="SBIN0000300",
            pan="ABCPP1234K", date_of_birth=datetime.date(1990, 5, 1))

    def test_the_database_holds_them_sealed_and_the_model_reads_them_plain(self):
        for model, pk, field, plain in (
                (EmployeePayDetails, self.details.pk, "account_number", "30012345678"),
                (EmployeePayDetails, self.details.pk, "pan", "ABCPP1234K"),
                (EmployeePayDetails, self.details.pk, "date_of_birth", datetime.date(1990, 5, 1)),
                (Employee, self.employee.pk, "uan", "100200300400"),
                (Employee, self.employee.pk, "esi_number", "3100123456")):
            with self.subTest(field=field):
                raw = column(model, field, pk)
                self.assertTrue(raw.startswith(FERNET_MARK), raw)
                self.assertNotIn(str(plain), raw)
                self.assertEqual(getattr(model.objects.get(pk=pk), field), plain)
        # The IFSC is a branch's public code: kept plain.
        self.assertEqual(column(EmployeePayDetails, "ifsc", self.details.pk), "SBIN0000300")

    def test_asked_whether_it_is_on_file_and_never_for_a_value(self):
        self.assertEqual(EmployeePayDetails.objects.exclude(pan="").count(), 1)
        self.assertEqual(EmployeePayDetails.objects.filter(date_of_birth__isnull=False).count(), 1)
        with self.assertRaises(SealedValueLookup):
            list(EmployeePayDetails.objects.filter(pan="ABCPP1234K"))

    def test_the_change_log_keeps_only_that_it_changed(self):
        self.details.pan = "ABCPP9999Z"
        self.details.save()
        kind = ContentType.objects.get_for_model(EmployeePayDetails)
        event = RecordEvent.objects.filter(content_type=kind, object_id=self.details.pk, kind="updated").first()
        self.assertEqual(event.changes["pan"], {"changed": True})
        made = RecordEvent.objects.filter(content_type=kind, object_id=self.details.pk, kind="created").first()
        self.assertNotIn("ABCPP1234K", str(made.changes))
        self.assertNotIn("30012345678", str(made.changes))

    def test_a_new_key_seals_them_again_and_without_their_key_nothing_reads_them(self):
        from django.conf import settings

        running = list(settings.FIELD_KEYS)  # what setUp's rows were sealed under
        with self.settings(FIELD_KEYS=[OLD_KEY]):
            person = Employee.objects.create(party=make_employee_party("E-2", "Bharat More"), employee_number="E-2",
                                             hire_date=datetime.date(2021, 1, 1))
            details = EmployeePayDetails.objects.create(employee=person, pan="ABCPM5555K")
            before = column(EmployeePayDetails, "pan", details.pk)
        with self.settings(FIELD_KEYS=[NEW_KEY, OLD_KEY, *running]):
            call_command("rotate_field_keys", verbosity=0, stdout=open("/dev/null", "w"))
            after = column(EmployeePayDetails, "pan", details.pk)
        self.assertNotEqual(before, after)
        with self.settings(FIELD_KEYS=[NEW_KEY]):
            self.assertEqual(EmployeePayDetails.objects.get(pk=details.pk).pan, "ABCPM5555K")
            self.assertEqual(EmployeePayDetails.objects.get(pk=self.details.pk).pan, "ABCPP1234K")
        with self.settings(FIELD_KEYS=[OLD_KEY]), self.assertRaises(Unreadable):
            EmployeePayDetails.objects.get(pk=details.pk)


# Slow: it unwinds every later migration and replays them.
@tag("migration")
class WhatIsThereIsSealedTests(TransactionTestCase):
    before = [("hr", "0044_alter_statutoryfigure_kind_pfmonthcharge")]
    after = [("hr", "0045_seal_a_persons_particulars")]

    def test_plain_rows_are_sealed_their_log_scrubbed_and_opened_again_going_back(self):
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        now = executor.loader.project_state(executor.loader.graph.leaf_nodes()).apps
        old = executor.loader.project_state(self.before).apps
        party = now.get_model("core", "Party").objects.create(code="E", name="E")
        person = old.get_model("hr", "Employee").objects.create(
            party_id=party.pk, employee_number="E", hire_date=datetime.date(2020, 1, 1), uan="100200300400")
        details = old.get_model("hr", "EmployeePayDetails").objects.create(
            employee=person, account_holder="E", account_number="30012345678", ifsc="SBIN0000300", pan="ABCPP1234K",
            date_of_birth=datetime.date(1990, 5, 1))
        kind = now.get_model("contenttypes", "ContentType").objects.get_or_create(app_label="hr",
                                                                                 model="employeepaydetails")[0]
        logged = now.get_model("core", "RecordEvent").objects.create(
            content_type_id=kind.pk, object_id=details.pk, kind="updated",
            changes={"pan": {"from": "ABCPP0000A", "to": "ABCPP1234K"}, "ifsc": {"from": "", "to": "SBIN0000300"}})

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        self.assertTrue(column(EmployeePayDetails, "pan", details.pk).startswith(FERNET_MARK))
        self.assertTrue(column(EmployeePayDetails, "date_of_birth", details.pk).startswith(FERNET_MARK))
        self.assertTrue(column(Employee, "uan", person.pk).startswith(FERNET_MARK))
        sealed = executor.loader.project_state(self.after).apps.get_model("hr", "EmployeePayDetails")
        row = sealed.objects.get(pk=details.pk)
        self.assertEqual((row.pan, row.account_number, row.date_of_birth),
                         ("ABCPP1234K", "30012345678", datetime.date(1990, 5, 1)))
        scrubbed = RecordEvent.objects.get(pk=logged.pk).changes
        self.assertEqual(scrubbed, {"pan": {"changed": True}, "ifsc": {"from": "", "to": "SBIN0000300"}})

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        self.assertEqual(column(EmployeePayDetails, "pan", details.pk), "ABCPP1234K")
        self.assertEqual(str(column(EmployeePayDetails, "date_of_birth", details.pk)), "1990-05-01")
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
