"""The loom exit station over HTTP, and the label it prints."""

import datetime
from pathlib import Path
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from apps.hr.models import Employee
from apps.inventory.models import Lot

from apps.core import barcode
from .orders import MaterialIssue, MaterialIssueLine
from .tests_orders import TODAY
from .tests_station import StationTestCase, at

GOLDEN = (
    "1101001000010001100010110001011101001101110011001110010110011101001001110011"
    "0100111011001001110110011101101110100110111001011000100010011011100100011011"
    "101001110011011101101110100110111001001110110011101101110100010001101100011"
    "101011"
)


class BarcodeTests(SimpleTestCase):
    def test_a_roll_code_encodes_to_what_an_independent_encoder_agrees(self):
        """Checked against python-barcode's symbol table when written."""
        self.assertEqual(barcode.modules("FR-261007-D-L17-07"), GOLDEN)

    def test_the_checksum(self):
        # 104 + the sum of position x value, modulo 103, worked by hand.
        self.assertEqual(barcode.values("FR-261007-D-L17-07")[-2], 35)

    def test_every_symbol_is_eleven_modules_and_distinct(self):
        self.assertTrue(all(sum(map(int, w)) == 11 for w in barcode.WIDTHS[:106]))
        self.assertEqual(sum(map(int, barcode.WIDTHS[106])), 13)
        self.assertEqual(len(set(barcode.WIDTHS)), 107)

    def test_a_character_set_b_cannot_hold_is_refused(self):
        with self.assertRaises(ValueError):
            barcode.values("FR-é")

    def test_the_drawing_has_its_quiet_zones(self):
        drawn = barcode.svg("FR-1")
        width = len(barcode.modules("FR-1")) + 2 * barcode.QUIET
        self.assertIn(f'viewBox="0 0 {width} 60"', drawn)
        self.assertIn('<rect x="10" ', drawn)


class StationApiTestCase(StationTestCase):
    def setUp(self):
        super().setUp()
        self.device = User.objects.create_user("station-lx1")
        self.device.user_permissions.add(Permission.objects.get(codename="weigh_at_station"))
        self.client = APIClient()
        self.client.force_authenticate(self.device)
        self.pin = self.operator.issue_pin()
        self.supervisor_pin = self.supervisor.issue_pin()
        self.base = f"/api/manufacturing/stations/{self.station.code}/"
        clock = patch("apps.manufacturing.station_views.timezone.now",
                      return_value=at(TODAY, 10, 42))
        clock.start()
        self.addCleanup(clock.stop)
        stamp = patch("apps.manufacturing.station.timezone.now",
                      return_value=at(TODAY, 10, 42))
        stamp.start()
        self.addCleanup(stamp.stop)

    def post(self, path, data):
        return self.client.post(self.base + path, data, format="json")

    def sign_in(self, pin=None):
        return self.post("sign-in/", {"pin": pin or self.pin})

    def roll(self, **data):
        data = {"loom": "L-17", "core": "C-76", "gross_kg": "106.8",
                "declared_m": "1006", **data}
        return self.post("rolls/", data)


class StationApiTests(StationApiTestCase):
    def test_a_device_without_the_permission_is_refused(self):
        client = APIClient()
        client.force_authenticate(User.objects.create_user("clerk"))
        self.assertEqual(client.get(self.base).status_code, 403)

    def test_the_station_says_what_it_serves(self):
        body = self.client.get(self.base).json()
        self.assertEqual([loom["code"] for loom in body["looms"]], ["L-17", "L-20"])
        self.assertEqual(body["looms"][0]["contractor"], "Contractor A")
        self.assertEqual(body["cores"], [{"code": "C-76", "tare_kg": "2.400"}])
        self.assertEqual((body["shift"], body["shift_date"]), ("D", "2026-06-01"))
        self.assertIsNone(body["operator"])

    @override_settings(TIME_ZONE="Asia/Kolkata")
    def test_the_day_a_count_closes_is_the_plants_yesterday_even_before_half_past_five(self):
        # O688: at 00:30 on 2 June in Kolkata it is still 1 June in UTC, and the page offered 31 May.
        late = datetime.datetime(2026, 6, 1, 19, 0, tzinfo=datetime.timezone.utc)
        with patch("apps.manufacturing.station_views.timezone.now", return_value=late):
            body = self.client.get(self.base).json()
        self.assertEqual(body["yesterday"], "2026-06-01")
        page = (Path(__file__).parent / "templates" / "manufacturing" / "station.html").read_text()
        self.assertNotIn("toISOString().slice(0, 10)", page, "the page works a day out in UTC again")

    def test_signing_in_names_the_person(self):
        wrong = "000001" if self.pin != "000001" else "000002"
        self.assertEqual(self.sign_in(wrong).status_code, 400)
        response = self.sign_in()
        self.assertEqual(response.json()["operator"]["number"], "EMP-0142")
        self.assertEqual(self.client.get(self.base).json()["operator"]["number"], "EMP-0142")

    def test_nothing_is_weighed_before_signing_in(self):
        response = self.roll()
        self.assertEqual(response.status_code, 400)
        self.assertIn("Sign in", str(response.content))
        self.assertEqual(self.client.get(self.base + "looms/L-17/").status_code, 400)

    def test_a_loom_the_station_does_not_serve(self):
        self.sign_in()
        self.assertEqual(self.client.get(self.base + "looms/L-99/").status_code, 400)

    def test_weighing_a_roll_and_printing_its_label(self):
        self.sign_in()
        response = self.roll()
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body["code"], "FR-260601-D-L17-01")
        self.assertEqual(Decimal(body["variance_percent"]), Decimal("0.60"))
        self.assertFalse(body["is_exception"])

        label = self.client.get(self.base + body["label"])
        self.assertEqual(label.status_code, 200)
        page = label.content.decode()
        self.assertIn("FR-260601-D-L17-01", page)
        self.assertIn("size: 100mm 75mm", page)
        self.assertIn(barcode.svg("FR-260601-D-L17-01"), page)

    def test_a_label_for_no_weighed_roll_is_not_found(self):
        self.assertEqual(self.client.get(self.base + "label/FR-NOPE/").status_code, 404)

    def test_bad_numbers_and_cores_are_sentences(self):
        self.sign_in()
        self.assertEqual(self.roll(gross_kg="heavy").status_code, 400)
        self.assertEqual(self.roll(core="C-00").status_code, 400)
        self.assertEqual(self.roll(loom="L-99").status_code, 400)

    def test_a_typed_weight_with_a_supervisors_pin(self):
        self.sign_in()
        body = self.roll(source="manual", supervisor_pin=self.supervisor_pin,
                         reason="scale_offline").json()
        self.assertEqual(body["source"], "manual")
        self.assertEqual(body["approved_by"]["number"], "EMP-0087")

    def test_a_wrong_supervisor_pin_counts_towards_the_lock(self):
        self.sign_in()
        wrong = next(p for p in ("000001", "000002", "000003")
                     if p not in (self.pin, self.supervisor_pin))
        for _ in range(5):
            self.assertEqual(self.roll(source="manual", supervisor_pin=wrong,
                                       reason="scale_offline").status_code, 400)
        self.assertTrue(self.client.get(self.base).json()["locked"])

    def test_a_revoked_pin_ends_the_session_it_opened(self):
        self.sign_in()
        self.operator.revoke_pin()
        self.assertEqual(self.roll().status_code, 400)
        self.assertIsNone(self.client.get(self.base).json()["operator"])

    def test_a_reissued_pin_ends_it_too(self):
        self.sign_in()
        self.operator.issue_pin()
        self.assertEqual(self.roll().status_code, 400)

    def test_somebody_who_has_left_is_signed_out(self):
        self.sign_in()
        Employee.objects.filter(pk=self.operator.pk).update(
            termination_date=TODAY - datetime.timedelta(days=1))
        self.assertEqual(self.roll().status_code, 400)

    def test_the_previous_roll_is_one_still_on_the_books(self):
        self.sign_in()
        self.roll()
        second = self.roll().json()["code"]
        Lot.objects.get(code=second).fabric_roll.entry.void()
        body = self.client.get(self.base + "looms/L-17/").json()
        self.assertEqual(body["previous_roll"]["code"], "FR-260601-D-L17-01")

    def test_a_voided_roll_has_no_label(self):
        self.sign_in()
        code = self.roll().json()["code"]
        Lot.objects.get(code=code).fabric_roll.entry.void()
        response = self.client.get(self.base + f"label/{code}/")
        self.assertEqual(response.status_code, 400)

    def test_signing_out_ends_it(self):
        self.sign_in()
        self.post("sign-out/", {})
        self.assertEqual(self.roll().status_code, 400)

    def test_a_sign_in_lapses_after_twelve_hours(self):
        self.sign_in()
        later = at(TODAY, 10, 42) + datetime.timedelta(hours=12, minutes=1)
        with patch("apps.manufacturing.station_views.timezone.now", return_value=later):
            self.assertIsNone(self.client.get(self.base).json()["operator"])


class TheLoomSaysWhatItIsMakingTests(StationApiTestCase):
    """Its tape batch among them: the tape kept by batch before its stock is placed (L5)."""

    tape_by_batch = True

    def test_the_loom_says_what_it_is_making(self):
        tape = self.spec.warp_tape.tape_item
        batch = Lot.objects.create(item=tape, code="TB-260601-D-03")
        self.stock(tape, "500", "120", lot=batch)
        issue = MaterialIssue.objects.create(work_order=self.run, issue_date=TODAY,
                                             warehouse=self.plant)
        MaterialIssueLine.objects.create(issue=issue, item=tape, quantity=Decimal("100"),
                                         uom=self.kg, lot=batch, line_number=1)
        issue.post()
        self.sign_in()
        self.roll()

        body = self.client.get(self.base + "looms/L-17/").json()
        self.assertEqual((body["run"], body["contractor"]), (self.run.number, "Contractor A"))
        self.assertEqual(body["specification"]["code"], "F-60")
        self.assertEqual(body["tape_batch"], "TB-260601-D-03")
        self.assertEqual(body["previous_roll"]["code"], "FR-260601-D-L17-01")


class AWeighedRollStandsAsWeighedTests(StationApiTestCase):
    """O272 (audit2_floor F4): FR-260601-D-L17-01, 104.4 kg net, declared 1,006 m at +0.60 %. The supervisor
    PATCHed 2,000 m (200) and DELETEd the roll (success) while its 104.4 kg stayed on the shelf."""

    def supervisor_api(self):
        from django.contrib.auth.models import Group
        from django.core.management import call_command

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("sup")
        user.groups.add(Group.objects.get(name="Production Supervisor"))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_its_metres_machine_and_width_are_not_edited(self):
        roll = self.weigh(declared="1006")
        client = self.supervisor_api()
        url = f"/api/manufacturing/fabric-rolls/{roll.pk}/"
        for field, value in (("length_m", "2000"), ("width_mm", "500"), ("machine", self.l20.pk)):
            with self.subTest(field=field):
                answer = client.patch(url, {field: value}, format="json")
                self.assertEqual(answer.status_code, 400, answer.content)
                self.assertIn(field, answer.json())
        roll.refresh_from_db()
        self.assertEqual((roll.length_m, roll.width_mm, roll.machine_id, roll.metres_variance_percent),
                         (Decimal("1006"), Decimal("600"), self.l17.pk, Decimal("0.60")))
        self.assertEqual(client.patch(url, {"notes": "edge fray"}, format="json").status_code, 200)

    def test_it_is_not_deleted_while_its_booking_and_stock_stand(self):
        from .rolls import FabricRoll

        roll = self.weigh()
        answer = self.supervisor_api().delete(f"/api/manufacturing/fabric-rolls/{roll.pk}/")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertTrue(FabricRoll.objects.filter(pk=roll.pk).exists())
        self.assertEqual(roll.lot.on_hand_at(), Decimal("104.4"))


class AHandRollIsWeighedTooTests(StationApiTestCase):
    """Review item 4 (P2): a roll POSTed with no entry was never "weighed": the supervisor patched its 500 m to
    9,999 (200) and deleted it (204)."""

    def test_a_roll_typed_in_by_hand_keeps_its_measures_and_stands(self):
        from django.contrib.auth.models import Group
        from django.core.management import call_command

        from .rolls import FabricRoll

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("sup")
        user.groups.add(Group.objects.get(name="Production Supervisor"))
        client = APIClient()
        client.force_authenticate(user)
        lot = Lot.objects.create(item=self.spec.fabric_item, code="FR-HAND-1")
        made = client.post("/api/manufacturing/fabric-rolls/", {
            "lot": lot.pk, "specification": self.spec.pk, "width_mm": "600", "length_m": "500",
            "net_weight_kg": "52.2", "core_weight_kg": "2.4", "is_tubular": True}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        url = f"/api/manufacturing/fabric-rolls/{made.json()['id']}/"
        self.assertEqual(client.patch(url, {"length_m": "9999"}, format="json").status_code, 400)
        self.assertEqual(client.delete(url).status_code, 400)
        self.assertEqual(FabricRoll.objects.get(lot=lot).length_m, Decimal("500"))


class TheAdminOffersNothingAWeighedRollRefusesTests(StationApiTestCase):
    """Review item 3 (P2 admin): a superuser's edited POST and delete of a weighed roll answered 500."""

    def test_its_page_is_read_only_and_it_is_not_deleted(self):
        from django.test import Client

        from apps.core.tests_second_factor import staff_session

        from .rolls import FabricRoll

        roll = self.weigh(declared="1006")
        browser = Client()
        staff_session(browser, User.objects.create_superuser("root", "r@x.y", "p"))
        page = f"/admin/manufacturing/fabricroll/{roll.pk}/"
        self.assertEqual(browser.get(page + "change/").status_code, 200)
        answer = browser.post(page + "change/", {"length_m": "2000", "notes": "edge fray"})
        self.assertIn(answer.status_code, (200, 302))
        roll.refresh_from_db()
        self.assertEqual((roll.length_m, roll.notes), (Decimal("1006"), "edge fray"))
        self.assertEqual(browser.post(page + "delete/", {"post": "yes"}).status_code, 403)
        browser.post("/admin/manufacturing/fabricroll/", {"action": "delete_selected", "_selected_action": [roll.pk],
                                                          "post": "yes"})
        self.assertTrue(FabricRoll.objects.filter(pk=roll.pk).exists())


class HrRevokesAStationPinTests(StationApiTestCase):
    """O471: the personnel office takes a PIN away over the API, and the station stops taking it."""

    def setUp(self):
        super().setUp()
        from django.core.management import call_command
        call_command("setup_roles", verbosity=0)
        self.url = f"/api/hr/employees/{self.operator.pk}/revoke-pin/"

    def as_role(self, role):
        from django.contrib.auth.models import Group
        user = User.objects.create_user(role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client, user

    def test_hr_revokes_and_the_next_sign_in_is_refused(self):
        self.assertEqual(self.sign_in().status_code, 200)
        hr, user = self.as_role("HR Admin")
        self.assertTrue(hr.get(f"/api/hr/employees/{self.operator.pk}/").json()["has_pin"])
        response = hr.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["has_pin"])
        self.operator.refresh_from_db()
        self.assertIsNone(self.operator.pin_digest)
        self.assertEqual(self.operator.updated_by, user)
        # The session the PIN opened ends on its next request, and the PIN opens no other.
        self.assertIsNone(self.client.get(self.base).json()["operator"])
        self.assertEqual(self.sign_in().status_code, 400)
        # Nor does it sign anything as a supervisor's would.
        self.assertIsNone(Employee.by_pin(self.pin, on_date=TODAY))

    def test_a_second_revoke_says_there_is_none(self):
        hr, _ = self.as_role("HR Admin")
        self.assertEqual(hr.post(self.url, {}, format="json").status_code, 200)
        again = hr.post(self.url, {}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertIn("holds no station PIN", again.content.decode())

    def test_who_only_reads_employees_may_not(self):
        payroll, _ = self.as_role("Payroll Officer")
        self.assertEqual(payroll.get(f"/api/hr/employees/{self.operator.pk}/").status_code, 200)
        self.assertEqual(payroll.post(self.url, {}, format="json").status_code, 403)
        self.operator.refresh_from_db()
        self.assertIsNotNone(self.operator.pin_digest)
        self.assertEqual(self.sign_in().status_code, 200)

    # -- issuing from the product (a PIN was issued only by load_demo) -----

    def issue_url(self, employee=None):
        return f"/api/hr/employees/{(employee or self.operator).pk}/issue-pin/"

    def test_hr_issues_a_pin_that_signs_in(self):
        self.operator.revoke_pin()
        hr, user = self.as_role("HR Admin")
        response = hr.post(self.issue_url(), {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        pin = response.json()["pin"]
        self.assertRegex(pin, r"^\d{6}$")
        self.assertTrue(response.json()["has_pin"])
        self.assertEqual(response["Cache-Control"], "no-store")
        self.operator.refresh_from_db()
        self.assertEqual(self.operator.updated_by, user)
        self.assertNotEqual(self.operator.pin_digest, pin)
        self.assertEqual(self.sign_in(pin).status_code, 200)
        # Nothing read later carries it: the record, the list, nor its history.
        later = hr.get(f"/api/hr/employees/{self.operator.pk}/").content.decode()
        self.assertNotIn(pin, later)
        self.assertNotIn("pin_digest", later)
        self.assertNotIn(pin, hr.get("/api/hr/employees/").content.decode())
        from apps.core.history import RecordEvent
        events = [str(row.__dict__) for row in RecordEvent.objects.all()]
        self.assertTrue(events)
        self.assertFalse([row for row in events if pin in row])

    def test_a_reissue_ends_the_old_pin_and_its_session(self):
        self.assertEqual(self.sign_in().status_code, 200)
        hr, _ = self.as_role("HR Admin")
        response = hr.post(self.issue_url(), {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(self.client.get(self.base).json()["operator"])
        self.assertEqual(self.sign_in().status_code, 400)
        self.assertEqual(self.sign_in(response.json()["pin"]).status_code, 200)

    def test_who_only_reads_employees_may_not_issue(self):
        payroll, _ = self.as_role("Payroll Officer")
        self.assertEqual(payroll.post(self.issue_url(), {}, format="json").status_code, 403)
        self.assertEqual(self.sign_in().status_code, 200)

    def test_a_leaver_is_refused_a_pin(self):
        Employee.objects.filter(pk=self.operator.pk).update(termination_date=TODAY - datetime.timedelta(days=1))
        hr, _ = self.as_role("HR Admin")
        response = hr.post(self.issue_url(), {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("has left", response.content.decode())
        self.assertNotIn('"pin"', response.content.decode())
