"""
O637, the gate: a return recorded against the wrong line is cancelled, kept, and the motor reads as out again. Its
guard let the three fields its cancellation writes through on any save, so saved again they cleared it, the motor
reading as back while it was out, or rewrote why. Its cancellation is written once, and core's correction_stands
keeps it.
"""
import datetime

from django.core.exceptions import ValidationError
from django.utils import timezone

from .gate import GatePassReturn
from .models import Item
from .tests_gate import GateTestCase


class ACancelledGateReturnStaysCancelledTests(GateTestCase):
    def setUp(self):
        super().setUp()
        self.motor = self.asset()
        self.controller = self.client_as("Controller")
        self.rollers = Item.objects.create(sku="ROLLER", name="Guide roller", uom=self.kg)

    def returnable(self, visit):
        made = self.ok(self.guard.post("/api/inventory/gate-passes/", {
            "kind": "returnable", "party_name": "Shree Rewinding Works", "purpose": "Rewind",
            "expected_return_date": str(timezone.localdate() + datetime.timedelta(days=7)),
            "visit": visit["id"]}, format="json"), 201)
        self.ok(self.guard.post("/api/inventory/gate-pass-lines/", {
            "gate_pass": made["id"], "asset": self.motor.pk, "quantity": "1"}, format="json"), 201)
        return self.ok(self.guard.get(f"/api/inventory/gate-passes/{made['id']}/"))

    def out_on(self):
        return self.ok(self.controller.get(f"/api/assets/assets/{self.motor.pk}/"))["out_on_pass"]

    def test_its_cancellation_is_not_undone_or_reworded_and_the_motor_reads_as_out(self):
        visit = self.visit(purpose="gate_pass")
        made = self.returnable(visit)
        self.ok(self.stores.post(f"/api/inventory/gate-passes/{made['id']}/approve/"))
        self.ok(self.guard.post(f"/api/inventory/gate-visits/{visit['id']}/leave/"))
        [line] = made["lines"]
        back = self.ok(self.guard.post(f"/api/inventory/gate-passes/{made['id']}/returned/",
                                       {"line": line["id"], "quantity": "1"}, format="json"))
        self.assertIsNone(self.out_on())
        [entry] = [e for row in back["lines"] for e in row["returns"]]
        self.ok(self.guard.post(f"/api/inventory/gate-passes/{made['id']}/cancel-return/",
                                {"entry": entry["id"], "reason": "the motor was another"}, format="json"))
        cancelled = GatePassReturn.objects.get(pk=entry["id"])
        for field, value in (("cancelled_at", None), ("cancel_reason", "typed twice")):
            with self.subTest(field=field):
                standing = GatePassReturn.objects.get(pk=entry["id"])
                setattr(standing, field, value)
                with self.assertRaisesMessage(ValidationError, "That return is cancelled already"):
                    standing.save(update_fields=["cancelled_at", "cancel_reason", "updated_at"])
        kept = GatePassReturn.objects.get(pk=entry["id"])
        self.assertEqual((kept.cancelled_at, kept.cancel_reason), (cancelled.cancelled_at, "the motor was another"))
        self.assertEqual(self.out_on()["number"], made["number"])
