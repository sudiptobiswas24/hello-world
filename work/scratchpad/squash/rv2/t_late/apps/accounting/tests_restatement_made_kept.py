"""
O639, a restatement as it was made: its day, its gain and loss accounts and the entry it posted are what the books
took. Its save guarded only how it was made: saved after, it named another gain account than the one its entry
credited, or another entry than its own, and its void then negated that one. Core's kept_as_made keeps each, and
still lets its void through.
"""
from django.core.exceptions import ValidationError

from .models import JournalEntry
from .restatement import Restatement
from .tests_restatement import YEAR_END, RestatementTestCase


class ARestatementIsKeptAsMadeTests(RestatementTestCase):
    def test_what_it_restated_and_posted_stands_and_it_is_still_voided(self):
        self.invoice()
        made = Restatement.make(YEAR_END)
        self.assertIsNotNone(made.journal_entry_id)
        another = JournalEntry.objects.create(date=YEAR_END)
        for field, value, words in (("gain_account", made.loss_account, "gain account"),
                                    ("journal_entry", another, "journal entry")):
            for update_fields in (None, [field, "updated_at"]):
                with self.subTest(field=field, update_fields=update_fields):
                    standing = Restatement.objects.get(pk=made.pk)
                    setattr(standing, field, value)
                    with self.assertRaisesMessage(ValidationError, f"is kept as it was made, and this would change "
                                                                   f"its {words}"):
                        standing.save(update_fields=update_fields)
        kept = Restatement.objects.get(pk=made.pk)
        self.assertEqual((kept.gain_account_id, kept.journal_entry_id), (made.gain_account_id, made.journal_entry_id))
        with self.assertRaisesMessage(ValidationError, "is posted; void it instead"):
            kept.delete()
        with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted"):
            Restatement.objects.filter(pk=made.pk).delete()
        kept.void(on_date=YEAR_END)
        self.assertEqual(Restatement.objects.get(pk=made.pk).voided_on, YEAR_END)
