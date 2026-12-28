"""
A count line reads the books as they stood when the place was looked at (O683). A scan made with no network keeps its
own time; uploaded after an issue, it was read against the books after the issue and posted the issue again as a
count difference. And a sheet refused to post whenever anything on it had moved since it was written, so a polymer
count could not post while production drew on it.

Worked by hand, every movement of item P in North: 40 received three hours ago; the sheet made two hours ago; a scan
an hour ago; 15 issued half an hour ago. The books stood at 40 when it was counted and stand at 25 now. Found 40, the
difference is none and 25 stays; found 38, it is 2 short and 23 is left. Refusals first.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from .adjustments import CLOCK_ALLOWANCE
from .models import MovementType, StockCount, StockMovement
from .tests_tracking import TrackingTestCase

HOUR = datetime.timedelta(hours=1)


class CountedAtItsMomentTests(TrackingTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("clerk")
        user.groups.add(Group.objects.get(name="Warehouse Staff"))
        self.clerk = APIClient()
        self.clerk.force_authenticate(user)
        # Whole seconds: a device sends its scan's moment in milliseconds, and the line keeps what it sent.
        self.now = timezone.now().replace(microsecond=0)
        self.move(Decimal("40"), self.now - 3 * HOUR)
        self.count = StockCount.objects.create(count_date=timezone.localdate(), warehouse=self.north,
                                               reason=self.reason)
        StockCount.objects.filter(pk=self.count.pk).update(created_at=self.now - 2 * HOUR)
        self.count.refresh_from_db()
        self.scanned = self.now - HOUR

    def move(self, quantity, at):
        return StockMovement.objects.create(
            item=self.plain, warehouse=self.north, uom=self.each, quantity=quantity, unit_cost=Decimal("5"),
            movement_type=MovementType.RECEIPT if quantity > 0 else MovementType.ISSUE, occurred_at=at)

    def scan(self, quantity, at):
        """A scan as the count screen sends it, made `at` and uploaded now, the clerk's."""
        response = self.clerk.post(f"/api/inventory/stock-counts/{self.count.pk}/scan/",
                                   {"code": "P", "quantity": quantity, "at": int(at.timestamp() * 1000)},
                                   format="json")
        if response.status_code != 200:
            raise ValidationError(response.json())
        return self.count.lines.get(pk=response.json()["line"]["id"])

    def test_a_scan_timed_after_now_or_before_the_sheet_is_the_devices_clock(self):
        with self.assertRaisesMessage(ValidationError, "the device's clock is ahead"):
            self.scan("40", self.now + CLOCK_ALLOWANCE + HOUR)
        with self.assertRaisesMessage(ValidationError, "the device's clock is behind"):
            self.scan("40", self.count.created_at - CLOCK_ALLOWANCE - datetime.timedelta(minutes=1))
        self.assertFalse(self.count.lines.exists())

    def test_a_second_scan_of_a_place_something_moved_in_between_is_refused(self):
        self.scan("20", self.scanned)
        self.move(Decimal("-15"), self.now - HOUR / 4 * 3)
        with self.assertRaisesMessage(ValidationError, "moved between two scans of it"):
            self.scan("5", self.now - HOUR / 2)
        self.assertEqual(self.count.lines.get().counted_quantity, Decimal("20"))

    def test_stock_recorded_since_as_moving_before_the_count_makes_it_recounted(self):
        self.scan("40", self.scanned)
        # Posted after the line was written, dated before the shelf was looked at: the books it was read against
        # are no longer the books.
        self.move(Decimal("-10"), self.now - HOUR * 3 / 2)
        with self.assertRaisesMessage(ValidationError, "recount those lines"):
            self.count.post()

    def test_an_issue_between_the_scan_and_its_upload_is_not_counted_again(self):
        self.move(Decimal("-15"), self.now - HOUR / 2)
        line = self.scan("40", self.scanned)
        self.assertEqual((line.system_quantity, line.variance(), line.counted_at), (40, 0, self.scanned))
        self.assertIsNone(self.count.post())
        self.assertEqual(self.plain.on_hand_at(self.north), 25)

    def test_what_was_found_short_then_is_short_now(self):
        self.move(Decimal("-15"), self.now - HOUR / 2)
        self.scan("38", self.scanned)
        adjustment = self.count.post()
        self.assertEqual(adjustment.lines.get().quantity, Decimal("-2"))
        self.assertEqual(self.plain.on_hand_at(self.north), 23)

    def test_a_count_posts_while_stock_goes_on_moving_after_it(self):
        line = self.count.add(self.plain, "40")
        self.move(Decimal("-15"), line.counted_at + datetime.timedelta(seconds=1))
        self.assertIsNone(self.count.post())
        self.assertEqual(self.plain.on_hand_at(self.north), 25)

    def test_two_scans_of_a_place_nothing_moved_in_between_add_up(self):
        self.scan("20", self.scanned)
        self.scan("20", self.now - HOUR / 2)
        self.assertEqual(self.count.lines.get().counted_quantity, Decimal("40"))


    def test_a_time_that_is_none_is_refused_beside_it(self):
        response = self.clerk.post(f"/api/inventory/stock-counts/{self.count.pk}/scan/",
                                   {"code": "P", "quantity": "1", "at": "soon"}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("milliseconds since 1970", response.json()["at"][0])

    def test_a_device_a_hair_behind_the_sheet_reads_as_the_sheet_made(self):
        line = self.scan("40", self.count.created_at - datetime.timedelta(seconds=2))
        self.assertEqual((line.counted_at, line.system_quantity), (self.count.created_at, 40))
