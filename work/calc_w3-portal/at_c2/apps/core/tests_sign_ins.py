"""
Sign-in history (apps/core/sign_ins.py): every sign-in, failure and sign-out, with address and device; each person
reads their own, the login keeper and the auditor everyone's. Scenario table: calc_w2-plat/scenarios_345.py.
"""

import time
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, override_settings
from rest_framework.test import APIClient

from . import session_limits
from .auth import LOCK_AFTER
from .second_factor import STEP_URL
from .sign_ins import SignInEvent
from .tests_second_factor import PW, SecondFactorCase

DEVICE = "Mozilla/5.0 (X11; Linux) Plant desk"
MINE, EVERYONE = "/api/core/sign-ins/", "/api/core/sign-in-log/"


def kinds(username):
    return list(SignInEvent.objects.filter(username=username).order_by("at", "id").values_list("kind", "detail"))


class RecordedTests(SecondFactorCase):
    def web(self):
        return Client(HTTP_USER_AGENT=DEVICE, REMOTE_ADDR="10.0.0.7")

    def sign_in(self, username, password=PW):
        return self.web().post("/accounts/login/?next=/app/", {"username": username, "password": password})

    # Refusals first: each failure, with why.
    def test_failures_are_kept_with_why_and_a_lock_once(self):
        clerk = self.person("clerk", "Sales Rep")
        self.assertEqual(self.sign_in("clerk", "wrong").status_code, 200)
        self.assertEqual(self.sign_in("nobody", "wrong").status_code, 200)
        failed = SignInEvent.objects.get(username="clerk")
        self.assertEqual((failed.kind, failed.detail, failed.user, failed.address, failed.device),
                         ("failed", "Wrong password", clerk, "10.0.0.7", DEVICE))
        self.assertEqual(kinds("nobody"), [("failed", "No login has this name")])
        self.assertIsNone(SignInEvent.objects.get(username="nobody").user)
        for _ in range(LOCK_AFTER - 1):
            self.sign_in("clerk", "wrong")
        self.sign_in("clerk")  # the right password, while locked
        self.sign_in("clerk")
        self.assertEqual(kinds("clerk"), [("failed", "Wrong password")] * LOCK_AFTER
                         + [("failed", "Locked after too many failures")])

    def test_an_integration_given_its_password_is_a_failure(self):
        from .api_keys import Integration

        robot = self.person("robot")
        Integration.objects.create(user=robot, name="Weighbridge")
        self.sign_in("robot")
        self.assertEqual(kinds("robot"), [("failed", "An integration signs in with its key, not a password")])

    def test_signed_in_and_out_with_a_password(self):
        rep = self.person("rep", "Sales Rep")
        web = self.web()
        self.assertEqual(web.post("/accounts/login/", {"username": "rep", "password": PW}).status_code, 302)
        web.post("/accounts/logout/")
        self.assertEqual(kinds("rep"), [("signed_in", "Password"), ("signed_out", "")])
        self.assertEqual(SignInEvent.objects.filter(user=rep).count(), 2)

    def test_a_second_factor_password_then_code_and_a_wrong_code(self):
        controller = self.person("ctl", "Controller")
        factor = self.enrolled(controller)
        web = self.web()
        web.post("/accounts/login/?next=/app/", {"username": "ctl", "password": PW})
        self.assertEqual(web.post(STEP_URL, {"code": "000000"}).status_code, 200)
        self.assertEqual(web.post(STEP_URL, {"code": self.code(factor)}).status_code, 302)
        self.assertEqual(kinds("ctl"), [("code_asked", "Second factor still to give"), ("failed", "Wrong code"),
                                        ("signed_in", "Password and code")])

    def test_a_code_given_again_is_kept_as_used_not_wrong(self):
        """O860: a right code replayed within its thirty seconds read as "Wrong code" in the history."""
        controller = self.person("ctl", "Controller")
        factor = self.enrolled(controller)
        first, second = self.web(), self.web()
        first.post("/accounts/login/?next=/app/", {"username": "ctl", "password": PW})
        code = self.code(factor)
        self.assertEqual(first.post(STEP_URL, {"code": code}).status_code, 302)
        second.post("/accounts/login/?next=/app/", {"username": "ctl", "password": PW})
        replayed = second.post(STEP_URL, {"code": code})
        self.assertEqual(replayed.status_code, 200)
        self.assertContains(replayed, "That code has been used already.")
        self.assertEqual(kinds("ctl"), [("code_asked", "Second factor still to give"), ("signed_in", "Password and code"),
                                        ("code_asked", "Second factor still to give"), ("failed", "Code already used")])

    def test_a_locked_code_step_is_a_failure_written_once_in_its_lock(self):
        from .second_factor import LOCK_AFTER as CODES

        controller = self.person("ctl", "Controller")
        self.enrolled(controller)
        web = self.web()
        web.post("/accounts/login/?next=/app/", {"username": "ctl", "password": PW})
        for _ in range(CODES + 2):
            web.post(STEP_URL, {"code": "000000"})
        self.assertEqual(kinds("ctl"), [("code_asked", "Second factor still to give")] + [("failed", "Wrong code")] * CODES
                         + [("failed", "Code step locked after too many wrong codes")])

    def test_a_session_its_limits_end(self):
        rep = self.person("rep", "Sales Rep")
        web = self.web()
        web.post("/accounts/login/", {"username": "rep", "password": PW})
        later = time.time() + session_limits.absolute_seconds() + 60
        with mock.patch("apps.core.session_limits.time.time", return_value=later):
            self.assertEqual(web.get("/api/core/me/")["X-Session-Ended"], "absolute")
        self.assertEqual(kinds("rep"), [("signed_in", "Password"), ("ended", "Signed in too long")])
        self.assertEqual(SignInEvent.objects.get(kind="ended").user, rep)


@override_settings(TIME_ZONE="Asia/Kolkata")
class ReadTests(SecondFactorCase):
    def setUp(self):
        super().setUp()
        self.rep = self.person("rep", "Sales Rep")
        self.keeper = self.person("keeper", "HR Admin")
        self.auditor = self.person("aud", "Auditor")
        for user, kind in ((self.rep, "signed_in"), (self.rep, "signed_out"), (self.keeper, "signed_in")):
            SignInEvent.objects.create(user=user, username=user.username, kind=kind, address="10.0.0.7", device=DEVICE)
        SignInEvent.objects.create(username="nobody", kind="failed", detail="No login has this name")

    def api(self, user):
        web = APIClient()
        web.force_authenticate(user)
        return web

    def test_what_is_refused(self):
        self.assertEqual(APIClient().get(MINE).status_code, 403)
        refused = self.api(self.rep).get(EVERYONE)
        self.assertEqual(refused.status_code, 403, refused.content)
        one = SignInEvent.objects.filter(user=self.rep).first()
        self.assertEqual(self.api(self.keeper).get(f"{MINE}{one.pk}/").status_code, 404)
        # Nobody holds a right to change or delete one; nor does the API offer it to a superuser, who holds them all.
        keeper = self.api(self.keeper)
        for answer in (keeper.delete(f"{EVERYONE}{one.pk}/"), keeper.patch(f"{EVERYONE}{one.pk}/", {"kind": "failed"})):
            self.assertEqual(answer.status_code, 403, answer.content)
        admin = self.api(User.objects.create_superuser("root", password=PW))
        for answer in (admin.delete(f"{EVERYONE}{one.pk}/"), admin.patch(f"{EVERYONE}{one.pk}/", {"kind": "failed"}),
                       admin.delete(f"{MINE}{one.pk}/"), self.api(self.rep).post(MINE, {"kind": "signed_in"})):
            self.assertEqual(answer.status_code, 405, answer.content)
        self.assertEqual(SignInEvent.objects.count(), 4)

    def test_each_reads_their_own_and_the_keeper_and_auditor_everyone(self):
        mine = self.api(self.rep).get(MINE).json()
        self.assertEqual([(row["kind"], row["username"]) for row in mine], [("signed_out", "rep"), ("signed_in", "rep")])
        self.assertEqual(mine[0]["kind_label"], "Signed out")
        self.assertEqual([row["kind"] for row in self.api(self.rep).get(MINE, {"kind": "signed_in"}).json()], ["signed_in"])
        for reader in (self.keeper, self.auditor):
            everyone = self.api(reader).get(EVERYONE).json()
            self.assertEqual(sorted(row["username"] for row in everyone), ["keeper", "nobody", "rep", "rep"])
        failed = self.api(self.keeper).get(EVERYONE, {"kind": "failed"}).json()
        self.assertEqual([(row["username"], row["user_name"], row["detail"]) for row in failed],
                         [("nobody", "", "No login has this name")])
