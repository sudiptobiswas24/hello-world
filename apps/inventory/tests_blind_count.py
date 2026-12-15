"""
A count sheet is blind to whoever counts until it posts (g108): shown what the books say, a counter writes it
down, and the difference a count exists to find is never found. Whoever may post the sheet (the Stores Manager)
reads the books on it as before; once posted, everyone who reads counts does.
"""

import datetime

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from rest_framework.test import APIClient

from .adjustments import StockCount
from .tests_adjustments import AdjustmentTestCase


class TheSheetIsBlindUntilItPosts(AdjustmentTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.stock("100", "5")
        self.count = StockCount.objects.create(count_date=datetime.date(2026, 3, 1), warehouse=self.warehouse,
                                               reason=self.recount)
        self.staff, self.manager = self.as_("Warehouse Staff"), self.as_("Stores Manager")

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def lines(self, client):
        response = client.get(f"/api/inventory/stock-counts/{self.count.pk}/")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["lines"]

    def test_the_counter_adds_a_count_and_is_not_told_the_books(self):
        added = self.staff.post(f"/api/inventory/stock-counts/{self.count.pk}/add/",
                                {"item": self.item.pk, "counted_quantity": "96"}, format="json")
        self.assertIn(added.status_code, (200, 201), added.content)
        self.assertNotIn("system_quantity", added.json())
        self.assertNotIn("variance", added.json())
        [line] = self.lines(self.staff)
        self.assertEqual((line["counted_quantity"], "system_quantity" in line, "variance" in line),
                         ("96.0000", False, False))

    def test_whoever_may_post_it_adds_a_count_and_is_told_the_books(self):
        added = self.manager.post(f"/api/inventory/stock-counts/{self.count.pk}/add/",
                                  {"item": self.item.pk, "counted_quantity": "96"}, format="json")
        self.assertIn(added.status_code, (200, 201), added.content)
        self.assertEqual((added.json()["system_quantity"], added.json()["variance"]), ("100.0000", "-4.0000"))

    def test_whoever_may_post_it_reads_the_books_and_the_difference(self):
        self.count.add(self.item, "96")
        [line] = self.lines(self.manager)
        self.assertEqual((line["system_quantity"], line["variance"]), ("100.0000", "-4.0000"))

    def test_posted_everyone_who_reads_counts_reads_them(self):
        self.count.add(self.item, "96")
        self.count.post()
        [line] = self.lines(self.staff)
        self.assertEqual((line["system_quantity"], line["variance"]), ("100.0000", "-4.0000"))
