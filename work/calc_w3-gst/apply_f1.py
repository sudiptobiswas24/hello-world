"""Apply the F1 change (drop-shipped free samples) to apps/gst/reversals.py. Run from the worktree."""
p = "apps/gst/reversals.py"
s = open(p).read()

# 1. The drop-ship helpers, before free_sample_due.
anchor = "def _kept_rates(delivery):"
assert s.count(anchor) == 1
helpers = '''def _made_by(delivery):
    """
    {delivery line id: the receipt line that made it} for a drop-ship delivery: the vendor's receipt it was posted from
    (its reference), line for line in the order both were made. Nothing came off a shelf here: the vendor's receipt
    booked the goods' cost to cost of sales (GoodsReceiptLine.drop_ship_cost), and the vendor's bill claimed their
    credit.
    """
    from apps.purchasing.models import GoodsReceiptLine

    waiting = list(GoodsReceiptLine.objects.filter(
        receipt__number=delivery.reference, receipt__posted=True, receipt__reverses__isnull=True,
        receipt__purchase_order__drop_ship_for=delivery.sales_order_id,
        order_line__sales_order_line__isnull=False).select_related("order_line__item").order_by("pk"))
    made = {}
    for line in delivery.lines.order_by("pk"):
        for receipt_line in waiting:
            if receipt_line.order_line.sales_order_line_id == line.order_line_id:
                made[line.pk] = receipt_line
                waiting.remove(receipt_line)
                break
    return made


def _drop_ship_cost(receipt_line):
    """What a drop-ship receipt line booked to cost of sales, less what the vendor's posted returns of it took back."""
    from apps.purchasing.models import GoodsReceiptLine

    if receipt_line.accrued_unit_cost is None:
        return ZERO  # an unstocked item: the receipt booked no cost (GoodsReceipt._post_drop_ship)
    cost = receipt_line.drop_ship_cost()
    for back in GoodsReceiptLine.objects.filter(reverses_line=receipt_line, receipt__posted=True):
        if back.accrued_unit_cost is not None:
            cost -= back.drop_ship_cost()
    return cost


def _rates_of_drop_ship(receipt_line):
    """
    (rates, where they came from, awaiting) for goods the vendor shipped straight to the customer: the input tax the
    vendor's posted bill for that order line claimed, in its heads. Not billed yet, no credit was claimed and there
    is nothing to take back until it is (`awaiting`: the next review reads the bill).
    """
    from apps.purchasing.models import BillLine

    billed = (BillLine.objects.filter(order_line=receipt_line.order_line, bill__posted=True, bill__taxes_recorded=True,
                                      bill__debits__isnull=True)
              .select_related("bill").prefetch_related("recorded_taxes")
              .order_by("-bill__bill_date", "-bill_id", "-pk").first())
    if billed is None:
        return {}, f"{receipt_line.order_line.order}: the vendor's bill is not posted yet", True
    return _claimed_rates(billed), f"{billed.bill.number}, the vendor's bill", False


'''
s = s.replace(anchor, helpers + anchor)

# 2. free_sample_due: a drop-ship delivery is worked from the receipt and the vendor's bill.
old = '''    kept = _kept_rates(delivery)
    costs, items = defaultdict(lambda: ZERO), {}
    for row in (DeliveryAllocation.objects.filter(line__delivery=delivery)'''
assert s.count(old) == 1
new = '''    kept = _kept_rates(delivery)
    if delivery.is_drop_ship:
        return _drop_shipped_due(delivery, kept)
    costs, items = defaultdict(lambda: ZERO), {}
    for row in (DeliveryAllocation.objects.filter(line__delivery=delivery)'''
s = s.replace(old, new)

old = '''    return figures, {"lines": worked}


def _free_samples():'''
assert s.count(old) == 1
new = '''    return figures, {"lines": worked}


def _drop_shipped_due(delivery, kept):
    """
    free_sample_due for a drop-shipped free sample (review of w3-gst): each line's cost is what the vendor's receipt
    booked for it, less what the vendor's posted returns took back; its rates are those the vendor's bill claimed.
    """
    from apps.accounting.models import round_money

    figures, worked = {head: ZERO for head in HEADS}, {}
    for line_id, receipt_line in sorted(_made_by(delivery).items()):
        key = str(line_id)
        if key in kept and not kept[key].get("awaiting"):
            rates = {head: Decimal(rate) for head, rate in kept[key]["rates"].items()}
            source, awaiting = kept[key].get("from", ""), False
        else:
            rates, source, awaiting = _rates_of_drop_ship(receipt_line)
        cost = max(_drop_ship_cost(receipt_line), ZERO)
        worked[key] = {"cost": str(cost), "rates": {head: str(rate) for head, rate in rates.items()}, "from": source}
        if awaiting:
            worked[key]["awaiting"] = True
        for head, rate in rates.items():
            figures[head] += round_money(cost * rate / 100)
    return figures, {"lines": worked}


def _free_samples():'''
s = s.replace(old, new)

# 3. Drop-shipped free samples are reviewed too.
old = '''    """Free samples' posted deliveries (not their returns), whose goods' credit 17(5)(h) blocks."""
    from apps.sales.models import Delivery
    from apps.sales.samples import SampleKind

    return Delivery.objects.filter(posted=True, reverses__isnull=True, sales_order__sample=SampleKind.FREE,
                                   is_drop_ship=False).select_related("sales_order").order_by("pk")'''
assert s.count(old) == 1
new = '''    """
    Free samples' posted deliveries (not their returns), whose goods' credit 17(5)(h) blocks: off the shelf or
    drop-shipped by the vendor (review of w3-gst: the vendor's bill claimed the credit all the same).
    """
    from apps.sales.models import Delivery
    from apps.sales.samples import SampleKind

    return Delivery.objects.filter(posted=True, reverses__isnull=True, sales_order__sample=SampleKind.FREE
                                   ).select_related("sales_order").order_by("pk")'''
s = s.replace(old, new)

# 4. Module docstring.
old = "  a return is given back at the rates the credit was taken back at."
assert s.count(old) == 1
s = s.replace(old, old + """ A drop-shipped free sample is worked the same way from the
  vendor's receipt that booked its cost (less the vendor's returns of it) and the vendor's bill that claimed its
  credit: nothing is due until that bill is posted.""")
open(p, "w").write(s)
print("applied")
