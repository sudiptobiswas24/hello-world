"""
GSTR-9, the annual return, and GSTR-9C, the reconciliation statement (w3-gst part 2).

GSTR-9 is compiled from the year's twelve GSTR-1 and GSTR-3B returns as the office reads them (returns.reported):
as filed where a filing is recorded with its figures, else from the books, said so month by month. Tables 4 and 5
are GSTR-1's, 6 to 9 GSTR-3B's, 17 and 18 the HSN of the documents. Part V (tables 10 to 14) is what the next
year's documents changed about this one up to the cut-off: credit and debit notes on this year's invoices, and
credit on this year's bills claimed or reversed, dated from 1 April to 30 November after the year (s.16(4), s.34(2)
as amended by the Finance Act 2022), or the day the annual return was filed if earlier. Each is flagged as such.

GSTR-9C sets the books' turnover (the year's revenue from operations in the annual accounts, accounting.annual)
against the return's, and lists each difference: credit notes after the year that the return reflects, and revenue
booked without an invoice, each by its entry. Taxable turnover, rate-wise tax and input credit likewise.

A filed annual return is a fact: its figures are kept as compiled when its filing is recorded, never compiled again
(mistake 4). Recorded only after the year has ended and every month's GSTR-1 and GSTR-3B is recorded filed (s.44
reads them), 9C only once 9 is. Never edited or deleted: an annual return is not revised on the portal either.

What these books do not keep is not left looking complete: each table that cannot be read from them is listed in
`not_kept`, and its figure stays nothing.
"""

import datetime
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import AuditModel, numbering_first

from .returns import HEADS, ZERO, _add, _money, kept, month, reported, revived

NOT_KEPT = [
    "4E and 5C: deemed exports and outward supplies on which the recipient pays tax are not kept here",
    "4K, 4L, 5J, 5K: amendments are not built; changes to earlier documents are credit and debit notes",
    "6B is shown under inputs: the split into capital goods and input services is not kept by claim",
    "6C and 6D are one figure, in 6D: reverse-charge credit is not kept by the supplier's registration",
    "6F, 6G, 6K to 6M: import of services, ISD credit and transition credit are not built",
    "7B to 7D, 7F, 7G: reversals under rules 39, 42 and 43 and of transition credit are not built",
    "8E: credit available and not availed is not kept",
    "8G is read as 8H: IGST paid at customs is claimed in the month its bill of entry is booked",
    "15: demands and refunds are not kept here",
    "16B, 16C: deemed supply under s.143 and goods sent on approval are not kept here",
]
HEAD_LABELS = {"igst": "Integrated tax", "cgst": "Central tax", "sgst": "State/UT tax", "cess": "Cess"}


def _heads():
    return {head: ZERO for head in HEADS}


def _plus(*figures, signs=None):
    """The sum of money or heads dicts, each with its sign."""
    signs = signs or [1] * len(figures)
    keys = list(figures[0])
    return {key: sum((sign * figure[key] for figure, sign in zip(figures, signs)), ZERO) for key in keys}


def year_of(day):
    """(1 April, 31 March) of the financial year `day` falls in."""
    start = datetime.date(day.year if day.month >= 4 else day.year - 1, 4, 1)
    return start, datetime.date(start.year + 1, 3, 31)


def year_label(start):
    return f"{start.year}-{str(start.year + 1)[2:]}"


def year_start(text):
    """'2025-26' or '2025' → 1 Apr 2025, refused in words otherwise."""
    try:
        first = int(str(text).split("-")[0])
        if not 2017 <= first <= 9998:
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationError(f"{text!r} is not a financial year; give it as 2025-26.") from None
    return datetime.date(first, 4, 1)


def periods(start):
    return [f"{(start.year if index < 9 else start.year + 1)}-{(index + 3) % 12 + 1:02d}" for index in range(12)]


def cut_off(start):
    """The last day the next year's returns may still change this year's (s.16(4), s.34(2)): 30 November after it, or
    the day the annual return was filed if earlier."""
    limit = datetime.date(start.year + 1, 11, 30)
    filing = AnnualReturnFiled.objects.filter(year_start=start, return_name="gstr9").first()
    return min(limit, filing.filed_on) if filing is not None else limit


# ---------------------------------------------------------------------------------------------------------------
# GSTR-9
# ---------------------------------------------------------------------------------------------------------------

def _items_total(entry, sign=1):
    total = _money()
    for item in entry.get("items", []):
        for key in total:
            total[key] += sign * item[key]
    return total


def _outward(returns):
    """Tables 4 and 5 (but 4G, which is GSTR-3B's), and table 17, from the year's GSTR-1."""
    t4 = {key: _money() for key in "ABCDEFIJKL"}
    t5 = {key: _money() for key in "ABCDEFHIJK"}
    hsn = defaultdict(lambda: _money() | {"quantity": ZERO})
    for g1 in returns:
        for row in g1["b2cs"]:
            t4["A"] = _plus(t4["A"], {key: row[key] for key in t4["A"]})
        for entry in g1["b2cl"]:
            t4["A"] = _plus(t4["A"], _items_total(entry))
        for entry in g1["b2b"]:
            table = {"regular": ("4", "B"), "sez_with_payment": ("4", "D"),
                     "sez_without_payment": ("5", "B")}[entry["type"]]
            target = t4 if table[0] == "4" else t5
            target[table[1]] = _plus(target[table[1]], _items_total(entry))
        for entry in g1["exp"]:
            if entry["type"] == "with_payment":
                t4["C"] = _plus(t4["C"], _items_total(entry))
            else:
                t5["A"] = _plus(t5["A"], _items_total(entry))
        for entry in g1["cdnr"]:
            debit = entry["note_type"] == "D"
            if entry["type"] == "sez_without_payment":
                t5["I" if debit else "H"] = _plus(t5["I" if debit else "H"], _items_total(entry))
            else:
                t4["J" if debit else "I"] = _plus(t4["J" if debit else "I"], _items_total(entry))
        for entry in g1["cdnur"]:
            debit = entry["note_type"] == "D"
            if entry["type"] == "b2cl":
                # A note on a large B2C invoice is netted into 4A, as GSTR-1's table 9B is (4I is B to E only).
                t4["A"] = _plus(t4["A"], _items_total(entry, 1 if debit else -1))
            elif entry["type"] == "exp_with_payment":
                t4["J" if debit else "I"] = _plus(t4["J" if debit else "I"], _items_total(entry))
            else:
                t5["I" if debit else "H"] = _plus(t5["I" if debit else "H"], _items_total(entry))
        for row in g1["advances_received"]:
            t4["F"] = _plus(t4["F"], {key: row[key] for key in t4["F"]})
        for row in g1["advances_adjusted"]:
            t4["F"] = _plus(t4["F"], {key: row[key] for key in t4["F"]}, signs=[1, -1])
        for key, totals in g1["nil"].items():
            t5["D"]["taxable"] += totals["exempt"]
            t5["E"]["taxable"] += totals["nil"]
            t5["F"]["taxable"] += totals["non_gst"]
        for table in ("hsn_b2b", "hsn_b2c"):
            for row in g1[table]:
                kept_row = hsn[(row["hsn"], row["uqc"], row["rate"])]
                for key in kept_row:
                    kept_row[key] += row[key]
    return t4, t5, [{"hsn": code, "uqc": uqc, "rate": rate} | totals
                    for (code, uqc, rate), totals in sorted(hsn.items())]


def _inward_hsn(start, end, state):
    """Table 18: the year's purchase documents by HSN, unit and rate, a credit note taking away."""
    from .returns import _bills

    hsn = defaultdict(lambda: _money() | {"quantity": ZERO})
    composition = _money()
    for document in _bills(start, end, state, reported=True):
        for line in document.lines:
            row = hsn[(line.hsn, line.uqc, line.rate)]
            _add(row, line, document.sign)
            row["quantity"] += document.sign * line.quantity
            if document.registration == "composition":
                _add(composition, line, document.sign)
    return ([{"hsn": code, "uqc": uqc, "rate": rate} | totals for (code, uqc, rate), totals in sorted(hsn.items())
             if any(totals.values())], composition)


def _next_year_notes(start, end, window_end, state, warnings):
    """
    Tables 10 and 11: debit and credit notes dated from the day after the year to the cut-off on invoices dated in
    the year, each listed. Read from the documents (the next year's GSTR-1 reports them as its own month's). A credit
    note on the year's invoice dated after the cut-off is flagged: it reduces no tax (s.34(2)), so it is in neither.
    """
    from .returns import _invoices

    added, reduced, listed = _money(), _money(), []
    first = end + datetime.timedelta(days=1)
    today = timezone.localdate()
    if window_end < first:
        return added, reduced, listed
    for document in _invoices(first, max(window_end, today), state):
        if not document.is_note:
            continue
        original = document.source.debits if document.is_debit else document.source.credits
        if original is None or not start <= original.invoice_date <= end:
            continue
        if document.date > window_end:
            if not document.is_debit:
                warnings.append(f"Credit note {document.number} of {document.date:%d %b %Y} on {original.number} of "
                                f"{original.invoice_date:%d %b %Y} is after the cut-off, {window_end:%d %b %Y}: it "
                                "reduces no tax of the year (CGST s.34(2)), and is in no table here")
            continue
        total = _money()
        for line in document.lines:
            _add(total, line)
        target = added if document.is_debit else reduced
        for key in target:
            target[key] += total[key]
        listed.append({"number": document.number, "date": document.date, "invoice": original.number,
                       "invoice_date": original.invoice_date, "table": "10" if document.is_debit else "11"} | total)
    return added, reduced, listed


def _next_year_credit(start, end, window_end, warnings):
    """
    Tables 12 and 13 (and 8C): credit on this year's bills claimed, or taken back under rule 37 and s.17(5), in the
    next year's GSTR-3B up to the cut-off, each listed with the month that reports it.
    """
    from .reversals import CreditReversal

    claimed, reversed_, listed = _heads(), _heads(), []
    first = end + datetime.timedelta(days=1)
    months = [period for period in periods(first) if month(period)[0] <= window_end]
    for period in months:
        try:
            rows = reported("gstr3b", period, compare=False)["itc"]["claimed"]
        except ValidationError as exc:
            warnings.append(f"GSTR-3B {period} could not be read for credit on this year's bills: "
                            f"{' '.join(exc.messages)}")
            continue
        for row in rows:
            if row["table"] == "4A5" and start <= row["date"] <= end:
                for head in HEADS:
                    claimed[head] += row[head]
                listed.append({"table": "13", "number": row["number"], "date": row["date"], "reported_in": period,
                               **{head: row[head] for head in HEADS}})
    for row in (CreditReversal.objects.filter(period__in=months, bill__bill_date__gte=start, bill__bill_date__lte=end,
                                              kind__in=("rule37", "s17_5", "s17_5r"))
                .select_related("bill").order_by("period", "pk")):
        for head in HEADS:
            reversed_[head] += getattr(row, head)
        listed.append({"table": "12", "number": row.bill.number, "date": row.bill.bill_date, "reported_in": row.period,
                       **{head: getattr(row, head) for head in HEADS}})
    return claimed, reversed_, listed


def _gstr2b(start):
    """8A: credit GSTR-2B made available for the year's months, a credit note taking away."""
    from .gstr2b import Gstr2bLine

    total = _heads()
    for line in Gstr2bLine.objects.filter(statement__period__in=periods(start), itc_available=True,
                                          reverse_charge=False):
        sign = -1 if line.kind == "credit_note" else 1
        for head in HEADS:
            total[head] += sign * getattr(line, head)
    return total


def _paid(period, g3):
    """What the month's tax was paid with: {head: {"cash", "igst", "cgst", "sgst", "cess"}}, interest and late fee."""
    from .setoff import GstSetOff

    paid = {head: {"cash": ZERO, **_heads()} for head in HEADS}
    rcm = g3.get("6.1", {}).get("reverse_charge", {}).get("paid_in_cash", {})
    for head in HEADS:
        paid[head]["cash"] += rcm.get(head, ZERO)
    interest, fee = _heads(), _heads()
    made = GstSetOff.objects.filter(period=period, voided_on__isnull=True).first()
    if made is not None:
        used, challan = made._kept("used"), made._kept("challan")
        for head in HEADS:
            paid[head]["cash"] += challan[head]["tax"]
            interest[head] += challan[head]["interest"]
            fee[head] += challan[head]["fee"]
            for source in HEADS:
                paid[head][source] += used[source][head]
    return paid, interest, fee


def gstr9(start):
    """The annual return for the financial year from `start` (1 April), table by table."""
    from .returns import _settings

    gst = _settings()
    start, end = year_of(start)
    if end >= timezone.localdate():
        raise ValidationError(f"The year {year_label(start)} ends on {end:%d %b %Y}: its annual return is compiled "
                              "once it has ended.")
    window_end = min(cut_off(start), timezone.localdate())
    from apps.accounting.gst import GstReturnFiled

    filed = {(row.return_name, row.period): row for row in GstReturnFiled.objects.filter(period__in=periods(start))}
    months, g1s, g3s, warnings = [], [], [], []
    for period in periods(start):
        g1, g3 = reported("gstr1", period, compare=False), reported("gstr3b", period, compare=False)
        g1s.append(g1)
        g3s.append((period, g3))
        states = {}
        for name in ("gstr1", "gstr3b"):
            row = filed.get((name, period))
            states[name] = (f"Filed {row.filed_on:%d %b %Y}" if row is not None else "Not filed: from the books")
        months.append({"period": period, **states})
        missing = [name.upper() for name in ("gstr1", "gstr3b") if (name, period) not in filed]
        if missing:
            warnings.append(f"{period}: {', '.join(missing)} not recorded as filed; read from the books as they stand.")

    t4, t5, t17 = _outward(g1s)
    t4["G"] = _money()
    t6 = {key: _heads() for key in "ABCDEFGHIJKLMNO"}
    t7 = {key: _heads() for key in "ABCDEFGHIJ"}
    t9 = {head: {"payable": ZERO, "cash": ZERO, **_heads()} for head in HEADS}
    interest, fee = _heads(), _heads()
    ineligible = _heads()
    for period, g3 in g3s:
        for key in t4["G"]:
            t4["G"][key] += g3["3.1d"][key]
        for head in HEADS:
            t6["A"][head] += g3["4A1"][head] + g3["4A3"][head] + g3["4A5"][head]
            t6["B"][head] += g3["4A5"][head] - g3["4D1"][head]
            t6["D"][head] += g3["4A3"][head]
            t6["E"][head] += g3["4A1"][head]
            t6["H"][head] += g3["4D1"][head]
            t7["A"][head] += g3["4B2"][head]
            t7["E"][head] += g3["4B1"][head]
            ineligible[head] += g3["4D2"][head]
            working = g3.get("6.1_working", {})
            t9[head]["payable"] += working.get("payable", {}).get(
                head, g3["3.1a"][head] + g3["3.1b"][head] + g3["3.1d"][head])
        paid, month_interest, month_fee = _paid(period, g3)
        for head in HEADS:
            t9[head]["cash"] += paid[head]["cash"]
            for source in HEADS:
                t9[head][source] += paid[head][source]
            interest[head] += month_interest[head]
            fee[head] += month_fee[head]
    t4["H"] = _plus(*(t4[key] for key in "ABCDEFG"))
    t4["M"] = _plus(t4["I"], t4["J"], t4["K"], t4["L"], signs=[-1, 1, 1, -1])
    t4["N"] = _plus(t4["H"], t4["M"])
    t5["G"] = _plus(*(t5[key] for key in "ABCDEF"))
    t5["L"] = _plus(t5["H"], t5["I"], t5["J"], t5["K"], signs=[-1, 1, 1, -1])
    t5["M"] = _plus(t5["G"], t5["L"])
    t5["N"] = _plus(t4["N"], t5["M"], t4["G"], signs=[1, 1, -1])
    t6["I"] = _plus(*(t6[key] for key in "BCDEFGH"))
    t6["J"] = _plus(t6["I"], t6["A"], signs=[1, -1])
    t6["N"] = _plus(t6["K"], t6["L"], t6["M"])
    t6["O"] = _plus(t6["I"], t6["N"])
    t7["I"] = _plus(*(t7[key] for key in "ABCDEFGH"))
    t7["J"] = _plus(t6["O"], t7["I"], signs=[1, -1])

    added, reduced, amendments = _next_year_notes(start, end, window_end, gst.state, warnings)
    claimed_next, reversed_next, credits_next = _next_year_credit(start, end, window_end, warnings)
    t8 = {key: _heads() for key in "ABCDEFGHIJK"}
    t8["A"] = _gstr2b(start)
    t8["B"] = _plus(t6["B"], t6["H"])
    t8["C"] = dict(claimed_next)
    t8["D"] = _plus(t8["A"], t8["B"], t8["C"], signs=[1, -1, -1])
    t8["F"] = ineligible
    t8["H"] = dict(t6["E"])
    t8["G"] = dict(t8["H"])
    t8["I"] = _plus(t8["G"], t8["H"], signs=[1, -1])
    t8["J"] = dict(t8["I"])
    t8["K"] = _plus(t8["E"], t8["F"], t8["J"])
    differential = {head: max(added[head] - reduced[head], ZERO) for head in HEADS}
    t16_composition = _inward_hsn(start, end, gst.state)
    t18, composition = t16_composition
    if amendments or credits_next:
        warnings.append(f"Part V: {len(amendments)} note(s) and {len(credits_next)} credit claim(s) or reversal(s) "
                        f"dated after the year, to {window_end:%d %b %Y}, change this year's figures; each is listed "
                        "and flagged as the next year's.")
    return {
        "gstin": gst.gstin, "year": year_label(start), "period": (start, end), "cut_off": window_end,
        "months": months,
        "4": t4, "5": t5, "6": t6, "7": t7, "8": t8,
        "9": {**t9, "interest": interest, "late_fee": fee},
        "10": added, "11": reduced, "12": reversed_next, "13": claimed_next,
        "14": {head: {"payable": differential[head], "paid": differential[head]} for head in HEADS},
        "15": {key: ZERO for key in ("refund_claimed", "refund_sanctioned", "refund_rejected", "refund_pending",
                                     "demand", "demand_paid", "demand_pending")},
        "16": {"composition": composition["taxable"], "deemed_supply": ZERO, "on_approval": ZERO},
        "17": t17, "18": t18,
        "19": {"cgst": fee["cgst"], "sgst": fee["sgst"]},
        "next_year": amendments + credits_next,
        "warnings": sorted(set(warnings)), "not_kept": NOT_KEPT,
    }


# ---------------------------------------------------------------------------------------------------------------
# GSTR-9C
# ---------------------------------------------------------------------------------------------------------------

def _revenue_without_an_invoice(start, end):
    """Revenue-from-operations lines of the year on entries no invoice or credit note posted: each, by its entry."""
    from apps.accounting.annual import Classification
    from apps.accounting.models import JournalLine
    from apps.sales.models import Invoice

    classified = Classification()
    revenue = [pk for pk, heading in classified.heading.items() if heading == "revenue_from_operations"]
    from_documents = set(Invoice.objects.filter(posted=True).exclude(journal_entry=None)
                         .values_list("journal_entry", flat=True))
    rows = []
    for line in (JournalLine.objects.filter(account_id__in=revenue, entry__posted=True, entry__date__gte=start,
                                            entry__date__lte=end).exclude(entry_id__in=from_documents)
                 .select_related("entry", "account").order_by("entry__date", "entry_id", "pk")):
        amount = line.credit - line.debit
        if amount:
            rows.append({"entry": line.entry_id, "date": line.entry.date, "reference": line.entry.reference,
                         "memo": line.entry.memo or line.description, "account": line.account.code,
                         "amount": amount})
    return rows


def _books_rate_wise(start, end, state):
    """The year's outward tax by rate, from the documents the books posted (9C table 9)."""
    from .returns import _invoices

    rates = defaultdict(_money)
    for document in _invoices(start, end, state):
        for line in document.taxed():
            _add(rates[line.rate], line, document.sign)
    return [{"rate": rate} | totals for rate, totals in sorted(rates.items()) if any(totals.values())]


def _books_input_tax(start, end, state):
    """12A: input tax on the year's bills from regular suppliers, as the books hold it (credit notes taking away)."""
    from .returns import _bills

    total = _heads()
    for document in _bills(start, end, state, reported=True):
        if not (document.registered and document.registration == "regular"):
            continue
        for line in document.lines:
            if line.reverse_charge or line.nature in ("nil", "exempt", "non_gst"):
                continue
            for head in HEADS:
                total[head] += document.sign * getattr(line, head)
    return total


def gstr9c(start):
    """The reconciliation statement for the financial year from `start`, compiled beside its GSTR-9."""
    from apps.accounting.annual import profit_and_loss

    from .returns import _settings

    gst = _settings()
    start, end = year_of(start)
    annual = reported_gstr9(start)
    books = profit_and_loss(start, end)
    turnover = next(step for step in books["steps"] if step["key"] == "revenue_from_operations")["current"]
    without_invoice = _revenue_without_an_invoice(start, end)
    unbilled = sum((row["amount"] for row in without_invoice), ZERO)
    after_year = annual["11"]["taxable"]
    debit_after = annual["10"]["taxable"]
    advances = annual["4"]["F"]["taxable"]
    t5 = {letter: ZERO for letter in "ABCDEFGHIJKLMNO"}
    t5.update({"A": turnover, "C": advances, "E": -after_year, "O": debit_after - unbilled})
    t5["P"] = sum(t5.values(), ZERO)
    t5["Q"] = annual["5"]["N"]["taxable"] + debit_after - after_year
    t5["R"] = t5["Q"] - t5["P"]
    reasons = []
    if advances:
        reasons.append({"table": "5C", "reason": "Advances on which tax was paid and not yet invoiced, net of those "
                                                 "adjusted (GSTR-9 table 4F): in the return, not the year's revenue",
                        "amount": advances})
    if after_year:
        reasons.append({"table": "5E", "reason": "Credit notes dated after the year on its invoices, reflected in "
                                                 "the annual return (table 11)", "amount": -after_year})
    if debit_after:
        reasons.append({"table": "5O", "reason": "Debit notes dated after the year on its invoices, reflected in the "
                                                 "annual return (table 10)", "amount": debit_after})
    for row in without_invoice:
        reasons.append({"table": "5O", "reason": f"Revenue booked without an invoice: {row['reference'] or 'entry'} "
                                                 f"of {row['date']:%d %b %Y}" + (f", {row['memo']}" if row["memo"]
                                                                                  else ""),
                        "amount": -row["amount"], "entry": row["entry"]})
    g9 = annual
    t7 = {"A": t5["P"],
          "B": g9["5"]["D"]["taxable"] + g9["5"]["E"]["taxable"] + g9["5"]["F"]["taxable"],
          "C": g9["5"]["A"]["taxable"] + g9["5"]["B"]["taxable"],
          "D": g9["5"]["C"]["taxable"]}
    t7["E"] = t7["A"] - t7["B"] - t7["C"] - t7["D"]
    t7["F"] = (g9["4"]["N"]["taxable"] - g9["4"]["G"]["taxable"] + g9["10"]["taxable"] - g9["11"]["taxable"])
    t7["G"] = t7["F"] - t7["E"]
    rate_wise = _books_rate_wise(start, end, gst.state)
    payable = {head: sum((row[head] for row in rate_wise), ZERO) for head in HEADS}
    payable_total = sum(payable.values(), ZERO) + sum(g9["9"]["interest"].values(), ZERO) + sum(
        g9["9"]["late_fee"].values(), ZERO)
    paid_total = sum((g9["9"][head]["cash"] + sum((g9["9"][head][source] for source in HEADS), ZERO)
                      for head in HEADS), ZERO) + sum(g9["9"]["interest"].values(), ZERO) + sum(
        g9["9"]["late_fee"].values(), ZERO)
    t9 = {"rates": rate_wise, "interest": g9["9"]["interest"], "late_fee": g9["9"]["late_fee"],
          "P": payable_total, "Q": paid_total, "R": payable_total - paid_total}
    books_input = _books_input_tax(start, end, gst.state)
    claimed_next = g9["8"]["C"]
    from .itc import credit

    claimed_from_earlier, claimed_this_year, waiting = _heads(), _heads(), _heads()
    for period in periods(start):
        p_start, p_end = month(period)
        try:
            rows = reported("gstr3b", period, compare=False)["itc"]["claimed"]
        except ValidationError:
            rows = credit(p_start, p_end, gst.state)["claimed"]
        for row in rows:
            if row["table"] != "4A5":
                continue
            target = claimed_from_earlier if row["date"] < start else claimed_this_year
            for head in HEADS:
                target[head] += row[head]
    for head in HEADS:
        waiting[head] = books_input[head] - claimed_this_year[head]
    t12 = {"A": books_input, "B": claimed_from_earlier, "C": waiting}
    t12["D"] = _plus(t12["A"], t12["B"], t12["C"], signs=[1, 1, -1])
    t12["E"] = dict(g9["7"]["J"])
    t12["F"] = _plus(t12["E"], t12["D"], signs=[1, -1])
    credit_reasons = []
    for label, figure in (("Credit on reverse charge, claimed once paid (6D)", g9["6"]["D"]),
                          ("IGST paid on imports, claimed off the bill of entry (6E)", g9["6"]["E"]),
                          ("Credit reclaimed (6H)", g9["6"]["H"]),
                          ("Credit reversed (7I), taken away", {head: -g9["7"]["I"][head] for head in HEADS})):
        if any(figure.values()):
            credit_reasons.append({"table": "13", "reason": label, **figure})
    if any(claimed_next.values()):
        credit_reasons.append({"table": "13", "reason": "Of 12C, claimed in the next year's returns by the cut-off "
                                                        "(GSTR-9 table 13)", **claimed_next})
    return {
        "gstin": gst.gstin, "year": year_label(start), "period": (start, end),
        "5": t5, "6": reasons, "7": t7,
        "8": [{"reason": "Taxable turnover differs by what 7B to 7D leave out of the books' turnover"}]
        if t7["G"] else [],
        "9": t9, "10": [] if not t9["R"] else [{"reason": "Tax payable by the books' documents differs from what the "
                                                          "returns paid: see GSTR-9 table 9 and table 14"}],
        "12": t12, "13": credit_reasons,
        "warnings": annual["warnings"],
    }


def reported_gstr9(start):
    """GSTR-9 as the office reads it: as filed, when its filing is recorded with its figures; else compiled."""
    start = year_of(start)[0]
    filing = AnnualReturnFiled.objects.filter(year_start=start, return_name="gstr9").first()
    if filing is not None and filing.figures is not None:
        result = revived(filing.figures)
        result["filed"] = {"filed_on": filing.filed_on, "arn": filing.arn}  # the screen says it is as filed
        return result
    return gstr9(start)


def reported_gstr9c(start):
    start = year_of(start)[0]
    filing = AnnualReturnFiled.objects.filter(year_start=start, return_name="gstr9c").first()
    if filing is not None and filing.figures is not None:
        result = revived(filing.figures)
        result["filed"] = {"filed_on": filing.filed_on, "arn": filing.arn}
        return result
    return gstr9c(start)


COMPILERS = {"gstr9": gstr9, "gstr9c": gstr9c}


class AnnualReturnFiled(AuditModel):
    """
    An annual return as filed on the portal: the year, the day, the ARN, and its figures kept as compiled when the
    filing was recorded. Recorded once the year has ended and its twelve GSTR-1 and GSTR-3B are recorded filed;
    GSTR-9C only after GSTR-9. Never edited or deleted.
    """

    RETURNS = [("gstr9", "GSTR-9"), ("gstr9c", "GSTR-9C")]

    return_name = models.CharField(max_length=8, choices=RETURNS)
    year_start = models.DateField(help_text="The financial year's first day, 1 April.")
    filed_on = models.DateField()
    arn = models.CharField(max_length=20, blank=True, verbose_name="ARN")
    figures = models.JSONField(null=True, editable=False)
    not_kept = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-year_start", "return_name"]
        verbose_name = "annual return filed"
        constraints = [models.UniqueConstraint(fields=["return_name", "year_start"], name="one_annual_return_a_year")]

    def __str__(self):
        return f"{self.get_return_name_display()} {year_label(self.year_start)}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("An annual return is recorded as it was filed; it is not revised.")
        problems = {}
        if self.return_name not in dict(self.RETURNS):
            problems["return_name"] = [f"{self.return_name!r} is not an annual return kept here."]
        if self.year_start is not None and (self.year_start.month, self.year_start.day) != (4, 1):
            problems["year_start"] = ["A financial year's first day, 1 April."]
        if problems:
            raise ValidationError(problems)
        start, end = year_of(self.year_start)
        today = timezone.localdate()
        if self.filed_on is None or self.filed_on > today:
            raise ValidationError({"filed_on": ["Give the day it was filed; that day has come."]})
        if self.filed_on <= end:
            raise ValidationError({"filed_on": [f"The annual return for {year_label(start)} is filed after the year "
                                                f"ends on {end:%d %b %Y}."]})
        self.arn = (self.arn or "").strip()
        with transaction.atomic():
            numbering_first()
            self._refuse_before_its_returns(start)
            try:
                figures, not_kept = kept(COMPILERS[self.return_name](start)), ""
            except ValidationError as exc:
                figures, not_kept = None, " ".join(exc.messages)
            self.figures, self.not_kept = figures, not_kept
            super().save(*args, **kwargs)

    def _refuse_before_its_returns(self, start):
        from apps.accounting.gst import GstReturnFiled

        if self.return_name == "gstr9c":
            if not AnnualReturnFiled.objects.filter(return_name="gstr9", year_start=start).exists():
                raise ValidationError(f"GSTR-9 for {year_label(start)} is not recorded as filed: GSTR-9C is filed "
                                      "with it, after it.")
            return
        filed = set(GstReturnFiled.objects.filter(period__in=periods(start)).values_list("return_name", "period"))
        missing = [f"{name.upper().replace('GSTR', 'GSTR-')} {period}" for period in periods(start)
                   for name in ("gstr1", "gstr3b") if (name, period) not in filed]
        if missing:
            shown = ", ".join(missing[:4]) + (f" and {len(missing) - 4} more" if len(missing) > 4 else "")
            raise ValidationError(f"The annual return is filed once every month's returns are: {shown} not recorded "
                                  "as filed.")

    def delete(self, *args, **kwargs):
        raise ValidationError("An annual return filed stays filed.")


# ---------------------------------------------------------------------------------------------------------------
# The portal's JSON for GSTR-9, and the rows the screen and its Excel show
# ---------------------------------------------------------------------------------------------------------------

GSTN = {"taxable": "txval", "igst": "iamt", "cgst": "camt", "sgst": "samt", "cess": "csamt"}


def _gstn(figure, heads=("taxable", *HEADS)):
    from .returns import _amount

    return {GSTN[key]: _amount(figure.get(key, ZERO)) for key in heads}


def _gstn_tax(figure):
    return _gstn(figure, HEADS)


def gstr9_json(result):
    """
    GSTR-9 in the shape of the portal's save request (GSTN's GSTR-9 API: table4 to table18 by its field names), every
    amount the exact Decimal (O728). Tables these books do not keep go out as nothing, listed in not_kept beside it:
    check them in the offline tool before uploading. Nothing is filed from here.
    """
    from .returns import _number

    t4, t5, t6, t7, t8, t9 = (result[key] for key in ("4", "5", "6", "7", "8", "9"))
    end = result["period"][1]
    return {
        "gstin": result["gstin"], "fp": f"{end:%m%Y}",
        "table4": {"b2c": _gstn(t4["A"]), "b2b": _gstn(t4["B"]), "exp": _gstn(t4["C"]), "sez": _gstn(t4["D"]),
                   "deemed": _gstn(t4["E"]), "at": _gstn(t4["F"]), "rchrg": _gstn(t4["G"]),
                   "sub_totalAG": _gstn(t4["H"]), "cr_nt": _gstn(t4["I"]), "dr_nt": _gstn(t4["J"]),
                   "amd_pos": _gstn(t4["K"]), "amd_neg": _gstn(t4["L"]), "sub_totalIL": _gstn(t4["M"]),
                   "sup_adv": _gstn(t4["N"])},
        "table5": {key: _gstn(t5[letter], ("taxable",)) for key, letter in (
            ("zero_rtd", "A"), ("sez", "B"), ("rchrg", "C"), ("exmt", "D"), ("nil", "E"), ("non_gst", "F"),
            ("sub_totalAF", "G"), ("cr_nt", "H"), ("dr_nt", "I"), ("amd_pos", "J"), ("amd_neg", "K"),
            ("sub_totalHK", "L"), ("tover_tax_np", "M"), ("total_tover", "N"))},
        "table6": {"itc_3b": _gstn_tax(t6["A"]),
                   "supp_non_rchrg": [{"itc_typ": "ip", **_gstn_tax(t6["B"])},
                                      {"itc_typ": "cg", **_gstn_tax(_heads())},
                                      {"itc_typ": "is", **_gstn_tax(_heads())}],
                   "supp_rchrg_unreg": [{"itc_typ": "ip", **_gstn_tax(t6["C"])}],
                   "supp_rchrg_reg": [{"itc_typ": "ip", **_gstn_tax(t6["D"])}],
                   "iog": [{"itc_typ": "ip", **_gstn_tax(t6["E"])}], "ios": _gstn_tax(t6["F"]),
                   "isd": _gstn_tax(t6["G"]), "itc_clmd": _gstn_tax(t6["H"]), "sub_totalBH": _gstn_tax(t6["I"]),
                   "difference": _gstn_tax(t6["J"]), "tran1": _gstn_tax(t6["K"]), "tran2": _gstn_tax(t6["L"]),
                   "other": _gstn_tax(t6["M"]), "sub_totalKM": _gstn_tax(t6["N"]),
                   "total_itc_availed": _gstn_tax(t6["O"])},
        "table7": {"rule37": _gstn_tax(t7["A"]), "rule39": _gstn_tax(t7["B"]), "rule42": _gstn_tax(t7["C"]),
                   "rule43": _gstn_tax(t7["D"]), "sec17": _gstn_tax(t7["E"]), "revsl_tran1": _gstn_tax(t7["F"]),
                   "revsl_tran2": _gstn_tax(t7["G"]),
                   "other": [{"desc": "Other reversals", **_gstn_tax(t7["H"])}] if any(t7["H"].values()) else [],
                   "tot_itc_revd": _gstn_tax(t7["I"]), "net_itc_aval": _gstn_tax(t7["J"])},
        "table8": {key: _gstn_tax(t8[letter]) for key, letter in (
            ("itc_2a", "A"), ("itc_tot", "B"), ("itc_inwd_supp", "C"), ("differenceABC", "D"),
            ("itc_nt_availd", "E"), ("itc_nt_eleg", "F"), ("iog_taxpaid", "G"), ("iog_itc_availd", "H"),
            ("iog_itc_ntavaild", "I"), ("differenceGH", "J"), ("tot_itc_lapsed", "K"))},
        "table9": {**{GSTN[head]: {"txpyble": t9[head]["payable"], "txpaid_cash": t9[head]["cash"],
                                   **{f"tax_paid_itc_{GSTN[source]}": t9[head][source] for source in HEADS
                                      if source != "cess" or head == "cess"}}
                      for head in HEADS},
                   "intr": {"txpyble": sum(t9["interest"].values(), ZERO),
                            "txpaid_cash": sum(t9["interest"].values(), ZERO)},
                   "fee": {"txpyble": sum(t9["late_fee"].values(), ZERO),
                           "txpaid_cash": sum(t9["late_fee"].values(), ZERO)}},
        "table10": {"dbn_amd": _gstn(result["10"]), "cdn_amd": _gstn(result["11"]),
                    "itc_rvsl": _gstn_tax(result["12"]), "itc_availd": _gstn_tax(result["13"]),
                    "total_turnover": _gstn(_plus(t4["N"], result["10"], result["11"], signs=[1, 1, -1]))},
        "table14": {GSTN[head]: {"txpyble": result["14"][head]["payable"], "txpaid": result["14"][head]["paid"]}
                    for head in HEADS},
        "table16": {"comp_supp": {"txval": result["16"]["composition"]},
                    "deemed_supp": {"txval": result["16"]["deemed_supply"]},
                    "not_supp": {"txval": result["16"]["on_approval"]}},
        "table17": {"items": [_hsn_item(row, _number) for row in result["17"]]},
        "table18": {"items": [_hsn_item(row, _number) for row in result["18"]]},
    }


def _hsn_item(row, number):
    return {"hsn_sc": row["hsn"], "uqc": row["uqc"], "qty": number(row["quantity"]), "rt": number(row["rate"]),
            "isconcesstional": "N", **_gstn(row)}


ROW_LABELS = {
    "4": ("Outward supplies on which tax is payable", {
        "A": "Supplies to unregistered persons (B2C)", "B": "Supplies to registered persons (B2B)",
        "C": "Zero-rated supply (export) on payment of tax", "D": "Supply to SEZs on payment of tax",
        "E": "Deemed exports", "F": "Advances on which tax is paid, not yet invoiced",
        "G": "Inward supplies on which tax is paid on reverse charge", "H": "Sub-total (A to G)",
        "I": "Credit notes issued on B to E", "J": "Debit notes issued on B to E",
        "K": "Amendments, plus", "L": "Amendments, minus", "M": "Sub-total (I to L)",
        "N": "Supplies and advances on which tax is to be paid (H + M)"}),
    "5": ("Outward supplies on which tax is not payable", {
        "A": "Zero-rated supply (export) without payment of tax", "B": "Supply to SEZs without payment of tax",
        "C": "Supplies on which the recipient pays tax on reverse charge", "D": "Exempted", "E": "Nil rated",
        "F": "Non-GST supply", "G": "Sub-total (A to F)", "H": "Credit notes issued on A to F",
        "I": "Debit notes issued on A to F", "J": "Amendments, plus", "K": "Amendments, minus",
        "L": "Sub-total (H to K)", "M": "Turnover on which tax is not to be paid (G + L)",
        "N": "Total turnover, advances included (4N + 5M - 4G)"}),
    "6": ("Input tax credit availed", {
        "A": "Total credit availed through GSTR-3B (table 4A)", "B": "Inward supplies (not imports, not reverse "
        "charge): inputs", "C": "Reverse charge from unregistered persons", "D": "Reverse charge from registered "
        "persons", "E": "Import of goods", "F": "Import of services", "G": "From an ISD", "H": "Reclaimed (rule 37 "
        "and others)", "I": "Sub-total (B to H)", "J": "Difference (I - A)", "K": "Transition credit (TRAN-1)",
        "L": "Transition credit (TRAN-2)", "M": "Any other credit", "N": "Sub-total (K to M)",
        "O": "Total credit availed (I + N)"}),
    "7": ("Input tax credit reversed and ineligible", {
        "A": "Rule 37", "B": "Rule 39", "C": "Rule 42", "D": "Rule 43", "E": "Section 17(5)", "F": "TRAN-1 "
        "reversal", "G": "TRAN-2 reversal", "H": "Other reversals", "I": "Total reversed (A to H)",
        "J": "Net credit available (6O - 7I)"}),
    "8": ("Other input tax credit", {
        "A": "Credit as per GSTR-2B", "B": "Credit as per 6B and 6H", "C": "This year's inward supplies "
        "claimed in the next year to the cut-off", "D": "Difference (A - (B + C))", "E": "Available, not availed",
        "F": "Available, ineligible", "G": "IGST paid on import of goods", "H": "IGST availed on import of goods "
        "(6E)", "I": "Difference (G - H)", "J": "Import credit not availed (I)", "K": "Total to lapse (E + F + J)"}),
}
PART_V = {"10": "Supplies and tax declared through debit notes after the year, to the cut-off",
          "11": "Supplies and tax reduced through credit notes after the year, to the cut-off",
          "12": "Credit of this year reversed in the next year's returns, to the cut-off",
          "13": "Credit of this year availed in the next year's returns, to the cut-off"}


def gstr9_rows(result):
    """GSTR-9 as rows for the screen and its Excel: {table, part, description, taxable, igst, cgst, sgst, cess}."""
    rows = []
    for number, (title, letters) in ROW_LABELS.items():
        for letter, label in letters.items():
            figure = result[number][letter]
            rows.append({"table": f"{number}{letter}", "part": title, "description": label,
                         "taxable": figure.get("taxable"), **{head: figure[head] for head in HEADS},
                         "next_year": False})
    for head in HEADS:
        paid = result["9"][head]
        rows.append({"table": f"9 {HEAD_LABELS[head]}", "part": "Tax paid", "description":
                     f"Payable {paid['payable']}; paid in cash {paid['cash']}; by credit "
                     + ", ".join(f"{source.upper()} {paid[source]}" for source in HEADS if paid[source]),
                     "taxable": None, **{key: (paid["payable"] if key == head else None) for key in HEADS},
                     "next_year": False})
    for number, label in PART_V.items():
        figure = result[number]
        rows.append({"table": number, "part": "Part V: the next year's returns", "description": label,
                     "taxable": figure.get("taxable"), **{head: figure[head] for head in HEADS}, "next_year": True})
    for row in result["next_year"]:
        rows.append({"table": row["table"], "part": "Part V: the next year's returns",
                     "description": f"{row['number']} of {row['date']:%d %b %Y}"
                                    + (f" on invoice {row['invoice']}" if row.get("invoice") else "")
                                    + (f", reported in {row['reported_in']}" if row.get("reported_in") else ""),
                     "taxable": row.get("taxable"), **{head: row[head] for head in HEADS}, "next_year": True})
    for row in result["17"]:
        rows.append({"table": "17", "part": "HSN of outward supplies", "description":
                     f"{row['hsn']} {row['uqc']} {row['quantity']} at {row['rate']}%", "taxable": row["taxable"],
                     **{head: row[head] for head in HEADS}, "next_year": False})
    for row in result["18"]:
        rows.append({"table": "18", "part": "HSN of inward supplies", "description":
                     f"{row['hsn']} {row['uqc']} {row['quantity']} at {row['rate']}%", "taxable": row["taxable"],
                     **{head: row[head] for head in HEADS}, "next_year": False})
    return rows


def gstr9c_rows(result):
    """GSTR-9C as rows for the screen and its Excel: {table, description, amount, igst, cgst, sgst, cess}."""
    labels5 = {"A": "Turnover (revenue from operations) in the audited annual accounts", "B": "Unbilled revenue at "
               "the beginning of the year (+)", "C": "Advances on which tax was paid, net of those adjusted in the year "
               "(+); the opening and closing split is not kept", "D": "Deemed supply under Schedule I (+)",
               "E": "Credit notes after the year reflected in the annual return (-)", "F": "Trade discounts not "
               "permissible under GST (+)", "G": "Turnover April to June 2017 (-)", "H": "Unbilled revenue at the end "
               "of the year (-)", "I": "Unadjusted advances at the beginning of the year (-)", "J": "Credit notes in "
               "the accounts not permissible under GST (+)", "K": "Supplies by SEZ units to DTA units (-)",
               "L": "Turnover under composition (-)", "M": "Adjustments under section 15 (+/-)", "N": "Foreign "
               "exchange adjustments (+/-)", "O": "Other reasons (+/-), listed in table 6",
               "P": "Annual turnover after adjustments", "Q": "Turnover declared in the annual return (GSTR-9)",
               "R": "Unreconciled turnover (Q - P)"}
    rows = [{"table": f"5{letter}", "description": label, "amount": result["5"][letter]}
            for letter, label in labels5.items()]
    rows += [{"table": f"6 ({row['table']})", "description": row["reason"], "amount": row["amount"]}
             for row in result["6"]]
    labels7 = {"A": "Annual turnover after adjustments (5P)", "B": "Exempted, nil rated and non-GST turnover",
               "C": "Zero-rated supplies without payment of tax", "D": "Supplies on which the recipient pays tax",
               "E": "Taxable turnover by the accounts (A - B - C - D)", "F": "Taxable turnover by the annual return",
               "G": "Unreconciled taxable turnover (F - E)"}
    rows += [{"table": f"7{letter}", "description": label, "amount": result["7"][letter]}
             for letter, label in labels7.items()]
    for row in result["9"]["rates"]:
        rows.append({"table": "9", "description": f"Tax by the accounts at {row['rate']}% on {row['taxable']}",
                     "amount": None, **{head: row[head] for head in HEADS}})
    rows += [{"table": "9P", "description": "Total tax payable by the accounts, interest and late fee included",
              "amount": result["9"]["P"]},
             {"table": "9Q", "description": "Total tax paid as declared in the annual return",
              "amount": result["9"]["Q"]},
             {"table": "9R", "description": "Unreconciled payment of tax (P - Q)", "amount": result["9"]["R"]}]
    labels12 = {"A": "Credit on purchases in the audited accounts", "B": "Credit of an earlier year claimed this year (+)",
                "C": "Credit in the accounts to be claimed in later years (-)", "D": "Credit by the accounts (A + B - C)",
                "E": "Net credit availed in the annual return (7J)", "F": "Unreconciled credit (E - D)"}
    for letter, label in labels12.items():
        figure = result["12"][letter]
        rows.append({"table": f"12{letter}", "description": label, "amount": sum(figure.values(), ZERO),
                     **{head: figure[head] for head in HEADS}})
    for row in result["13"]:
        rows.append({"table": row["table"], "description": row["reason"],
                     "amount": sum((row[head] for head in HEADS), ZERO), **{head: row[head] for head in HEADS}})
    return rows
