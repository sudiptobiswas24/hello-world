"""
w3-gst part 3: Form 26AS read (TRACES text, '^' delimited, or CSV) and matched to the TDS customers deducted
(sales.CustomerTds) by deductor TAN, section and amount. Worked by hand here: the parser's reading of the sample file
and every match the tests expect.

REFUSALS FIRST
 R1 not a 26AS: no PART-I and no header naming "TAN of Deductor" -> "This is not Form 26AS as TRACES gives it ..."
 R2 another PAN than the company's (AAACN1234F from its GSTIN 27AAACN1234F1Z5): refused naming both
 R3 a year other than the one asked (file says 2025-26, asked 2026-27): refused
 R4 a transaction dated outside the year (31-Mar-2026 in 2026-27): refused naming the line
 R5 a bad TAN on a deductor line ("MUMU1234E"): refused naming the line
 R6 an amount that is not a number ("1OO.00"): refused naming the line
 R7 the same file kept twice: refused, naming when it was kept
 R8 nothing in Part I: refused ("no tax deducted in Part I")
 R9 hand match: the entry's TAN, section or amount differ from the deduction's -> refused saying which
 R10 hand match: an entry already matched, or a deduction already matched -> refused naming the match
 R11 hand match: an entry not credited (booked U: unmatched with the deductor's challan) -> refused
 R12 undo without a reason -> refused; undo twice -> refused
 R13 a deduction matched is not unconfirmed by hand, nor reversed (already refused while confirmed)
 R14 a statement superseded by a later one of the year is not matched against
 R15 a statement with matches is not deleted
"""
import csv
import io
import re
import datetime
from decimal import Decimal

SAMPLE = """File Creation Date^Permanent Account Number (PAN)^Current Status of PAN^Financial Year^Assessment Year^Name of Assessee^Address Line 1^Address Line 2^Address Line 3^Address Line 4^Address Line 5^Statecode^Pin Code
20-11-2026^AAACN1234F^Active^2026-27^2027-28^NARMADA POLYSACKS PRIVATE LIMITED^PLOT 12^MIDC^^NAGPUR^^27^440016

PART-I - Details of Tax Deducted at Source
Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)^Total TDS Deposited(Rs.)
1^ULTRA CEMENT LIMITED^MUMU12345E^^^^^3500000.00^3500.00^3500.00
^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks^Amount Paid / Credited(Rs.)^Tax Deducted(Rs.)^TDS Deposited(Rs.)
^1^194Q^15-Jun-2026^F^31-Jul-2026^-^1000000.00^1000.00^1000.00
^2^194Q^10-Jul-2026^F^31-Oct-2026^-^1500000.00^1500.00^1500.00
^3^194Q^12-Aug-2026^U^31-Oct-2026^-^1000000.00^1000.00^1000.00
2^GODAVARI FERTILISERS LTD^HYDG01234B^^^^^200000.00^4000.00^4000.00
^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks^Amount Paid / Credited(Rs.)^Tax Deducted(Rs.)^TDS Deposited(Rs.)
^1^194C^05-Sep-2026^F^31-Oct-2026^-^200000.00^4000.00^4000.00

PART-II - Details of Tax Deducted at Source for 15G / 15H
Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)^Total TDS Deposited(Rs.)
No Transactions Present
PART-III - Details of Transactions under Proviso to section 194B/First Proviso to sub-section (1) of section 194R/ Proviso to sub-section(1) of section 194S/Sub-section (2) of section 194BA
No Transactions Present
"""

TAN = re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")


def parse(text):
    delimiter = "^" if "^" in text else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    head, part, deductor, entries = {}, None, None, []
    for number, fields in enumerate(rows, start=1):
        fields = [f.strip() for f in fields]
        if not any(fields):
            continue
        first = fields[0]
        m = re.match(r"^PART-([IVX]+)\b", first)
        if m:
            part = m.group(1)
            continue
        if "Permanent Account Number (PAN)" in fields:
            names = fields
            values = [f.strip() for f in rows[number]]   # the next line
            head = dict(zip(names, values))
            continue
        if part != "I":
            continue
        if first.isdigit() and len(fields) > 2:
            deductor = {"name": fields[1], "tan": fields[2]}
            assert TAN.match(fields[2]), (number, fields[2])
            continue
        if first == "" and len(fields) > 9 and fields[1].isdigit():
            entries.append({"line": number, **deductor, "section": fields[2],
                            "date": datetime.datetime.strptime(fields[3], "%d-%b-%Y").date(), "status": fields[4],
                            "booked": datetime.datetime.strptime(fields[5], "%d-%b-%Y").date(),
                            "paid": Decimal(fields[7].replace(",", "")), "deducted": Decimal(fields[8].replace(",", "")),
                            "deposited": Decimal(fields[9].replace(",", ""))})
    return head, entries


head, entries = parse(SAMPLE)
print("PAN", head["Permanent Account Number (PAN)"], "FY", head["Financial Year"], "made", head["File Creation Date"])
for e in entries:
    print(e["line"], e["tan"], e["section"], e["date"], e["status"], e["deducted"])
assert [e["line"] for e in entries] == [8, 9, 10, 13]
assert sum(e["deducted"] for e in entries) == Decimal("7500.00")
assert [e["status"] for e in entries] == ["F", "F", "U", "F"]

# The books (CustomerTds), recorded by the AR Manager from remittances, all with the deductor's TAN:
#  T1 Ultra 194Q 1,000.00 deducted 15 Jun 2026 (invoice of 10,00,000 at 0.1%)
#  T2 Ultra 194Q 1,500.00 deducted 12 Jul 2026
#  T3 Ultra 194Q 1,000.00 deducted 12 Aug 2026 -> its entry is U (not credited): stays unmatched, listed
#  T4 Godavari 194C 4,000.00 on 05 Sep 2026 -> matches line 13
#  T5 Godavari 194C 2,000.00 on 20 Sep 2026 -> nothing in 26AS: "not in 26AS"
books = [("T1", "MUMU12345E", "194Q", Decimal("1000.00"), datetime.date(2026, 6, 15)),
         ("T2", "MUMU12345E", "194Q", Decimal("1500.00"), datetime.date(2026, 7, 12)),
         ("T3", "MUMU12345E", "194Q", Decimal("1000.00"), datetime.date(2026, 8, 12)),
         ("T4", "HYDG01234B", "194C", Decimal("4000.00"), datetime.date(2026, 9, 5)),
         ("T5", "HYDG01234B", "194C", Decimal("2000.00"), datetime.date(2026, 9, 20))]

matched, used = [], set()
for e in sorted(entries, key=lambda e: (e["date"], e["line"])):
    if e["status"] != "F":
        continue
    candidates = [b for b in books if b[0] not in used and b[1] == e["tan"] and b[2] == e["section"]
                  and b[3] == e["deducted"]]
    if not candidates:
        continue
    best = min(candidates, key=lambda b: (abs((b[4] - e["date"]).days), b[0]))
    used.add(best[0])
    matched.append((e["line"], best[0]))
print("matched", matched)
assert matched == [(8, "T1"), (9, "T2"), (13, "T4")]
print("26AS not in the books:", [e["line"] for e in entries if e["line"] not in {m[0] for m in matched}])  # [10] (U)
print("books not in 26AS:", [b[0] for b in books if b[0] not in used])                                   # T3, T5
# Totals: 26AS credited (status F) 1000+1500+4000 = 6500.00; matched 6500.00; ours not in 26AS 1000+2000 = 3000.00
assert sum(e["deducted"] for e in entries if e["status"] == "F") == Decimal("6500.00")
print("credited in 26AS 6500.00, matched 6500.00, in the books and not in 26AS 3000.00, in 26AS not credited 1000.00")

# A match never claims one entry twice: two deductions of 1,000.00 by Ultra under 194Q (T1 and a T1b on 16 Jun) and
# one entry of 1,000.00 on 15 Jun: T1 (0 days off) takes it; T1b stays "not in 26AS".
# Undo T1's match ("Deductor revised its return"): T1 unconfirmed, the entry free again; matching again takes it again.
# A later 26AS of the year (made 15-02-2027) without line 9's 1,500: kept, the 2026-11 one superseded; its matches
# carried to the same entries (TAN, section, date, amount) of the new one, T2's undone in words: "not in the Form 26AS
# made on 15 Feb 2027".
