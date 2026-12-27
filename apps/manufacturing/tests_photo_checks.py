"""
Step instructions and photo checks (L11), from calc_w2-mfg/l11_floor.py. R-WEAVE's step 10 Weave asks two photos,
"First metre against the standard" and "Selvedge"; release copies them to the run with the step's instructions.
Taken at LX-1 by EMP-0142's PIN, voided ("Blurred") and taken again; the run closes once both stand. Refusals first.
"""

import datetime
import struct
import tempfile
import zlib
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APIClient

from .machines import Machine
from .photo_checks import PhotoCheck, checks_owed, checks_untaken, take_photo
from .routing import RoutingOperation
from .tests_orders import TODAY
from .tests_station import StationTestCase, at

FIRST, SELVEDGE = "First metre against the standard", "Selvedge"
SAID = "Check the warp tension before the first metre.\nStop at a broken end; do not knot over it."


def png_bytes():
    """A real one-pixel PNG, so a browser draws it."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xcc\x22\x22")) + chunk(b"IEND", b""))


def png(name="check.png"):
    return SimpleUploadedFile(name, png_bytes(), content_type="image/png")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="erp-photo-checks-"))
class PhotoTestCase(StationTestCase):
    def setUp(self):
        super().setUp()
        clock = patch("django.utils.timezone.now", return_value=at(TODAY, 9, 15))
        clock.start()
        self.addCleanup(clock.stop)
        self.step = RoutingOperation.objects.get(routing__code="R-WEAVE", sequence=10)
        self.step.instructions = SAID
        self.step.photo_checks = f"  {FIRST}  \n\n{SELVEDGE}\n"
        self.step.save()
        self.run.cancel()
        self.run = self.released_run()
        self.operation = self.run.operations.get()

    def take(self, check=FIRST, upload=None, **extra):
        return take_photo(self.operation, check, upload or png(), extra.pop("taken_by", self.operator),
                          station=self.station, machine=extra.pop("machine", self.l17), **extra)


class WhatAStepRefusesTests(PhotoTestCase):
    def test_a_step_names_each_check_once_and_an_outside_step_none(self):
        self.step.refresh_from_db()
        self.assertEqual(self.step.photo_checks, f"{FIRST}\n{SELVEDGE}")
        self.step.photo_checks = f"{SELVEDGE}\nselvedge"
        with self.assertRaisesMessage(ValidationError, "'selvedge' is named twice."):
            self.step.save()
        self.step.photo_checks = "x" * 121
        with self.assertRaisesMessage(ValidationError, "is longer than 120 letters"):
            self.step.save()
        outside = RoutingOperation(routing=self.step.routing, sequence=20, name="Laminate", is_outside=True,
                                   photo_checks="Coat weight")
        with self.assertRaisesMessage(ValidationError, "A step a vendor does is photographed by nobody here"):
            outside.save()


class WhatAPhotoRefusesTests(PhotoTestCase):
    def test_a_check_the_step_does_not_ask_and_a_file_that_is_not_a_photo(self):
        with self.assertRaisesMessage(ValidationError, "asks no check 'Bale strap'; it asks " f"{FIRST}, {SELVEDGE}."):
            self.take("Bale strap")
        with self.assertRaisesMessage(ValidationError, "is named .jpg and is not one inside"):
            self.take(upload=SimpleUploadedFile("first.jpg", b"%PDF-1.4 not a photo"))
        with self.assertRaisesMessage(ValidationError, "A photo check is kept as .jpg, .jpeg, .png; 'first.pdf' is not."):
            self.take(upload=SimpleUploadedFile("first.pdf", b"%PDF-1.4"))
        with self.assertRaisesMessage(ValidationError, "'first.png' is empty."):
            self.take(upload=SimpleUploadedFile("first.png", b""))
        with self.assertRaisesMessage(ValidationError, "Take the photo first."):
            take_photo(self.operation, FIRST, None, self.operator)
        gone = self.employee("EMP-0999", "Left", termination_date=datetime.date(2026, 5, 31),
                             employment_status="terminated")
        with self.assertRaisesMessage(ValidationError, "is not employed on 01 Jun 2026"):
            self.take(taken_by=gone)
        self.assertFalse(PhotoCheck.objects.exists())

    def test_one_standing_photo_a_check_and_only_while_the_run_is_released(self):
        first = self.take()
        with self.assertRaisesMessage(ValidationError, f"'{FIRST}' on {self.run.number} is already taken; void"):
            self.take()
        self.take(SELVEDGE)
        self.run.close(TODAY)
        with self.assertRaisesMessage(ValidationError, "is closed; reopen it before voiding a photo it was closed on"):
            first.void("Blurred")
        self.run.reopen(TODAY)
        first.void("Blurred")
        self.run.cancel()
        with self.assertRaisesMessage(ValidationError, "is cancelled; a photo check is taken while the run is released"):
            self.take()

    def test_kept_as_taken_never_deleted_and_voided_once_saying_why(self):
        photo = self.take()
        fresh = PhotoCheck.objects.get(pk=photo.pk)
        fresh.check_name = SELVEDGE
        with self.assertRaisesMessage(ValidationError, "A photo is kept as it was taken"):
            fresh.save()
        with self.assertRaisesMessage(ValidationError, "is not deleted; void it, saying why"):
            photo.delete()
        with self.assertRaisesMessage(ValidationError, "Say why the photo is voided."):
            photo.void("  ")
        photo.void("Blurred")
        with self.assertRaisesMessage(ValidationError, "is already void."):
            photo.void("Again")

    def test_the_run_is_not_closed_while_a_check_is_untaken(self):
        self.take()
        # Both places a check is taken (O818): said to the supervisor who is refused at the office screen.
        with self.assertRaisesMessage(ValidationError, f"is not closed while its photo checks are not all taken: "
                                                       f"10 Weave: {SELVEDGE}. Take them at the station that serves "
                                                       "the machine, or on the run's page in the office."):
            self.run.close(TODAY)


class ARunReadsWhatItWasReleasedWithTests(PhotoTestCase):
    def test_copied_at_release_taken_voided_taken_again_and_closed(self):
        self.assertEqual((self.operation.instructions, self.operation.photo_checks), (SAID, f"{FIRST}\n{SELVEDGE}"))
        self.step.photo_checks = "Something new"
        self.step.save()
        self.operation.refresh_from_db()
        self.assertEqual(self.operation.photo_checks, f"{FIRST}\n{SELVEDGE}")
        self.assertEqual([check for _, check in checks_untaken(self.run)], [FIRST, SELVEDGE])
        first = self.take()
        self.assertEqual((first.taken_by, first.station, first.machine, first.taken_at),
                         (self.operator, self.station, self.l17, at(TODAY, 9, 15)))
        self.assertTrue(first.photo.name.startswith(f"photo-checks/{self.run.pk}/"))
        self.assertEqual([check for _, check in checks_untaken(self.run)], [SELVEDGE])
        first.void("Blurred")
        self.assertEqual([check for _, check in checks_untaken(self.run)], [FIRST, SELVEDGE])
        self.take()
        self.take(SELVEDGE)
        self.assertEqual(checks_untaken(self.run), [])
        self.run.close(TODAY)
        self.assertEqual(PhotoCheck.objects.filter(voided_at__isnull=True).count(), 2)
        self.assertEqual(PhotoCheck.objects.get(voided_at__isnull=False).void_reason, "Blurred")


class AtTheStationTests(PhotoTestCase):
    def setUp(self):
        super().setUp()
        device = User.objects.create_user("station-lx1")
        device.user_permissions.add(Permission.objects.get(codename="weigh_at_station"))
        self.client = APIClient()
        self.client.force_authenticate(device)
        self.pin = self.operator.issue_pin()
        self.base = f"/api/manufacturing/stations/{self.station.code}/"

    def test_the_loom_shows_the_step_and_a_photo_is_sent_as_a_form(self):
        body = {"loom": "L-17", "operation": self.operation.pk, "check": FIRST, "photo": png()}
        refused = self.client.post(f"{self.base}photo-check/", body, format="multipart")
        self.assertEqual((refused.status_code, refused.data), (400, ["Sign in with your PIN first."]))
        self.client.post(f"{self.base}sign-in/", {"pin": self.pin}, format="json")
        steps = self.client.get(f"{self.base}looms/L-17/").json()["steps"]
        self.assertEqual(steps, [{"operation": self.operation.pk, "sequence": 10, "name": "Weave", "instructions": SAID,
                                  "checks": [{"check": FIRST, "taken": False, "taken_at": None, "taken_by": None},
                                             {"check": SELVEDGE, "taken": False, "taken_at": None,
                                              "taken_by": None}]}])
        other = self.released_run()
        wrong = self.client.post(f"{self.base}photo-check/",
                                 {**body, "photo": png(), "operation": other.operations.get().pk}, format="multipart")
        self.assertEqual(wrong.status_code, 400)
        other.cancel()
        not_served = self.client.post(f"{self.base}photo-check/", {**body, "photo": png(), "loom": "L-30"},
                                      format="multipart")
        self.assertEqual((not_served.status_code, not_served.data), (400, ["LX-1 does not serve L-30."]))
        sent = self.client.post(f"{self.base}photo-check/", {**body, "photo": png()}, format="multipart")
        self.assertEqual(sent.status_code, 201, sent.content)
        self.assertEqual((sent.data["check"], sent.data["run"]), (FIRST, self.run.number))
        self.assertEqual([(c["check"], c["taken"]) for c in sent.data["steps"][0]["checks"]],
                         [(FIRST, True), (SELVEDGE, False)])
        self.assertEqual(sent.data["steps"][0]["checks"][0]["taken_by"], {"number": "EMP-0142", "name": "Operator"})
        again = self.client.post(f"{self.base}photo-check/", {**body, "photo": png()}, format="multipart")
        self.assertEqual(again.status_code, 400)
        self.assertIn("is already taken", str(again.data))
        self.assertEqual(self.client.get("/api/manufacturing/photo-checks/").status_code, 403)


class InTheOfficeTests(PhotoTestCase):
    URL = "/api/manufacturing/photo-checks/"

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_supervisor_sees_and_voids_the_engineer_only_sees_the_rep_neither(self):
        photo = self.take()
        floor, engineer, rep = (self.as_(role) for role in ("Production Supervisor", "Process Engineer", "Sales Rep"))
        self.assertEqual(rep.get(self.URL).status_code, 403)
        due = floor.get(f"{self.URL}due/", {"work_order": self.run.pk}).json()
        self.assertEqual([(row["check"], row["state"], row["photo"]) for row in due],
                         [(FIRST, "taken", photo.pk), (SELVEDGE, "due", None)])
        image = engineer.get(f"{self.URL}{photo.pk}/photo/")
        self.assertEqual((image.status_code, image["Content-Type"]), (200, "image/png"))
        self.assertEqual(b"".join(image.streaming_content), png_bytes())
        self.assertEqual(engineer.post(f"{self.URL}{photo.pk}/void/", {"reason": "Blurred"},
                                       format="json").status_code, 403)
        self.assertEqual(floor.patch(f"{self.URL}{photo.pk}/", {"check_name": SELVEDGE}, format="json").status_code, 405)
        self.assertEqual(floor.delete(f"{self.URL}{photo.pk}/").status_code, 403)  # nobody holds delete_photocheck
        voided = floor.post(f"{self.URL}{photo.pk}/void/", {"reason": "Blurred"}, format="json")
        self.assertEqual((voided.status_code, voided.data["state"], voided.data["void_reason"]), (200, "void", "Blurred"))
        self.assertEqual(engineer.get(self.URL, {"voided_at__isnull": "true"}).json(), [])
        # The step's words are the engineer's to write, and reach the runs released after.
        changed = engineer.patch(f"/api/manufacturing/routing-operations/{self.step.pk}/",
                                 {"photo_checks": f"{FIRST}\nBale strap"}, format="json")
        self.assertEqual((changed.status_code, changed.data["photo_checks"]), (200, f"{FIRST}\nBale strap"))
        self.assertEqual(floor.patch(f"/api/manufacturing/routing-operations/{self.step.pk}/",
                                     {"instructions": "x"}, format="json").status_code, 403)
        self.assertEqual(self.run.operations.get().photo_checks, f"{FIRST}\n{SELVEDGE}")


class AStepThatNeverRanTests(PhotoTestCase):
    """
    Review of L11 (probe calc_review_w2-mfg/probe_photo.py): a close asked for every check of every step, steps that
    never ran included, and once material is drawn a run is not cancelled. A run abandoned before its photographed
    step could be neither closed nor cancelled, its work in progress held for good, and the only way out was a
    photograph of a step that never happened.
    """

    def draw_warp(self):
        from .orders import MaterialIssue, MaterialIssueLine

        issue = MaterialIssue.objects.create(work_order=self.run, issue_date=TODAY, warehouse=self.plant)
        MaterialIssueLine.objects.create(issue=issue, item=self.spec.warp_tape.tape_item, quantity=Decimal("100"),
                                         uom=self.kg, line_number=1)
        issue.post()

    def test_a_run_abandoned_before_its_photographed_step_is_closed(self):
        self.draw_warp()
        self.assertEqual(self.run.unaccounted(), Decimal("12000.00"))  # 100 kg of warp at 120
        self.assertEqual(checks_owed(self.run), [])
        self.assertEqual([check for _, check in checks_untaken(self.run)], [FIRST, SELVEDGE])
        self.run.close(TODAY)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, "closed")

    def test_a_step_that_ran_owes_every_check(self):
        self.draw_warp()
        self.weigh()
        with self.assertRaisesMessage(ValidationError, f"is not closed while its photo checks are not all taken: "
                                                       f"10 Weave: {FIRST}; 10 Weave: {SELVEDGE}."):
            self.run.close(TODAY)


class ASectionNoStationServesTests(PhotoTestCase):
    def test_its_steps_ask_no_photo(self):
        from .orders import WorkCentre

        printing = WorkCentre.objects.create(code="PRINT", name="Printing")
        Machine.objects.create(work_centre=printing, code="PR-1")
        printed = RoutingOperation(routing=self.step.routing, sequence=20, name="Print", work_centre=printing,
                                   setup_minutes=Decimal("0"), units_per_hour=Decimal("40"), rate_uom=self.kg,
                                   photo_checks="Registration")
        with self.assertRaisesMessage(ValidationError, "No station serves PRINT, so nobody can take a photo at "
                                                       "20 Print. Set up a station for its machines first"):
            printed.save()

    def test_a_run_is_not_released_on_a_step_whose_station_has_gone(self):
        # The station taken off the looms after the step was written: a run released on it could never be closed.
        self.run.cancel()
        self.station.machines.clear()
        with self.assertRaisesMessage(ValidationError, "No station serves WEAVE, so nobody can take a photo at "
                                                       "10 Weave."):
            self.released_run()


class WhereNoStationCanTakeItTests(PhotoTestCase):
    """
    O818, O819: a run is not closed until each step that ran has its photos, and a photo could be taken only at a
    station, for the run station.run_on picks. Two released runs on one weaving bank, neither naming a loom: run_on
    refuses, neither run's photo can be taken, and neither closes until a loom is assigned. A loom moved off its
    station after release: the run owes photos nobody can take. The supervisor takes them in the office, naming who
    took each; asked the same questions as a station's photo.
    """

    URL = "/api/manufacturing/photo-checks/take/"

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client, user

    def form(self, check=FIRST, **extra):
        return {"operation": self.operation.pk, "check": check, "taken_by": self.operator.pk,
                "photo": extra.pop("photo", None) or png(), **extra}

    def test_two_runs_on_one_bank_have_their_photos_taken_in_the_office(self):
        from .station import run_on

        other = self.released_run()
        with self.assertRaisesMessage(ValidationError, "L-17 is on 2 released runs"):
            run_on(self.l17)
        floor, supervisor = self.as_("Production Supervisor")
        first = floor.post(self.URL, self.form(), format="multipart")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual((first.data["run"], first.data["check_name"], first.data["taken_by"], first.data["station"],
                          first.data["machine"]), (self.run.number, FIRST, self.operator.pk, None, None))
        second = floor.post(self.URL, self.form(SELVEDGE, machine=self.l20.pk), format="multipart")
        self.assertEqual((second.status_code, second.data["machine_code"]), (201, "L-20"))
        self.assertEqual(PhotoCheck.objects.get(pk=second.data["id"]).created_by, supervisor)
        self.assertEqual((checks_owed(self.run), checks_untaken(self.run)), ([], []))
        self.assertEqual([check for _, check in checks_untaken(other)], [FIRST, SELVEDGE])

    def test_a_loom_taken_off_its_station_after_release_is_photographed_in_the_office(self):
        self.station.machines.clear()
        floor, _supervisor = self.as_("Production Supervisor")
        for check in (FIRST, SELVEDGE):
            self.assertEqual(floor.post(self.URL, self.form(check), format="multipart").status_code, 201)
        self.assertEqual(checks_untaken(self.run), [])

    def test_what_the_office_may_not_send(self):
        floor, _supervisor = self.as_("Production Supervisor")
        engineer, _ = self.as_("Process Engineer")
        self.assertEqual(engineer.post(self.URL, self.form(), format="multipart").status_code, 403)
        for body, words in (
                (self.form("Bale strap"), "asks no check 'Bale strap'"),
                (self.form(photo=SimpleUploadedFile("first.pdf", b"%PDF-1.4")), "is kept as"),
                (self.form(machine=Machine.objects.create(work_centre=self.station_less_centre(), code="PR-1").pk),
                 "PR-1 is not in"),
                ({**self.form(), "station": self.station.pk}, "station")):
            refused = floor.post(self.URL, body, format="multipart")
            self.assertEqual(refused.status_code, 400, (words, refused.content))
            self.assertIn(words, refused.content.decode())
        gone = self.employee("EMP-0999", "Left in May", termination_date=datetime.date(2026, 5, 15),
                             employment_status="terminated")
        refused = floor.post(self.URL, self.form(taken_by=gone.pk), format="multipart")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("is not employed on 01 Jun 2026", refused.content.decode())
        self.assertEqual(PhotoCheck.objects.count(), 0)

    def test_taken_again_after_a_void_and_never_twice(self):
        floor, supervisor = self.as_("Production Supervisor")
        made = floor.post(self.URL, self.form(), format="multipart")
        twice = floor.post(self.URL, self.form(), format="multipart")
        self.assertEqual(twice.status_code, 400)
        self.assertIn("is already taken; void that photo", twice.content.decode())
        self.assertEqual(floor.post(f"/api/manufacturing/photo-checks/{made.data['id']}/void/",
                                    {"reason": "The wrong roll"}, format="json").status_code, 200)
        self.assertEqual(floor.post(self.URL, self.form(), format="multipart").status_code, 201)
        self.run.cancel()
        refused = floor.post(self.URL, self.form(SELVEDGE), format="multipart")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("a photo check is taken while the run is released", refused.content.decode())

    def station_less_centre(self):
        from .orders import WorkCentre

        return WorkCentre.objects.create(code="PRINT", name="Printing")
