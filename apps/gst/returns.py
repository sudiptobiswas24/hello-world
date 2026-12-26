"""
GSTR-1 and GSTR-3B, compiled from what documents recorded when they
posted.

Nothing here reads a party's profile, an item's HSN code or a tax's rate
as they stand today. Each figure is what a document froze when it
posted: its taxes, rates and return columns, the party's GSTIN,
registration and state, the line's HSN. A customer who re-registers in
another state next month does not move last month's sale, and a return
compiled twice for the same period gives the same figures.

A document posted before tax recording existed has none of that, so a
period containing one is refused rather than filled in from today's
configuration.

Built:
- GSTR-1: B2B (with SEZ), B2CL, B2CS, exports, credit notes to
  registered (CDNR) and unregistered (CDNUR) buyers, nil / exempt /
  non-GST, the HSN summary split B2B and B2C, documents issued, and
  advances (table 11: 11A received and not invoiced in the period, 11B
  adjusted against an invoice or refunded).
- GSTR-3B: 3.1(a), (b), (c), (d), (e); 3.2; 4(A)(1), 4(A)(3), 4(A)(5); 5; and
  6.1's reverse-charge row: the tax owed and what challans paid of it in
  cash (reverse_charge.GstCashPayment); and 6.1's working, the tax payable
  split into what credit may set off and what must be paid in cash, the
  cash footed to the ledger (`6.1_working`). 4(A)(3) is what was paid, not what
  was owed: credit on reverse charge waits for the payment (Rule 36(1)(b)).

Not built, and returned as `not_built` rather than left looking
complete: import of services (4(A)(2)), amendments, e-commerce operators, and table 6's set-off of
tax other than reverse charge, interest and late fee.

Nothing is filed. Filing needs GSTN credentials through a GST Suvidha
Provider, which this system does not hold. `gstr1_json` gives the
offline tool's shape; validate it in that tool before uploading.
"""

import calendar
import datetime
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from apps.core.documents import grouped

from apps.accounting.gst import GstSettings
from apps.accounting.models import round_money
from apps.purchasing.models import Bill
from apps.sales.models import Invoice

from .particulars import hsn_is_short, reports_six_digits

ZERO = Decimal("0")
HEADS = ("igst", "cgst", "sgst", "cess")
ZERO_RATED = ("sez", "overseas")
NOT_BUILT = [
    "4(A)(2): import of services",
    "4(A)(4): inward supplies from an Input Service Distributor",
    "Amendments to earlier periods",
    "Supplies through e-commerce operators",
]
# The portal refuses a document number longer than this.
NUMBER_LIMIT = 16


def month(period):
    """'2026-09' → (1 Sep 2026, 30 Sep 2026)."""
    try:
        year, number = (int(part) for part in period.split("-"))
        last = calendar.monthrange(year, number)[1]
        # Built inside the question too: 99999-01 and 0000-01 are months to calendar, not to a date (O291).
        return datetime.date(year, number, 1), datetime.date(year, number, last)
    except (ValueError, AttributeError, OverflowError):
        raise ValidationError(f"{period!r} is not a period; give it as YYYY-MM.") from None


def _money():
    return {head: ZERO for head in HEADS} | {"taxable": ZERO}


def _add(total, line, sign=1):
    total["taxable"] += sign * line.taxable
    for head in HEADS:
        total[head] += sign * getattr(line, head)


@dataclass
class Line:
    hsn: str
    uqc: str
    quantity: Decimal
    nature: str  # taxed, zero_rated, nil, exempt, non_gst
    rate: Decimal
    taxable: Decimal
    igst: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    cess: Decimal = ZERO
    source: object = None
    rates: dict = field(default_factory=dict)
    # Tax the company pays on the supplier's behalf, by head: reported in
    # 3.1(d) as owed and in 4(A)(3) as credit, never in 4(A)(5).
    reverse_charge: dict = field(default_factory=dict)


@dataclass
class Document:
    source: object
    is_note: bool
    number: str
    date: datetime.date
    gstin: str
    registration: str
    place: str
    inter: bool
    value: Decimal
    lines: list = field(default_factory=list)
    is_debit: bool = False

    @property
    def sign(self):
        """A credit note takes away; an invoice and a debit note (O235) add."""
        return -1 if self.is_note and not self.is_debit else 1

    @property
    def registered(self):
        return bool(self.gstin)

    @property
    def zero_rated(self):
        return self.registration in ZERO_RATED

    def taxed(self):
        return [line for line in self.lines if line.nature in ("taxed", "zero_rated")]

    def igst(self):
        return sum((line.igst for line in self.lines), ZERO)


def _uqc(line):
    """The code of the unit the line's quantity is in: its order's, else the item's."""
    # A debit note's line bills more for its invoice's line, in that line's unit (review F6).
    debited = getattr(line, "debits_line", None)
    if debited is not None and getattr(line, "item", None) is None:
        line = debited
    item = getattr(line, "item", None)
    if item is None:
        return "NA"
    order_line = getattr(line, "order_line", None)
    unit = getattr(order_line, "uom", None) or item.uom
    code = getattr(unit, "gst_uqc", None)
    return code.code if code else "OTH"


def _document(source, date, state, is_note):
    rate = source.exchange_rate or Decimal("1")

    def base(amount):
        return round_money(amount * rate)

    place = source.place_of_supply
    document = Document(
        source=source, is_note=is_note, number=source.number, date=date,
        gstin=source.party_gstin, registration=source.party_registration,
        # No place at all is reported as local and flagged: neither answer
        # is known, and inter-state would add a state to table 3.2.
        # A supply to an SEZ is inter-state whatever the states (IGST Act s.7(5)(b)).
        place=place, inter=((place != state) or source.party_registration == "sez") if place else False,
        value=base(source.total()),
    )
    # In entry order: the e-invoice numbers its items from these.
    for line in sorted(source.lines.all(), key=lambda line: line.pk):
        rows = list(line.recorded_taxes.all())
        gst = [row for row in rows if row.gst_head in HEADS]
        if document.zero_rated:
            nature = "zero_rated"
        elif not rows:
            nature = "exempt"
        elif not gst:
            nature = "non_gst"
        elif all(row.rate == 0 for row in gst):
            nature = "nil"
        else:
            nature = "taxed"
        hsn = line.hsn_code
        uqc = "NA" if hsn.startswith("99") else _uqc(line)
        recorded = Line(
            hsn=hsn, uqc=uqc,
            # A debit note adds value, not quantity: its goods line keeps the invoice's unit at nothing more.
            quantity=ZERO if uqc == "NA" or getattr(line, "debits_line_id", None) else line.quantity,
            nature=nature,
            rate=sum((row.rate for row in gst if row.gst_head != "cess"), ZERO),
            taxable=base(line.net_amount()),
            source=line,
        )
        for row in gst:
            if row.reverse_charge:
                recorded.reverse_charge[row.gst_head] = recorded.reverse_charge.get(row.gst_head, ZERO) \
                    + base(row.amount)
                continue
            setattr(recorded, row.gst_head, getattr(recorded, row.gst_head) + base(row.amount))
            recorded.rates[row.gst_head] = recorded.rates.get(row.gst_head, ZERO) + row.rate
        document.lines.append(recorded)
    return document


def _settings():
    settings = GstSettings.active()
    if settings is None:
        raise ValidationError("GST is not set up: there is no active registration.")
    return settings


def _refuse_unrecorded(queryset, what):
    unrecorded = list(queryset.filter(taxes_recorded=False).values_list("number", flat=True))
    if unrecorded:
        raise ValidationError(
            f"{len(unrecorded)} {what} in this period posted before taxes were "
            f"recorded ({', '.join(unrecorded[:10])}); a return cannot be "
            "compiled from figures they never froze."
        )


def _invoice_queryset(start, end):
    # Down payments carry no GST — none is due on an advance for goods —
    # and neither do the credit notes that give one back.
    # Nor do opening balances brought in at go-live: the old system
    # reported those supplies, in returns already filed.
    return Invoice.objects.filter(
        posted=True, is_down_payment=False, is_opening_balance=False,
        invoice_date__gte=start, invoice_date__lte=end,
    ).exclude(credits__is_down_payment=True).exclude(
        # A plain credit of an opening balance is no supply; a note with
        # its own GST on the old invoice is (credit_old_supply).
        credits__is_opening_balance=True, corrects_old_supply=False).exclude(
        # An invoice whose IRN the portal cancelled is off GSTR-1 there, and the note the books
        # reverse it by was never issued (einvoice.record_cancellation): neither is reported here.
        einvoice__cancelled_at__isnull=False).exclude(cancels_irn_of__isnull=False)


def _invoices(start, end, state):
    queryset = _invoice_queryset(start, end)
    _refuse_unrecorded(queryset, "invoices and credit notes")
    queryset = queryset.select_related("credits", "debits").prefetch_related(
        "lines__recorded_taxes__tax", "lines__item__uom__gst_uqc",
    ).order_by("invoice_date", "number")
    return [
        _note_or_invoice(invoice, state)
        for invoice in queryset
    ]


def _note_or_invoice(invoice, state):
    """An invoice, or a note on one: a credit note, or a debit note (O235), reported in CDNR/CDNUR."""
    document = _document(invoice, invoice.invoice_date, state, invoice.is_credit_note() or invoice.is_debit_note())
    document.is_debit = invoice.is_debit_note()
    return document


def _bill_queryset(start, end, reported=False):
    # The mirror of _invoices: a prepayment is no inward supply, and
    # neither is the debit note that gives one back. Counted, its lines
    # carry no tax and read as exempt purchases, netted out of table 5.
    # `reported`: the bills a return of [start, end] reports, by the month kept at posting (O727), which for
    # a bill received after its month's GSTR-3B was filed is the month it was posted in; else by bill date.
    dated = Q(bill_date__gte=start, bill_date__lte=end)
    if reported:
        dated = (Q(reported_in="") & dated) | Q(reported_in__gte=f"{start:%Y-%m}", reported_in__lte=f"{end:%Y-%m}")
    return Bill.objects.filter(dated,
        posted=True, is_prepayment=False, is_opening_balance=False,
    ).exclude(debits__is_prepayment=True).exclude(
        debits__is_opening_balance=True, corrects_old_supply=False)


def _bills(start, end, state, reported=False):
    queryset = _bill_queryset(start, end, reported)
    _refuse_unrecorded(queryset, "bills and debit notes")
    queryset = queryset.prefetch_related("lines__recorded_taxes__tax").order_by("bill_date", "number")
    return [_document(bill, bill.bill_date, state, bill.is_debit_note()) for bill in queryset]


def _section(document, settings, value=None):
    """Where an invoice is reported in GSTR-1; `value` when not the document's own."""
    if document.registration == "overseas":
        return "exp"
    if document.registered:
        return "b2b"
    # The limit the invoice posted under (O287), kept on it; read live only for one posted before it was kept.
    limit = getattr(document.source, "b2cl_limit", None)
    if document.inter and (document.value if value is None else value) > (settings.b2cl_limit if limit is None
                                                                            else limit):
        return "b2cl"
    return "b2cs"


def _b2b_type(document):
    """A B2B invoice's type, regular or to an SEZ with or without payment; a note's is its invoice's."""
    if document.registration != "sez":
        return "regular"
    return "sez_with_payment" if document.igst() else "sez_without_payment"


INVOICE_TYPES = {"regular": "R", "sez_with_payment": "SEWP", "sez_without_payment": "SEWOP"}


def _items(document):
    """The taxed lines of a document, one row per rate."""
    by_rate = defaultdict(_money)
    for line in document.taxed():
        _add(by_rate[line.rate], line)
    return [{"rate": rate} | totals for rate, totals in sorted(by_rate.items())]


def _head(document):
    return {
        "number": document.number,
        "date": document.date,
        "value": document.value,
        "place_of_supply": document.place,
    }


def _shipping_bill(invoice):
    """Table 6A's shipping bill for an export invoice, as recorded on it (sales.exports), or None."""
    from apps.sales.exports import ShippingBill

    bill = ShippingBill.objects.filter(invoice=invoice).first()
    if bill is None:
        return None
    return {"port_code": bill.port_code, "number": bill.sb_number, "date": bill.sb_date}


def gstr1(start, end):
    """
    Outward supplies for the period, table by table.

    A credit note is reported where its invoice was: against a
    registered buyer in CDNR; against a large inter-state or an export
    invoice in CDNUR; against anything in the B2C summary by netting it
    there, which is what the summary is.
    """
    settings = _settings()
    documents = _invoices(start, end, settings.state)
    result = {
        "gstin": settings.gstin, "period": (start, end),
        "b2b": [], "b2cl": [], "exp": [], "b2cs": [], "cdnr": [], "cdnur": [],
        "nil": {}, "hsn_b2b": [], "hsn_b2c": [], "documents": [],
        "advances_received": [], "advances_adjusted": [],
        "warnings": [], "not_built": NOT_BUILT,
    }
    b2cs = defaultdict(_money)
    nil = defaultdict(lambda: {"nil": ZERO, "exempt": ZERO, "non_gst": ZERO})
    hsn = {"hsn_b2b": defaultdict(lambda: _money() | {"quantity": ZERO}),
           "hsn_b2c": defaultdict(lambda: _money() | {"quantity": ZERO})}

    for document in documents:
        sign = document.sign
        original = (document.source.debits if document.is_debit else document.source.credits) if document.is_note else None
        if original is not None and original.is_opening_balance:
            # The old invoice is here only as what was owed on it: the note
            # froze the same buyer, and says what the old one was for.
            invoice = document
            section = _section(document, settings, value=document.source.old_invoice_value or ZERO)
        else:
            if original is not None and original.taxes_recorded:
                invoice = _document(original, original.invoice_date, settings.state, False)
            else:
                # An invoice or, for a note whose invoice predates recording,
                # the note itself: it froze the same party when it posted.
                invoice = document
            section = _section(invoice, settings)

        if section == "b2cs":
            for line in document.taxed():
                _add(b2cs[(document.inter, document.place, line.rate)], line, sign)
        elif not document.is_note:
            entry = _head(document) | {"items": _items(document)}
            if section == "b2b":
                entry |= {"gstin": document.gstin, "type": _b2b_type(document)}
            elif section == "exp":
                entry["type"] = "with_payment" if document.igst() else "without_payment"
                # Table 6A: the shipping bill customs gave it, recorded on the invoice (sales.exports, L20).
                entry["shipping_bill"] = _shipping_bill(document.source)
                if entry["shipping_bill"] is None and document.source.moves_goods():
                    result["warnings"].append(
                        f"{document.number}: an export of goods with no shipping bill recorded. Record it on the "
                        "invoice once customs give it: the IGST refund and the FEMA period both run from it.")
            result[section].append(entry)
        else:
            entry = _head(document) | {
                # The old system's number, for a note on one of its invoices.
                "original": original.reference if original.is_opening_balance else original.number,
                "original_date": original.invoice_date,
                "items": _items(document),
                "note_type": "D" if document.is_debit else "C",
            }
            if section == "b2b":
                # Filed as the invoice it corrects was (O285): a note on an SEZ invoice is an SEZ note.
                result["cdnr"].append(entry | {"gstin": document.gstin, "type": _b2b_type(invoice)})
            else:
                kind = "b2cl" if section == "b2cl" else (
                    "exp_with_payment" if invoice.igst() else "exp_without_payment"
                )
                result["cdnur"].append(entry | {"type": kind})

        key = ("inter" if document.inter else "intra",
               "registered" if document.registered else "unregistered")
        for line in document.lines:
            if line.nature in ("nil", "exempt", "non_gst"):
                nil[key][line.nature] += sign * line.taxable

        table = "hsn_b2b" if document.registered else "hsn_b2c"
        for line in document.lines:
            row = hsn[table][(line.hsn, line.uqc, line.rate)]
            _add(row, line, sign)
            row["quantity"] += sign * line.quantity
            if not line.hsn:
                result["warnings"].append(f"{document.number}: a line has no HSN or SAC code.")
            elif line.uqc == "OTH":
                result["warnings"].append(
                    f"{document.number}: HSN {line.hsn} is in a unit with no GST unit code."
                )
            # The rule the e-invoice refuses by (particulars.hsn_is_short), from the day the company
            # declared its turnover past 5 crore. An item may hold four digits, so a four-digit code
            # went into the summary without a word, on a B2C invoice no IRN ever looked at (O539).
            if hsn_is_short(line.hsn) and reports_six_digits(settings, document.date):
                result["warnings"].append(
                    f"{document.number}: HSN {line.hsn} has {len(line.hsn)} digits. From "
                    f"{settings.einvoicing_from:%d %b %Y} the company reports six or more."
                )
        if len(document.number) > NUMBER_LIMIT:
            result["warnings"].append(
                f"{document.number} is longer than the {NUMBER_LIMIT} characters the "
                "portal accepts."
            )
        if not document.place and not document.zero_rated:
            result["warnings"].append(
                f"{document.number} has no place of supply: its party had no state "
                "when it posted."
            )

    result["b2cs"] = [
        {"supply": "inter" if inter else "intra", "place_of_supply": place, "rate": rate}
        | totals
        for (inter, place, rate), totals in sorted(b2cs.items())
        if any(totals.values())
    ]
    result["nil"] = {f"{supply}_{party}": totals for (supply, party), totals in sorted(nil.items())}
    for table, rows in hsn.items():
        result[table] = [
            {"hsn": code, "uqc": uqc, "rate": rate} | totals
            for (code, uqc, rate), totals in sorted(rows.items())
        ]
    result["documents"] = _documents_issued(start, end)
    received, adjusted = _advances(start, end, settings.state)
    result["advances_received"], result["advances_adjusted"] = _rows(received), _rows(adjusted)
    result["warnings"] = sorted(set(result["warnings"]))
    return result


def _rows(totals):
    return [
        {"supply": "inter" if inter else "intra", "place_of_supply": place, "rate": rate} | money
        for (inter, place, rate), money in sorted(totals.items())
        if any(money.values())
    ]


def _advances(start, end, state):
    """
    Table 11: tax on advances for services (job work), by place and rate.

    11A is tax on advances received in the period and not adjusted in it:
    what was received less what was drawn down or given back by the end
    of the period. 11B is the tax on earlier advances adjusted in the
    period, against an invoice or by a refund. An advance received and
    invoiced in the same month is in neither, as the portal expects.
    """
    from apps.sales.models import Invoice

    received, adjusted = defaultdict(_money), defaultdict(_money)
    deposits = Invoice.objects.filter(
        posted=True, is_down_payment=True, invoice_date__lte=end,
        lines__recorded_taxes__gst_head__in=HEADS,
    ).distinct().prefetch_related(
        "lines__recorded_taxes", "applications__tax_reversals__tax",
        "credit_notes__lines__recorded_taxes",
    )
    for deposit in deposits:
        document = _document(deposit, deposit.invoice_date, state, False)
        (line,) = document.lines
        key = (document.inter, document.place, line.rate)
        rate = deposit.exchange_rate or Decimal("1")
        events = []
        for application in deposit.applications.all():
            event = _money()
            for row in application.tax_reversals.all():
                if row.tax.gst_head in HEADS:
                    event[row.tax.gst_head] += round_money(row.amount * rate)
            event["taxable"] = round_money(application.amount * rate) - sum(event[head] for head in HEADS)
            events.append((application.date, event))
        for note in deposit.credit_notes.all():
            if note.posted:
                (returned,) = _document(note, note.invoice_date, state, True).lines
                event = _money()
                _add(event, returned)
                events.append((note.invoice_date, event))
        if start <= deposit.invoice_date:
            row = received[key]
            _add(row, line)
            for when, event in events:
                if when <= end:
                    for column in event:
                        row[column] -= event[column]
        else:
            for when, event in events:
                if start <= when <= end:
                    for column in event:
                        adjusted[key][column] += event[column]
    return received, adjusted


# Table 13's natures of document, as the portal numbers them (doc_num).
DOCUMENT_NATURES = {
    "invoices": (1, "Invoices for outward supply"),
    "debit_notes": (4, "Debit Note"),
    "credit_notes": (5, "Credit Note"),
    "receipt_vouchers": (6, "Receipt Voucher"),
    "refund_vouchers": (8, "Refund Voucher"),
    "job_work_challans": (9, "Delivery Challan for job work"),
}


def _series_of(number):
    """'INV-2026-00012' -> ('INV-2026-', 12): the series a number belongs to, and its place in it."""
    match = re.search(r"(\d+)(\D*)$", number)
    if match is None:
        return number, 0
    return number[:match.start()] + "#" + match.group(2), int(match.group(1))


def _documents_issued(start, end):
    """
    Table 13: every number a series gave out in the period, whatever table
    its document is reported in, or none. A down payment takes an invoice
    number and is no supply: read from the supplies reported, INV-1 to
    INV-3 with the down payment between them said 2 were issued in a range
    of three. Job-work challans are a nature of their own; one withdrawn is
    cancelled.
    """
    from apps.manufacturing.jobwork import JobWorkChallan

    numbered = Invoice.objects.filter(posted=True, invoice_date__gte=start, invoice_date__lte=end).exclude(number="")
    # The old system's open invoices take a number here but were issued there, and a plain credit of
    # one is no supply: as _invoices leaves them out of every table, table 13 does not count them (O286).
    numbered = numbered.exclude(is_opening_balance=True).exclude(
        credits__is_opening_balance=True, corrects_old_supply=False)
    # (number, when withdrawn): an invoice is withdrawn only by its IRN's cancellation, which
    # withdraws the note the books reverse it by as well; any other correction is a credit note.
    kinds = (
        ("invoices", numbered.filter(credits__isnull=True, debits__isnull=True, is_down_payment=False).values_list(
            "number", "einvoice__cancelled_at")),
        ("debit_notes", numbered.filter(debits__isnull=False).values_list("number", "einvoice__cancelled_at")),
        ("credit_notes", numbered.filter(credits__isnull=False, credits__is_down_payment=False).values_list(
            "number", "cancels_irn_of__cancelled_at")),
        # Rule 50 and 51 vouchers, each its own nature and series (review F3).
        ("receipt_vouchers", numbered.filter(is_down_payment=True, credits__isnull=True).values_list(
            "number", "einvoice__cancelled_at")),
        ("refund_vouchers", numbered.filter(credits__is_down_payment=True).values_list(
            "number", "cancels_irn_of__cancelled_at")),
        ("job_work_challans", JobWorkChallan.objects.filter(
            posted=True, challan_date__gte=start, challan_date__lte=end).exclude(number="").values_list(
            "number", "voided_at")),
    )
    # A leaf of a downtime book spoiled on paper is a number of its series cancelled (g117).
    from apps.core.downtime import SpoiledLeaf

    spoiled = {"invoices": [(leaf.number, True) for leaf in SpoiledLeaf.objects.filter(
        book__kind="sales.invoice", on_date__gte=start, on_date__lte=end)]}
    rows = []
    for kind, issued in kinds:
        series = defaultdict(list)
        for number, withdrawn in [*issued, *spoiled.get(kind, [])]:
            key, place = _series_of(number)
            series[key].append((place, number, withdrawn is not None))
        for numbers in (sorted(found) for _, found in sorted(series.items())):
            cancelled = sum(1 for _, _, withdrawn in numbers if withdrawn)
            rows.append({"kind": kind, "from": numbers[0][1], "to": numbers[-1][1], "total": len(numbers),
                         "cancelled": cancelled})
    return rows


def gstr3b(start, end, recording=False):
    """
    The monthly summary: tax on outward supplies, and input tax credit.

    Credit is claimed only on a bill from a registered, regular supplier.
    A composition dealer cannot charge tax, an unregistered one has no
    GSTIN to claim against, and an SEZ unit's supply is an import; tax on
    their bills is listed in the warnings, not claimed.
    """
    settings = _settings()
    result = {
        "gstin": settings.gstin, "period": (start, end),
        "3.1a": _money(), "3.1b": _money(), "3.1c": _money(), "3.1d": _money(), "3.1e": _money(),
        "3.2": [], "4A1": _money(), "4A3": _money(), "4A5": _money(), "5": {"inter": ZERO, "intra": ZERO},
        "6.1": {},
        "5_non_gst": {"inter": ZERO, "intra": ZERO},
        "warnings": [], "not_built": NOT_BUILT,
    }
    table = {"taxed": "3.1a", "zero_rated": "3.1b", "nil": "3.1c", "exempt": "3.1c",
             "non_gst": "3.1e"}
    unregistered = defaultdict(_money)
    for document in _invoices(start, end, settings.state):
        sign = document.sign
        for line in document.lines:
            _add(result[table[line.nature]], line, sign)
            if (line.nature == "taxed" and document.inter
                    and (not document.registered or document.registration == "composition")):
                _add(unregistered[document.place], line, sign)
    result["3.2"] = [
        {"place_of_supply": place, "taxable": totals["taxable"], "igst": totals["igst"]}
        for place, totals in sorted(unregistered.items())
    ]
    # Tax on advances for services is due when they are received, and
    # given back when they are adjusted: table 11 of GSTR-1, net, in 3.1(a).
    received, adjusted = _advances(start, end, settings.state)
    for totals, sign in ((received, 1), (adjusted, -1)):
        for money in totals.values():
            for column in money:
                result["3.1a"][column] += sign * money[column]

    from apps.purchasing.imports import BillOfEntry

    documents = _bills(start, end, settings.state, reported=True)
    # A bill of entry's duty bill, and the note its void raises, are customs duty and the IGST paid on an
    # import, claimed in 4(A)(1) (itc.py): no inward supply, so not read as exempt in table 5 (O726).
    customs = {pk for pair in BillOfEntry.objects.filter(
        Q(duty_bill__in=[document.source.pk for document in documents])
        | Q(void_note__in=[document.source.pk for document in documents])).values_list("duty_bill", "void_note")
        for pk in pair if pk}
    for document in documents:
        if document.source.pk in customs:
            continue
        sign = document.sign
        # A supply from an SEZ unit is an import in substance: its IGST is
        # paid on the bill of entry, not claimed off the unit's invoice.
        claimable = document.registered and document.registration == "regular"
        for line in document.lines:
            if line.reverse_charge:
                # Owed by the company whoever the supplier is; claimed back
                # in 4(A)(3) once paid in cash, below.
                result["3.1d"]["taxable"] += sign * line.taxable
                for head, amount in line.reverse_charge.items():
                    result["3.1d"][head] += sign * amount
                continue
            if document.registration == "overseas":
                # An import of goods: its IGST is paid at customs and claimed off the bill of entry (4(A)(1));
                # the supplier's invoice is no exempt or non-GST inward supply (O726).
                continue
            if line.nature in ("nil", "exempt"):
                result["5"]["inter" if document.inter else "intra"] += sign * line.taxable
            elif line.nature == "non_gst":
                result["5_non_gst"]["inter" if document.inter else "intra"] += sign * line.taxable
            elif claimable:
                continue  # claimed through the ledger, below
            elif any(getattr(line, head) for head in HEADS):
                result["warnings"].append(
                    f"{document.number}: the supplier's registration is "
                    f"{document.registration or 'unknown'}, so tax on its bill is not "
                    "claimed as credit."
                )
    # Input credit is claimed once, in the month the ledger says (itc.py): its own month's documents, and any
    # an earlier filed return went without; a month filed reads back what it claimed.
    from .itc import credit, totals

    found = credit(start, end, settings.state, recording=recording)
    result["itc"], result["itc_held"] = {"claimed": found["claimed"]}, found["held"]
    result["itc_lapsed"] = found.get("lapsed", [])
    result["4A1"] = totals(result["itc"]["claimed"], "4A1")
    result["4A5"] = totals(result["itc"]["claimed"], "4A5")
    if found["held"]:
        # A debit note waiting with its held bill is listed below nil (credit_of signs it): said apart, not netted
        # into what the bills carry, which read 0.00 held for a bill whose whole note waited with it (O738).
        bills = [row for row in found["held"] if sum((row[head] for head in HEADS), ZERO) >= 0]
        notes = [row for row in found["held"] if row not in bills]
        said = []
        if bills:
            waiting = sum((row[head] for row in bills for head in HEADS), ZERO)
            said.append(f"{len(bills)} purchase document(s) carry {grouped(waiting)} of input credit not claimed this "
                        "month: credit waits for the month GSTR-2B shows the supplier's invoice (s.16(2)(aa)).")
        if notes:
            back = -sum((row[head] for row in notes for head in HEADS), ZERO)
            said.append(f"{len(notes)} debit note(s) waiting with their bills take back {grouped(back)} of it once "
                        "those are claimed.")
        result["warnings"].append(" ".join([*said, "Each is listed under Credit held, with its reason."]))
    # Reverse charge is paid in cash, never from credit (s.2(82), s.49(4)), and its credit is taken once
    # paid (Rule 36(1)(b)): 6.1 and 4(A)(3) read the challans standing for the period, not the bills (mistake 4).
    from .reverse_charge import credit_claimed, paid_in_cash

    paid = paid_in_cash(start, end)
    payable = {head: result["3.1d"][head] for head in HEADS}
    # Credit only where the document stands as well (s.16(2)(a)): the self-invoice for a supplier not
    # registered, the supplier's invoice for one who was. Read from the credits claimed, not recomputed.
    result["4A3"] = credit_claimed(start, end)
    for head in HEADS:
        if paid[head] != result["4A3"][head]:
            result["warnings"].append(
                f"Reverse charge {head.upper()}: {grouped(paid[head])} paid in cash, {grouped(result['4A3'][head])} "
                "claimed; the rest "
                "waits for its self-invoice.")
    # 4(B), 4(D) and 4(C), the net credit: after every 4(A) row it nets, 4(A)(3) included.
    _reversals(result, start, recording)
    result["6.1"] = {"reverse_charge": {"payable": payable, "paid_through_itc": {head: ZERO for head in HEADS},
                                        "paid_in_cash": dict(paid)}}
    for head in HEADS:
        if payable[head] != paid[head]:
            result["warnings"].append(
                f"Reverse charge {head.upper()}: {grouped(payable[head])} owed for the period, {grouped(paid[head])} "
                "paid in cash; "
                "the credit is claimed only on what is paid.")
    # The working behind table 6.1, not a reported figure (left out when a filed return is compared):
    # the tax payable split into what credit may set off and what must be paid in cash. Output tax
    # excludes tax payable on reverse charge (s.2(82)) and the credit ledger pays only output tax
    # (s.49(4)), so reverse charge is cash, always; the rest may be paid from credit, in the order the
    # portal applies (s.49(5), s.49A, Rule 88A) against a credit ledger the portal keeps, not these books.
    from .reverse_charge import owed_against_the_ledger

    # A 4(C) below nil is tax payable other than reverse charge, added to 6.1 as the portal does (setoff.py).
    # Output tax below nil under a head is carried as the set-off carries it, by the set-off's own rule
    # (setoff.carry): 6.1 once took 3.1 as compiled, and a month whose credit notes passed its sales showed tax
    # payable of -9,000.00 beside a set-off that cleared nil and carried the 9,000.00.
    from .setoff import carry, paid_by

    taken_back = {head: max(-result["4C"][head], ZERO) for head in HEADS}
    carried = carry(f"{start:%Y-%m}", {head: result["3.1a"][head] + result["3.1b"][head] for head in HEADS})
    output = {head: carried["output"][head] + taken_back[head] for head in HEADS}
    credit = dict(result["4C"])
    footing = owed_against_the_ledger()
    result["6.1_working"] = {
        "payable": {head: output[head] + payable[head] for head in HEADS},
        "credit_may_set_off": output,
        "brought": carried["brought"],
        "carried": carried["carried"],
        "taken_back": taken_back,
        "credit_of_the_period": credit,
        "cash_only": payable,
        "paid_in_cash": dict(paid),
        "still_to_pay_in_cash": {head: payable[head] - paid[head] for head in HEADS},
        "ledger": footing,
        # What the month's standing set-off paid of the rest, from credit and by its challan (drive gst5).
        "set_off": paid_by(f"{start:%Y-%m}"),
    }
    below = _below_nil(result)
    if below:
        result["warnings"].append(below)
    if not footing["agrees"]:
        result["warnings"].append(
            f"Reverse charge still to pay in cash is {grouped(footing['to_pay'])} by the bills and challans, and "
            f"{grouped(footing['ledger'])} in the ledger accounts it is owed into: something else moved them by "
            f"{grouped(footing['difference'])}.")
    # A month set off before it is filed, then posted into: the set-off paid other figures (setoff.py).
    from .setoff import moved_from_the_set_off

    moved = moved_from_the_set_off(f"{start:%Y-%m}", result)
    if moved:
        result["warnings"].append(moved)
    result["warnings"] = sorted(set(result["warnings"]))
    return result


def _below_nil(result):
    """
    A sentence if table 3.1(a) or (b) is below nil anywhere, else "". The month's credit notes are more than its
    supplies: s.34(2) of the CGST Act lets a credit note declared in the return reduce the tax liability, and the
    set-off clears nil under the head and carries the rest against the same head's output tax of the months after
    (setoff.carry), as the portal's negative liability statement carries it. What the return itself shows is not
    settled here: GSTN's FAQ on GSTR-3B says such a value arises from credit notes and that a negative GSTR-2B value
    is filled in as nil, while the negative liability statement lets a negative liability be entered and carries it.
    The figures stay as the documents net them, and the question is said, for the tax adviser.
    """
    parts = []
    for table, name in (("3.1a", "3.1(a)"), ("3.1b", "3.1(b)")):
        below = [(field, result[table][field]) for field in ("taxable", *HEADS) if result[table][field] < 0]
        if below:
            parts.append(f"{name} " + ", ".join(
                f"{'taxable value' if field == 'taxable' else field.upper()} {grouped(value)}" for field, value in below))
    if not parts:
        return ""
    return (f"Below nil: {'; '.join(parts)}. The month's credit notes are more than its supplies; the set-off clears "
            "nil under the head and carries the rest against its output tax of the months after (CGST Act s.34(2)), "
            "as 6.1 shows. Whether the portal takes the figure below nil, into its negative liability statement, or "
            "at nil is for the tax adviser to say before this return is filed.")


def _reversals(result, start, recording):
    """
    4(B) and 4(D): credit taken back and given back (reversals.py), each reported in the month its event is
    kept for. A reclaim is claimed again in 4(A)(5) and shown in 4(D)(1) (circular 170/02/2022). 4(C) is the
    net credit the month adds to the credit ledger.
    """
    from .reversals import reported as reversals_reported, review

    period = f"{start:%Y-%m}"
    tables, rows = reversals_reported(period)
    for table in ("4B1", "4B2", "4D1", "4D2"):
        result[table] = dict(tables.get(table, {head: ZERO for head in HEADS}))
    # 17(5) tax claimed in this compile and not booked yet: taken back beside its claim. A row the ledger
    # reads back (claimed_in) was booked as its filing was recorded, and is in the events already.
    for row in result["itc"]["claimed"]:
        if "claimed_in" not in row and row.get("blocked"):
            for head in HEADS:
                result["4B1"][head] += row["blocked"][head]
    for head in HEADS:
        result["4A5"][head] += result["4D1"][head]
    result["itc_reversals"] = rows
    result["4C"] = {head: result["4A1"][head] + result["4A3"][head] + result["4A5"][head]
                    - result["4B1"][head] - result["4B2"][head] for head in HEADS}
    # What a review today would book that is not booked yet: said, while the month is still open to it.
    from apps.accounting.gst import GstReturnFiled

    from .reversals import open_month

    today = timezone.localdate()
    if open_month(today) == period and (recording or not GstReturnFiled.objects.filter(
            return_name="gstr3b", period=period).exists()):
        waiting = review(dry_run=True)
        if waiting:
            result["warnings"].append(
                f"The credit review has {len(waiting)} reversal(s) or reclaim(s) not booked yet (Rule 37, s.17(5), "
                "s.16(4)): run it before filing, or this return goes without them.")


def _amount(value):
    """Money for the offline tool's JSON: the exact Decimal, never a float (O728); gstr1_json_text writes it."""
    return Decimal(value)


def _number(value):
    """A rate or quantity: exact, without the column's trailing zeros (18.0000 is 18), never in exponent form."""
    value = Decimal(value)
    return value.quantize(Decimal(1)) if value == value.to_integral_value() else value.normalize()


_EXACT = "\u0000exact:"


def gstr1_json_text(payload):
    """
    gstr1_json's payload as the file's text: every amount written as the exact number it is (O728), where
    json would write a float's binary approximation, 1456790.0 for 1456790.00 and worse past fifteen digits.
    """
    import json

    def exact(value):
        if isinstance(value, Decimal):
            return _EXACT + format(value, "f")
        raise TypeError(f"{type(value).__name__} is not a figure of the return.")

    text = json.dumps(payload, default=exact)
    return re.sub(r'"\\u0000exact:(-?[0-9]+(?:\.[0-9]+)?)"', r"\1", text)


def _gstn_date(value):
    return value.strftime("%d-%m-%Y")


def _gstn_items(items, heads=("iamt", "camt", "samt", "csamt")):
    names = {"iamt": "igst", "camt": "cgst", "samt": "sgst", "csamt": "cess"}
    return [
        {"num": index, "itm_det": {"rt": _number(item["rate"]), "txval": _amount(item["taxable"])}
         | {key: _amount(item[names[key]]) for key in heads}}
        for index, item in enumerate(items, start=1)
    ]


def _gstn_advances(rows):
    by_place = defaultdict(list)
    for row in rows:
        by_place[(row["place_of_supply"], row["supply"])].append({
            "rt": _number(row["rate"]), "ad_amt": _amount(row["taxable"]),
            "iamt": _amount(row["igst"]), "camt": _amount(row["cgst"]),
            "samt": _amount(row["sgst"]), "csamt": _amount(row["cess"]),
        })
    return [{"pos": place, "sply_ty": supply.upper(), "itms": items}
            for (place, supply), items in by_place.items()]


def gstr1_json(result):
    """
    GSTR-1 in the offline tool's JSON shape. Validate it in that tool
    before uploading: its schema is published by GSTN and revised by
    advisory, and this was written to the version known when it was.
    """
    start, _ = result["period"]
    b2b = defaultdict(list)
    for entry in result["b2b"]:
        b2b[entry["gstin"]].append({
            "inum": entry["number"], "idt": _gstn_date(entry["date"]),
            "val": _amount(entry["value"]), "pos": entry["place_of_supply"],
            "rchrg": "N",
            "inv_typ": INVOICE_TYPES[entry["type"]],
            "itms": _gstn_items(entry["items"]),
        })
    b2cl = defaultdict(list)
    for entry in result["b2cl"]:
        b2cl[entry["place_of_supply"]].append({
            "inum": entry["number"], "idt": _gstn_date(entry["date"]),
            "val": _amount(entry["value"]),
            "itms": _gstn_items(entry["items"], heads=("iamt", "csamt")),
        })
    exp = defaultdict(list)
    for entry in result["exp"]:
        # Export items are flat in the tool's file, not numbered as num/itm_det (O535). The shipping bill
        # (sbpcode, sbnum, sbdt) is optional there: given once recorded on the invoice (L20), left out until then.
        bill = entry.get("shipping_bill")
        exp["WPAY" if entry["type"] == "with_payment" else "WOPAY"].append({
            "inum": entry["number"], "idt": _gstn_date(entry["date"]),
            "val": _amount(entry["value"]),
            **({"sbpcode": bill["port_code"], "sbnum": bill["number"], "sbdt": _gstn_date(bill["date"])}
               if bill else {}),
            "itms": [item["itm_det"] for item in _gstn_items(entry["items"], heads=("iamt", "csamt"))],
        })
    cdnr = defaultdict(list)
    for entry in result["cdnr"]:
        cdnr[entry["gstin"]].append({
            "ntty": entry["note_type"], "nt_num": entry["number"], "nt_dt": _gstn_date(entry["date"]),
            "val": _amount(entry["value"]), "pos": entry["place_of_supply"],
            "rchrg": "N", "inv_typ": INVOICE_TYPES[entry["type"]], "itms": _gstn_items(entry["items"]),
        })
    return {
        "gstin": result["gstin"],
        "fp": start.strftime("%m%Y"),
        "b2b": [{"ctin": gstin, "inv": invoices} for gstin, invoices in b2b.items()],
        "b2cl": [{"pos": pos, "inv": invoices} for pos, invoices in b2cl.items()],
        "exp": [{"exp_typ": kind, "inv": invoices} for kind, invoices in exp.items()],
        # An inter-state row carries IGST, an intra-state one CGST and SGST: never the other heads (O535).
        "b2cs": [
            {"sply_ty": row["supply"].upper(), "pos": row["place_of_supply"], "typ": "OE",
             "rt": _number(row["rate"]), "txval": _amount(row["taxable"])}
            | ({"iamt": _amount(row["igst"])} if row["supply"].upper() == "INTER"
               else {"camt": _amount(row["cgst"]), "samt": _amount(row["sgst"])})
            | {"csamt": _amount(row["cess"])}
            for row in result["b2cs"]
        ],
        "cdnr": [{"ctin": gstin, "nt": notes} for gstin, notes in cdnr.items()],
        "at": _gstn_advances(result["advances_received"]),
        "txpd": _gstn_advances(result["advances_adjusted"]),
        "cdnur": [
            {"typ": {"b2cl": "B2CL", "exp_with_payment": "EXPWP",
                     "exp_without_payment": "EXPWOP"}[entry["type"]],
             "ntty": entry["note_type"], "nt_num": entry["number"], "nt_dt": _gstn_date(entry["date"]),
             "val": _amount(entry["value"]),
             # The place is given for a B2CL note only (O535).
             **({"pos": entry["place_of_supply"]} if entry["type"] == "b2cl" else {}),
             "itms": _gstn_items(entry["items"], heads=("iamt", "csamt"))}
            for entry in result["cdnur"]
        ],
        "nil": {"inv": [
            {"sply_ty": {"inter_registered": "INTRB2B", "intra_registered": "INTRAB2B",
                         "inter_unregistered": "INTRB2C",
                         "intra_unregistered": "INTRAB2C"}[key],
             "nil_amt": _amount(totals["nil"]), "expt_amt": _amount(totals["exempt"]),
             "ngsup_amt": _amount(totals["non_gst"])}
            for key, totals in result["nil"].items()
        ]},
        # Table 12 in two parts since GSTN's 2025 advisory: hsn_b2b and hsn_b2c (O535).
        "hsn": {
            f"hsn_{table}": [
                {"num": index, "hsn_sc": row["hsn"], "uqc": row["uqc"],
                 "qty": _number(row["quantity"]), "rt": _number(row["rate"]),
                 "txval": _amount(row["taxable"]), "iamt": _amount(row["igst"]),
                 "camt": _amount(row["cgst"]), "samt": _amount(row["sgst"]),
                 "csamt": _amount(row["cess"])}
                for index, row in enumerate(result[f"hsn_{table}"], start=1)
            ]
            for table in ("b2b", "b2c")
        },
        # doc_num is the nature of the document (1 invoices, 5 credit notes, 9 job-work
        # challans), not a running count: counted, credit notes went out as nature 1.
        "doc_issue": {"doc_det": [
            {"doc_num": DOCUMENT_NATURES[kind][0], "doc_typ": DOCUMENT_NATURES[kind][1], "docs": [{
                "num": index, "from": series["from"], "to": series["to"],
                "totnum": series["total"], "cancel": series["cancelled"],
                "net_issue": series["total"] - series["cancelled"],
            } for index, series in enumerate(
                (row for row in result["documents"] if row["kind"] == kind), start=1)]}
            for kind in DOCUMENT_NATURES if any(row["kind"] == kind for row in result["documents"])
        ]},
    }



# -- filed returns (O386) --------------------------------------------------

COMPILERS = {"gstr1": gstr1, "gstr3b": gstr3b}
# What a return says about itself rather than reports: left out when a filed return is compared with the books.
_NOT_REPORTED = ("warnings", "not_built", "filed", "6.1_working", "itc_held", "itc_lapsed")


def kept(value):
    """`value` as JSON, every Decimal, date and tuple tagged so revived() gives back exactly the same."""
    if isinstance(value, Decimal):
        return {"$decimal": str(value)}
    if isinstance(value, datetime.datetime):
        raise TypeError("A return holds days, not moments.")
    if isinstance(value, datetime.date):
        return {"$date": value.isoformat()}
    if isinstance(value, tuple):
        return {"$tuple": [kept(item) for item in value]}
    if isinstance(value, list):
        return [kept(item) for item in value]
    if isinstance(value, dict):
        if any(not isinstance(key, str) or key.startswith("$") for key in value):
            raise TypeError(f"A return's keys are words: {list(value)[:3]}")
        return {key: kept(item) for key, item in value.items()}
    if value is None or isinstance(value, (str, bool, int)):
        return value
    raise TypeError(f"A return does not hold a {type(value).__name__}.")


def revived(value):
    if isinstance(value, list):
        return [revived(item) for item in value]
    if isinstance(value, dict):
        if len(value) == 1:
            (key, item), = value.items()
            if key == "$decimal":
                return Decimal(item)
            if key == "$date":
                return datetime.date.fromisoformat(item)
            if key == "$tuple":
                return tuple(revived(part) for part in item)
        return {key: revived(item) for key, item in value.items()}
    return value


def _month_before(period):
    year, number = int(period[:4]), int(period[5:])
    return f"{year - (number == 1)}-{12 if number == 1 else number - 1:02d}"


# The section that keeps a later month's return out until the earlier month's is furnished.
_IN_ORDER = {"gstr1": "s.37(4)", "gstr3b": "s.39(10)"}


def refuse_filing_out_of_order(filing):
    """
    Registered with accounting before keep_filed_figures (GstConfig.ready): a return is recorded filed only once the
    month before's return of the same kind is, as the portal takes it (CGST Act s.37(4) for GSTR-1, s.39(10) for
    GSTR-3B). The first filing recorded here may be any month whose month before reports nothing in these books:
    the returns before the books began were filed elsewhere. Left unasked, a month was recorded filed while the
    month before stood open, and documents dated in that month still posted into a return the portal already held.
    """
    from apps.accounting.gst import GstReturnFiled

    name, before = filing.return_name, _month_before(filing.period)
    if GstReturnFiled.objects.filter(return_name=name, period=before).exists():
        return
    started = GstReturnFiled.objects.filter(return_name=name, period__lt=filing.period).order_by("-period").first()
    start, end = month(before)
    documents = _invoice_queryset(start, end).count()
    if name == "gstr3b":
        documents += _bill_queryset(start, end, reported=True).count()
    if started is None and not documents:
        return
    label = dict(GstReturnFiled.RETURNS)[name]
    why = (f"{documents} posted document(s) are reported in it" if documents else
           f"{label} {started.period} is recorded, so the months since are filed here too")
    raise ValidationError(f"{label} {before} is not recorded as filed, and {why}: the portal takes a month's {label} "
                          f"only once the month before's is filed (CGST Act {_IN_ORDER[name]}). Record {label} "
                          f"{before} first.")


def keep_filed_figures(filing):
    """
    Registered with accounting (GstConfig.ready): recording a filing keeps the return as it stands then.
    One that cannot be compiled (GST not set up, a document posted before taxes were recorded) keeps
    nothing and says why, rather than refusing to record what was filed on the portal.
    """
    from .models import FiledReturnFigures

    try:
        compile_it = COMPILERS[filing.return_name]
        extra = {"recording": True} if filing.return_name == "gstr3b" else {}
        figures, not_kept = kept(compile_it(*month(filing.period), **extra)), ""
    except ValidationError as exc:
        figures, not_kept = None, " ".join(exc.messages)
    FiledReturnFigures.objects.create(filing=filing, figures=figures, not_kept=not_kept,
                                      created_by=filing.created_by, updated_by=filing.updated_by)


def _moved(was, now):
    """The sections of a return whose figures differ between two compilations of it."""
    return sorted(key for key in set(was) | set(now)
                  if key not in _NOT_REPORTED and was.get(key) != now.get(key))


def _filing_line(filing):
    return f"{filing} was filed on {filing.filed_on:%d-%m-%Y}" + (f" (ARN {filing.arn})" if filing.arn else "")


def reported(name, period, compare=True):
    """
    The return `name` ("gstr1", "gstr3b") for `period` (YYYY-MM) as the office reads it: as filed,
    when its filing is recorded with its figures (O386); else compiled from the books as they stand.
    Either way the warnings say where the books have moved from a return filed: the filed month's own,
    and every later month's of the fiscal year until the change is reported there. `compare=False`
    reads the same figures without those warnings, which compile each filed month again: GSTR-9 reads
    thirty-two months and shows none of them (annual.py).
    """
    from apps.accounting.gst import GstReturnFiled
    from apps.core.models import Company

    start, end = month(period)
    filing = GstReturnFiled.objects.filter(return_name=name, period=period).select_related("figures").first()
    record = getattr(filing, "figures", None) if filing is not None else None
    if record is not None and record.figures is not None:
        result = revived(record.figures)
        result["warnings"] = list(result["warnings"]) + [
            f"{_filing_line(filing)}: these are its figures as kept when the filing was recorded."]
        try:
            moved = _moved(result, COMPILERS[name](start, end)) if compare else []
        except ValidationError:
            moved = []
        if moved:
            result["warnings"].append(
                f"Since it was filed the books have moved in {', '.join(moved)}: report the change in a later "
                "month's return (amendments are not built here).")
    else:
        result = COMPILERS[name](start, end)
        if filing is not None:
            why = record.not_kept if record is not None else "it was recorded before filed figures were kept"
            result["warnings"].append(f"{_filing_line(filing)}, but its figures were not kept ({why}): these are "
                                      "the books as they stand now.")
        elif compare:
            fy_start, _ = Company.get().fiscal_year_bounds(start)
            earlier = GstReturnFiled.objects.filter(
                return_name=name, period__gte=f"{fy_start:%Y-%m}", period__lt=period,
                figures__figures__isnull=False).select_related("figures").order_by("period")
            for before in earlier:
                try:
                    moved = _moved(revived(before.figures.figures), COMPILERS[name](*month(before.period)))
                except ValidationError:
                    continue
                if moved:
                    result["warnings"].append(
                        f"{_filing_line(before)} and the books for that month have moved since, in "
                        f"{', '.join(moved)}: report the change in this return (amendments are not built here).")
    if filing is not None:
        result["filed"] = {"filed_on": filing.filed_on, "arn": filing.arn}
    return result
