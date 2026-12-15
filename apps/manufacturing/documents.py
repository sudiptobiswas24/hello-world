"""
The job-work challan on paper: the delivery challan of rule 55 that goes
with goods sent for job work under section 143, on the plant's shared
layout (apps/core/documents.py).
"""
from decimal import Decimal

from reportlab.lib.units import mm

from apps.core.documents import money, render_document
from apps.core.models import Company


def render_challan_pdf(challan):
    meta = [
        ["Number", challan.number or "(draft)"],
        ["Date", challan.challan_date.strftime("%d %b %Y") if challan.challan_date else ""],
        ["Purpose", "Job work"],
    ]
    if challan.job_worker_gstin:
        meta.append(["GSTIN", challan.job_worker_gstin])
    if challan.vehicle:
        meta.append(["Vehicle", challan.vehicle])
    due = sorted({line.due_back_by() for line in challan.lines.all()})
    if due:
        meta.append(["Due back by", due[0].strftime("%d %b %Y")])

    currency = Company.get().base_currency
    header = ["Description", "HSN", "Quantity", "Taxable value", "GST"]
    rows, total = [], Decimal("0")
    for line in challan.lines.all():
        rows.append([line.description, line.hsn_code, f"{line.quantity:,.3f}", money(line.value, currency),
                     f"{line.tax_rate:,.0f}%"])
        total += line.value
    if not rows:
        rows.append(["No lines", "", "", "", ""])
    note = challan.notes or None
    if challan.voided_at:
        note = "VOID. " + (note or "")
    return render_document(
        heading="Delivery Challan", document=challan, party=challan.job_worker,
        address=challan.job_worker.billing_address(), party_label="JOB WORKER", meta=meta,
        totals=[["Taxable value", total]], currency=currency, note=note,
        table=(header, rows, [74 * mm, 22 * mm, 26 * mm, 32 * mm, 20 * mm]),
    )


def render_issue_pdf(issue):
    """
    The slip material leaves the store for the floor on, or comes back on (g106): the run it is for, from where,
    each line's batch, bin and quantity, and who issued and who took it. No value: the floor signs for quantities.
    """
    from apps.core.documents import bold, counted, lines

    returning = issue.direction == "return"
    order = issue.work_order
    meta = [["Number", issue.number or "(draft)"],
            ["Date", issue.issue_date.strftime("%d %b %Y") if issue.issue_date else ""],
            ["Run", order.number or ""],
            ["Into" if returning else "From", issue.warehouse.name]]
    if issue.contractor_id:
        meta.append(["Contractor", issue.contractor.name])
    header = ["Item", "Batch", "Bin", "Quantity"]
    rows = []
    for line in issue.lines.select_related("item", "uom", "lot", "bin"):
        rows.append([f"{line.item.sku} {line.item.name}", line.lot.code if line.lot_id else "",
                     line.bin.code if line.bin_id else "",
                     f"{counted(line.quantity)} {line.uom.code if line.uom_id else line.item.uom.code}"])
    written = len(rows)
    if not rows:
        rows.append(["No lines", "", "", ""])
    product = getattr(order, "item", None)
    note = "Returned to the store as above." if returning else "Issued as above. Issued by, and received by."
    if issue.voided_at:
        note = "VOID. " + note
    return render_document(
        heading="Material Return Slip" if returning else "Material Issue Slip", document=issue, party=None,
        address=None, party_label="FOR", party_text=lines([bold(order.number or "Run"),
                                                             str(product) if product is not None else ""]),
        meta=meta, totals=[["Lines", str(written)]], note=note,
        table=(header, rows, [84 * mm, 32 * mm, 26 * mm, 32 * mm]),
    )
