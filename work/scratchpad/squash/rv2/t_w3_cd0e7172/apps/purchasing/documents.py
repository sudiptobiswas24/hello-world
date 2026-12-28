"""The purchase order on paper, for the vendor: on the plant's shared layout (apps/core/documents.py)."""

from apps.accounting.trade_terms import freight_meta
from apps.core.documents import bold, lines, render_document
from apps.core.models import Company

from .models import VendorProfile


def render_purchase_order_pdf(order):
    meta = [
        ["Number", order.number or "(draft)"],
        ["Date", order.order_date.strftime("%d %b %Y") if order.order_date else ""],
    ]
    if order.reference:
        meta.append(["Reference", order.reference])
    profile = VendorProfile.objects.filter(party_id=order.vendor_id).first()
    if profile and profile.our_account_number:
        meta.append(["Our account", profile.our_account_number])
    if order.payment_terms_id:
        meta.append(["Terms", order.payment_terms.name])
    meta += freight_meta(order, "Port of loading")
    expected = sorted({line.expected_date for line in order.lines.all() if line.expected_date})
    if expected:
        meta.append(["Deliver by", expected[0].strftime("%d %b %Y") if len(expected) == 1
                     else f"{expected[0]:%d %b %Y} to {expected[-1]:%d %b %Y}"])
    company = Company.get()
    if order.subcontract_warehouse_id:
        meta.append(["Deliver to", str(order.subcontract_warehouse)])
    elif company.address_id:
        meta.append(["Deliver to", company.address.formatted().replace("\n", ", ")])

    totals = [["Subtotal", order.subtotal()]]
    for tax, amount in sorted(order.tax_breakdown().items(), key=lambda pair: pair[0].code):
        totals.append([tax.name, amount])
    totals.append(["Total", order.total()])
    return render_document(
        heading="Purchase Order", document=order, party=order.vendor, address=order.vendor.billing_address(),
        party_label="TO", meta=meta, totals=totals, note=order.shipping_note or None,
        letterhead_text=_buyer(company), party_text=_vendor(order.vendor),
    )


def _buyer(company):
    """
    The plant as the supplier must bill it (O410): its legal name, address, GSTIN and state. The supplier's
    tax invoice names the buyer's GSTIN and the place of supply, and the order named neither.
    """
    from apps.accounting.gst import STATES, GstSettings

    parts = [bold(company.name)]
    if company.legal_name and company.legal_name != company.name:
        parts.append(company.legal_name)
    if company.address_id:
        parts.extend(company.address.formatted().splitlines())
    gst = GstSettings.active()
    if gst is not None:
        parts.append(f"GSTIN {gst.gstin}")
        parts.append(f"State {STATES.get(gst.state, gst.state)} ({gst.state})")
    return lines(parts)


def _vendor(vendor):
    """The vendor, with the GSTIN the order is placed under, so a wrong one is seen before the invoice comes."""
    from apps.core.documents import address_block

    profile = getattr(vendor, "tax_profile", None)
    parts = [bold(vendor.name), address_block(vendor.billing_address())]
    if profile is not None and profile.gstin:
        parts.append(f"GSTIN {profile.gstin}")
    return lines(parts)


def render_receipt_pdf(receipt):
    """
    The goods received note the store signs for what came in (g106): from whom, against which order and their
    challan, each line's batch, where it went and how much, and what the weighbridge said. No price: the bill is the
    accounts' paper. A receipt reversed prints as the goods going back.
    """
    from apps.core.documents import counted
    from reportlab.lib.units import mm

    returning = bool(receipt.reverses_id)
    order = receipt.purchase_order
    meta = [["Number", receipt.number or "(draft)"],
            ["Date", receipt.receipt_date.strftime("%d %b %Y") if receipt.receipt_date else ""],
            ["Our order", order.number or ""]]
    if receipt.reference:
        meta.append(["Their challan", receipt.reference])
    if returning:
        meta.append(["Returns", receipt.reverses.number])
    if receipt.weighing_id:
        meta.append(["Weighing", str(receipt.weighing)])
    if receipt.documented_weight_kg is not None:
        meta.append(["Their weight", f"{counted(receipt.documented_weight_kg)} kg"])
    if receipt.objection:
        meta.append(["Objection", receipt.objection])

    header = ["Item", "Batch", "Into", "Quantity"]
    rows, total = [], 0
    for line in receipt.lines.select_related("order_line__item", "order_line__uom", "warehouse", "bin", "lot"):
        ordered = line.order_line
        what = ordered.description or (f"{ordered.item.sku} {ordered.item.name}" if ordered.item_id else "")
        where = line.warehouse.code + (f" / {line.bin.code}" if line.bin_id else "")
        unit = ordered.uom.code if ordered.uom_id else ""
        rows.append([what, line.lot.code if line.lot_id else "", where,
                     f"{counted(abs(line.quantity_received))} {unit}".strip()])
        total += 1
    if not rows:
        rows.append(["No lines", "", "", ""])
    note = ("Returned to the vendor as above." if returning
            else "Received as above, subject to inspection. Store keeper, and checked by.")
    return render_document(
        heading="Return to Vendor" if returning else "Goods Received Note", document=receipt, party=order.vendor,
        address=order.vendor.billing_address(), party_label="TO" if returning else "FROM", meta=meta,
        totals=[["Lines", str(total)]], note=note, table=(header, rows, [80 * mm, 30 * mm, 34 * mm, 30 * mm]),
    )
