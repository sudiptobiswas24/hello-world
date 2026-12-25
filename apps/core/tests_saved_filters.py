"""
A list kept under a name, each person's own.

  Asha keeps "Unpaid, Acme" on the invoices: the narrowing, not the page
  she was on. Ravi sees none of Asha's views, cannot remove them, and may
  keep his own under the same name. A second "Unpaid, Acme" of Asha's on
  the same list is refused in words, as is a nameless one, one kept for a
  place outside the application, and one that is not a narrowing.
"""

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .saved_filters import SavedFilter

SAVED = "/api/core/saved-filters/"
INVOICES = "/sales/invoices"


class SavedFilterTests(TestCase):
    def setUp(self):
        self.asha, self.ravi = User.objects.create_user("asha"), User.objects.create_user("ravi")
        self.as_asha, self.as_ravi = APIClient(), APIClient()
        self.as_asha.force_authenticate(self.asha)
        self.as_ravi.force_authenticate(self.ravi)

    def keep(self, client=None, **given):
        body = {"screen": INVOICES, "name": "Unpaid, Acme", "query": {"customer": "7", "open": "true", "page": "3"}, **given}
        return (client or self.as_asha).post(SAVED, body, format="json")

    def test_the_narrowing_is_kept_and_where_she_was_is_not(self):
        made = self.keep()
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(SavedFilter.objects.get().query, {"customer": "7", "open": "true"})
        rows = self.as_asha.get(SAVED, {"screen": INVOICES}).json()
        self.assertEqual([row["name"] for row in rows], ["Unpaid, Acme"])
        self.assertEqual(self.as_asha.get(SAVED, {"screen": "/sales/orders"}).json(), [])

    def test_each_persons_own(self):
        made = self.keep().json()
        self.assertEqual(self.as_ravi.get(SAVED, {"screen": INVOICES}).json(), [])
        self.assertEqual(self.as_ravi.delete(f"{SAVED}{made['id']}/").status_code, 404)
        self.assertEqual(self.keep(self.as_ravi).status_code, 201)
        self.assertEqual(self.as_asha.delete(f"{SAVED}{made['id']}/").status_code, 204)

    def test_what_is_refused_and_why(self):
        self.keep()
        twice = self.keep()
        self.assertEqual(twice.status_code, 400)
        self.assertIn("already", twice.json()["name"][0])
        for given, field in (({"name": "  "}, "name"), ({"screen": "https://elsewhere.example/"}, "screen"),
                             ({"name": "Other", "query": ["customer"]}, "query"),
                             ({"name": "Other", "query": {"customer": 7}}, "query")):
            with self.subTest(given=given):
                refused = self.keep(**given)
                self.assertEqual(refused.status_code, 400, refused.content)
                self.assertIn(field, refused.json())
        self.assertEqual(SavedFilter.objects.count(), 1)

    def test_nobody_signed_in_keeps_nothing(self):
        self.assertEqual(APIClient().post(SAVED, {"screen": INVOICES, "name": "x", "query": {}}, format="json").status_code,
                         403)


class SharedFilterTests(TestCase):
    """
    A kept view shared with a role its keeper holds: Asha (AR Manager) shares "Unpaid, Acme" with the AR Managers;
    Ravi, one too, picks it and sees who kept it, and may not rename, re-narrow or forget it. Meena, in another role,
    never sees it. Asha renames it, stops sharing it (the reverse), forgets it (the delete); leaving the role, or her
    login switched off, stops the share.
    """

    def setUp(self):
        from django.contrib.auth.models import Group

        self.managers, self.payroll = Group.objects.create(name="AR Manager"), Group.objects.create(name="Payroll Officer")
        self.asha = User.objects.create_user("asha", first_name="Asha")
        self.ravi, self.meena = User.objects.create_user("ravi"), User.objects.create_user("meena")
        self.asha.groups.add(self.managers)
        self.ravi.groups.add(self.managers)
        self.meena.groups.add(self.payroll)
        self.clients = {}
        for user in (self.asha, self.ravi, self.meena):
            self.clients[user.username] = APIClient()
            self.clients[user.username].force_authenticate(user)

    def keep(self, **given):
        body = {"screen": INVOICES, "name": "Unpaid, Acme", "query": {"customer": "7"}, "shared_with": "AR Manager", **given}
        return self.clients["asha"].post(SAVED, body, format="json")

    def seen_by(self, username):
        return [(row["name"], row["kept_by"], row["mine"]) for row in
                self.clients[username].get(SAVED, {"screen": INVOICES}).json()]

    # Refusals first.
    def test_what_is_refused_and_why(self):
        refused = self.keep(shared_with="Payroll Officer")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("you do not hold Payroll Officer", refused.json()["shared_with"][0])
        self.assertIn("shared_with", self.keep(shared_with="Nobody's role").json())
        made = self.keep().json()
        where = f"{SAVED}{made['id']}/"
        for username in ("ravi",):
            forget = self.clients[username].delete(where)
            self.assertEqual(forget.status_code, 403, forget.content)
            self.assertIn("Asha kept this view", forget.json()["detail"])
            rename = self.clients[username].patch(where, {"name": "Mine now"}, format="json")
            self.assertEqual(rename.status_code, 403, rename.content)
        self.assertEqual(self.clients["meena"].delete(where).status_code, 404)
        renarrowed = self.clients["asha"].patch(where, {"query": {"customer": "8"}}, format="json")
        self.assertEqual(renarrowed.status_code, 400, renarrowed.content)
        self.assertIn("keeps the narrowing", renarrowed.json()["query"][0])
        self.assertEqual(SavedFilter.objects.get().query, {"customer": "7"})
        self.assertEqual(SavedFilter.objects.get().name, "Unpaid, Acme")

    def test_shared_picked_renamed_unshared_and_forgotten(self):
        made = self.keep()
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["shared_with"], "AR Manager")
        self.assertEqual(self.seen_by("asha"), [("Unpaid, Acme", "Asha", True)])
        self.assertEqual(self.seen_by("ravi"), [("Unpaid, Acme", "Asha", False)])
        self.assertEqual(self.seen_by("meena"), [])
        where = f"{SAVED}{made.json()['id']}/"
        self.assertEqual(self.clients["asha"].patch(where, {"name": "Acme unpaid"}, format="json").status_code, 200)
        self.assertEqual(self.seen_by("ravi"), [("Acme unpaid", "Asha", False)])
        unshared = self.clients["asha"].patch(where, {"shared_with": None}, format="json")
        self.assertEqual((unshared.status_code, unshared.json()["shared_with"]), (200, None))
        self.assertEqual(self.seen_by("ravi"), [])
        self.assertEqual(self.clients["asha"].patch(where, {"shared_with": "AR Manager"}, format="json").status_code, 200)
        self.assertEqual(self.clients["asha"].delete(where).status_code, 204)
        self.assertEqual(self.seen_by("ravi"), [])

    def test_a_keeper_who_leaves_the_role_stops_sharing_with_it(self):
        self.keep()
        self.asha.groups.remove(self.managers)
        self.assertIsNone(SavedFilter.objects.get().shared_with)
        self.assertEqual(self.seen_by("ravi"), [])
        self.asha.groups.add(self.managers)
        SavedFilter.objects.update(shared_with=self.managers)
        self.managers.user_set.remove(self.asha)
        self.assertIsNone(SavedFilter.objects.get().shared_with)
        self.asha.groups.add(self.managers)
        SavedFilter.objects.update(shared_with=self.managers)
        self.asha.groups.clear()
        self.assertIsNone(SavedFilter.objects.get().shared_with)

    def test_a_keeper_switched_off_shares_nothing(self):
        self.keep()
        self.asha.is_active = False
        self.asha.save()
        self.assertEqual(self.seen_by("ravi"), [])
