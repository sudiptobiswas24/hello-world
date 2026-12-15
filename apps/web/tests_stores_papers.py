"""
The stores' papers (g106): what the guard, the driver and the floor carry, none of which printed before. Each is
read as printed (printed_text), and fetched over the API under the record's own read permission.

Figures: a transfer of 10 of 100 held at 5.00 leaves worth 50.00; a gate pass of a motor declared at 25,000.00 and
3 rollers at 600.00 is worth 25,600.00; 5 kg of polymer that left at 95.00 a kg on a pass with no value given
is worth 475.00.
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from apps.gst.tests import gstin
from apps.gst.tests_tax_invoice import printed_text
from apps.inventory.documents import render_gate_pass_pdf, render_transfer_pdf
from apps.inventory.gate import GatePass
from apps.inventory.models import Item, MovementType, StockMovement, Warehouse
from apps.inventory.tests_gate import GateTestCase
from apps.inventory.transfers import StockTransfer, StockTransferLine
from apps.manufacturing.documents import render_issue_pdf
from apps.manufacturing.orders import IssueDirection
from apps.manufacturing.tests_orders import RunTestCase
from apps.purchasing.documents import render_receipt_pdf
from apps.purchasing.tests import PurchasingTestCase


def text(render, *args):
    return " ".join(" ".join(printed_text(render, *args)).split())


class TheGatePass(GateTestCase):
    def setUp(self):
        super().setUp()
        self.motor = self.asset()
        self.rollers = Item.objects.create(sku="ROLLER", name="Guide roller", uom=self.kg, hsn_code="84483990")
        self.consignee = gstin("27AABCS1234R1Z")

    def made(self, **body):
        return self.guard.post("/api/inventory/gate-passes/", {
            "kind": "returnable", "party_name": "Shree Rewinding Works", "purpose": "Rewind",
            "party_address": "Plot 4, MIDC Bhosari\nPune 411026", "party_gstin": self.consignee,
            "expected_return_date": "2026-12-31", **body}, format="json")

    def line(self, gate_pass, **body):
        return self.ok(self.guard.post("/api/inventory/gate-pass-lines/", {"gate_pass": gate_pass["id"], **body},
                                       format="json"), 201)

    def test_a_gstin_that_cannot_be_real_is_refused_beside_its_field(self):
        refused = self.made(party_gstin="27AABCS1234R1Z0")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("party_gstin", refused.data)

    def test_a_value_below_nothing_is_refused(self):
        made = self.ok(self.made(), 201)
        refused = self.guard.post("/api/inventory/gate-pass-lines/", {"gate_pass": made["id"], "item": self.rollers.pk,
                                                                      "quantity": "3", "value": "-1"}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)

    def test_a_returnable_pass_prints_as_the_challan_of_rule_55(self):
        made = self.ok(self.made(), 201)
        self.line(made, asset=self.motor.pk, quantity="1", value="25000")
        self.line(made, item=self.rollers.pk, quantity="3", value="600")
        page = text(render_gate_pass_pdf, GatePass.objects.get(pk=made["id"]))
        for said in ("Returnable Gate Pass", "CONSIGNEE", "Shree Rewinding Works", "Plot 4, MIDC Bhosari",
                     f"GSTIN {self.consignee}", "Purpose Rewind", "Due back by 31 Dec 2026", "84483990",
                     "25,000.00", "600.00", "Value", "25,600.00", "Not a supply"):
            self.assertIn(said, page)
        response = self.guard.get(f"/api/inventory/gate-passes/{made['id']}/pdf/")
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "application/pdf"))

    def test_with_no_value_given_it_prints_what_the_stock_left_at(self):
        made = self.ok(self.made(kind="non_returnable"), 201)
        scrap = Warehouse.objects.create(code="SCR", name="Scrap")
        StockMovement.objects.create(item=self.polymer, warehouse=scrap, uom=self.kg, movement_type=MovementType.ADJUSTMENT,
                                     quantity=Decimal("5"), document_quantity=Decimal("5"), unit_cost=Decimal("95"),
                                     value=Decimal("475"), occurred_at=timezone.now(), reference="ADJ-0")
        out = StockMovement.objects.create(item=self.polymer, warehouse=scrap,
                                           uom=self.kg, movement_type=MovementType.ADJUSTMENT, quantity=Decimal("-5"),
                                           document_quantity=Decimal("-5"), unit_cost=Decimal("95"),
                                           value=Decimal("-475"), occurred_at=timezone.now(), reference="ADJ-1")
        self.line(made, item=self.polymer.pk, quantity="5", movement=out.pk)
        page = text(render_gate_pass_pdf, GatePass.objects.get(pk=made["id"]))
        self.assertIn("Gate Pass", page)
        self.assertNotIn("Returnable", page)
        self.assertIn("475.00", page)

    def test_a_value_unknown_prints_no_total(self):
        made = self.ok(self.made(), 201)
        self.line(made, item=self.rollers.pk, quantity="3")
        page = text(render_gate_pass_pdf, GatePass.objects.get(pk=made["id"]))
        self.assertIn("Lines 1", page)
        self.assertNotIn("Value 0.00", page)


class TheTransferChallan(PurchasingTestCase):
    def test_it_names_both_places_each_line_and_the_value_it_left_at(self):
        self.item.hsn_code = "39269099"
        self.item.save()
        here = Warehouse.objects.create(code="N", name="North godown", address="Survey 12, Chakan")
        there = Warehouse.objects.create(code="S", name="South godown", address="Gat 7, Talegaon")
        StockMovement.objects.create(item=self.item, warehouse=here, uom=self.uom, movement_type=MovementType.RECEIPT,
                                     quantity=Decimal("100"), unit_cost=Decimal("5"), occurred_at=timezone.now())
        transfer = StockTransfer.objects.create(transfer_date=datetime.date(2026, 4, 1), from_warehouse=here,
                                                to_warehouse=there, reference="TRUCK 9")
        StockTransferLine.objects.create(transfer=transfer, item=self.item, uom=self.uom, quantity=Decimal("10"))
        transfer.post()
        page = text(render_transfer_pdf, StockTransfer.objects.get(pk=transfer.pk))
        for said in ("Stock Transfer Challan", "South godown", "Gat 7, Talegaon", "From North godown, Survey 12, Chakan",
                     "PART-1 Part", "39269099", "10 each", "50.00", "not sold"):
            self.assertIn(said, page)


class TheGoodsReceivedNote(PurchasingTestCase):
    def test_it_names_the_vendor_their_challan_and_each_line_and_no_price(self):
        line = self.make_po_line()
        receipt = self.receive(line, Decimal("10"))
        type(receipt).objects.filter(pk=receipt.pk).update(reference="DC/889")
        receipt.refresh_from_db()
        page = text(render_receipt_pdf, receipt)
        for said in ("Goods Received Note", "FROM", "Supplier Co", f"Our order {line.order.number}",
                     "Their challan DC/889", "PART-1 Part", "WH1", "10 each", "subject to inspection"):
            self.assertIn(said, page)
        self.assertNotIn("5.00", page)

    def test_goods_sent_back_print_as_the_return(self):
        receipt = self.receive(self.make_po_line(), Decimal("10"))
        returned = receipt.create_return(debit_bills=False)
        page = text(render_receipt_pdf, returned)
        for said in ("Return to Vendor", "TO", f"Returns {receipt.number}", "Returned to the vendor"):
            self.assertIn(said, page)
        self.assertNotIn("Goods Received Note", page)


class TheIssueSlip(RunTestCase):
    def test_an_issue_and_a_return_each_name_the_run_and_their_lines(self):
        order = self.order()
        type(order).objects.filter(pk=order.pk).update(number="WO-2026-00042")
        order.refresh_from_db()
        for direction, heading, where in ((IssueDirection.ISSUE, "Material Issue Slip", "From Plant"),
                                          (IssueDirection.RETURN, "Material Return Slip", "Into Plant")):
            with self.subTest(direction=direction):
                slip = self.issue(order, [(self.tape, "12.5")], direction=direction)
                page = text(render_issue_pdf, slip)
                for said in (heading, "Run WO-2026-00042", where, "TAPE-1000", "12.5 kg"):
                    self.assertIn(said, page)
