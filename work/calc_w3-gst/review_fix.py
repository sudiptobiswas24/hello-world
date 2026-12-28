"""
w3-gst review fixes: every case with its expected number, refusals first. Plain Python, no Django.
Run: python3 /home/user/work/calc_w3-gst/review_fix.py
"""
import datetime
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN

D = Decimal


def money(x):
    return (x + 0).quantize(D("0.01"), rounding=ROUND_HALF_UP) + 0


def rupees(x):
    return x.quantize(D("1"), rounding=ROUND_HALF_UP)


def heads(cost, rates):
    return {h: money(cost * r / 100) for h, r in rates.items()}


print("== F5: s.17(5)(h) taken back in the heads the purchase claimed (reversals.free_sample_due)")
print("refusal/none: goods bought without GST (no GST row on the purchase bill line): nothing to take back:",
      heads(D("800"), {}))
print("widget bought intra-state (CGST 9 + SGST 9), 200 shipped free at 4.00 = 800.00:",
      heads(D("200") * D("4.00"), {"cgst": D(9), "sgst": D(9)}))
igst = heads(D("200") * D("4.00"), {"igst": D(18)})
print("widget bought inter-state (IGST 18), same sample: 4(B)(1)", igst, "-> IGST input account -144.00, CGST/SGST 0")
back = heads(D("40") * D("4.00"), {"igst": D(18)})
print("40 of them come back (160.00): given back", back, "-> standing", {"igst": igst["igst"] - back["igst"]})
print("no purchase bill at all (made here, or stock from an adjustment): the item's sales taxes, as before:",
      heads(D("800"), {"cgst": D(9), "sgst": D(9)}))
print("latest purchase before the delivery's day decides: bills on 1 Mar (IGST 18) and 5 Mar (CGST9+SGST9),"
      " shipped 10 Mar -> CGST/SGST; a bill dated 15 Mar (after) is not read")

print()
print("== F1: drop-shipped free sample (probe A)")
print("refusal/none: the vendor's bill not posted yet: no credit claimed, nothing due:", heads(D("60.00"), {}))
dropped = heads(D("10") * D("6.00"), {"cgst": D(9), "sgst": D(9)})
print("10 widgets drop-shipped at 6.00 = 60.00, billed CGST 9 + SGST 9: 4(B)(1)", dropped)
print("billed IGST 18 by an out-of-state vendor:", heads(D("60.00"), {"igst": D(18)}))
due_after = heads(D("6") * D("6.00"), {"cgst": D(9), "sgst": D(9)})
print("customer returns 4 to the vendor (return receipt 24.00): due on 36.00", due_after,
      "given back", {h: dropped[h] - due_after[h] for h in dropped})
print("a BILLED sample drop-shipped: nothing (not given away)")

print()
print("== F3: broker 194H at the dated row's thresholds (probe D)")
row_single, row_annual = None, D("25000")
template_annual = D("20000")
bill = D("22000")
print("refusal side: a 25,000 row from 1 Apr 2027 not standing on 10 May 2026 -> template thresholds")
print("22,000 billed 10 May 2027 under the row's 25,000:", D("0") if bill <= row_annual else rupees(bill * 2 / 100),
      "(the template 20,000 would deduct", rupees(bill * 2 / 100), ")")
year = bill + D("5000")
print("then 5,000 billed 20 May 2027: year 27,000 > 25,000 -> base 27,000, tax", rupees(year * D(2) / 100))


print()
print("== F2: s.201(1A) on 194H deducted on a broker's bill (probe B)")


def months_or_part(start, end):
    # s.201(1A) as accounting.tds reads it: `start` excluded, `end` counted, each month reckoned from `start`;
    # part of a month is a month. The smallest n with start + n months >= end.
    def add(day, n):
        m = day.month - 1 + n
        y, m = day.year + m // 12, m % 12 + 1
        last = [31, 29 if y % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
        return datetime.date(y, m, min(day.day, last))
    if end <= start:
        return 0
    n = 1
    while add(start, n) < end:
        n += 1
    return n


def base(tax):
    return (tax / 100).to_integral_value(rounding=ROUND_DOWN) * 100


tax = rupees(D("22000") * 2 / 100)
print("deducted", tax, "on 10 Jun 2026, due", datetime.date(2026, 7, 7), "base (rule 119A)", base(tax))
for paid in (datetime.date(2026, 7, 7), datetime.date(2026, 7, 8), datetime.date(2026, 7, 9),
             datetime.date(2026, 7, 10), datetime.date(2026, 7, 11)):
    if paid <= datetime.date(2026, 7, 7):
        print(f"  paid {paid}: on time, nothing (refused: deposited by its due date)")
        continue
    n = months_or_part(datetime.date(2026, 6, 10), paid)
    print(f"  paid {paid}: {n} month(s) x 1.5% x {base(tax)} =", money(base(tax) * D("1.5") / 100 * n))
print("  unpaid, read 10 Jul 2026: shown", money(base(tax) * D("1.5") / 100 * months_or_part(datetime.date(2026, 6, 10),
                                                                                           datetime.date(2026, 7, 10))),
      "not bookable until paid")
print("  late deduction: none (deducted on the bill's day, the day it is credited to the broker)")
print("  bill voided before payment: nothing owed")
