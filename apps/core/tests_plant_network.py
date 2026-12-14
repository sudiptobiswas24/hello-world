"""
Reached from outside the plant (apps/core/plant_network.py; the owner, 13 December 2026, many staff on their
phones). With the plant's ranges named, the station and the admin answer only the plant, an API key is taken only
from there, every login needs its second factor from anywhere else, and a factor is enrolled only at the plant.
With none named, every caller is the plant's, as before.
"""

import base64

import pyotp
from django.contrib.auth.models import Group, User
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase, override_settings
from rest_framework.test import APIClient

from .api_keys import ApiKeyUse
from .plant_network import from_the_plant
from .second_factor import SecondFactor
from .tests_api_keys import KeyCase
from .tests_second_factor import ME, PW, factor_for_tests

PLANT = "10.20.0.14"
OUTSIDE = "203.0.113.7"
RANGES = ["10.20.0.0/16"]


class PlantCase(TestCase):
    def setUp(self):
        call_command("setup_roles", verbosity=0)

    def person(self, name, *roles):
        user = User.objects.create_user(name, password=PW)
        user.groups.add(*Group.objects.filter(name__in=roles))
        return user

    def signed_in_with_password(self, username, address, wanted="/app/"):
        web = Client(REMOTE_ADDR=address)
        answer = web.post(f"/accounts/login/?next={wanted}", {"username": username, "password": PW})
        self.assertEqual(answer.status_code, 302, answer.content[:300])
        return web, answer["Location"]


@override_settings(PLANT_NETWORKS=RANGES)
class OutsideThePlantTests(PlantCase):
    def test_the_station_and_the_admin_answer_only_the_plant(self):
        for path, what in (("/station/EXT-1/", "The station"), ("/admin/", "The admin")):
            refused = Client(REMOTE_ADDR=OUTSIDE).get(path)
            self.assertEqual(refused.status_code, 403, path)
            self.assertIn(f"{what} answers only on the plant network", refused.content.decode())
            self.assertNotEqual(Client(REMOTE_ADDR=PLANT).get(path).status_code, 403, path)

    def test_a_password_alone_signs_in_at_the_plant_and_nowhere_else(self):
        self.person("stores", "Stores Manager")
        at_the_plant, landed = self.signed_in_with_password("stores", PLANT)
        self.assertEqual((landed, at_the_plant.get(ME).status_code), ("/app/", 200))
        outside, step = self.signed_in_with_password("stores", OUTSIDE)
        self.assertTrue(step.startswith("/accounts/second-factor/"), step)
        self.assertEqual(outside.get(ME).status_code, 403)

    def test_a_factor_is_enrolled_at_the_plant_only(self):
        stores = self.person("stores", "Stores Manager")
        outside, step = self.signed_in_with_password("stores", OUTSIDE)
        page = outside.get(step)
        self.assertEqual(page.status_code, 403)
        self.assertIn("is set up only on the plant network", page.content.decode())
        self.assertNotIn('id="secret"', page.content.decode())
        posted = outside.post(step, {"code": "123456", "password": PW})
        self.assertEqual(posted.status_code, 403)
        self.assertFalse(SecondFactor.objects.filter(user=stores).exists())

    def test_enrolled_at_the_plant_the_phone_signs_in_from_anywhere(self):
        stores = self.person("stores", "Stores Manager")
        factor = factor_for_tests(stores)
        outside, step = self.signed_in_with_password("stores", OUTSIDE, "/app/sales/orders")
        done = outside.post(step, {"code": pyotp.TOTP(factor.secret).now()})
        self.assertEqual((done.status_code, done["Location"]), (302, "/app/sales/orders"))
        self.assertEqual(outside.get(ME).json()["username"], "stores")

    def test_a_session_opened_at_the_plant_is_nobody_outside_it_until_the_code(self):
        self.person("stores", "Stores Manager")
        phone, _ = self.signed_in_with_password("stores", PLANT)
        self.assertEqual(phone.get(ME).status_code, 200)
        phone.defaults["REMOTE_ADDR"] = OUTSIDE  # the same phone, off the plant's Wi-Fi
        self.assertEqual(phone.get(ME).status_code, 403)
        phone.defaults["REMOTE_ADDR"] = PLANT
        self.assertEqual(phone.get(ME).status_code, 200)

    def test_http_basic_is_refused_from_outside(self):
        self.person("stores", "Stores Manager")
        said = {}
        for where, address in (("plant", PLANT), ("outside", OUTSIDE)):
            api = APIClient(REMOTE_ADDR=address)
            api.credentials(HTTP_AUTHORIZATION="Basic " + base64.b64encode(f"stores:{PW}".encode()).decode())
            answer = api.get(ME)
            said[where] = (answer.status_code, "signs in with a second factor" in answer.content.decode())
        self.assertEqual(said, {"plant": (200, False), "outside": (403, True)})

    def test_through_the_public_listener_a_plant_address_is_outside(self):
        # O685: a router that rewrites callers' addresses made the internet "the plant". The public site marks
        # what came through it (RUNBOOK.md), and that is outside whatever the address says.
        public = Client(REMOTE_ADDR=PLANT, HTTP_X_ERP_ZONE="public")
        self.assertEqual((public.get("/station/").status_code, public.get("/admin/").status_code), (403, 403))
        self.assertFalse(from_the_plant(RequestFactory().get("/", REMOTE_ADDR=PLANT, HTTP_X_ERP_ZONE="public")))
        self.assertTrue(from_the_plant(RequestFactory().get("/", REMOTE_ADDR=PLANT, HTTP_X_ERP_ZONE="plant")))
        self.person("stores", "Stores Manager")
        web = Client(REMOTE_ADDR=PLANT, HTTP_X_ERP_ZONE="public")
        answer = web.post("/accounts/login/?next=/app/", {"username": "stores", "password": PW})
        self.assertEqual(answer.status_code, 302, answer.content[:300])
        self.assertNotEqual(answer["Location"], "/app/", "a password alone signed in through the public site")
        self.assertEqual(web.get(ME).status_code, 403)

    def test_the_health_check_answers_the_plant_and_the_machine_itself_only(self):
        # It names the disk, the backup's age and the migrations: not for the internet (O685).
        refused = Client(REMOTE_ADDR=OUTSIDE).get("/healthz/")
        self.assertEqual(refused.status_code, 403)
        self.assertIn("The health check answers only on the plant network", refused.content.decode())
        self.assertNotEqual(Client(REMOTE_ADDR=PLANT).get("/healthz/").status_code, 403)
        self.assertNotEqual(Client(REMOTE_ADDR="127.0.0.1").get("/healthz/").status_code, 403)

    @override_settings(TRUSTED_PROXIES=1)
    def test_behind_the_proxy_the_address_is_the_one_the_proxy_saw(self):
        # The caller writes what it likes before the proxy's own entry; only the proxy's is read.
        spoofed = Client(REMOTE_ADDR="10.20.0.2", HTTP_X_FORWARDED_FOR=f"10.20.9.9, {OUTSIDE}")
        self.assertEqual(spoofed.get("/admin/").status_code, 403)
        inside = Client(REMOTE_ADDR="10.20.0.2", HTTP_X_FORWARDED_FOR=PLANT)
        self.assertEqual(inside.get("/admin/").status_code, 302)

    def test_an_address_written_both_ways_is_the_same_address(self):
        request = RequestFactory().get("/", REMOTE_ADDR=f"::ffff:{PLANT}")
        self.assertTrue(from_the_plant(request))
        self.assertFalse(from_the_plant(RequestFactory().get("/", REMOTE_ADDR=OUTSIDE)))


@override_settings(PLANT_NETWORKS=RANGES)
class AnApiKeyOutsideThePlantTests(KeyCase):
    def test_a_key_is_taken_only_from_the_plant_and_the_refusal_kept(self):
        bridge = self.integration("Scale SC-1")
        key = self.issue(self.hrc, bridge, label="Weighbridge PC").json()["key"]
        inside = self.keyed(key)
        inside.defaults["REMOTE_ADDR"] = PLANT
        self.assertEqual(inside.get(ME).status_code, 200)
        outside = self.keyed(key)
        outside.defaults["REMOTE_ADDR"] = OUTSIDE
        refused = outside.get(ME)
        self.assertIn(refused.status_code, (401, 403))
        self.assertIn("an API key is taken only from the plant network", refused.content.decode())
        self.assertTrue(ApiKeyUse.objects.filter(address=OUTSIDE, refused__contains="plant network").exists())


class WithNoNetworkNamedTests(PlantCase):
    def test_every_caller_is_the_plants(self):
        self.person("stores", "Stores Manager")
        outside, landed = self.signed_in_with_password("stores", OUTSIDE)
        self.assertEqual((landed, outside.get(ME).status_code), ("/app/", 200))
        self.assertNotEqual(Client(REMOTE_ADDR=OUTSIDE).get("/admin/").status_code, 403)

    @override_settings(PLANT_NETWORKS=["10.20.0.0/16", "plant wifi"])
    def test_a_range_that_is_not_one_is_said_in_words(self):
        from apps.imports.management.commands.go_live_check import FAIL, checks

        with self.assertRaisesMessage(ImproperlyConfigured, "'plant wifi' is not an address range"):
            from_the_plant(RequestFactory().get("/", REMOTE_ADDR=PLANT))
        found = [(level, what) for level, what, detail in checks() if "plant network" in what]
        self.assertEqual(found, [(FAIL, "Settings: plant network")])
