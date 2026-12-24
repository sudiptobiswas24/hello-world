"""
The stores' own papers (g106): the gate pass a vehicle carries out, as the challan of rule 55 when the goods are
not sold, and the challan a transfer between the plant's own places travels with. On the shared layout
(apps/core/documents.py). Neither printed before: the guard and the driver carried nothing the system made.
"""
from decimal import Decimal

from reportlab.lib.units import mm

from apps.core.documents import bold, counted, lines, money, render_document
from apps.core.models import Company


def consigner():
    """The plant as a challan names its consigner: its name, address, GSTIN and state (rule 55(1)(b))."""
    from apps.accounting.gst import STATES, GstSettings

    company = Company.get()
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


def _hsn(line):
    if line.item_id:
        return line.item.hsn_code or ""
    return ""


def render_gate_pass_pdf(gate_pass):
    """
    A returnable pass is the delivery challan goods sent for repair travel under (rule 55): consigner and
    consignee with their GSTINs, each line's description, HSN, quantity and value, and when it is due back.
    """
    from .gate import PassKind

    returnable = gate_pass.kind == PassKind.RETURNABLE
    meta = [["Number", gate_pass.number or "(draft)"],
            ["Date", gate_pass.pass_date.strftime("%d %b %Y") if gate_pass.pass_date else ""]]
    if gate_pass.purpose:
        meta.append(["Purpose", gate_pass.purpose])
    if returnable and gate_pass.expected_return_date:
        meta.append(["Due back by", gate_pass.expected_return_date.strftime("%d %b %Y")])
    if gate_pass.visit_id and gate_pass.visit.vehicle_number:
        meta.append(["Vehicle", gate_pass.visit.vehicle_number])
    if gate_pass.approved_by_id:
        meta.append(["Approved by", gate_pass.approved_by.get_username()])

    currency = Company.get().base_currency
    header = ["Description", "HSN", "Quantity", "Value"]
    rows, total, known = [], Decimal("0"), True
    for line in gate_pass.lines.select_related("item", "asset", "movement", "away_movement"):
        value = line.value_for_the_challan()
        known = known and value is not None
        total += value or Decimal("0")
        rows.append([line.label(), _hsn(line), counted(line.quantity), "" if value is None else money(value, currency)])
    written = len(rows)
    if not rows:
        rows.append(["No lines", "", "", ""])
    consignee = [bold(gate_pass.party_name), *gate_pass.party_address.splitlines()]
    if gate_pass.party_gstin:
        consignee.append(f"GSTIN {gate_pass.party_gstin}")
    note = ("Not a supply: sent out to come back, and returned against this pass." if returnable
            else "Goes out for good.")
    if gate_pass.status == "cancelled":
        note = "CANCELLED. " + note
    return render_document(
        heading="Returnable Gate Pass" if returnable else "Gate Pass", document=gate_pass, party=None, address=None,
        party_label="CONSIGNEE", party_text=lines(consignee), letterhead_text=consigner(), meta=meta,
        totals=[["Value", total]] if known and written else [["Lines", str(written)]],
        currency=currency, note=note,
        table=(header, rows, [92 * mm, 24 * mm, 28 * mm, 30 * mm]),
    )


def _place(warehouse):
    parts = [bold(warehouse.name)]
    parts.extend((warehouse.address or "").splitlines())
    return parts


def render_transfer_pdf(transfer):
    """
    The challan a transfer travels with between the plant's own places: from and to, each line's HSN, batch, bins
    and quantity, and the value it left at once dispatched (rule 55(1)(c), goods moved other than as a supply).
    """
    meta = [["Number", transfer.number or "(draft)"],
            ["Date", transfer.transfer_date.strftime("%d %b %Y") if transfer.transfer_date else ""],
            ["From", ", ".join(part for part in [transfer.from_warehouse.name,
                                                 *(transfer.from_warehouse.address or "").splitlines()] if part)]]
    if transfer.reference:
        meta.append(["Reference", transfer.reference])
    currency = Company.get().base_currency
    header = ["Item", "HSN", "Batch", "Bins", "Quantity", "Value"]
    rows, total = [], Decimal("0")
    lines_ = transfer.lines.select_related("item", "uom", "lot", "from_bin", "to_bin").prefetch_related(
        "steps__out_movement")
    for line in lines_:
        # What it left the first place at: the steps out of it (a transfer through transit takes two).
        left = [abs(step.out_movement.value) for step in line.steps.all()
                if step.source_id == transfer.from_warehouse_id and step.out_movement.value is not None]
        value = sum(left, Decimal("0")) if left else None
        total += value or Decimal("0")
        bins = " to ".join(str(place.code) for place in (line.from_bin, line.to_bin) if place is not None)
        rows.append([f"{line.item.sku} {line.item.name}", line.item.hsn_code or "", line.lot.code if line.lot_id else "",
                     bins, f"{counted(line.quantity)} {line.uom.code if line.uom_id else line.item.uom.code}",
                     "" if value is None else money(value, currency)])
    written = len(rows)
    if not rows:
        rows.append(["No lines", "", "", "", "", ""])
    note = "Goods moved between the company's own places, not sold."
    if transfer.memo:
        note = f"{transfer.memo}. {note}"
    return render_document(
        heading="Stock Transfer Challan", document=transfer, party=None, address=None, party_label="TO",
        party_text=lines(_place(transfer.to_warehouse)), letterhead_text=consigner(), meta=meta,
        totals=[["Value", total]] if total else [["Lines", str(written)]], currency=currency, note=note,
        table=(header, rows, [56 * mm, 20 * mm, 22 * mm, 26 * mm, 28 * mm, 26 * mm]),
    )
