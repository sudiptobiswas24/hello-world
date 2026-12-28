"""
w3-gst part 2: every figure the tests use, worked in plain Python, refusals first.
Run: python3 part2.py
"""
import calendar
import datetime as dt
from decimal import Decimal as D, ROUND_HALF_UP, ROUND_FLOOR

print("=== REFUSALS (no figures; each a test) ===")
for r in [
    "R1  interest on a deduction paid on its due day: nothing owed, refused in words",
    "R2  booking interest twice: the second finds nothing more owed",
    "R3  interest on a reversed deduction: none owed",
    "R4  interest on late deposit while the tax is unpaid: accrues on the screen, not bookable until paid",
    "R5  reversing a charge a live challan paid: refused, void the challan first",
    "R6  deleting or editing a charge: refused (reverse it)",
    "R7  a charge challan whose counterfoil amount differs: refused (pay_over's own words)",
    "R8  234E fee on a statement filed on its due day: nothing owed",
    "R9  a statement recorded filed twice for one quarter, a day still to come, or edited/deleted: refused",
    "R10 GSTR-9 recorded filed before the year ends or before all 24 monthly returns are recorded: refused",
    "R11 GSTR-9C before GSTR-9: refused; an annual filing edited/deleted: refused",
    "R12 a due-date rule changed once a due was read from it is still editable (nothing posts at it) but needs confirming again; unconfirmed rows are refused in words",
    "R13 roles: GST Officer cannot book TDS charges or pay challans; Purchasing Clerk cannot read the calendar",
]:
    print(r)


def add_months(day, k):
    y, m = divmod(day.month - 1 + k, 12)
    y, m = day.year + y, m + 1
    return dt.date(y, m, min(day.day, calendar.monthrange(y, m)[1]))


def months_text(start, end):
    """Months or part from `start` (excluded, GCA s.9) to `end`, British calendar months from the start (GCA s.3(35))."""
    if end <= start:
        return 0
    k = 1
    while add_months(start, k) < end:
        k += 1
    return k


def months_calendar(start, end):
    """TRACES' count: every calendar month the span touches, both ends included."""
    if end <= start:
        return 0
    return (end.year * 12 + end.month) - (start.year * 12 + start.month) + 1


def base_100(tax):
    """Rule 119A(c): the tax rounded down to a multiple of 100."""
    return (D(tax) / 100).to_integral_value(rounding=ROUND_FLOOR) * 100


def rupees(x):
    return D(x).quantize(D("1"), rounding=ROUND_HALF_UP)


def deposit_due(day):
    if day.month == 3:
        return dt.date(day.year, 4, 30)
    nxt = add_months(day.replace(day=1), 1)
    return nxt.replace(day=7)


def deposit_interest(tax, deducted, paid, rate=D("1.5")):
    due = deposit_due(deducted)
    if paid <= due:
        return 0, 0, D("0"), D("0")
    mt, mc = months_text(deducted, paid), months_calendar(deducted, paid)
    b = base_100(tax)
    return mt, mc, rupees(b * rate / 100 * mt), rupees(b * rate / 100 * mc)


print("\n=== s.201(1A)(ii) late deposit, 1.5% a month or part (deducted -> paid) ===")
cases = [
    ("28-day Feb", D("1234"), dt.date(2026, 1, 31), dt.date(2026, 2, 7)),
    ("28-day Feb", D("1234"), dt.date(2026, 1, 31), dt.date(2026, 2, 8)),
    ("28-day Feb", D("1234"), dt.date(2026, 1, 31), dt.date(2026, 2, 28)),
    ("28-day Feb", D("1234"), dt.date(2026, 1, 31), dt.date(2026, 3, 1)),
    ("30-day Apr", D("5000"), dt.date(2026, 4, 30), dt.date(2026, 5, 7)),
    ("30-day Apr", D("5000"), dt.date(2026, 4, 30), dt.date(2026, 5, 8)),
    ("30-day Apr", D("5000"), dt.date(2026, 4, 30), dt.date(2026, 5, 30)),
    ("30-day Apr", D("5000"), dt.date(2026, 4, 30), dt.date(2026, 5, 31)),
    ("31-day May", D("2050"), dt.date(2026, 5, 31), dt.date(2026, 6, 7)),
    ("31-day May", D("2050"), dt.date(2026, 5, 31), dt.date(2026, 6, 8)),
    ("31-day May", D("2050"), dt.date(2026, 5, 31), dt.date(2026, 6, 30)),
    ("31-day May", D("2050"), dt.date(2026, 5, 31), dt.date(2026, 7, 1)),
    ("March", D("10000"), dt.date(2026, 3, 31), dt.date(2026, 4, 30)),
    ("March", D("10000"), dt.date(2026, 3, 31), dt.date(2026, 5, 1)),
]
for label, tax, ded, paid in cases:
    mt, mc, it, ic = deposit_interest(tax, ded, paid)
    print(f"{label:10} tax {tax} base {base_100(tax)} deducted {ded} due {deposit_due(ded)} paid {paid}: "
          f"text {mt} m = {it}; TRACES {mc} m = {ic}")

print("\n=== s.201(1A)(i) late deduction, 1% a month or part (credited -> deducted) ===")
credit, deducted, tax = dt.date(2026, 6, 10), dt.date(2026, 8, 20), D("3000")
mt, mc = months_text(credit, deducted), months_calendar(credit, deducted)
print(f"credited {credit} deducted {deducted} tax {tax}: text {mt} m = {rupees(base_100(tax) / 100 * mt)}; "
      f"TRACES {mc} m = {rupees(base_100(tax) / 100 * mc)}; deposit due {deposit_due(deducted)}")
credit, deducted, tax = dt.date(2026, 6, 10), dt.date(2026, 6, 10), D("3000")
print(f"same day: {months_text(credit, deducted)} m = 0")

print("\n=== accruing, unpaid (not bookable): deducted 15 Oct 2026, 4,000, today 26 Dec 2026 ===")
mt = months_text(dt.date(2026, 10, 15), dt.date(2026, 12, 26))
print(f"text {mt} m = {rupees(base_100(D('4000')) * D('1.5') / 100 * mt)}")

print("\n=== top-up: booked to 8 June (31 May deduction, 2,050): 30; nothing more owed after (R2) ===")

print("\n=== s.234E: 200 a day, from the day after the due date to the day filed, capped at the statement's tax ===")


def fee(due, filed, cap, per_day=D("200")):
    days = max((filed - due).days, 0)
    return days, min(per_day * days, cap)


for form, quarter, due, filed, cap in [
    ("26Q", "Q1 2026-27", dt.date(2026, 7, 31), dt.date(2026, 7, 31), D("10000")),
    ("26Q", "Q1 2026-27", dt.date(2026, 7, 31), dt.date(2026, 8, 1), D("10000")),
    ("26Q", "Q1 2026-27", dt.date(2026, 7, 31), dt.date(2026, 9, 30), D("10000")),
    ("26Q", "Q4 2025-26", dt.date(2026, 5, 31), dt.date(2026, 6, 2), D("10000")),
    ("26Q", "Q2 2026-27", dt.date(2026, 10, 31), dt.date(2026, 11, 3), D("10000")),
]:
    days, amount = fee(due, filed, cap)
    print(f"{form} {quarter} due {due} filed {filed}: {days} day(s) -> {amount} (cap {cap})")
print("top-up: 200 booked to 1 Nov (planned filing), filed 3 Nov: 600 due, 400 more to book")

print("\n=== statement due dates (rule: months after the quarter's last month, day; Q4 its own row) ===")
for q_end, (months, day) in [(dt.date(2026, 6, 30), (1, 31)), (dt.date(2026, 9, 30), (1, 31)),
                             (dt.date(2026, 12, 31), (1, 31)), (dt.date(2027, 3, 31), (2, 31))]:
    m = add_months(q_end.replace(day=1), months)
    print(q_end, "->", m.replace(day=min(day, calendar.monthrange(m.year, m.month)[1])))

print("\n=== monthly due dates for November 2026 ===")
nov = dt.date(2026, 11, 1)
dec = add_months(nov, 1)
for what, day in [("GSTR-1", 11), ("GSTR-3B", 20), ("TDS/TCS deposit", 7), ("PF", 15), ("ESI", 15)]:
    print(what, dec.replace(day=day))
print("PT Maharashtra (monthly payer): last day of the month itself:", nov.replace(day=30))
print("TDS deposit for March 2027: 30 Apr 2027")
for d_, pct in [((6, 15), 15), ((9, 15), 45), ((12, 15), 75), ((3, 15), 100)]:
    y = 2026 if d_[0] >= 4 else 2027
    print(f"advance tax instalment {dt.date(y, *d_)}: {pct}% of the year's tax cumulative")

print("\n=== GSTR-9 for FY 2026-27 is not filed before 31 Mar 2027; tests use FY 2025-26 (Apr 2025 - Mar 2026) ===")
# Documents (all intra, 9% + 9%):
A = D("100000")   # B2B invoice 10 May 2025
B = D("20000")    # B2C (unregistered) invoice 15 Jun 2025
CN1 = D("10000")  # credit note on A, 5 Aug 2025 (in-year: 4I)
CN2 = D("5000")   # credit note on A, 10 May 2026 (next year, before 30 Nov: Part V table 11)
X = D("40000")    # bill, registered vendor, 12 May 2025, claimed in May 2025's 3B
Y = D("10000")    # bill dated 25 Mar 2026, shown in April 2026's 2B, claimed in April 2026's 3B (filed 20 May 2026)
t = lambda v: (v * D("0.09")).quantize(D("0.01"))
print(f"4A (B2C): taxable {B} cgst {t(B)} sgst {t(B)}")
print(f"4B (B2B): taxable {A} cgst {t(A)} sgst {t(A)}")
print(f"4H: taxable {A + B} cgst {t(A) + t(B)}")
print(f"4I (credit notes on B to E): taxable {CN1} cgst {t(CN1)}")
print(f"4M: -{CN1}; 4N: {A + B - CN1} cgst {t(A) + t(B) - t(CN1)}")
print(f"5N total turnover = 4N + 5M - 4G = {A + B - CN1}")
print(f"6B inputs: cgst {t(X)} sgst {t(X)}; 6A (3B 4A total) = same; 6J difference 0")
print(f"7J net ITC = 6O - 7I = cgst {t(X)}")
print(f"8C (FY bill claimed next FY by the cut-off): cgst {t(Y)} sgst {t(Y)}; table 13 same")
print(f"8A (2B for FY, X shown May 2025 only): cgst {t(X)}; 8B = 6B+6H = {t(X)}; 8D = A-(B+C) = {t(X) - t(X) - t(Y)}")
print(f"table 11 (amendments reducing, next-year note within the cut-off): taxable {CN2} cgst {t(CN2)} sgst {t(CN2)}")
print(f"table 9 payable cgst = output {t(A) + t(B) - t(CN1)}")
print(f"9C 5A turnover per books (revenue from operations, FY): {A + B - CN1}")
print(f"9C 5D credit notes after year end in the annual return: -{CN2} -> 5Q {A + B - CN1 - CN2}")
print(f"9C 5R turnover in the annual return = 5N + 10 - 11 = {A + B - CN1 - CN2}; unreconciled 0")
print("with a manual journal of 2,500 credited to revenue from operations (unbilled, 31 Mar 2026):")
print(f"  books {A + B - CN1 + 2500}, listed 'booked without an invoice' -2,500 -> 5Q {A + B - CN1 - CN2}: reconciled")
print(f"9C 7: taxable turnover 5Q - (exempt, nil, non-GST, zero-rated w/o tax, RCM) = {A + B - CN1 - CN2}; 7F = 4N - 4G + 10 - 11 = {A + B - CN1 - CN2}")
print(f"9C 9 rate 18%: taxable {A + B - CN1} cgst {t(A) + t(B) - t(CN1)}; 9Q paid per GSTR-9 table 9 payable same; 9R 0")
print(f"9C 12: 12A ITC in books for FY documents = {t(X) + t(Y)} cgst; 12C booked this year claimed next = {t(Y)}; 12D = {t(X)}; 12E = 7J {t(X)}; 12F 0")
