"""
Demo data for purchasing, wave 2 part 1 (O733, O725), loaded by load_demo's weighbridge step in one line.

Polymer is agreed to arrive within half a per cent of what was ordered, by weight. One lorry from Granule House brings
two orders of raffia granule, 6,000 kg and 4,000 kg by their challans; the weighbridge nets 10,030 kg, split by the
challans 6,018 kg and 4,012 kg, each within its half per cent (6,030 and 4,020 at most) and received in full. The first
is billed at what came: 6,018 kg at 112, 6,74,016.00. The scorecard then reads Granule House by value, with the
copolymer lot whose certificate was outside specification and the weight claim on the copolymer lorry behind it.
Numbers worked in calc_w2-pur/scenarios.py ("demo_pur").

Part 2: Ravi, the purchase officer, is the buyer of both raffia orders, so Purchasing > Pending order lines lists what
Granule House still owes under him; and he asks for the UV masterbatch the reorder rule keeps between 150 and 400 kg
(asks_for_reorders, from the rule's own step), so the night's reorder run drafts its requisition from him.
"""

from decimal import Decimal as D

from apps.accounting.models import Account
from apps.core.models import Party
from apps.hr.models import Employee
from apps.inventory.models import GateVisit, Item, Warehouse
from apps.purchasing.models import GoodsReceipt, PurchaseOrder, PurchaseOrderLine, ReceivingTolerance


def load(day, typist):
    """`day(n)` is n days from the demo's today; `typist` may type a weighbridge reading the scale did not send."""
    granule, raffia = Party.objects.get(code="V-GRAN"), Item.objects.get(sku="PP-RAFFIA")
    plant = Warehouse.objects.get(code="PLANT")
    ReceivingTolerance.objects.create(item=raffia, percent=D("0.50"),
                                      note="Polymer by weight arrives within half a per cent either way")

    buyer = Employee.objects.get(user__username="ravi").party
    orders = []
    for quantity in ("6000", "4000"):
        order = PurchaseOrder.objects.create(vendor=granule, order_date=day(-4), buyer=buyer)
        PurchaseOrderLine.objects.create(order=order, item=raffia, uom=raffia.uom, quantity=D(quantity),
                                         unit_price=D("112"), warehouse=plant, expected_date=day(-1))
        order.confirm()
        orders.append(order)

    lorry = GateVisit.objects.create(
        vehicle_number="GJ06 BX 2210", driver_name="Iqbal Shaikh", transporter_name="Vadodara Freight Carriers",
        purpose="inward_order", reference=" + ".join(order.number for order in orders),
        carried="PP raffia granule, bagged, two orders")
    weighing = lorry.start_weighing(scale_code="WB-1")
    for side, weight in (("gross", "26050.000"), ("tare", "16020.000")):
        weighing.record(side, "typed", weight, reason="calibration", by=typist)
    lorry.check_out()

    receipts = []
    for order, challan in zip(orders, ("6000.000", "4000.000")):
        receipt = order.create_receipt(receipt_date=day(-1), warehouse=plant)
        receipt.weighing, receipt.documented_weight_kg = weighing, D(challan)
        receipt.save()
        receipts.append(receipt)
    for receipt in receipts:
        line = receipt.lines.get()
        line.quantity_received = receipt.share_of_the_weighing(check=True)
        line.save()
    for receipt in receipts:
        GoodsReceipt.objects.get(pk=receipt.pk).post()

    bill = orders[0].create_bill(Account.objects.get(code="2000"), bill_date=day(-1),
                                 reference=f"GH/{day(-1):%y%m}/RAF-6018")
    bill.post()
    return {"orders": orders, "receipts": receipts, "bill": bill, "weighing": weighing}


def asks_for_reorders():
    """Ravi asks for what the reorder rules find short: the night's requisition is drafted from him."""
    from apps.purchasing.models import ReorderRule

    ravi = Employee.objects.get(user__username="ravi").party
    for rule in ReorderRule.objects.filter(requested_by__isnull=True):
        rule.requested_by = ravi
        rule.save()  # through save(): the asker is checked to be an employee there
