"""
The equipment register (L11). Figures from calc_w2-mfg/l11_floor.py: read on 1 June 2026, L-17's warranty to
9 Apr 2027 has 312 days left; the compressor's to 20 Jun 2026 is ending with 19; the old extruder's to 31 Mar 2024
is out (-792); a warranty ending on the day is ending with 0, and one 30 days off is still in.
"""

import datetime
import tempfile

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.attachments import attach
from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .equipment import Equipment, WarrantyStatus, warranties_ending
from .machines import Machine
from .orders import WorkCentre

ON = datetime.date(2026, 6, 1)


# Papers kept in a folder of the run's own, not the tree's media/.
@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="erp-equipment-"))
class RegisterTestCase(TestCase):
    def setUp(self):
        self.weave = WorkCentre.objects.create(code="WEAVE", name="Weaving")
        self.extr = WorkCentre.objects.create(code="EXTR", name="Tape line")
        self.l17 = Machine.objects.create(work_centre=self.weave, code="L-17")
        self.vendor = Party.objects.create(code="V-LOHIA", name="Lohia Corp")
        PartyRoleAssignment.objects.create(party=self.vendor, role=PartyRole.VENDOR)

    def loom(self, **extra):
        return Equipment.objects.create(**{
            "code": "EQ-L17", "name": "Circular loom", "machine": self.l17, "maker": "Lohia",
            "serial_number": "LS-4417", "vendor": self.vendor, "bought_on": datetime.date(2025, 4, 10),
            "installed_on": datetime.date(2025, 4, 20), "warranty_until": datetime.date(2027, 4, 9), **extra})


class WhatTheRegisterRefusesTests(RegisterTestCase):
    def test_a_warranty_ending_before_it_was_bought(self):
        with self.assertRaisesMessage(ValidationError, "before it was bought on 10 Apr 2025"):
            self.loom(warranty_until=datetime.date(2025, 4, 1))
        self.assertFalse(Equipment.objects.exists())

    def test_installed_before_it_was_bought(self):
        with self.assertRaisesMessage(ValidationError, "installed on 05 Apr 2025, before it was bought"):
            self.loom(installed_on=datetime.date(2025, 4, 5))

    def test_one_makers_serial_twice_but_two_blank_serials_pass(self):
        self.loom()
        with self.assertRaisesMessage(ValidationError, "Lohia's serial LS-4417 is already in the register"):
            Equipment.objects.create(code="EQ-L18", name="Loom", maker="Lohia", serial_number=" LS-4417 ")
        # The database holds it too, for a write that goes round save().
        with self.assertRaises(IntegrityError), transaction.atomic():
            Equipment.objects.bulk_create([Equipment(code="EQ-L19", name="Loom", maker="Lohia",
                                                     serial_number="LS-4417")])
        Equipment.objects.create(code="EQ-C1", name="Compressor")
        Equipment.objects.create(code="EQ-C2", name="Compressor")
        self.assertEqual(Equipment.objects.count(), 3)

    def test_a_machine_said_to_stand_in_another_bank(self):
        with self.assertRaisesMessage(ValidationError, "L-17 stands in WEAVE"):
            self.loom(work_centre=self.extr)
        made = self.loom(work_centre=self.weave)
        self.assertEqual(made.stands_in(), self.weave)

    def test_a_second_record_for_one_machine(self):
        self.loom()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Equipment.objects.create(code="EQ-L17B", name="Loom again", machine=self.l17)

    def test_deleted_with_its_papers_kept_but_retired(self):
        loom = self.loom()
        user = User.objects.create_user("fitter")
        attach(loom, SimpleUploadedFile("warranty-card.pdf", b"%PDF-1.4 card"), user)
        with self.assertRaisesMessage(ValidationError, "has papers kept with it; retire it"):
            loom.delete()
        loom.is_active = False
        loom.save()
        self.assertFalse(Equipment.objects.get().is_active)
        spare = Equipment.objects.create(code="EQ-SPARE", name="Spare motor")
        spare.delete()  # nothing kept with it: it goes
        self.assertEqual(Equipment.objects.count(), 1)


class AWarrantyIsReadOnTheDayTests(RegisterTestCase):
    def test_in_ending_out_and_none_on_the_day(self):
        loom = self.loom()
        rows = {
            "EQ-COMP-1": datetime.date(2026, 6, 20), "EQ-EXT-OLD": datetime.date(2024, 3, 31),
            "EQ-CHILLER": None, "EQ-EDGE-30": datetime.date(2026, 7, 1), "EQ-EDGE-29": datetime.date(2026, 6, 30),
            "EQ-TODAY": ON,
        }
        made = {code: Equipment.objects.create(code=code, name=code, warranty_until=until)
                for code, until in rows.items()}
        self.assertEqual(loom.warranty_on(ON), (WarrantyStatus.IN, 312))
        self.assertEqual({code: row.warranty_on(ON) for code, row in made.items()}, {
            "EQ-COMP-1": (WarrantyStatus.ENDING, 19), "EQ-EXT-OLD": (WarrantyStatus.OUT, -792),
            "EQ-CHILLER": (WarrantyStatus.NONE, None), "EQ-EDGE-30": (WarrantyStatus.IN, 30),
            "EQ-EDGE-29": (WarrantyStatus.ENDING, 29), "EQ-TODAY": (WarrantyStatus.ENDING, 0)})
        self.assertEqual(loom.warranty_said(ON), "Under warranty with Lohia Corp until 09 Apr 2027.")
        self.assertEqual(made["EQ-EXT-OLD"].warranty_said(ON), "Out of warranty since 01 Apr 2024.")
        self.assertEqual([row.code for row in warranties_ending(ON)], ["EQ-TODAY", "EQ-COMP-1", "EQ-EDGE-29"])
        made["EQ-COMP-1"].is_active = False
        made["EQ-COMP-1"].save()
        self.assertEqual([row.code for row in warranties_ending(ON)], ["EQ-TODAY", "EQ-EDGE-29"])


class TheRegisterOverTheApiTests(RegisterTestCase):
    URL = "/api/manufacturing/equipment/"

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_kept_by_maintenance_and_read_by_the_floor(self):
        fitter, floor, sales = (self.as_(role) for role in ("Maintenance", "Production Supervisor", "Sales Rep"))
        today = timezone.localdate()
        body = {"code": "EQ-L17", "name": "Circular loom", "machine": self.l17.pk, "maker": "Lohia",
                "model_number": "Lohia 6/1000", "serial_number": "LS-4417", "vendor": self.vendor.pk,
                "bought_on": str(today - datetime.timedelta(days=400)),
                "installed_on": str(today - datetime.timedelta(days=390)),
                "warranty_until": str(today + datetime.timedelta(days=19)),
                "warranty_terms": "Parts and labour", "notes": "Second-hand gearbox fitted"}
        self.assertEqual(floor.post(self.URL, body, format="json").status_code, 403)
        self.assertEqual(sales.get(self.URL).status_code, 403)
        made = fitter.post(self.URL, body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        read = floor.get(f"{self.URL}{made.data['id']}/").json()
        self.assertEqual({key: read[key] for key in ("machine_code", "vendor_name", "stands_in", "warranty",
                                                     "warranty_label", "warranty_days_left", "model_number",
                                                     "warranty_terms", "notes")},
                         {"machine_code": "L-17", "vendor_name": "Lohia Corp", "stands_in": "WEAVE",
                          "warranty": "ending", "warranty_label": "Warranty ending", "warranty_days_left": 19,
                          "model_number": "Lohia 6/1000", "warranty_terms": "Parts and labour",
                          "notes": "Second-hand gearbox fitted"})
        self.assertEqual([row["code"] for row in floor.get(f"{self.URL}warranties-ending/").json()], ["EQ-L17"])
        self.assertEqual(floor.get(f"{self.URL}warranties-ending/", {"within": "10"}).json(), [])
        self.assertEqual(floor.get(f"{self.URL}warranties-ending/", {"within": "ten"}).status_code, 400)

        wrong = fitter.patch(f"{self.URL}{made.data['id']}/", {"work_centre": self.extr.pk}, format="json")
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("L-17 stands in WEAVE", str(wrong.data))
        fixed = fitter.patch(f"{self.URL}{made.data['id']}/", {"serial_number": "LS-4471"}, format="json")
        self.assertEqual((fixed.status_code, fixed.data["serial_number"]), (200, "LS-4471"))

        papers = fitter.post("/api/core/attachments/", {
            "model": "manufacturing.equipment", "id": made.data["id"],
            "file": SimpleUploadedFile("invoice.pdf", b"%PDF-1.4 invoice")}, format="multipart")
        self.assertEqual(papers.status_code, 201, papers.content)
        refused = fitter.delete(f"{self.URL}{made.data['id']}/")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("retire it", str(refused.data))
        self.assertEqual(floor.delete(f"{self.URL}{made.data['id']}/").status_code, 403)
