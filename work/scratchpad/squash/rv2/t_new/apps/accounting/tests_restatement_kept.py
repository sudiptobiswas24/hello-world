"""
O637, a restatement voided: its entry negated and its reversal taken back, the books read as if it had not been
made, and the day can be restated afresh. Its save guarded only how it was made; saved with no void it stood again
over its own negation, and the day read as restated already. Core's correction_stands refuses it.
"""
import datetime

from django.core.exceptions import ValidationError

from .models import JournalEntry
from .restatement import Restatement
from .tests_restatement import YEAR_END, RestatementTestCase


class AVoidedRestatementStaysVoidTests(RestatementTestCase):
    def test_its_void_is_not_undone_or_moved_and_the_day_is_restated_afresh(self):
        self.invoice()
        made = Restatement.make(YEAR_END)
        made.void(on_date=YEAR_END)
        kept = Restatement.objects.get(pk=made.pk)
        for field, value in (("voided_on", None), ("voided_on", datetime.date(2026, 3, 30)),
                             ("void_entry", None), ("void_entry", JournalEntry.objects.create(date=YEAR_END))):
            with self.subTest(field=field, value=value):
                standing = Restatement.objects.get(pk=made.pk)
                setattr(standing, field, value)
                with self.assertRaisesMessage(ValidationError, "a correction stands"):
                    standing.save()
        again = Restatement.objects.get(pk=made.pk)
        self.assertEqual((again.voided_on, again.void_entry_id, again.void_reversal_entry_id),
                         (kept.voided_on, kept.void_entry_id, kept.void_reversal_entry_id))
        fresh = Restatement.make(YEAR_END)
        self.assertNotEqual(fresh.pk, made.pk)
        self.assertIsNone(fresh.voided_on)
