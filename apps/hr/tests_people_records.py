"""
A person's papers and training with when each lapses, and the Factories Act's accident report (Form 18) and
register. Figures from /home/user/work/calc_w1-hr/records.py; the plant's day is 1 December 2026.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.web.checks import CHECKS

from .models import Employee
from .people_records import (Accident, AccidentStatus, DocumentKind, EmployeeDocument, TrainingKind, TrainingRecord,
                             accident_register, papers_due)
from .tests_people import PeopleTestCase

D = datetime.date
TODAY = D(2026, 12, 1)


def morning_count(key, day):
    return next(check for check in CHECKS if check.key == key).count(day)


class RecordsTestCase(PeopleTestCase):
    def setUp(self):
        super().setUp()
        today = mock.patch("django.utils.timezone.localdate", return_value=TODAY)
        today.start()
        self.addCleanup(today.stop)


class PapersTests(RecordsTestCase):
    def test_a_lapsing_paper_is_said_and_renewed_and_the_renewal_taken_off(self):
        with self.assertRaisesMessage(ValidationError, "lapses: say when"):
            EmployeeDocument.objects.create(employee=self.riley, kind=DocumentKind.MEDICAL_FITNESS,
                                            issued_on=D(2025, 12, 20))
        fitness = EmployeeDocument.objects.create(employee=self.riley, kind=DocumentKind.MEDICAL_FITNESS,
                                                  issued_on=D(2025, 12, 20), expires_on=D(2026, 12, 20),
                                                  issued_by="Certifying surgeon, Silvassa")
        licence = EmployeeDocument.objects.create(employee=self.riley, kind=DocumentKind.DRIVING_LICENCE,
                                                  number="DN09 2019 0001", issued_on=D(2019, 6, 30),
                                                  expires_on=D(2027, 6, 30))
        EmployeeDocument.objects.create(employee=self.riley, kind=DocumentKind.AADHAAR, issued_on=D(2015, 1, 1))
        self.assertEqual((fitness.status(), licence.status()), ("due", "valid"))
        self.assertEqual(papers_due(TODAY), [("document", fitness)])
        self.assertEqual(morning_count("papers_due", TODAY), 1)
        renewal = fitness.renew(D(2026, 11, 28), D(2027, 11, 28))
        fitness.refresh_from_db()
        self.assertEqual((fitness.status(), renewal.status(), fitness.renewed_by), ("renewed", "valid", renewal))
        self.assertEqual(papers_due(TODAY), [])
        with self.assertRaisesMessage(ValidationError, "renew that one"):
            fitness.renew(D(2026, 11, 29), D(2027, 11, 29))
        with self.assertRaisesMessage(ValidationError, "take that off first"):
            fitness.delete()
        # The renewal entered in error: taken off, the old one is back on the calendar.
        renewal.delete()
        fitness.refresh_from_db()
        self.assertEqual((fitness.renewed_by, fitness.status()), (None, "due"))

    def test_a_leavers_papers_are_not_followed_up(self):
        EmployeeDocument.objects.create(employee=self.other, kind=DocumentKind.MEDICAL_FITNESS,
                                        issued_on=D(2025, 11, 1), expires_on=D(2026, 11, 1))
        self.assertEqual(len(papers_due(TODAY)), 1)
        self.other.terminate(D(2026, 11, 30))
        self.assertEqual(papers_due(TODAY), [])


class TrainingTests(RecordsTestCase):
    def test_a_lapsing_course_is_said_until_it_is_attended_again(self):
        TrainingRecord.objects.create(employee=self.riley, kind=TrainingKind.INDUCTION, course="Induction",
                                      trained_on=D(2025, 1, 2), hours=Decimal("4"))
        forklift = TrainingRecord.objects.create(employee=self.riley, kind=TrainingKind.MACHINE,
                                                 course="Forklift operation", trained_on=D(2025, 12, 15),
                                                 hours=Decimal("8"), valid_until=D(2026, 12, 15))
        self.assertEqual(papers_due(TODAY), [("training", forklift)])
        TrainingRecord.objects.create(employee=self.riley, kind=TrainingKind.MACHINE, course="Forklift Operation",
                                      trained_on=D(2026, 11, 30), hours=Decimal("8"), valid_until=D(2027, 11, 30))
        self.assertEqual(papers_due(TODAY), [])

    def test_refused_before_they_joined_or_without_hours(self):
        with self.assertRaisesMessage(ValidationError, "was not employed"):
            TrainingRecord.objects.create(employee=self.riley, kind=TrainingKind.SAFETY, course="Fire drill",
                                          trained_on=D(2024, 6, 1), hours=Decimal("2"))
        with self.assertRaisesMessage(ValidationError, "how many hours"):
            TrainingRecord.objects.create(employee=self.riley, kind=TrainingKind.SAFETY, course="Fire drill",
                                          trained_on=D(2026, 6, 1), hours=Decimal("0"))


class AccidentTests(RecordsTestCase):
    def accident(self, **extra):
        values = dict(employee=self.riley, occurred_on=D(2026, 11, 10), occurred_time=datetime.time(10, 0),
                      place="Weaving, loom 14", cause="Hand caught in the shuttle guard", injury="Crushed finger",
                      stopped_work_on=D(2026, 11, 10), stopped_work_time=datetime.time(10, 5))
        values.update(extra)
        return Accident.objects.create(**values)

    def test_reported_returned_and_voided_and_the_register(self):
        with self.assertRaisesMessage(ValidationError, "Say who was hurt"):
            self.accident(employee=None)
        with self.assertRaisesMessage(ValidationError, "at or after the accident"):
            self.accident(stopped_work_time=datetime.time(9, 0))
        accident = self.accident()
        with self.assertRaisesMessage(ValidationError, "a draft: delete it instead"):
            accident.void("x")
        with self.assertRaisesMessage(ValidationError, "Inspector's office"):
            accident.report(D(2026, 11, 11))
        accident.report(D(2026, 11, 11), "Inspector of Factories, Silvassa")
        accident.refresh_from_db()
        self.assertEqual(timezone.localtime(accident.report_due_at).replace(tzinfo=None),
                         datetime.datetime(2026, 11, 10, 22, 0))
        accident.place = "Elsewhere"
        with self.assertRaisesMessage(ValidationError, "what was reported stands"):
            accident.save()
        with self.assertRaisesMessage(ValidationError, "void it instead"):
            Accident.objects.get(pk=accident.pk).delete()
        accident = Accident.objects.get(pk=accident.pk)
        accident.returned(D(2026, 11, 14))
        self.assertEqual(accident.days_lost(), 3)
        row = accident_register(D(2026, 11, 1), D(2026, 11, 30))[0]
        self.assertEqual((row["late"], row["days_lost"], row["status"]), (True, 3, AccidentStatus.REPORTED))
        Employee.objects.filter(pk=self.riley.pk).update(esi_number="3110045672")
        accident = Accident.objects.get(pk=accident.pk)
        form = accident.form_18()
        self.assertEqual((form["injured"], form["occurred_at"], form["stopped_work_at"], form["reported_to"]),
                         (str(self.riley), "10:00", "10:05", "Inspector of Factories, Silvassa"))
        # hr13: the employee's ESI number, which Form 18 asks for; read off the bank details, it was always blank.
        self.assertEqual(form["esi_number"], "3110045672")
        with self.assertRaisesMessage(ValidationError, "take it off first"):
            accident.void("Entered against the wrong person")
        accident.returned(None)
        with self.assertRaisesMessage(ValidationError, "Say why"):
            accident.void("")
        accident.void("Entered against the wrong person")
        row = accident_register(D(2026, 11, 1), D(2026, 11, 30))[0]
        self.assertEqual((row["status"], row["void_reason"]), (AccidentStatus.VOIDED, "Entered against the wrong person"))
        with self.assertRaisesMessage(ValidationError, "voided"):
            accident.returned(D(2026, 11, 14))

    def test_a_manager_drafts_hr_reports_and_others_are_refused(self):
        manager = self.as_(self.manager.user)
        made = manager.post("/api/hr/accidents/", {
            "employee": self.riley.pk, "occurred_on": "2026-11-10", "occurred_time": "10:00",
            "place": "Weaving, loom 14", "cause": "Hand caught in the shuttle guard"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        pk = made.json()["id"]
        self.assertEqual(manager.post(f"/api/hr/accidents/{pk}/report/", {"reported_to": "x"},
                                      format="json").status_code, 403)
        hr = self.as_(self.hr)
        reported = hr.post(f"/api/hr/accidents/{pk}/report/",
                           {"reported_on": "2026-11-10", "reported_to": "Inspector of Factories"}, format="json")
        self.assertEqual(reported.status_code, 200, reported.content)
        self.assertEqual(reported.json()["status"], "reported")
        self.assertEqual(hr.get(f"/api/hr/accidents/{pk}/form18/").json()["occurred_at"], "10:00")
        register = hr.get("/api/hr/accident-register/", {"start": "2026-11-01", "end": "2026-11-30"})
        self.assertEqual((register.status_code, register.json()[0]["late"]), (200, False))
        self.assertEqual(self.as_(self.riley.user).get("/api/hr/accidents/").status_code, 403)
        self.assertEqual(self.as_(self.books).get("/api/hr/accident-register/",
                                                  {"start": "2026-11-01", "end": "2026-11-30"}).status_code, 403)


class PapersOverTheApiTests(RecordsTestCase):
    def test_hr_enters_and_renews_and_self_service_is_refused(self):
        hr = self.as_(self.hr)
        made = hr.post("/api/hr/employee-documents/", {
            "employee": self.riley.pk, "kind": "medical_fitness", "issued_on": "2025-12-20",
            "expires_on": "2026-12-20"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["state"], "due")
        due = hr.get("/api/hr/employee-documents/due/")
        self.assertEqual([row["record"] for row in due.json()], [made.json()["id"]])
        renewed = hr.post(f"/api/hr/employee-documents/{made.json()['id']}/renew/",
                          {"issued_on": "2026-11-28", "expires_on": "2027-11-28"}, format="json")
        self.assertEqual(renewed.status_code, 201, renewed.content)
        self.assertEqual(hr.get("/api/hr/employee-documents/due/").json(), [])
        course = hr.post("/api/hr/training/", {"employee": self.riley.pk, "kind": "safety", "course": "Fire drill",
                                               "trained_on": "2026-11-02", "hours": "2.00"}, format="json")
        self.assertEqual(course.status_code, 201, course.content)
        self.assertEqual(self.as_(self.riley.user).get("/api/hr/employee-documents/").status_code, 403)
        self.assertEqual(self.as_(self.manager.user).post("/api/hr/training/", {}, format="json").status_code, 403)
