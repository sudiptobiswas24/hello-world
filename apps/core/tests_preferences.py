"""
A person's own language, kept on the server (apps/core/preferences.py): read with /api/core/me/, set there with
PATCH by the person for themselves alone. Scenario table: calc_w2-plat/part2/scenarios.py (I1-I6).
"""

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .history import RecordEvent
from .preferences import Preference, language_of

ME = "/api/core/me/"


class LanguageTests(TestCase):
    def setUp(self):
        self.asha, self.ravi = User.objects.create_user("asha"), User.objects.create_user("ravi")
        self.client = APIClient()
        self.client.force_authenticate(self.asha)

    # Refusals first.
    def test_a_language_the_application_does_not_speak_is_refused_in_words(self):
        answer = self.client.patch(ME, {"language": "fr"}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["language"], ["Choose one of: en (English), hi (हिन्दी (Hindi))."])
        self.assertFalse(Preference.objects.exists())

    def test_nothing_but_the_language_is_set_here_and_what_else_is_sent_is_named(self):
        answer = self.client.patch(ME, {"language": "hi", "is_superuser": True}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json(), {"is_superuser": ["Only your language is set here."]})
        self.assertEqual(self.client.patch(ME, {}, format="json").status_code, 400)
        self.asha.refresh_from_db()
        self.assertFalse(self.asha.is_superuser)
        self.assertFalse(Preference.objects.exists())

    def test_nobody_signed_in_sets_nothing(self):
        self.assertIn(APIClient().patch(ME, {"language": "hi"}, format="json").status_code, (401, 403))

    def test_english_until_chosen_then_hindi_for_that_person_alone_and_back(self):
        self.assertEqual(self.client.get(ME).json()["language"], "en")
        answer = self.client.patch(ME, {"language": "hi"}, format="json")
        self.assertEqual((answer.status_code, answer.json()), (200, {"language": "hi"}))
        self.assertEqual(self.client.get(ME).json()["language"], "hi")
        theirs = APIClient()
        theirs.force_authenticate(self.ravi)
        self.assertEqual(theirs.get(ME).json()["language"], "en")
        # The reverse: English again, the same one row changed, each change in its history.
        self.assertEqual(self.client.patch(ME, {"language": "en"}, format="json").json(), {"language": "en"})
        self.assertEqual(language_of(self.asha), "en")
        self.assertEqual(Preference.objects.count(), 1)
        kept = Preference.objects.get()
        self.assertEqual(RecordEvent.objects.filter(object_id=kept.pk, content_type__model="preference").count(), 2)
