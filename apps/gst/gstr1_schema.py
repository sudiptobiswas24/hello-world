"""
The GSTR-1 JSON the GST offline tool imports, written down as a shape (O535): every key each table may carry,
how it nests, and the form of every figure. `problems(payload)` lists where a payload leaves it.

Taken from GSTN's published GSTR-1 JSON (the offline tool's "Import Files" schema, with the March 2025
advisory splitting table 12 into B2B and B2C). A key not listed is refused, as the tool refuses it; a key
listed as optional may be left out. The tool itself is the last word: validate a month's file in it before the
first upload of each schema version, and change this shape when GSTN revises it.
"""

import datetime
import re
from decimal import Decimal

GSTIN = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
STATE = re.compile(r"(0[1-9]|[1-3][0-9]|9[67])$")
RATES = {Decimal(rate) for rate in ("0", "0.1", "0.25", "1", "1.5", "3", "5", "6", "7.5", "12", "18", "28", "40")}


class Optional:
    def __init__(self, shape):
        self.shape = shape


def text(longest, pattern=None):
    def check(value):
        if not isinstance(value, str) or not value or len(value) > longest:
            return f"a text of 1 to {longest} characters"
        if pattern is not None and not re.fullmatch(pattern, value):
            return f"a text matching {pattern}"
        return None
    return check


def one_of(*choices):
    def check(value):
        return None if value in choices else f"one of {', '.join(map(str, choices))}"
    return check


def gstin(value):
    return None if isinstance(value, str) and GSTIN.match(value) else "a GSTIN of 15 characters"


def state(value):
    return None if isinstance(value, str) and STATE.match(value) else "a state code of two digits"


def date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}-\d{2}-\d{4}", value):
        return "a date as dd-mm-yyyy"
    try:
        datetime.datetime.strptime(value, "%d-%m-%Y")
    except ValueError:
        return "a date as dd-mm-yyyy"
    return None


def _number(value, places):
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return "a number (never text, never a float)"
    value = Decimal(value)
    if not value.is_finite() or value.as_tuple().exponent < -places:
        return f"a number with at most {places} decimal places"
    return None


def money(value):
    found = _number(value, 2)
    if found is None and Decimal(value) < 0:
        return "a figure not below nothing"
    return found


def quantity(value):
    return _number(value, 2) or (None if Decimal(value) >= 0 else "a quantity not below nothing")


def rate(value):
    return _number(value, 2) or (None if Decimal(value) in RATES else "a GST rate the tool knows")


def whole(lowest=0, highest=None):
    def check(value):
        if isinstance(value, bool) or not isinstance(value, int) or value < lowest or (highest and value > highest):
            return f"a whole number from {lowest}" + (f" to {highest}" if highest else "")
        return None
    return check


def _item(heads):
    return {"rt": rate, "txval": money, **{head: Optional(money) for head in heads}}


TAX = ("iamt", "camt", "samt", "csamt")
NUMBERED = lambda heads: [{"num": whole(1), "itm_det": _item(heads)}]  # noqa: E731
HSN_ROW = {"num": whole(1), "hsn_sc": text(8, r"\d{4,8}"), "desc": Optional(text(30)),
           "user_desc": Optional(text(30)), "uqc": text(3, r"[A-Z]{2,3}"), "qty": quantity, "rt": rate,
           "txval": money, "iamt": money, "camt": money, "samt": money, "csamt": money}
ADVANCE = [{"pos": state, "sply_ty": one_of("INTER", "INTRA"),
            "itms": [{"rt": rate, "ad_amt": money, **{head: Optional(money) for head in TAX}}]}]

SHAPE = {
    "gstin": gstin,
    "fp": text(6, r"(0[1-9]|1[0-2])20\d{2}"),
    "version": Optional(text(20)),
    "hash": Optional(text(64)),
    "b2b": Optional([{"ctin": gstin, "inv": [{
        "inum": text(16, r"[A-Za-z0-9/-]+"), "idt": date, "val": money, "pos": state, "rchrg": one_of("Y", "N"),
        "inv_typ": one_of("R", "SEWP", "SEWOP", "DE", "CBW"), "diff_percent": Optional(one_of(Decimal("0.65"))),
        "etin": Optional(gstin), "itms": NUMBERED(TAX)}]}]),
    "b2cl": Optional([{"pos": state, "inv": [{
        "inum": text(16, r"[A-Za-z0-9/-]+"), "idt": date, "val": money, "diff_percent": Optional(one_of(Decimal("0.65"))),
        "etin": Optional(gstin), "itms": NUMBERED(("iamt", "csamt"))}]}]),
    "exp": Optional([{"exp_typ": one_of("WPAY", "WOPAY"), "inv": [{
        "inum": text(16, r"[A-Za-z0-9/-]+"), "idt": date, "val": money,
        "sbpcode": Optional(text(6, r"[A-Z0-9]{6}")), "sbnum": Optional(text(7, r"\d{3,7}")), "sbdt": Optional(date),
        # Export items are not numbered: rate, value and tax, flat.
        "itms": [{"rt": rate, "txval": money, "iamt": money, "csamt": Optional(money)}]}]}]),
    "b2cs": Optional([{"sply_ty": one_of("INTER", "INTRA"), "pos": state, "typ": one_of("OE", "E"), "rt": rate,
                       "txval": money, **{head: Optional(money) for head in TAX},
                       "diff_percent": Optional(one_of(Decimal("0.65"))), "etin": Optional(gstin)}]),
    "cdnr": Optional([{"ctin": gstin, "nt": [{
        "ntty": one_of("C", "D"), "nt_num": text(16, r"[A-Za-z0-9/-]+"), "nt_dt": date, "val": money,
        "pos": state, "rchrg": one_of("Y", "N"), "inv_typ": one_of("R", "SEWP", "SEWOP", "DE", "CBW"),
        "diff_percent": Optional(one_of(Decimal("0.65"))), "itms": NUMBERED(TAX)}]}]),
    "cdnur": Optional([{"typ": one_of("B2CL", "EXPWP", "EXPWOP"), "ntty": one_of("C", "D"),
                        "nt_num": text(16, r"[A-Za-z0-9/-]+"), "nt_dt": date, "val": money, "pos": Optional(state),
                        "diff_percent": Optional(one_of(Decimal("0.65"))), "itms": NUMBERED(("iamt", "csamt"))}]),
    "at": Optional(ADVANCE),
    "txpd": Optional(ADVANCE),
    "nil": Optional({"inv": [{"sply_ty": one_of("INTRB2B", "INTRAB2B", "INTRB2C", "INTRAB2C"),
                              "nil_amt": money, "expt_amt": money, "ngsup_amt": money}]}),
    "hsn": Optional({"hsn_b2b": Optional([HSN_ROW]), "hsn_b2c": Optional([HSN_ROW])}),
    "doc_issue": Optional({"doc_det": [{"doc_num": whole(1, 12), "doc_typ": Optional(text(100)), "docs": [{
        "num": whole(1), "from": text(16), "to": text(16), "totnum": whole(0), "cancel": whole(0),
        "net_issue": whole(0)}]}]}),
}

# Within a row, what the tool also asks: an inter-state row carries IGST and no CGST or SGST, and the other
# way for an intra-state one; a credit or debit note to an unregistered buyer names a place only for B2CL.
_INTER_ONLY, _INTRA_ONLY = {"iamt"}, {"camt", "samt"}


def _walk(value, shape, where, found):
    if isinstance(shape, Optional):
        shape = shape.shape
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            found.append(f"{where}: an object")
            return
        for key in sorted(set(value) - set(shape)):
            found.append(f"{where}.{key}: not a key the tool knows")
        for key, inner in shape.items():
            if key not in value:
                if not isinstance(inner, Optional):
                    found.append(f"{where}.{key}: missing")
                continue
            _walk(value[key], inner, f"{where}.{key}", found)
    elif isinstance(shape, list):
        if not isinstance(value, list):
            found.append(f"{where}: a list")
            return
        for index, item in enumerate(value):
            _walk(item, shape[0], f"{where}[{index}]", found)
    else:
        said = shape(value)
        if said:
            found.append(f"{where}: {said}, not {value!r}")


def _rows_agree(payload, found):
    for index, row in enumerate(payload.get("b2cs", [])):
        heads = set(row) & set(TAX)
        wrong = heads & (_INTRA_ONLY if row.get("sply_ty") == "INTER" else _INTER_ONLY)
        if wrong:
            found.append(f"b2cs[{index}]: a {row.get('sply_ty')} row carries {', '.join(sorted(wrong))}")
    for index, note in enumerate(payload.get("cdnur", [])):
        if ("pos" in note) != (note.get("typ") == "B2CL"):
            found.append(f"cdnur[{index}]: pos is given for B2CL notes and only for them")


def problems(payload):
    """Where `payload` (gstr1_json's, Decimals and all) leaves the offline tool's shape: [] when it does not."""
    found = []
    _walk(payload, SHAPE, "gstr1", found)
    if isinstance(payload, dict):
        _rows_agree(payload, found)
    return found
