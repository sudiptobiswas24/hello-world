"""
A leaf of a downtime book entered back and spoiled at the same moment (g117): both check that the other has not
happened, so without the company's numbering row held first both would pass, and the series would count one number
issued and cancelled. Held, the second waits for the first and is refused. PostgreSQL only; SQLite serialises
writers by accident and proves nothing.
"""

import datetime
import unittest

from django.db import connection
from django.test import tag

from apps.core.downtime import SpoiledLeaf
from apps.sales import tests_downtime
from apps.sales.models import Invoice

from .tests_races import RaceCase, fixture, race


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class DowntimeLeafRaceTests(RaceCase):
    def test_a_leaf_is_entered_back_or_spoiled_never_both(self):
        made = fixture(self, tests_downtime.DowntimeTestCase)
        book = made.book(3)
        paper = made.paper()
        outcomes = race((SpoiledLeaf, Invoice),
                        lambda: type(book).objects.get(pk=book.pk).spoil(
                            "INV-D-2026-00001", made.accounts, datetime.date(2026, 3, 1), "Torn"),
                        lambda: Invoice.objects.get(pk=paper.pk).enter_back("INV-D-2026-00001", made.accounts))
        self.once(outcomes)
        self.assertEqual(SpoiledLeaf.objects.filter(number="INV-D-2026-00001").count()
                         + Invoice.objects.filter(number="INV-D-2026-00001").count(), 1, outcomes)
