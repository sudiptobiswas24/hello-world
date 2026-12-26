"""
An export's packing list and certificate of origin, printed from the invoice and the deliveries its goods travelled
under (Delivery.invoice), on the plant's shared layout (apps/core/documents.py).

A delivery's bales are the packages: each with its bags, the bags at the weight they were checked against (net) and
the bale on the floor scale (gross). Bales are manufacturing's: read here through the delivery's own reverse
accessor, never imported, so sales keeps no knowledge of how they are packed. Goods loaded loose are one line each.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.http import HttpResponse

from apps.core.documents import counted, grouped, render_document
from apps.core.models import Company
from apps.core.documents import lines as markup

from .exports import is_export, shipped_on

ZERO = Decimal("0")


def _deliveries(invoice):
    return list(invoice.consignments.filter(posted=True, reverses__isnull=True).order_by("delivery_date", "pk")
                .prefetch_related("lines__order_line__item", "lines__lot"))


def packages(invoice):
    """
    [(package, goods, bags, net kg or None, gross kg or None)] for the deliveries the invoice billed: a bale each,
    then what was loaded loose; and the deliveries themselves. Refused for an invoice that is no export of goods.
    """
    if not invoice.posted or not is_export(invoice):
        raise ValidationError(f"{invoice.number or 'This invoice'} is not a posted export invoice.")
    deliveries = _deliveries(invoice)
    if not deliveries:
        raise ValidationError(f"No posted delivery travelled under {invoice.number}: its packages are read from "
                              "the deliveries, so tie them to it first.")
    rows = []
    for delivery in deliveries:
        in_bales = set()
        for bale in delivery.bales.filter(broken_at__isnull=True).order_by("number").prefetch_related(
                "lines__delivery_line"):
            goods = sorted({line.delivery_line.order_line.label() for line in bale.lines.all()
                            if line.delivery_line_id})
            in_bales |= {line.delivery_line_id for line in bale.lines.all() if line.delivery_line_id}
            rows.append((bale.number, ", ".join(goods) or bale.item.name, bale.bags(), bale.nominal_kg(),
                         bale.gross_kg))
        for line in delivery.lines.all():
            if line.pk in in_bales:
                continue
            lot = f" (lot {line.lot.code})" if line.lot_id else ""
            rows.append((f"{delivery.number}: loose", f"{line.order_line.label()}{lot}", line.quantity_shipped,
                         None, None))
    return rows, deliveries


def company_name():
    company = Company.get()
    return company.legal_name or company.name


def _kg(value):
    return "" if value is None else grouped(value, places=3)


def _shipping(invoice, deliveries):
    """What the two papers both say about how the goods travel."""
    day, bill = shipped_on(invoice)
    order = invoice.sales_order if invoice.sales_order_id else None
    discharge = (order.port_of_discharge if order else "") or ""
    loading = (invoice.port or {}).get("label") or (invoice.port or {}).get("city") or ""
    destination = invoice.delivered_to()
    meta = [
        ["Invoice", f"{invoice.number} of {invoice.invoice_date:%d %b %Y}"],
        ["Shipping bill", f"{bill.sb_number} of {bill.sb_date:%d %b %Y}, port {bill.port_code}" if bill
         else "Not yet recorded"],
        ["Port of loading", loading or "Not recorded"],
        ["Port of discharge", discharge or "Not recorded"],
        ["Final destination", destination.country.name if destination and destination.country_id else ""],
        ["Deliveries", ", ".join(delivery.number for delivery in deliveries)],
    ]
    if order and order.incoterm:
        meta.append(["Terms", order.get_incoterm_display()])
    vehicles = ", ".join(sorted({d.vehicle_number for d in deliveries if d.vehicle_number}))
    if vehicles:
        meta.append(["Vehicle", vehicles])
    return meta, order


def packing_list_pdf(invoice):
    from reportlab.lib.units import mm

    rows, deliveries = packages(invoice)
    meta, order = _shipping(invoice, deliveries)
    header = ["Package", "Goods", "Bags", "Net kg", "Gross kg"]
    table = [[number, goods, counted(bags), _kg(net), _kg(gross)] for number, goods, bags, net, gross in rows]
    bales = [row for row in rows if row[3] is not None or row[4] is not None]
    weighed = [row[4] for row in bales if row[4] is not None]
    totals = [["Packages", str(len(rows))], ["Bags", counted(sum((row[2] for row in rows), ZERO))],
              ["Net kg (bales)", _kg(sum((row[3] or ZERO for row in bales), ZERO))]]
    if weighed:
        totals.append(["Gross kg (bales weighed)", _kg(sum(weighed, ZERO))])
    blocks = []
    trucks = [delivery for delivery in deliveries if delivery.weighing_id]
    for delivery in trucks:
        weighing = delivery.weighing
        if weighing.gross_kg is not None and weighing.tare_kg is not None:
            net = weighing.gross_kg - weighing.tare_kg
            blocks.append((f"Truck of {delivery.number}",
                           f"Weighbridge {weighing.number}: gross {_kg(weighing.gross_kg)} kg, tare "
                           f"{_kg(weighing.tare_kg)} kg, net {_kg(net)} kg"))
    if order and order.marking:
        blocks.append(("Marks", order.marking))
    pdf = render_document(
        heading="Packing List", document=invoice, party=invoice.customer, address=invoice.delivered_to(),
        party_label="CONSIGNEE", meta=meta, totals=totals,
        table=(header, table, [30 * mm, 72 * mm, 22 * mm, 25 * mm, 25 * mm]), number=invoice.number, blocks=blocks)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{invoice.number}-packing-list.pdf"'
    return response


def certificate_of_origin_pdf(invoice):
    """
    The exporter's application for a (non-preferential) certificate of origin, set out for the chamber of commerce
    to certify: goods by HSN with their marks, packages and gross weight, and the exporter's declaration.
    """
    from reportlab.lib.units import mm

    rows, deliveries = packages(invoice)
    meta, order = _shipping(invoice, deliveries)
    meta.insert(0, ["Country of origin", "India"])
    lines = list(invoice.lines.select_related("item").order_by("pk"))
    header = ["Goods", "HSN", "Quantity", "Packages"]
    numbers = [row[0] for row in rows]
    table = [[markup([line.description or (line.item.name if line.item_id else "")]),
              (line.item.hsn_code if line.item_id else "") or "", counted(line.quantity), ""]
             for line in lines if line.item_id]
    if table:
        table[0][3] = markup([f"{len(numbers)} packages", f"{numbers[0]} to {numbers[-1]}" if numbers else ""])
    weighed = [row[4] for row in rows if row[4] is not None]
    totals = [["Packages", str(len(rows))]]
    if weighed:
        totals.append(["Gross kg", _kg(sum(weighed, ZERO))])
    blocks = [("Declaration", "The undersigned exporter declares that the above details and statements are "
                              "correct, that all the goods were produced in India, and that they comply with the "
                              "origin requirements for goods exported to the country named.")]
    if order and order.marking:
        blocks.append(("Marks", order.marking))
    pdf = render_document(
        heading="Certificate of Origin", subheading="Application by the exporter, for certification",
        document=invoice, party=invoice.customer, address=invoice.delivered_to(), party_label="CONSIGNEE",
        meta=meta, totals=totals, table=(header, table, [86 * mm, 24 * mm, 30 * mm, 34 * mm]),
        number=invoice.number, blocks=blocks, signatory=company_name())
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{invoice.number}-certificate-of-origin.pdf"'
    return response
