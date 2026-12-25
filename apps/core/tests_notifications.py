"""
The notification centre (apps/core/notifications.py): notify() a login, a role or several; each person reads,
counts, marks read and unread and puts away only their own. Scenario table: calc_w2-plat/scenarios_345.py.
"""

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from .notifications import Notification, notify, withdraw

NOTICES = "/api/core/notifications/"


class NotifyTests(TestCase):
    def setUp(self):
        self.role = Group.objects.create(name="AR Manager")
        self.asha, self.ravi = User.objects.create_user("asha"), User.objects.create_user("ravi")
        self.gone = User.objects.create_user("gone", is_active=False)
        for user in (self.asha, self.ravi, self.gone):
            user.groups.add(self.role)

    # Refusals first.
    def test_what_is_refused(self):
        with self.assertRaises(ValidationError) as refused:
            notify(self.asha, "Look here", "https://elsewhere.example/steal")
        self.assertIn("A place in the application", str(refused.exception))
        with self.assertRaises(ValidationError):
            notify(self.asha, "Look here", "//elsewhere.example/")
        with self.assertRaises(ValidationError):
            notify(self.asha, "   ")
        with self.assertRaises(TypeError):
            notify(42, "Who?")
        self.assertEqual(notify("No such role", "Nobody hears this"), [])
        self.assertFalse(Notification.objects.exists())

    def test_a_role_is_told_person_by_person_and_a_switched_off_login_is_not(self):
        told = notify("AR Manager", "Invoices overdue: 4", "/sales/invoices?overdue=true")
        self.assertEqual(sorted(notice.user.username for notice in told), ["asha", "ravi"])
        notify([self.role, self.asha], "Once each", "")
        self.assertEqual(Notification.objects.filter(user=self.asha).count(), 2)
        self.assertEqual(Notification.objects.filter(user=self.gone).count(), 0)

    def test_an_unread_one_under_a_key_is_brought_up_to_date_and_a_read_one_is_not(self):
        first = notify(self.asha, "Invoices overdue: 4", "/sales/invoices", key="check:overdue")[0]
        again = notify(self.asha, "Invoices overdue: 5", "/sales/invoices", key="check:overdue")[0]
        self.assertEqual((again.pk, Notification.objects.get().text), (first.pk, "Invoices overdue: 5"))
        Notification.objects.update(read_at=first.created_at)
        fresh = notify(self.asha, "Invoices overdue: 6", "/sales/invoices", key="check:overdue")[0]
        self.assertNotEqual(fresh.pk, first.pk)
        self.assertEqual(Notification.objects.count(), 2)
        self.assertEqual(withdraw(self.asha, ["check:overdue"]), 1)
        self.assertEqual(list(Notification.objects.values_list("text", flat=True)), ["Invoices overdue: 5"])


class NotificationApiTests(TestCase):
    def setUp(self):
        self.asha, self.ravi = User.objects.create_user("asha"), User.objects.create_user("ravi")
        self.web = APIClient()
        self.web.force_authenticate(self.asha)
        self.mine = notify(self.asha, "Invoices overdue: 4", "/sales/invoices")[0]
        self.older = notify(self.asha, "Licences to renew: 1", "/settings/licences")[0]
        self.theirs = notify(self.ravi, "Not for Asha", "")[0]

    def unread(self, web=None):
        return (web or self.web).get(f"{NOTICES}unread/").json()["count"]

    def test_what_is_refused(self):
        self.assertEqual(APIClient().get(NOTICES).status_code, 403)
        self.assertEqual(APIClient().get(f"{NOTICES}unread/").status_code, 403)
        for answer in (self.web.post(f"{NOTICES}{self.theirs.pk}/read/"), self.web.delete(f"{NOTICES}{self.theirs.pk}/"),
                       self.web.get(f"{NOTICES}{self.theirs.pk}/")):
            self.assertEqual(answer.status_code, 404, answer.content)
        self.assertEqual(self.web.post(NOTICES, {"text": "made up"}).status_code, 405)
        self.assertEqual(self.web.patch(f"{NOTICES}{self.mine.pk}/", {"text": "changed"}).status_code, 405)
        self.assertIsNone(Notification.objects.get(pk=self.theirs.pk).read_at)

    def test_read_unread_read_all_and_put_away(self):
        listed = self.web.get(NOTICES).json()
        self.assertEqual([row["text"] for row in listed], ["Licences to renew: 1", "Invoices overdue: 4"])
        self.assertEqual(self.unread(), 2)
        read = self.web.post(f"{NOTICES}{self.mine.pk}/read/")
        self.assertEqual((read.status_code, read.json()["read"]), (200, True))
        self.assertEqual(self.unread(), 1)
        self.assertEqual([row["text"] for row in self.web.get(NOTICES, {"unread": "true"}).json()], ["Licences to renew: 1"])
        self.assertEqual(len(self.web.get(NOTICES, {"unread": "false"}).json()), 2)
        again = self.web.delete(f"{NOTICES}{self.mine.pk}/read/")
        self.assertEqual((again.status_code, again.json()["read"]), (200, False))
        self.assertEqual(self.unread(), 2)
        self.assertEqual(self.web.post(f"{NOTICES}read-all/").json(), {"marked": 2})
        self.assertEqual(self.unread(), 0)
        ravi = APIClient()
        ravi.force_authenticate(self.ravi)
        self.assertEqual(self.unread(ravi), 1)
        self.assertEqual(self.web.delete(f"{NOTICES}{self.older.pk}/").status_code, 204)
        self.assertEqual([row["text"] for row in self.web.get(NOTICES).json()], ["Invoices overdue: 4"])
