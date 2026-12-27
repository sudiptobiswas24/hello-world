"""
Sales documents on paper: the invoice and credit note, the quotation, the
customer statement and the delivery challan, each on the plant's shared
layout (apps/core/documents.py), differing in heading, details and how
their figures are summarised.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from reportlab.lib.units import mm

from apps.accounting.trade_terms import freight_meta
from apps.core.documents import (
    CURRENT, bold, contacts, counted, lines, money, printed_footer, registered_gstin, render_document, rupees_in_words,
)
from apps.core.models import Company, to_date

from .samples import SampleKind


COPIES = {
    "original": "Original for recipient",
    "duplicate": "Duplicate for transporter",
    "triplicate": "Triplicate for supplier",
}
HEAD_NAMES = {"cgst": "CGST", "sgst": "SGST", "igst": "IGST", "cess": "Cess"}
HEAD_ORDER = ("cgst", "sgst", "igst", "cess")


def _address_lines(address):
    return address.formatted().splitlines() if address is not None else []


def _state_of(address):
    from apps.accounting.gst import state_code

    return (state_code(address) or "") if address is not None else ""


def _without_igst_abroad(invoice):
    """An export or SEZ supply bearing no IGST: made under bond or LUT."""
    return invoice.party_registration in ("overseas", "sez") and not any(
        head == "igst" and amount > 0
        for line in invoice.lines.all() for head, _, amount, _ in _line_taxes(invoice, line))


def _undertaking(invoice, posting):
    """
    The LUT an export without IGST is made under, as kept: its original's on a credit note; else the
    one in force on its date, and refused at posting when there is none.
    """
    from apps.accounting.models import LetterOfUndertaking

    if invoice.is_credit_note():
        return (invoice.credits.issued_as or {}).get("lut") if invoice.credits_id else None
    # An opening balance is what the old books still had owed, not a supply made under this system: no LUT was
    # needed for it here, as no e-invoice, e-way bill or GSTR-1 row is (O710). An export customer's unpaid old
    # invoice was refused at the import for want of an LUT in force on its old date.
    if invoice.is_opening_balance or not _without_igst_abroad(invoice):
        return None
    day = to_date(invoice.invoice_date)
    found = LetterOfUndertaking.in_force(day)
    if found is None and posting:
        from apps.accounting.gst import GstSettings

        if GstSettings.active() is not None:
            raise ValidationError(
                f"{invoice.number or 'This invoice'} is an export or SEZ supply without IGST dated "
                f"{day:%d %b %Y}, and no Letter of Undertaking is in force on that day. Record the LUT "
                "for that financial year (its ARN), or charge IGST.")
    return found.as_kept() if found else None


def their_words(ordered):
    """The buyer's own words for an order line, as their PO has it (g104): its line number and their material code."""
    if ordered is None:
        return []
    return [part for part in (f"Your line {ordered.customer_line}" if ordered.customer_line else "",
                              f"material {ordered.customer_material}" if ordered.customer_material else "") if part]


def their_order(order):
    """The buyer's PO as their papers name it (g104): its number, and its date when it was given."""
    if order is None or not order.reference:
        return ""
    return order.reference + (f" of {order.customer_po_date:%d %b %Y}" if order.customer_po_date else "")


def _buyer(invoice):
    """What the buyer's accounts match an invoice against beside its number (g104): their PO, dated; our code."""
    profile = getattr(invoice.customer, "customer_profile", None)
    said = {}
    if their_order(invoice.sales_order if invoice.sales_order_id else None):
        # Their PO as printed, and as the invoice's reference took it: the one is not printed twice.
        said["order"], said["reference"] = their_order(invoice.sales_order), invoice.sales_order.reference
    if profile is not None and profile.our_vendor_code:
        said["vendor_code"] = profile.our_vendor_code
    return said


def issued_particulars(invoice, posting=False):
    """
    Who issued the invoice to whom, and where, as it stands at posting: what
    CGST Rule 46 has the paper say, kept with the invoice so a reprint says
    what was issued. The company renamed, moved or re-registered, or the
    customer renamed, would otherwise reprint every invoice they ever had.
    """
    from apps.accounting.gst import GstSettings

    company = Company.get()
    registration = GstSettings.active()
    customer = invoice.customer
    billed = invoice.billed_to()
    shipped = invoice.shipping_address
    gstin = invoice.party_gstin
    if not invoice.taxes_recorded:
        # A draft, or a document from before taxes were kept: the customer's registration as it stands.
        profile = getattr(customer, "tax_profile", None)
        gstin = (profile.gstin or "") if profile else ""
    particulars = {
        "supplier": {
            "name": company.legal_name or company.name,
            "trade_name": company.name,
            "address": _address_lines(company.address),
            "gstin": registration.gstin if registration else "",
            "state": registration.state if registration else _state_of(company.address),
            "tax_id": registered_gstin(company),
            # Kept with the rest, so the foot of a reprint is what was issued, not today's phone (O566).
            "contacts": contacts(company),
            # And the head's logo (None: issued without one), so a reprint draws the one it was issued with (O841).
            "logo": company.logo_id,
        },
        "recipient": {
            "name": customer.legal_name or customer.name,
            "address": _address_lines(billed),
            "gstin": gstin,
            "state": gstin[:2] if gstin else _state_of(billed),
        },
        "delivery": None,
        "lut": _undertaking(invoice, posting),
        # What each line was called and counted in: an item renamed later is not what was sold (review F5).
        "lines": {str(line.pk): {"description": line.label(), "unit": _unit(line), "theirs": their_words(line.order_line if line.order_line_id else None)}
                  for line in invoice.lines.all()},
        "buyer": _buyer(invoice),
    }
    if shipped is not None and (billed is None or shipped.pk != billed.pk):
        particulars["delivery"] = {"address": _address_lines(shipped), "state": _state_of(shipped),
                                   "consignee": consignee(customer, shipped, billed)}
    return particulars


def consignee(customer, shipped, billed):
    """
    Whose the delivery address is, when it is not the buyer's own: {"name", "gstin"}, else None (O152).
    The e-invoice's ShipDtls names the party the goods go to, and named the buyer for a third party's
    godown. Own as accounting.gst.place_of_supply reads it: the bill-to is the buyer's whoever it
    names, and any address of the buyer's party is its own.
    """
    if (shipped is None or shipped.party_id is None or shipped.party_id == customer.pk
            or (billed is not None and shipped.pk == billed.pk)):
        return None
    party = shipped.party
    profile = getattr(party, "tax_profile", None)
    return {"name": party.legal_name or party.name, "gstin": (profile.gstin or "") if profile else ""}


def _state_name(code):
    from apps.accounting.gst import OVERSEAS_PLACE, STATES

    if not code:
        return ""
    if code == OVERSEAS_PLACE:
        return f"Other country ({code})"
    return f"{STATES.get(code, code)} ({code})"


def _line_taxes(invoice, line):
    """[(head, rate, amount, reverse charge)] as the line posted; as it computes on a draft."""
    if invoice.taxes_recorded:
        return [(row.gst_head or row.tax.code, row.rate, row.amount, row.reverse_charge)
                for row in line.recorded_taxes.all()]
    return [(tax.gst_head or tax.code, tax.rate, amount, tax.reverse_charge)
            for tax, amount in line.tax_amounts()]


def _unit(line):
    item = getattr(line, "item", None)
    if item is None:
        return ""
    unit = getattr(getattr(line, "order_line", None), "uom", None) or item.uom
    return unit.code if unit else ""


def _rate(value):
    return f"{value.normalize():f}%"


def export_words(invoice):
    """What Rule 46's proviso has an export or SEZ invoice say, by whether it bore integrated tax."""
    registration = invoice.party_registration
    if registration not in ("overseas", "sez"):
        return None
    paid = any(head == "igst" and amount > 0
               for line in invoice.lines.all() for head, _, amount, _ in _line_taxes(invoice, line))
    if registration == "overseas":
        return ("SUPPLY MEANT FOR EXPORT ON PAYMENT OF INTEGRATED TAX" if paid else
                "SUPPLY MEANT FOR EXPORT UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF "
                "INTEGRATED TAX")
    return ("SUPPLY MEANT FOR SEZ UNIT OR SEZ DEVELOPER FOR AUTHORISED OPERATIONS ON PAYMENT OF "
            "INTEGRATED TAX" if paid else
            "SUPPLY MEANT FOR SEZ UNIT OR SEZ DEVELOPER FOR AUTHORISED OPERATIONS UNDER BOND OR "
            "LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX")


def tax_invoice(invoice, copy="original"):
    """
    What the printed tax invoice or credit note says, field by field (CGST
    Rule 46 and, for a note, Rule 53), read from what the document posted:
    its kept registrations and place of supply, each line's kept HSN and
    taxes. A draft reads as it would post, and says it is a draft.

    An invoice posted before `issued_as` existed prints the company and the
    customer as they stand, which is all it ever printed.
    """
    if copy not in COPIES:
        raise ValidationError(f"{copy!r} is not a copy; say {', '.join(COPIES)}.")
    issued = invoice.issued_as or issued_particulars(invoice)
    supplier, recipient = issued["supplier"], issued["recipient"]
    note = invoice.is_credit_note()
    if note and invoice.credits.is_down_payment:
        # CGST Rule 51: an advance given back is a refund voucher, naming the receipt voucher (O238).
        heading = "Refund Voucher"
    elif note:
        heading = "Credit Note"
    elif invoice.is_debit_note():
        heading = "Debit Note"
    elif invoice.is_down_payment:
        # CGST Rule 50: an advance received is a receipt voucher, not an invoice; for job work, a service,
        # it carries the tax due on it (O238).
        heading = "Receipt Voucher"
    elif supplier["gstin"]:
        heading = "Tax Invoice"
    else:
        heading = "Invoice"
    from .models import invoice_stamps

    for stamp in invoice_stamps(invoice):
        # A cancelled IRN, or the books' reversal of one: the paper says so, never "Tax Invoice" (review F4).
        heading = stamp.get("heading") or heading

    lines, by_rate, reverse_charge = [], {}, False
    kept_lines = issued.get("lines") or {}
    for line in sorted(invoice.lines.all(), key=lambda line: line.pk):
        kept = kept_lines.get(str(line.pk)) or {"description": line.label(), "unit": _unit(line)}
        taxes = _line_taxes(invoice, line)
        taxable = line.posted_net if line.posted_net is not None else line.net_amount()
        charged = []
        for head, rate, amount, reverse in sorted(
                taxes, key=lambda row: HEAD_ORDER.index(row[0]) if row[0] in HEAD_ORDER else 9):
            reverse_charge = reverse_charge or reverse
            charged.append((HEAD_NAMES.get(head, head), rate, amount))
            key = (HEAD_ORDER.index(head) if head in HEAD_ORDER else 9, HEAD_NAMES.get(head, head), rate)
            by_rate[key] = by_rate.get(key, Decimal("0")) + amount
        lines.append({
            "description": kept["description"],
            # The buyer's own words for the line, as issued (g104): an invoice issued before they were kept has none.
            "theirs": kept.get("theirs", []),
            "hsn": (line.hsn_code if invoice.taxes_recorded else line.current_hsn()) or "",
            "quantity": line.quantity, "unit": kept["unit"], "unit_price": line.unit_price,
            "discount_percent": line.discount_percent, "taxable": taxable, "taxes": charged,
            "amount": taxable + sum((amount for _, _, amount in charged), Decimal("0")),
        })
    return {
        "heading": heading,
        "copy": COPIES[copy],
        "number": invoice.number or "(draft)",
        "date": invoice.invoice_date,
        "supplier": supplier | {"state_name": _state_name(supplier["state"])},
        # Issued before the buyer's references were kept: none (g104).
        "buyer": issued.get("buyer") or {},
        "recipient": recipient | {"state_name": _state_name(recipient["state"])},
        "delivery": (issued["delivery"] | {"state_name": _state_name(issued["delivery"]["state"])}
                     if issued["delivery"] else None),
        "place_of_supply": _state_name(invoice.place_of_supply) if invoice.taxes_recorded else "",
        "reverse_charge": "Yes" if reverse_charge else "No",
        "credits": ({"number": invoice.credits.number, "date": invoice.credits.invoice_date}
                    if note and invoice.credits_id else None)
        # Rule 53: a debit note names the invoice it supplements, as a credit note does.
        or ({"number": invoice.debits.number, "date": invoice.debits.invoice_date}
            if invoice.debits_id else None),
        "lines": lines,
        "taxable": sum((line["taxable"] for line in lines), Decimal("0")),
        "taxes": [(name, rate, amount) for (_, name, rate), amount in sorted(by_rate.items())],
        "export": export_words(invoice),
        "lut": issued.get("lut"),
        "tcs": [{"section": row.law_section(), "rate": row.rate_percent, "base": row.base, "amount": row.amount,
                 "declaration": (f"Form {row.declaration.form} {row.declaration.reference}".strip()
                                 + f" received {row.declaration.received_on:%d %b %Y}") if row.declaration_id else None,
                 "gives_back": row.gives_back.invoice.number if row.gives_back_id else None,
                 # The buyer's lower-collection certificate the part was collected at (O619).
                 "certificate": row.certificate.reference if row.certificate_id else None}
                for row in invoice.tcs_collected.select_related("section", "declaration", "certificate",
                                                                "gives_back__invoice")],
        "signatory": supplier["name"],
    }


def _party_text(recipient):
    parts = [bold(recipient["name"]), *recipient["address"]]
    parts.append(f"GSTIN {recipient['gstin']}" if recipient["gstin"] else "Unregistered")
    if recipient["state_name"]:
        parts.append(f"State {recipient['state_name']}")
    return lines(parts)


def _letterhead_text(supplier):
    parts = [bold(supplier["trade_name"] or supplier["name"])]
    if supplier["trade_name"] and supplier["name"] != supplier["trade_name"]:
        parts.append(supplier["name"])
    parts.extend(supplier["address"])
    if supplier["gstin"]:
        parts.append(f"GSTIN {supplier['gstin']}")
    if supplier["state_name"]:
        parts.append(f"State {supplier['state_name']}")
    return lines(parts)


def render_invoice_pdf(invoice, copy="original"):
    """Return the invoice as PDF bytes: the tax invoice Rule 46 describes, or the credit note naming its invoice."""
    currency = invoice.currency
    printed = tax_invoice(invoice, copy)
    meta = [
        ["Number", printed["number"]],
        ["Date", printed["date"].strftime("%d %b %Y") if printed["date"] else ""],
    ]
    if printed["credits"]:
        meta.append(["Against", f"{printed['credits']['number']} dated "
                                f"{printed['credits']['date']:%d %b %Y}"])
    if printed["place_of_supply"]:
        meta.append(["Place of supply", printed["place_of_supply"]])
    meta.append(["Reverse charge", printed["reverse_charge"]])
    if invoice.due_date:
        meta.append(["Due", invoice.due_date.strftime("%d %b %Y")])
    if invoice.payment_terms_id:
        meta.append(["Terms", invoice.payment_terms.name])
    if invoice.sales_order_id:
        meta += freight_meta(invoice.sales_order)
    if invoice.reference and invoice.reference != printed["buyer"].get("reference"):
        meta.append(["Reference", invoice.reference])
    # What the buyer's accounts match the invoice against (g104), as issued: their PO, dated, and our code in their
    # books.
    for label, key in (("Your order", "order"), ("Our vendor code", "vendor_code")):
        if printed["buyer"].get(key):
            meta.append([label, printed["buyer"][key]])
    from .models import invoice_stamps

    qr = None
    for stamp in invoice_stamps(invoice):
        meta.extend([label, value] for label, value in stamp["rows"])
        qr = qr or stamp.get("qr")

    header = ["Description", "HSN/SAC", "Qty", "Rate", "Taxable value", "Tax", "Amount"]
    rows = []
    for line in printed["lines"]:
        description = line["description"]
        if line["theirs"]:
            description = lines([description, ", ".join(line["theirs"])])
        if line["discount_percent"]:
            description = lines([description, f"less {line['discount_percent'].normalize():f}%"])
        rows.append([
            description, line["hsn"] or "—",
            f"{counted(line['quantity'])} {line['unit']}".strip(),
            money(line["unit_price"], currency), money(line["taxable"], currency),
            lines(part for name, rate, amount in line["taxes"]
                  for part in (f"{name} {_rate(rate)}", money(amount, currency))) or "—",
            money(line["amount"], currency),
        ])
    # Wide enough for a crore on one line: 1,76,40,000.00 broke into "1,764,000.0" over "0" (O409).
    table = (header, rows, [31 * mm, 20 * mm, 22 * mm, 17 * mm, 28 * mm, 26 * mm, 30 * mm])

    totals = [["Taxable value", printed["taxable"]]]
    totals += [[f"{name} @ {_rate(rate)}", amount] for name, rate, amount in printed["taxes"]]
    for row in printed["tcs"]:
        if not row["declaration"]:
            what = "TCS given back" if row["gives_back"] else "TCS collected"
            totals.append([f"{what} u/s {row['section']} @ {_rate(row['rate'])} on {money(row['base'], currency)}",
                           row["amount"]])
    totals.append(["Total", invoice.total()])
    if invoice.amount_paid():
        totals.append(["Paid", f"-{money(invoice.amount_paid(), currency)}"])
    if invoice.amount_credited():
        totals.append(["Credited", f"-{money(invoice.amount_credited(), currency)}"])
    totals.append(["Amount due", invoice.amount_due()])

    note = total_in_words(invoice)
    if currency and not currency.is_base and invoice.exchange_rate:
        note = (
            f"Amounts shown in {currency.code}. Booked at {invoice.exchange_rate} "
            "to the reporting currency."
        )
    particulars = Company.get().bank_particulars()
    if particulars and not invoice.is_credit_note():
        note = f"{note or ''} Please remit to {particulars}.".strip()

    blocks = []
    if printed["delivery"]:
        delivery = printed["delivery"]
        to = delivery.get("consignee")
        text = lines(([bold(to["name"]), f"GSTIN {to['gstin']}" if to["gstin"] else "Unregistered"] if to else [])
                     + [*delivery["address"]] + ([f"State {delivery['state_name']}"] if delivery["state_name"] else []))
        blocks.append(("DELIVERED TO", text))
    if printed["export"]:
        words = bold(printed["export"])
        if printed["lut"] and "WITHOUT PAYMENT" in printed["export"]:
            lut = printed["lut"]
            words = lines([words, f"LUT ARN {lut['arn']} dated {to_date(lut['filed_on']):%d %b %Y}, "
                                  f"for {lut['financial_year']}"])
        blocks.append(("", words))
    for row in printed["tcs"]:
        if row["declaration"]:
            blocks.append(("", f"TCS u/s {row['section']} not collected: the buyer's declaration, "
                               f"{row['declaration']}."))
        if row["certificate"]:
            blocks.append(("", f"TCS u/s {row['section']} at {_rate(row['rate'])} on {money(row['base'], currency)}: "
                               f"the buyer's certificate for a lower rate, {row['certificate']}."))

    return render_document(
        heading=printed["heading"], subheading=printed["copy"],
        document=invoice, party=invoice.customer, address=invoice.billing_address,
        letterhead_text=_letterhead_text(printed["supplier"]),
        # The logo it was issued under (O841); kept before the logo was kept: the logo as it stands, as such an
        # invoice always printed.
        logo=printed["supplier"]["logo"] if "logo" in printed["supplier"] else CURRENT,
        party_text=_party_text(printed["recipient"]),
        meta=meta, totals=totals, note=note, qr=qr, table=table, currency=currency,
        blocks=blocks, signatory=printed["signatory"],
        footer=printed_footer(printed["supplier"]),
    )


def _ship_to(order):
    address = order.shipping_address
    return address.formatted().replace("\n", ", ") if address else ""


def order_note(order, proforma):
    """What the paper says under its total: what it is and, on a proforma, where to pay."""
    if proforma:
        note = ("Proforma invoice: not a tax invoice, and no supply has been made under it. The tax invoice "
                "follows the delivery.")
        particulars = Company.get().bank_particulars()
        if particulars:
            note += f" Please remit to {particulars}."
        return note
    return ("We acknowledge your order as set out above and will advise dispatch. Prices and taxes are as "
            "agreed; the tax invoice follows the delivery.")


def render_order_pdf(order, proforma=False):
    """The sales order as an acknowledgement, or as a proforma invoice asking for the money."""
    meta = [
        ["Number", order.number or "(draft)"],
        ["Date", order.order_date.strftime("%d %b %Y") if order.order_date else ""],
    ]
    if their_order(order):
        meta.append(["Your order", their_order(order)])
    if order.payment_terms_id:
        meta.append(["Terms", order.payment_terms.name])
    meta += freight_meta(order)
    if _ship_to(order):
        meta.append(["Ship to", _ship_to(order)])
    totals = [["Subtotal", order.subtotal()]]
    for tax, amount in sorted(order.tax_breakdown().items(), key=lambda pair: pair[0].code):
        totals.append([tax.name, amount])
    totals.append(["Total", order.total()])
    return render_document(
        heading="Proforma Invoice" if proforma else "Order Acknowledgement", document=order,
        party=order.customer, address=order.billing_address, meta=meta, totals=totals,
        party_label="BILL TO" if proforma else "ORDERED BY", note=order_note(order, proforma),
    )


def total_in_words(document):
    """What a tax invoice writes under its total, for a rupee document; None in any other currency."""
    currency = document.currency
    if currency is None or currency.code != "INR":
        return None
    return f"Total in words: {rupees_in_words(document.total())}."


def render_quotation_pdf(quotation):
    """Return the quotation as PDF bytes."""
    meta = [
        ["Number", quotation.number or "(draft)"],
        ["Date", quotation.quotation_date.strftime("%d %b %Y") if quotation.quotation_date else ""],
    ]
    if quotation.valid_until:
        meta.append(["Valid until", quotation.valid_until.strftime("%d %b %Y")])
    if quotation.payment_terms_id:
        meta.append(["Terms", quotation.payment_terms.name])
    if quotation.reference:
        meta.append(["Reference", quotation.reference])

    totals = [["Subtotal", quotation.subtotal()]]
    for tax, amount in sorted(quotation.tax_breakdown().items(), key=lambda pair: pair[0].code):
        totals.append([tax.name, amount])
    totals.append(["Total", quotation.total()])

    note = None
    if quotation.valid_until:
        note = f"This quotation is valid until {quotation.valid_until:%d %b %Y}."

    return render_document(
        heading="Quotation", document=quotation, party=quotation.customer,
        address=quotation.billing_address, meta=meta, totals=totals,
        party_label="PREPARED FOR", note=note, table=_quotation_table(quotation),
    )


def _quotation_table(quotation):
    """
    The priced lines with their headings and notes in their places (L13, quotation_templates.py), in the columns the
    plain table prints; None, the plain table, when it has no wording of its own.
    """
    from .quotation_templates import TextKind, quotation_rows

    if not quotation.texts.exists():
        return None
    currency = quotation.currency
    header = ["Description", "Qty", "Unit price", "Disc", "Tax", "Amount"]
    widths = [68 * mm, 18 * mm, 26 * mm, 14 * mm, 20 * mm, 28 * mm]
    rows = []
    for kind, row in quotation_rows(quotation):
        if kind == "text":
            rows.append([bold(row.text) if row.kind == TextKind.SECTION else row.text, "", "", "", "", ""])
            continue
        rows.append([
            row.label(), counted(row.quantity), money(row.unit_price, currency),
            f"{row.discount_percent:,.0f}%" if row.discount_percent else "—",
            ", ".join(tax.code for tax, _ in row.tax_amounts()) or "—", money(row.net_amount(), currency),
        ])
    return header, rows, widths


def render_statement_pdf(statement):
    """Render a customer statement (from sales.customer_statement) as PDF."""
    currency = statement["currency"]
    customer = statement["customer"]

    meta = [["As at", statement["as_of"].strftime("%d %b %Y")]]
    if statement["since"]:
        meta.append(["From", statement["since"].strftime("%d %b %Y")])
    if customer.code:
        meta.append(["Account", customer.code])

    header = ["Date", "Type", "Reference", "Charges", "Credits", "Balance"]
    rows = []
    if statement["since"]:
        rows.append([
            statement["since"].strftime("%d %b %Y"), "Opening balance", "", "", "",
            money(statement["opening_balance"], currency),
        ])
    for entry in statement["entries"]:
        rows.append([
            entry.date.strftime("%d %b %Y"),
            entry.kind,
            entry.reference or entry.description or "—",
            money(entry.debit, currency) if entry.debit else "",
            money(entry.credit, currency) if entry.credit else "",
            money(entry.balance, currency),
        ])
    if not rows:
        rows.append(["—", "Nothing outstanding", "", "", "", money(Decimal("0"), currency)])

    totals = [["Balance due", statement["closing_balance"]]]
    if statement["overdue"] > 0:
        totals.insert(0, ["Of which overdue", statement["overdue"]])

    note = None
    if statement["overdue"] > 0:
        note = (
            f"{money(statement['overdue'], currency)} of this balance is past its due date. "
            "Please arrange payment, or contact us if any item is in dispute."
        )

    return render_document(
        heading="Statement", document=None, party=customer,
        address=customer.billing_address(), meta=meta, totals=totals,
        party_label="STATEMENT FOR", note=note, currency=currency,
        number=statement["as_of"].strftime("%Y-%m-%d"),
        table=(header, rows, [22 * mm, 30 * mm, 42 * mm, 26 * mm, 26 * mm, 28 * mm]),
    )


def batches_shipped(line):
    """
    The challan's batch column (O490): the batches that left, as the posted line's allocations say,
    each with its quantity in the stocking unit when there are several; the batch typed on a draft.
    """
    left = [(lot, quantity) for lot, _shelf, quantity in line.lots_shipped() if lot is not None]
    if not left:
        return line.lot.code if line.lot_id else "—"
    if len(left) == 1:
        return left[0][0].code
    unit = line.order_line.item.uom.code
    return ", ".join(f"{lot.code} {counted(quantity)} {unit}" for lot, quantity in left)


def render_delivery_pdf(delivery):
    """The delivery challan the lorry carries: what left, for whom, by which transporter and vehicle."""
    order = delivery.sales_order
    customer = order.customer
    meta = [
        ["Number", delivery.number or "(draft)"],
        ["Date", delivery.delivery_date.strftime("%d %b %Y") if delivery.delivery_date else ""],
        ["Order", order.number or ""],
    ]
    if their_order(order):
        meta.append(["Your order", their_order(order)])
    if delivery.reference:
        meta.append(["Reference", delivery.reference])
    if delivery.reverses_id:
        meta.append(["Returns", delivery.reverses.number])
    if delivery.transporter_id:
        meta.append(["Transporter", delivery.transporter.name])
    if delivery.lr_number:
        meta.append(["LR", f"{delivery.lr_number}" + (f" of {delivery.lr_date:%d %b %Y}" if delivery.lr_date else "")])
    if delivery.vehicle_number:
        meta.append(["Vehicle", delivery.vehicle_number])
    if delivery.received_on:
        meta.append(["Received", f"{delivery.received_on:%d %b %Y}" + (f" by {delivery.received_by}" if delivery.received_by else "")])

    header = ["Description", "Lot", "Quantity", "Unit"]
    rows, total = [], Decimal("0")
    for line in delivery.lines.select_related("order_line__item__uom", "order_line__uom", "lot"):
        words = their_words(line.order_line)
        rows.append([lines([line.order_line.label(), ", ".join(words)]) if words else line.order_line.label(),
                     batches_shipped(line),
                     counted(line.quantity_shipped), line.order_line.uom.code if line.order_line.uom_id else ""])
        total += line.quantity_shipped
    if not rows:
        rows.append(["No lines", "", "", ""])
    blocks = []
    if order.sample == SampleKind.FREE and not delivery.reverses_id:
        # A free sample leaves on this challan alone, with no invoice (O849): the paper the lorry carries says the
        # goods go free, and why no tax invoice travels with them. Goods given with no consideration to one who is
        # not related are no supply (Schedule I; CBIC Circular 92/11/2019-GST), so they move on a delivery challan
        # under rule 55(1)(c). The wording is the tax adviser's to confirm (reports/w3-trade-part3.md, left).
        meta.append(["Sent", "Free sample: no consideration"])
        blocks.append(("Free sample", "Goods sent free of cost as samples, not for sale: no consideration is charged "
                                      "and no tax invoice is issued. Not a supply; moved under this delivery "
                                      "challan, rule 55(1)(c) of the CGST Rules, 2017."))
    return render_document(
        heading="Return" if delivery.reverses_id else "Delivery Challan", document=delivery, party=customer,
        address=delivery.shipping_address or customer.shipping_address(), party_label="DELIVER TO",
        meta=meta, totals=[["Total quantity", counted(total)]],
        table=(header, rows, [92 * mm, 32 * mm, 28 * mm, 22 * mm]), blocks=blocks,
        note="Received the above goods in good condition." if not delivery.reverses_id else None,
    )


def render_pick_list_pdf(rows, *, heading, document, meta, where):
    """The route a picker carries: bin, goods, batch, quantity and which delivery each is for, in walking order."""
    header = ["Bin", "Goods", "Batch", "Quantity", "For"]
    body = [[row["bin"].code if row["bin"] else "—", f"{row['item'].sku} {row['item'].name}",
             row["lot"].code if row["lot"] else "—",
             counted(row['quantity']) + (f" ({row['problem']})" if row["problem"] else ""),
             ", ".join(row["for"])] for row in rows]
    if not body:
        body.append(["Nothing to pick", "", "", "", ""])
    return render_document(
        heading=heading, document=document, party=where, address=None, party_label="PICK AT",
        meta=meta, totals=[["Lines", str(len(rows))]],
        table=(header, body, [22 * mm, 60 * mm, 26 * mm, 34 * mm, 32 * mm]),
    )
