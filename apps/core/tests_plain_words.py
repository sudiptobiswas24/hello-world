"""
DRF's own refusals said in words (inv6, gst6, hr6, hr1): what reached the clerk beside the box and in the toast was
"This field may not be null.", "The fields employee, on must make a unique set.", "leave policy with this code already
exists." and "Time has wrong format. Use one of these formats instead: hh:mm[:ss[.uuuuuu]]." Driven through the API as
the HR Admin who met them.
"""

import datetime

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.core.tests_roles import RolesTestCase
from apps.hr.attendance import AttendanceDay
from apps.hr.models import Employee, LeavePolicy


class DrfRefusalsInWordsTests(RolesTestCase):
    def setUp(self):
        super().setUp()
        party = Party.objects.create(code="P-501", name="Mahesh Jadhav")
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.EMPLOYEE)
        self.mahesh = Employee.objects.create(party=party, employee_number="501", hire_date=datetime.date(2020, 1, 1),
                                              working_days="123456")
        self.kiran = self.as_("HR Admin")

    def test_an_empty_box_and_a_time_left_as_text_are_said_in_words(self):
        answer = self.kiran.post("/api/hr/attendance/", {"employee": None, "on": "2026-12-22", "status": "present",
                                                         "time_in": ""}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertEqual(answer.json()["employee"], ["This cannot be left empty."])
        self.assertEqual(answer.json()["time_in"], ["Write a time as hours and minutes, like 09:30."])
        self.assertEqual(AttendanceDay.objects.count(), 0)

    def test_a_day_entered_twice_is_told_by_what_it_was_entered_for(self):
        AttendanceDay.objects.create(employee=self.mahesh, on=datetime.date(2026, 12, 22), status="present")
        answer = self.kiran.post("/api/hr/attendance/", {"employee": self.mahesh.pk, "on": "2026-12-22",
                                                         "status": "present"}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertEqual(answer.json()["non_field_errors"],
                         ["Already entered for 501 - Mahesh Jadhav, 22 Dec 2026: open that one to change it."])
        self.assertEqual(AttendanceDay.objects.count(), 1)

    def test_a_code_taken_is_said_as_a_sentence(self):
        LeavePolicy.objects.create(code="CL", name="Casual leave", leave_type="vacation", annual_days=12)
        answer = self.kiran.post("/api/hr/leave-policies/", {"code": "CL"}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertEqual(answer.json()["code"], ["Another leave policy already has this code."])
        self.assertEqual(answer.json()["name"], ["This cannot be left empty."])

    def test_a_sentence_of_the_codebases_own_is_left_as_it_is(self):
        from rest_framework.exceptions import ErrorDetail

        from apps.core.api import in_plain_words

        own = {"amount": [ErrorDetail("A revision back-dated is a rise: 100 is not above 16500.", code="invalid")]}
        self.assertEqual(in_plain_words(own, {}), own)
