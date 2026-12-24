"""
O730: goods out for repair on a returnable gate pass are off the shelf and on no shelf anybody picks from; they come
back good to a shelf, damaged to quarantine or written off, and a pass that never comes back is closed as lost, the
loss posted at cost_of_removing. Each has its reverse. Driven through the API as the Security Guard and the Stores
Manager. Numbers worked in /home/user/work/calc_w1-inv/o730_gate.py.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounting.models import Account, AccountType, JournalLine
from apps.core.models import Company

from .adjustments import AdjustmentReason, StockAdjustment
from .gate import GatePass, GatePassLine, PassStatus
from .models import MovementType, StockMovement, Warehouse
from .picking import plan_issue
from .tests_gate import GateTestCase

D = Decimal


class GoodsOutForRepairAreOffTheShelf(GateTestCase):
    def setUp(self):
        super().setUp()
        self.inventory = Account.objects.create(code="1200", name="Stores", account_type=AccountType.ASSET)
        self.scrap = Account.objects.create(code="6400", name="Stock lost and scrapped", account_type=AccountType.EXPENSE)
        Company.objects.update(default_inventory_account=self.inventory)
        self.reason = AdjustmentReason.objects.create(code="LOST", name="Lost or scrapped", account=self.scrap,
                                                      direction="decrease")
        self.rm = Warehouse.objects.create(code="RM", name="Raw material store")
        self.away = self.repair  # GateTestCase's: the plant's one out-for-repair warehouse, and its quarantine bay
        for quantity, cost in (("10", "95"), ("10", "105.40")):
            StockMovement.objects.create(item=self.polymer, warehouse=self.rm, uom=self.kg, quantity=D(quantity),
                                         movement_type=MovementType.RECEIPT, unit_cost=D(cost),
                                         value=D(quantity) * D(cost), occurred_at=timezone.now())

    def shelf(self, warehouse):
        held, worth = self.polymer._replay_valuation(warehouse)
        return held, worth.quantize(D("0.01"))

    def balance(self, account):
        return sum((row.debit - row.credit for row in JournalLine.objects.filter(account=account, entry__posted=True)),
                   D("0"))

    def out_on_foot(self, quantity="6"):
        made = GatePass.objects.create(kind="returnable", party_name="Shree Rewinding Works", from_warehouse=self.rm,
                                       expected_return_date=timezone.localdate() + datetime.timedelta(days=7))
        GatePassLine.objects.create(gate_pass=made, item=self.polymer, quantity=D(quantity))
        self.ok(self.stores.post(f"/api/inventory/gate-passes/{made.pk}/approve/"))
        self.ok(self.guard.post(f"/api/inventory/gate-passes/{made.pk}/leave/"))
        return made, made.lines.get()

    def back(self, client, made, line, quantity, **fields):
        return client.post(f"/api/inventory/gate-passes/{made.pk}/returned/",
                           {"line": line.pk, "quantity": quantity, **fields}, format="json")

    def test_out_back_lost_and_found_each_with_its_reverse(self):
        made, line = self.out_on_foot()
        self.assertEqual(GatePass.objects.get(pk=made.pk).repair_warehouse, self.away, "the plant's one, as approved")
        # Out: off the shelf it left, on the out-for-repair one, and nobody picks it there.
        self.assertEqual(self.shelf(self.rm), (D("14"), D("1402.80")))
        self.assertEqual(self.shelf(self.away), (D("6"), D("601.20")))
        self.assertEqual((self.polymer.available_at(self.rm), self.polymer.available_at(self.away)), (D("14"), 0))
        with self.assertRaisesMessage(ValidationError, "nothing is picked or issued from it"):
            plan_issue(self.polymer, self.away, D("1"))

        good = self.ok(self.back(self.guard, made, line, "2"))
        damaged = self.back(self.guard, made, line, "1", condition="damaged", note="bearing seized")
        self.assertIn("quarantine warehouse", str(damaged.data), "damaged goes somewhere said")
        self.ok(self.back(self.guard, made, line, "1", condition="damaged", note="bearing seized",
                          warehouse=self.qc.pk))
        refused = self.back(self.guard, made, line, "1", condition="damaged", note="cracked", reason=self.reason.pk)
        self.assertIn("somebody who may write stock off", str(refused.data), "the guard does not write stock off")
        self.ok(self.back(self.stores, made, line, "1", condition="damaged", note="cracked", reason=self.reason.pk))
        self.assertEqual(self.shelf(self.rm), (D("16"), D("1603.20")))
        self.assertEqual(self.shelf(self.qc), (D("1"), D("100.20")))
        self.assertEqual(self.shelf(self.away), (D("2"), D("200.40")))
        self.assertEqual((self.balance(self.scrap), self.balance(self.inventory)), (D("100.20"), D("-100.20")))

        # The reverse of the good return: out again, from the shelf it went to.
        entry = good["lines"][0]["returns"][0]["id"]
        self.ok(self.guard.post(f"/api/inventory/gate-passes/{made.pk}/cancel-return/",
                                {"entry": entry, "reason": "booked on the wrong pass"}, format="json"))
        self.assertEqual(self.shelf(self.rm), (D("14"), D("1402.80")))
        self.assertEqual(self.shelf(self.away), (D("4"), D("400.80")))

        # Not coming back: the 4 still out written off at what the out-for-repair shelf holds them at.
        url = f"/api/inventory/gate-passes/{made.pk}/close-lost/"
        self.assertEqual(self.guard.post(url, {"reason": self.reason.pk, "note": "repairer shut"},
                                         format="json").status_code, 403)
        closed = self.ok(self.stores.post(url, {"reason": self.reason.pk, "note": "repairer shut"}, format="json"))
        self.assertEqual((closed["status"], closed["lines"][0]["outstanding"]), ("lost", D("0")))
        loss = StockAdjustment.objects.get(number=closed["losses"][0]["adjustment_number"])
        self.assertEqual(loss.total_value(), D("-400.80"))
        self.assertEqual(self.shelf(self.away), (D("0"), D("0.00")))
        self.assertEqual((self.balance(self.scrap), self.balance(self.inventory)), (D("501.00"), D("-501.00")))
        with self.assertRaisesMessage(ValidationError, "undo it there"):
            loss.void()
        refused = self.back(self.guard, made, line, "1")
        self.assertIn("closed as lost", str(refused.data))

        # Found: the write-off voided, the goods out on the pass again, and they come back.
        found = self.ok(self.stores.post(f"/api/inventory/gate-passes/{made.pk}/reopen/",
                                         {"reason": "repairer reopened"}, format="json"))
        self.assertEqual((found["status"], found["lines"][0]["outstanding"]), ("out", D("4")))
        self.assertEqual(self.shelf(self.away), (D("4"), D("400.80")))
        self.assertEqual((self.balance(self.scrap), self.balance(self.inventory)), (D("100.20"), D("-100.20")))
        self.ok(self.back(self.guard, made, line, "4"))
        self.assertEqual(GatePass.objects.get(pk=made.pk).status, PassStatus.RETURNED)
        self.assertEqual(self.shelf(self.rm), (D("18"), D("1803.60")))
        # What the company holds: 2,004.00 received less the 100.20 written off, on its shelves.
        total = sum((self.shelf(place)[1] for place in (self.rm, self.qc, self.away)), D("0"))
        self.assertEqual(total, D("1903.80"))

    def test_a_pass_with_stock_says_its_shelf_and_takes_no_more_than_is_there(self):
        made = GatePass.objects.create(kind="returnable", party_name="X",
                                       expected_return_date=timezone.localdate() + datetime.timedelta(days=7))
        GatePassLine.objects.create(gate_pass=made, item=self.polymer, quantity=D("25"))
        with self.assertRaisesMessage(ValidationError, "Say which warehouse the items leave"):
            made.approve(self.stores.user)
        GatePass.objects.filter(pk=made.pk).update(from_warehouse=self.rm)
        with self.assertRaisesMessage(ValidationError, "only 20 at"):
            GatePass.objects.get(pk=made.pk).approve(self.stores.user)
        GatePass.objects.filter(pk=made.pk).update(from_warehouse=self.away)
        with self.assertRaisesMessage(ValidationError, "is not a shelf goods are sent out from"):
            GatePass.objects.get(pk=made.pk).approve(self.stores.user)

    def test_the_out_for_repair_shelf_is_moved_only_by_its_passes(self):
        from .transfers import StockTransfer, StockTransferLine

        self.out_on_foot()
        transfer = StockTransfer.objects.create(transfer_date=timezone.localdate(), from_warehouse=self.away,
                                                to_warehouse=self.rm)
        StockTransferLine.objects.create(transfer=transfer, item=self.polymer, uom=self.kg, quantity=D("1"))
        with self.assertRaisesMessage(ValidationError, "they move on their gate pass"):
            transfer.post()
        self.away.is_out_for_repair = False
        with self.assertRaisesMessage(ValidationError, "whether it holds goods out for repair cannot change"):
            self.away.save()

    def test_an_asset_closed_lost_then_disposed_of_does_not_go_out_again(self):
        lathe = self.asset()
        made = GatePass.objects.create(kind="returnable", party_name="Shree Rewinding Works",
                                       expected_return_date=timezone.localdate() + datetime.timedelta(days=7))
        GatePassLine.objects.create(gate_pass=made, asset=lathe, quantity=D("1"))
        self.ok(self.stores.post(f"/api/inventory/gate-passes/{made.pk}/approve/"))
        self.ok(self.guard.post(f"/api/inventory/gate-passes/{made.pk}/leave/"))
        closed = self.ok(self.stores.post(f"/api/inventory/gate-passes/{made.pk}/close-lost/",
                                          {"reason": self.reason.pk, "note": "stolen in transit"}, format="json"))
        self.assertEqual((closed["status"], closed["losses"][0]["adjustment"]), ("lost", None), "an asset writes no stock off")
        lathe.dispose(on_date=timezone.localdate(), memo="lost at the repairer")
        refused = self.stores.post(f"/api/inventory/gate-passes/{made.pk}/reopen/", {"reason": "found"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("reverse the disposal", str(refused.data))

    def test_damaged_goods_in_quarantine_are_cleared_to_a_shelf_and_back_out(self):
        made, line = self.out_on_foot()
        back = self.ok(self.back(self.guard, made, line, "1", condition="damaged", note="dented",
                                 warehouse=self.qc.pk))
        entry = back["lines"][0]["returns"][0]["id"]
        url = f"/api/inventory/gate-passes/{made.pk}/clear/"
        self.assertEqual(self.guard.post(url, {"entry": entry}, format="json").status_code, 403,
                         "the guard does not release quarantine")
        refused = self.stores.post(url, {"entry": entry, "warehouse": self.away.pk}, format="json")
        self.assertIn("not a shelf goods are cleared to", str(refused.data))
        self.ok(self.stores.post(url, {"entry": entry}, format="json"))
        self.assertEqual((self.shelf(self.rm), self.shelf(self.qc)), ((D("15"), D("1503.00")), (D("0"), D("0.00"))))
        self.assertEqual(self.stores.post(url, {"entry": entry}, format="json").status_code, 400, "cleared once")
        # The reverse: the return cancelled takes them from the shelf they were cleared to, back out on the pass.
        self.ok(self.guard.post(f"/api/inventory/gate-passes/{made.pk}/cancel-return/",
                                {"entry": entry, "reason": "not ours"}, format="json"))
        self.assertEqual((self.shelf(self.rm), self.shelf(self.away)), ((D("14"), D("1402.80")), (D("6"), D("601.20"))))

    def test_a_return_whose_goods_were_used_since_is_refused_in_words(self):
        made, line = self.out_on_foot("20")
        back = self.ok(self.back(self.guard, made, line, "2"))
        from .adjustments import StockAdjustment, StockAdjustmentLine

        used = StockAdjustment.objects.create(adjustment_date=timezone.localdate(), warehouse=self.rm,
                                              reason=self.reason, memo="burst bags")
        StockAdjustmentLine.objects.create(adjustment=used, item=self.polymer, uom=self.kg, quantity=D("-2"))
        used.post()
        refused = self.guard.post(f"/api/inventory/gate-passes/{made.pk}/cancel-return/",
                                  {"entry": back["lines"][0]["returns"][0]["id"], "reason": "wrong pass"},
                                  format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Only 0 of", str(refused.data))

    def test_the_challan_carries_what_the_goods_left_at(self):
        """
        The 24 December drive (inv3): three heater bands went to a repairer on a returnable pass with Value left
        blank ("Blank: what the stock leaves at"), and the rule 55 challan printed no value: the line's value was
        read only from a move for good, and a returnable pass moves its stock on away_movement. Here 6 kg leave at
        the average of 10 at 95 and 10 at 105.40, 100.20: 601.20.
        """
        import re
        from unittest import mock

        made, line = self.out_on_foot()
        self.assertEqual(GatePassLine.objects.get(pk=line.pk).value_for_the_challan(), D("601.20"))
        with mock.patch("reportlab.rl_config.pageCompression", 0):
            pdf = self.stores.get(f"/api/inventory/gate-passes/{made.pk}/pdf/")
        self.assertEqual(pdf.status_code, 200)
        text = " ".join(t.decode("cp1252", "replace") for t in re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", pdf.content))
        self.assertIn("601.20", text)


class AGatePassLossAboveTheLimitWaitsForApproval(GoodsOutForRepairAreOffTheShelf):
    """
    The review of O730: a pass closed as lost, and damaged goods written off as they came back, skipped the
    company's approval limit (g105), and closing as lost took only the right to approve a pass. Numbers in
    /home/user/work/calc_w1-inv-fix/review_findings.py: 6 out at an average of 100.20 = 601.20; 1 = 100.20.
    """

    def setUp(self):
        super().setUp()
        Company.objects.update(stock_adjustment_approval_above=D("100"))

    def test_lost_above_the_limit_waits_for_the_controller_and_a_return_withdraws_it(self):
        made, line = self.out_on_foot()
        url = f"/api/inventory/gate-passes/{made.pk}/close-lost/"
        body = {"reason": self.reason.pk, "note": "repairer shut"}
        waiting = self.ok(self.stores.post(url, body, format="json"), 202)
        self.assertEqual(waiting["status"], "out")
        draft = StockAdjustment.objects.get(pk=waiting["write_off_waiting"])
        self.assertEqual((draft.posted, draft.worth_now()), (False, D("601.20")))
        self.assertEqual((self.shelf(self.away), self.balance(self.scrap)), ((D("6"), D("601.20")), D("0")))
        # One comes back: the request is withdrawn, and five need approving afresh.
        self.ok(self.back(self.guard, made, line, "1"))
        self.assertIsNone(GatePass.objects.get(pk=made.pk).write_off_waiting_id)
        self.assertFalse(StockAdjustment.objects.filter(pk=draft.pk).exists())
        draft = self.ok(self.stores.post(url, body, format="json"), 202)["write_off_waiting"]
        controller = self.client_as("Controller")
        self.ok(controller.post(f"/api/inventory/stock-adjustments/{draft}/approve/"))
        closed = self.ok(self.stores.post(url, body, format="json"))
        self.assertEqual((closed["status"], closed["write_off_waiting"]), ("lost", None))
        self.assertEqual((self.balance(self.scrap), self.balance(self.inventory)), (D("501.00"), D("-501.00")))
        # The reverse: found, the approved write-off is voided.
        self.ok(self.stores.post(f"/api/inventory/gate-passes/{made.pk}/reopen/", {"reason": "found"},
                                 format="json"))
        self.assertEqual(self.balance(self.scrap), D("0.00"))

    def test_damaged_above_the_limit_goes_to_quarantine_not_written_off_alone(self):
        made, line = self.out_on_foot()
        refused = self.back(self.stores, made, line, "2", condition="damaged", note="cracked", reason=self.reason.pk)
        self.assertEqual(refused.status_code, 400, refused.data)
        self.assertIn("quarantine warehouse", str(refused.data))
        self.assertEqual((self.shelf(self.away), self.balance(self.scrap)), ((D("6"), D("601.20")), D("0")))
        self.assertFalse(StockAdjustment.objects.exists(), "refused, nothing is left behind")
        # Within the limit (one at 100.20 is above 100: raise the limit) it is written off as before.
        Company.objects.update(stock_adjustment_approval_above=D("150"))
        self.ok(self.back(self.stores, made, line, "1", condition="damaged", note="cracked", reason=self.reason.pk))
        self.assertEqual(self.balance(self.scrap), D("100.20"))

    def test_closing_as_lost_needs_the_right_to_write_stock_off(self):
        from django.contrib.auth.models import Permission, User

        made, _line = self.out_on_foot()
        signer = User.objects.create_user("signs_passes_only")
        signer.user_permissions.add(Permission.objects.get(codename="approve_gatepass"))
        signer = User.objects.get(pk=signer.pk)
        with self.assertRaisesMessage(ValidationError, "write stock off"):
            GatePass.objects.get(pk=made.pk).close_lost(self.reason, note="gone", by=signer)


# The parent's tests run once, under it, with no limit.
for _name in [name for name in vars(GoodsOutForRepairAreOffTheShelf) if name.startswith("test")]:
    setattr(AGatePassLossAboveTheLimitWaitsForApproval, _name, None)
