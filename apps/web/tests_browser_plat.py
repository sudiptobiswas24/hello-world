"""
What every record screen does, driven as the people who use them: a new form sends no time for a time left alone,
and a figure it started with and was cleared is refused, not put back; a deleted record is not read again on the way
back to its list.
"""

import datetime
import re

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.hr.attendance import AttendanceDay
from apps.hr.models import Employee
from apps.purchasing.imports import BillOfEntry

from .tests_browser import BrowserTestCase


class RecordScreenInTheBrowserTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        party = Party.objects.create(code="P-W1", name="Rohit Bhosale")
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.EMPLOYEE)
        self.worker = Employee.objects.create(party=party, employee_number="W1", hire_date=datetime.date(2020, 1, 1),
                                              working_days="123456", paid_by_attendance=True)

    def test_a_day_with_no_times_is_entered_from_the_form(self):
        # hr1: an untouched In and Out went as "", which DRF reads as a time written wrongly, so an absent day (which
        # may carry no time) could never be entered from the form.
        page = self.sign_in(self.person("HR Admin"), "/app/payroll/attendance/new")
        page.get_by_role("combobox", name="Who").fill("W1")
        page.get_by_role("option", name=re.compile("Rohit Bhosale")).click()
        page.get_by_label("Day").fill("2026-10-05")
        page.get_by_label("Came in").select_option(label="Absent")
        page.get_by_label("Note").fill("Out at a customer all day")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/payroll/attendance/\d+$"))
        expect(page.locator("main")).to_contain_text("Out at a customer all day")
        day = AttendanceDay.objects.get()
        self.assertEqual((day.on, day.status, day.time_in, day.time_out),
                         (datetime.date(2026, 10, 5), "absent", None, None))
        self.assertEqual(self.problems, [])

    def test_a_refusal_names_the_box_as_the_form_does_in_words(self):
        # acct4, inv6, hr6: the toast began with the server's key ("Employee:", "Indent date:") where the form says
        # "Who" and "Date", and went on in DRF's English ("This field may not be null.").
        page = self.sign_in(self.person("HR Admin"), "/app/payroll/attendance/new")
        page.get_by_label("Day").fill("2026-10-05")
        page.get_by_role("button", name="Create", exact=True).click()
        expect(page.locator("main")).to_contain_text("This cannot be left empty.")
        expect(page.locator(".toast-bad")).to_contain_text("Who: This cannot be left empty.")
        self.assertEqual(AttendanceDay.objects.count(), 0)

    def test_a_figure_the_new_form_started_with_and_was_cleared_is_refused_not_put_back(self):
        # review of inv6: a new record left out every empty box, so a bill of entry's surcharge cleared for an exempt
        # consignment was not sent and saved at the model's 10% without a word. A box that started with a figure and
        # was cleared is sent empty, and refused beside the box, so the clerk types the 0 meant.
        page = self.sign_in(self.person("AP Manager"), "/app/purchasing/bills-of-entry/new")
        surcharge = page.get_by_label("Social welfare surcharge % of duty")
        expect(surcharge).to_have_value("10")
        surcharge.fill("")
        page.get_by_role("button", name="Create", exact=True).click()
        said = page.locator(".field", has=surcharge).locator(".field-error")
        expect(said).to_have_text("This cannot be left empty.")
        duty = page.locator(".field", has=page.get_by_label("Basic customs duty %"))
        expect(duty.locator(".field-error")).to_have_count(0)
        self.assertTrue(page.url.endswith("/purchasing/bills-of-entry/new"), page.url)
        self.assertEqual(BillOfEntry.objects.count(), 0)

    def test_a_deleted_record_is_not_read_again_on_the_way_back(self):
        # inv13, gst9: every delete read the record again, and each of its panels, before going back to the list:
        # 404s in the console on every delete.
        day = AttendanceDay.objects.create(employee=self.worker, on=datetime.date(2026, 10, 5), status="absent")
        page = self.sign_in(self.person("HR Admin"), f"/app/payroll/attendance/{day.pk}")
        expect(page.get_by_role("button", name="Delete")).to_be_visible()
        with self.answering(page, ""):
            page.get_by_role("button", name="Delete").click()
            page.wait_for_url(re.compile(r"/payroll/attendance$"))
        expect(page.locator(".toast-ok")).to_contain_text("Deleted")
        self.assertEqual(AttendanceDay.objects.count(), 0)
        self.assertEqual(self.problems, [])

    def test_the_palette_offers_one_new_record_of_a_list_in_words(self):
        # hr9 review: 'New call and visit', 'New login and role', 'New TDS by customers'. A screen whose label does
        # not make one record says what one is.
        page = self.sign_in(self.person("Sales Rep"))
        expect(page.get_by_role("heading", name="Good", exact=False)).to_be_visible()
        page.keyboard.press("Control+k")
        page.keyboard.type("new call")
        expect(page.get_by_text("New call or visit")).to_be_visible()
        expect(page.get_by_text("New call and visit")).to_have_count(0)
        page.keyboard.press("Enter")
        page.wait_for_url(re.compile(r"/sales/activities/new$"))
        self.assertEqual(self.problems, [])

