"""
w3-gst part 1: scenario table for the GSP adapter and L14, refusals first.
Plain Python; every expected number a test uses is printed here.
"""
import datetime
import hashlib
from decimal import Decimal, ROUND_HALF_UP

D = Decimal
def money(x): return D(x).quantize(D("0.01"), rounding=ROUND_HALF_UP)
def rupees(x): return D(x).quantize(D("1"), rounding=ROUND_HALF_UP)

print("== GSP adapter: refusals ==")
refusals = [
    ("R1", "register with no provider configured", "refused: no GST Suvidha Provider set up; upload by hand"),
    ("R2", "the fake provider with PRODUCTION on", "refused: the fake issues IRNs no portal knows"),
    ("R3", "register an e-invoice already registered", "refused: already registered as <irn>"),
    ("R4a", "register through the portal one recorded by hand", "refused: uploaded by hand; record its answers by hand"),
    ("R4b", "record by hand one sent through the portal", "refused: sent through <provider>; its answer comes from there"),
    ("R5", "register while a send is in flight (< 5 min)", "refused: being sent since hh:mm, wait for its answer"),
    ("R6", "portal refuses with code 2172", "exchange kept refused with codes; no IRN; retry generates again"),
    ("R7", "cancel through the portal 24h01m after ack", "refused before sending; no exchange; words: more than 24 hours"),
    ("R8", "cancel through the portal an IRN registered by hand", "refused: cancel it on the portal and record by hand"),
    ("R9", "portal answer whose QR names another document", "exchange kept 'rejected here'; no IRN recorded"),
    ("R10", "rebuild the payload after an unanswered send", "refused: what was sent stands until the portal is asked"),
    ("R11", "delete an e-invoice that was sent", "refused: kept with what the portal answered"),
    ("R12", "extend an e-way bill 9h before expiry", "refused: the portal extends within 8 hours of expiry"),
    ("R13", "update the vehicle of a cancelled/expired bill", "refused in words"),
]
for row in refusals:
    print(" | ".join(row))

print("\n== GSP adapter: the worst case (S2: 100 kg at 150 to a Maharashtra buyer) ==")
taxable = money(D("100") * D("150"))
cgst = money(taxable * D("9") / 100)
print("taxable", taxable, "cgst", cgst, "sgst", cgst, "total", taxable + 2 * cgst)
gstin = "27AAACD1234E1Z5"  # illustrative; the fake hashes whatever seller GSTIN the plant has
for number in ("INV-0001",):
    irn = hashlib.sha256(f"{gstin}2026-27INV{number}".encode()).hexdigest()
    print("fake IRN for", number, "=", irn, "(64 hex)", len(irn))
steps = [
    ("1", "generate_irn", "portal accepts, the answer never arrives", "exchange timed_out; EInvoice.irn empty; portal holds 1"),
    ("2", "irn_by_document", "found", "exchange found; EInvoice.irn = portal's; portal holds 1; no second generate"),
]
for row in steps:
    print(" | ".join(row))
print("timeout before acceptance: generate timed_out, by_document not_found, generate accepted -> 3 exchanges, 1 IRN")
print("duplicate on generate (2150): generate refused 2150, by_document found -> recorded, 1 IRN")

print("\n== Cancel through the portal within 24h ==")
print("credit note total", taxable + 2 * cgst, "on the invoice's own date; AR nets to 0.00")

print("\n== E-way bill validity, Rule 138(10): one day per 200 km or part (regular cargo) ==")
def days_for(km, per=200):
    return max(1, -(-km // per))
for km in (150, 200, 201, 300, 400, 401):
    print(f"{km} km -> {days_for(km)} day(s)")
print("one day ends at midnight of the day after generation: generated 10 Sep 11:30 for 300 km -> valid to 12 Sep 23:59:59")
print("extension window: 8 hours either side of expiry (portal practice); 9h before -> refused; 7h59m before -> taken")

print("\n== L14: a TDS rate row dated after a bill never applies to it ==")
# 194C other than individual: 2%, single 30,000, annual 1,00,000 from 1 Apr 2025.
# A hypothetical budget row from 1 Apr 2026: single 50,000, annual 2,00,000 (test figures, not the law).
def owed_whole(this, year_before, untaxed_before, single, annual, rate):
    year_crossed = annual is not None and year_before + this > annual
    if single is None and annual is None or year_crossed:
        base = untaxed_before + this
    elif single is not None and this > single:
        base = this
    else:
        base = D("0")
    return base, rupees(base * rate / 100)
print("bill 31 Mar 2026 of 40,000 (old row):", owed_whole(D("40000"), D("0"), D("0"), D("30000"), D("100000"), D("2")))
print("bill 1 Apr 2026 of 40,000 (new row):", owed_whole(D("40000"), D("0"), D("0"), D("50000"), D("200000"), D("2")))
print("bill 1 Apr 2026 of 40,000 under the old row would have been:", owed_whole(D("40000"), D("0"), D("0"), D("30000"), D("100000"), D("2")))
# 194Q excess: 0.1% over 50 lakh; hypothetical row from 1 Apr 2026 at 1 crore.
def owed_excess(this, year_before, limit, rate):
    base = max(D("0"), year_before + this - limit) - max(D("0"), year_before - limit)
    return base, rupees(base * rate / 100)
print("194Q bill 31 Mar 2026 of 60 lakh, year before 0, limit 50 lakh:", owed_excess(D("6000000"), D("0"), D("5000000"), D("0.1")))
print("194Q bill 10 Apr 2026 of 60 lakh, year before 0, limit 1 crore:", owed_excess(D("6000000"), D("0"), D("10000000"), D("0.1")))

print("\n== L14: GST rate in force by HSN (illustrative test rows, not seeded law) ==")
print("HSN 6305: 18% from 1 Jul 2017; 5% from 11 Sep 2026 (test row)")
print("invoice 10 Sep 2026 at 18% -> in force, registers; the 11 Sep row never applies to it")
print("invoice 11 Sep 2026 at 18% -> refused: 6305 bears 5% from 11 Sep 2026")
print("invoice 11 Sep 2026 at 5% -> in force")
print("no row for an HSN -> nothing is asked")
print("an unconfirmed row standing -> refused in words: not confirmed by the accountant")

print("\n== L14: GST figures as dated rows (set-off interest and late fee) ==")
cash = D("10000")
due = datetime.date(2026, 10, 20)
paid = datetime.date(2026, 11, 19)
days = (paid - due).days
print("days late", days)
print("interest at 18% throughout:", money(cash * D("18") * days / D("36500")))
split = datetime.date(2026, 11, 5)
first = (split - due).days - 0  # 21 Oct .. 4 Nov
first = (split - datetime.date(2026, 10, 21)).days
second = (paid - split).days + 1
print("spans", first, second, first + second)
print("interest 18% to 4 Nov, 12% from 5 Nov (test row):", money((cash * D("18") * first + cash * D("12") * second) / D("36500")))
print("late fee 25 a day x", days, "=", min(D("25") * days, D("5000")), "each of CGST and SGST (above-5-crore ceiling 5,000)")
print("nil return: 10 a day x", days, "=", min(D("10") * days, D("250")), "(ceiling 250)")
print("late fee at 25/day to 4 Nov then 50/day from 5 Nov (test row):", min(D("25") * first + D("50") * second, D("5000")))

print("\n== L14: TDS thresholds mid-year (the dates the tests use: one financial year, one month) ==")
# 194C 2%, old row from 1 Apr 2000: single 30,000, annual 1,00,000. New row from 15 Jun 2026: single 50,000,
# annual 2,00,000 (test figures, not the law).
print("contractor A bill 10 Jun 2026 of 40,000 (old row):", owed_whole(D("40000"), D("0"), D("0"), D("30000"), D("100000"), D("2")))
print("contractor A bill 12 Jun 2026 of 40,000, deducted after the 15 Jun row was entered (old row, year 40,000 before):",
      owed_whole(D("40000"), D("40000"), D("0"), D("30000"), D("100000"), D("2")))
print("contractor B bill 16 Jun 2026 of 40,000 (new row):", owed_whole(D("40000"), D("0"), D("0"), D("50000"), D("200000"), D("2")))
print("contractor B bill 16 Jun 2026 under the old row would have been:", owed_whole(D("40000"), D("0"), D("0"), D("30000"), D("100000"), D("2")))
# 194Q 0.1%: old row limit 50 lakh; new row from 15 Jun 2026 at 1 crore (test figure).
print("194Q bills 10 Jun 30 lakh + 30 lakh (old row):", owed_excess(D("3000000"), D("3000000"), D("5000000"), D("0.1")))
print("194Q bills 16 Jun 30 lakh + 30 lakh (new row 1 crore):", owed_excess(D("3000000"), D("3000000"), D("10000000"), D("0.1")))
