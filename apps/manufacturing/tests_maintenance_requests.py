"""
Faults the floor reports (L11), from calc_w2-mfg/l11_floor.py: EMP-0142 at LX-1 reports L-17's warp let-off
squealing at 10:42 on 1 June 2026. Taken up, it is a job on L-17 with those words; the job cancelled leaves it open;
taken up again and done, it is done. Declined, the decline undone, withdrawn. Refusals first.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .machines import Machine
from .maintenance import MaintenanceJob
from .maintenance_requests import MaintenanceRequest, RequestState, raise_request
from .tests_orders import TODAY
from .tests_station import StationTestCase, at

SQUEAL = "Warp let-off squealing"


class RequestTestCase(StationTestCase):
    def setUp(self):
        super().setUp()
        clock = patch("django.utils.timezone.now", return_value=at(TODAY, 10, 42))
        clock.start()
        self.addCleanup(clock.stop)

    def reported(self, fault=SQUEAL, machine=None, **extra):
        return raise_request(machine or self.l17, self.operator, fault, station=self.station, **extra)


class WhatARequestRefusesTests(RequestTestCase):
    def test_nothing_said_a_loom_the_station_does_not_serve_and_someone_not_employed(self):
        with self.assertRaisesMessage(ValidationError, "Say what is wrong with it."):
            self.reported("   ")
        l30 = Machine.objects.create(work_centre=self.centre, code="L-30")
        with self.assertRaisesMessage(ValidationError, "LX-1 does not serve L-30."):
            self.reported(machine=l30)
        gone = self.employee("EMP-0999", "Left", termination_date=datetime.date(2026, 5, 31),
                             employment_status="terminated")
        with self.assertRaisesMessage(ValidationError, "is not employed on 01 Jun 2026"):
            raise_request(self.l17, gone, SQUEAL, station=self.station)
        self.assertFalse(MaintenanceRequest.objects.exists())

    def test_what_was_said_is_never_rewritten_and_never_deleted(self):
        row = self.reported(machine_stopped=True)
        self.assertEqual((row.fault, row.machine_stopped, row.raised_at), (SQUEAL, True, at(TODAY, 10, 42)))
        for field, value in (("fault", "Warp let-off noisy"), ("machine", self.l20), ("machine_stopped", False)):
            fresh = MaintenanceRequest.objects.get(pk=row.pk)
            setattr(fresh, field, value)
            with self.subTest(field), self.assertRaisesMessage(ValidationError, "kept as it was said"):
                fresh.save()
        with self.assertRaisesMessage(ValidationError, "withdraw it, saying why. It is not deleted."):
            row.delete()
        self.assertEqual(MaintenanceRequest.objects.get().fault, SQUEAL)

    def test_taken_up_only_when_open_and_not_before_it_was_reported(self):
        row = self.reported()
        with self.assertRaisesMessage(ValidationError, "the job is not due before"):
            row.take_up(datetime.date(2026, 5, 31), Decimal("60"))
        row.take_up(TODAY, Decimal("60"))
        with self.assertRaisesMessage(ValidationError, "is in hand; only an open request is taken up"):
            row.take_up(TODAY, Decimal("60"))
        with self.assertRaisesMessage(ValidationError, "is in hand; only an open request is declined"):
            row.decline("Not a fault")
        with self.assertRaisesMessage(ValidationError, "on the board; cancel the job first"):
            row.withdraw("Raised on the wrong loom")
        self.assertEqual(MaintenanceJob.objects.count(), 1)

    def test_declined_and_withdrawn_say_why_and_end_what_may_follow(self):
        row = self.reported()
        with self.assertRaisesMessage(ValidationError, "Say why, so whoever reported it is told."):
            row.decline("  ")
        with self.assertRaisesMessage(ValidationError, "was not declined"):
            row.undo_decline()
        row.decline("Same as the request at 09:10")
        self.assertEqual(row.state(), RequestState.DECLINED)
        with self.assertRaisesMessage(ValidationError, "is declined; only an open request is taken up"):
            row.take_up(TODAY, Decimal("60"))
        row.undo_decline()
        self.assertEqual((row.state(), row.declined_reason), (RequestState.OPEN, ""))
        with self.assertRaisesMessage(ValidationError, "Say why it is withdrawn."):
            row.withdraw("")
        row.withdraw("Raised on the wrong loom")
        self.assertEqual(row.state(), RequestState.WITHDRAWN)
        for attempt in (lambda: row.take_up(TODAY, Decimal("60")), lambda: row.decline("x"),
                        row.undo_decline, lambda: row.withdraw("again")):
            with self.assertRaises(ValidationError):
                attempt()
        self.assertFalse(MaintenanceJob.objects.exists())


class ARequestsLifeIsReadOffItsJobTests(RequestTestCase):
    def test_taken_up_cancelled_taken_up_again_and_done(self):
        row = self.reported()
        self.assertEqual(row.state(), RequestState.OPEN)
        job = row.take_up(TODAY, Decimal("60"), technician=self.supervisor)
        self.assertEqual((job.machine, job.work_centre, job.fault, job.due_on, job.planned_minutes, job.technician),
                         (self.l17, self.centre, SQUEAL, TODAY, Decimal("60"), self.supervisor))
        self.assertEqual(job.notes, "Reported by EMP-0142 at 01 Jun 2026 10:42")
        self.assertEqual(MaintenanceRequest.objects.get().state(), RequestState.IN_HAND)

        job.cancel("Fitter found nothing wrong yet")
        row = MaintenanceRequest.objects.get()
        self.assertEqual(row.state(), RequestState.OPEN)
        second = row.take_up(TODAY, Decimal("60"))
        self.assertNotEqual(second.pk, job.pk)
        second.complete(on_date=TODAY, minutes=Decimal("45"))
        row = MaintenanceRequest.objects.get()
        self.assertEqual((row.state(), row.job, row.job.actual_minutes), (RequestState.DONE, second, Decimal("45.00")))
        with self.assertRaisesMessage(ValidationError, "is done; there is nothing to withdraw"):
            row.withdraw("late")
        second.reopen("Completed on the wrong loom")
        self.assertEqual(MaintenanceRequest.objects.get().state(), RequestState.IN_HAND)

    def test_a_job_deleted_leaves_it_open(self):
        row = self.reported()
        row.take_up(TODAY, Decimal("60")).delete()
        row = MaintenanceRequest.objects.get()
        self.assertEqual((row.job, row.state()), (None, RequestState.OPEN))

    def test_a_cancel_seen_under_the_lock_not_from_the_object_in_hand(self):
        row = self.reported()
        job = row.take_up(TODAY, Decimal("60"))
        MaintenanceJob.objects.get(pk=job.pk).cancel("Raised twice")
        # `row` still holds the job as it was, open; the decline reads it again under its lock.
        row.decline("Not a fault after all")
        self.assertEqual(MaintenanceRequest.objects.get().state(), RequestState.DECLINED)


class FromTheStationTests(RequestTestCase):
    def setUp(self):
        super().setUp()
        device = User.objects.create_user("station-lx1")
        device.user_permissions.add(Permission.objects.get(codename="weigh_at_station"))
        self.client = APIClient()
        self.client.force_authenticate(device)
        self.pin = self.operator.issue_pin()
        self.base = f"/api/manufacturing/stations/{self.station.code}/"

    def test_reported_with_a_pin_on_a_loom_it_serves(self):
        body = {"machine": "L-17", "fault": SQUEAL, "stopped": "true"}
        refused = self.client.post(f"{self.base}maintenance-request/", body, format="json")
        self.assertEqual((refused.status_code, refused.data), (400, ["Sign in with your PIN first."]))
        self.client.post(f"{self.base}sign-in/", {"pin": self.pin}, format="json")
        wrong = self.client.post(f"{self.base}maintenance-request/", {**body, "machine": "L-30"}, format="json")
        self.assertEqual((wrong.status_code, wrong.data), (400, ["LX-1 does not serve L-30."]))
        blank = self.client.post(f"{self.base}maintenance-request/", {**body, "fault": " "}, format="json")
        self.assertEqual(blank.status_code, 400)
        self.assertIn("Say what is wrong with it.", str(blank.data))
        made = self.client.post(f"{self.base}maintenance-request/", body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual({key: made.data[key] for key in ("machine", "fault", "state")},
                         {"machine": "L-17", "fault": SQUEAL, "state": "open"})
        row = MaintenanceRequest.objects.get()
        self.assertEqual((row.raised_by, row.station, row.machine_stopped), (self.operator, self.station, True))
        shown = self.client.get(self.base).json()["requests"]
        self.assertEqual([(r["machine"], r["fault"], r["state"]) for r in shown], [("L-17", SQUEAL, "open")])
        row.withdraw("Raised twice")
        self.assertEqual(self.client.get(self.base).json()["requests"], [])
        # The tablet's login reads nothing of the office's list.
        self.assertEqual(self.client.get("/api/manufacturing/maintenance-requests/").status_code, 403)


class TheOfficeOverTheApiTests(RequestTestCase):
    URL = "/api/manufacturing/maintenance-requests/"

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_maintenance_takes_up_and_declines_the_supervisor_raises_and_withdraws(self):
        fitter, floor, engineer = (self.as_(role) for role in
                                   ("Maintenance", "Production Supervisor", "Process Engineer"))
        self.assertEqual(engineer.get(self.URL).status_code, 403)
        raised = floor.post(self.URL, {"machine": self.l20.pk, "raised_by": self.operator.pk,
                                       "fault": "Weft breaking every few metres"}, format="json")
        self.assertEqual(raised.status_code, 201, raised.content)
        self.assertEqual((raised.data["state"], raised.data["station_code"], raised.data["raised_by_name"]),
                         ("open", "", "EMP-0142 · Operator"))
        url = f"{self.URL}{raised.data['id']}/"
        # Never rewritten: a role that may correct one is offered no PATCH; nobody may delete one.
        self.assertEqual(floor.patch(url, {"fault": "x"}, format="json").status_code, 405)
        self.assertEqual(fitter.delete(url).status_code, 403)

        self.assertEqual(engineer.post(f"{url}take-up/", {"due_on": "2026-06-01", "planned_minutes": "60"},
                                       format="json").status_code, 403)
        bad = fitter.post(f"{url}take-up/", {"due_on": "2026-06-01", "planned_minutes": "sixty"}, format="json")
        self.assertEqual(bad.status_code, 400)
        taken = fitter.post(f"{url}take-up/", {"due_on": "2026-06-01", "planned_minutes": "60",
                                               "technician": self.supervisor.pk}, format="json")
        self.assertEqual(taken.status_code, 201, taken.content)
        self.assertEqual((taken.data["state"], taken.data["job_due_on"]), ("in_hand", "2026-06-01"))
        job = MaintenanceJob.objects.get(pk=taken.data["job"])
        self.assertEqual((job.fault, job.machine, job.created_by.username), (
            "Weft breaking every few metres", self.l20, "Maintenance"))
        refused = floor.post(f"{url}withdraw/", {"reason": "Raised twice"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("cancel the job first", str(refused.data))

        other = raise_request(self.l17, self.operator, SQUEAL, station=self.station)
        other_url = f"{self.URL}{other.pk}/"
        declined = fitter.post(f"{other_url}decline/", {"reason": "Same as the request at 09:10"}, format="json")
        self.assertEqual((declined.status_code, declined.data["state_label"]), (200, "Declined"))
        undone = fitter.post(f"{other_url}undo-decline/", {}, format="json")
        self.assertEqual((undone.status_code, undone.data["state"]), (200, "open"))
        withdrawn = floor.post(f"{other_url}withdraw/", {"reason": "Raised on the wrong loom"}, format="json")
        self.assertEqual((withdrawn.status_code, withdrawn.data["state"], withdrawn.data["withdrawn_reason"]),
                         (200, "withdrawn", "Raised on the wrong loom"))
        listed = fitter.get(self.URL, {"withdrawn_at__isnull": "true"}).json()
        self.assertEqual([row["machine_code"] for row in listed], ["L-20"])
