"""
Scenario table for Schedule II depreciation (w3-acct part 1), worked by hand in plain Python.

Not the engine: each figure is worked here from the rule in words, so a test that agrees with both
agrees with the rule, not with the code's own arithmetic.

The rule (Companies Act 2013, Schedule II; conventions decided here, for the adviser to confirm):
  - A month's charge under straight line is the year's charge / 12, i.e. depreciable / life months;
    a part month (Note 8: pro rata from the date of addition, up to the date of sale) takes the share
    of the month's days in service. Total first, divide last: within a span of one life, the charge
    through a month is round(base x months served / months of life left), and each month takes that
    less what the months before took. The month the life ends in takes all that is left.
  - A sale on day D is in service to D - 1.
  - Extra shift (Part C note): +50% of the normal charge for days worked double shift, +100% for
    triple: round(base x (1/2 double days + triple days) / (days in month x months left)). Never
    above what is left to depreciate (cost - residual - charged).
  - A change of life (dated, from the 1st of a month) applies from its date: what is left is spread
    over the new life less the months already served. Months charged are never re-worked.
  - Written-down value: rate = 1 - (residual / cost) ^ (1 / life in years), to four places
    (18.10% for 15 years at 5%). Each financial year's base is the WDV at its start (or at the day put
    to use); a month's charge = base x rate / 12 x the month's share, total first as above.
Refusals first, then the figures.
"""

import calendar
import datetime
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

D = datetime.date


def money(fraction_of_rupees):
    """Round a Fraction of rupees half up to the paisa, as a Decimal."""
    value = Decimal(fraction_of_rupees.numerator) / Decimal(fraction_of_rupees.denominator)
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def dim(day):
    return calendar.monthrange(day.year, day.month)[1]


def share(first, last, month):
    """Days of `month` from first to last (both counted, clipped to the month) over the month's days."""
    start = max(first, month.replace(day=1))
    end = min(last, month.replace(day=dim(month)))
    return Fraction(max((end - start).days + 1, 0), dim(month))


def months(start, end):
    """Month firsts from start's month to end's month."""
    out, cursor = [], start.replace(day=1)
    while cursor <= end:
        out.append(cursor)
        cursor = (cursor.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return out


def slm(base, life_left, served):
    """[(month, charge)] for a straight-line span: served = [(month first, share)], in order."""
    out, before, cum = [], Decimal("0"), Fraction(0)
    for month, part in served:
        cum += part
        through = money(Fraction(base) * cum / life_left)
        out.append((month, through - before))
        before = through
    return out


def show(title, rows):
    print(f"\n{title}")
    for row in rows:
        print("   ", *row)


print("REFUSALS (expected words, no figures)")
for line in (
    "R1 a shift record on an asset whose class is NESD (electrical installations) -> refused",
    "R2 a shift record on a component -> refused: enter it on the machine it is part of",
    "R3 a shift record for a month already charged -> refused, names the month",
    "R4 a shift record overlapping another of the same machine -> refused",
    "R5 a shift record before the asset went into service / on a day still to come -> refused",
    "R6 a category life dated 1 Dec 2026 with Dec 2026 charged -> refused (prospective only)",
    "R7 a category life not on the 1st of a month -> refused",
    "R8 a category life differing from Part C with no justification -> refused",
    "R9 a residual above 5% of cost with no justification on the category -> refused going into service",
    "R10 written-down value with no residual -> refused going into service",
    "R11 a component placed in service while its asset is a draft -> refused (goes in with it)",
    "R12 reinstating a replaced component while its replacement stands -> refused",
    "R13 a replacement naming a component of another asset -> refused",
    "R14 splitting off a component for all of the cost or more -> refused",
    "R15 deleting/editing a shift record whose month is charged -> refused",
    "R16 removing a category life an asset has been charged at -> refused",
):
    print("  ", line)

# S1: a mid-month addition, straight line. Cost 1,20,000, residual 5% (6,000), Part C IV(i)(a) 15 years.
cost, residual, life = Decimal("120000"), Decimal("6000.00"), 180
base = cost - residual
put_to_use = D(2026, 4, 15)
assert money(Fraction(cost) * Fraction(5, 100)) == residual
served = [(m, share(put_to_use, D(2027, 3, 31), m)) for m in months(put_to_use, D(2027, 3, 31))]
s1 = slm(base, Fraction(life), served)
show("S1 straight line, put to use 15 Apr 2026, 1,20,000 less 6,000 over 180 months", s1)
s1_year = sum(charge for _, charge in s1)
print("    FY 2026-27 total", s1_year, "(= round(114000 x (11 + 16/30) / 180))",
      money(Fraction(base) * (11 + Fraction(16, 30)) / 180))
print("    a full month", money(Fraction(base) / 180))

# S2: a disposal in the year. A1 bought and put to use 1 Feb 2026: 60,000, residual 3,000, 180 months.
a1_cost, a1_res = Decimal("60000"), Decimal("3000.00")
a1_base = a1_cost - a1_res
a1_served = [(m, share(D(2026, 2, 1), D(2027, 1, 19), m)) for m in months(D(2026, 2, 1), D(2027, 1, 19))]
s2 = slm(a1_base, Fraction(180), a1_served)
show("S2 A1 straight line 1 Feb 2026, sold 20 Jan 2027 for 50,000 (in service to 19 Jan)", s2)
before_year = sum(c for m, c in s2 if m < D(2026, 4, 1))
in_year = sum(c for m, c in s2 if m >= D(2026, 4, 1))
accumulated_at_sale = before_year + in_year
print("    charged to 31 Mar 2026", before_year, " charged in FY 2026-27", in_year,
      " accumulated at sale", accumulated_at_sale)
print("    of which Apr-Dec 2026", sum(c for m, c in s2 if D(2026, 4, 1) <= m <= D(2026, 12, 1)),
      " Jan 2027 (19/31)", s2[-1][1])
nbv = a1_cost - accumulated_at_sale
print("    book value at sale", nbv, " loss on sale at 50,000", nbv - Decimal("50000"))

# S3: a shift month crossing a month end, on S1's asset: double shift 21 Jan - 20 Feb 2027, triple 1-10 Mar 2027.
monthly = Fraction(base) / 180
jan = money(Fraction(base) * Fraction(1, 2) * 11 / (31 * 180))
feb = money(Fraction(base) * Fraction(1, 2) * 20 / (28 * 180))
mar = money(Fraction(base) * 10 / (31 * 180))
show("S3 extra shift on S1's asset: double 21 Jan-20 Feb 2027 (11 days in Jan, 20 in Feb), triple 1-10 Mar",
     [("Jan 2027 extra", jan), ("Feb 2027 extra", feb), ("Mar 2027 extra", mar),
      ("FY normal + extra", s1_year + jan + feb + mar)])

# S3b: never above what is left. A component: 6,000, residual 300, 12 months, put to use 1 Apr 2026; triple shift
# whole months Apr-Jul, double Aug-Dec.
c_base = Decimal("5700")
rows, charged = [], Decimal("0")
cum = 0
for index, month in enumerate(months(D(2026, 4, 1), D(2026, 12, 31))):
    cum += 1
    normal = money(Fraction(c_base) * cum / 12) - money(Fraction(c_base) * (cum - 1) / 12)
    factor = Fraction(1) if month <= D(2026, 7, 1) else Fraction(1, 2)
    extra = money(Fraction(c_base) * factor * dim(month) / (dim(month) * 12))
    left = c_base - charged
    normal = min(normal, left)
    extra = min(extra, left - normal)
    charged += normal + extra
    rows.append((month.strftime("%b %Y"), "normal", normal, "extra", extra, "charged", charged))
show("S3b cap: 6,000 less 300 over 12 months, triple Apr-Jul, double Aug-Dec", rows)

# S4: a component replaced. Extrusion line capitalised at 1,00,000 on 1 Apr 2026 and put to use that day,
# residual 5,000 (5%); split before use: screw and barrel 20,000 over 60 months, its residual 20/100 of 5,000.
main_cost, main_res = Decimal("80000"), Decimal("4000.00")
comp_cost, comp_res = Decimal("20000"), Decimal("1000.00")
old = slm(comp_cost - comp_res, Fraction(60),
          [(m, share(D(2026, 4, 1), D(2026, 11, 15), m)) for m in months(D(2026, 4, 1), D(2026, 11, 15))])
old_acc = sum(c for _, c in old)
show("S4 old screw and barrel, 20,000 less 1,000 over 60 months, replaced 16 Nov 2026 (in service to 15 Nov)", old)
print("    accumulated", old_acc, " book value written off", comp_cost - old_acc)
new_cost = Decimal("24000")
new_res = money(Fraction(new_cost) * Fraction(5, 100))
new = slm(new_cost - new_res, Fraction(60),
          [(m, share(D(2026, 11, 16), D(2027, 3, 31), m)) for m in months(D(2026, 11, 16), D(2027, 3, 31))])
show(f"S4 new screw and barrel 24,000 less {new_res} over 60 months from 16 Nov 2026", new)
print("    to 31 Mar 2027", sum(c for _, c in new))
main = slm(main_cost - main_res, Fraction(180),
           [(m, Fraction(1)) for m in months(D(2026, 4, 1), D(2027, 3, 31))])
print("    main body 80,000 less 4,000 over 180 months: a month", main[0][1], main[1][1],
      " FY", sum(c for _, c in main))

# S5: a change of life from 1 Jan 2027 (180 -> 120 months) on S1's asset (no shifts).
to_dec = sum(c for m, c in s1 if m <= D(2026, 12, 1))
left = base - to_dec
served_before = Fraction(16, 30) + 8
life_left = 120 - served_before
s5 = slm(left, life_left, [(m, Fraction(1)) for m in months(D(2027, 1, 1), D(2027, 3, 31))])
show(f"S5 life 120 months from 1 Jan 2027: charged to Dec {to_dec}, left {left}, months left {life_left} "
     f"({float(life_left):.6f})", s5)
print("    FY 2026-27", to_dec + sum(c for _, c in s5))

# S6: written-down value, 1,00,000, residual 5,000, 15 years, put to use 10 Oct 2026.
rate = (Decimal(1) - Decimal(str((5000 / 100000) ** (1 / 15)))).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
print(f"\nS6 written-down value: rate {rate} (1 - 0.05^(1/15) = {1 - 0.05 ** (1 / 15):.6f})")
wdv_base = Fraction(Decimal("100000")) * Fraction(rate)
served = [(m, share(D(2026, 10, 10), D(2027, 3, 31), m)) for m in months(D(2026, 10, 10), D(2027, 3, 31))]
rows, before, cum = [], Decimal("0"), Fraction(0)
for month, part in served:
    cum += part
    through = money(wdv_base * cum / 12)
    rows.append((month.strftime("%b %Y"), through - before))
    before = through
show("S6 FY 2026-27 (base 1,00,000)", rows)
y2_base = Decimal("100000") - before
y2_month = money(Fraction(y2_base) * Fraction(rate) / 12)
print("    WDV at 1 Apr 2027", y2_base, " April 2027 charge (base x rate / 12)", y2_month)

# S7: residual 5% by default.
for c in ("120000", "33333.33"):
    print(f"\nS7 residual of {c}: {money(Fraction(Decimal(c)) * Fraction(5, 100))}")

# S8: the Companies Act schedule for FY 2026-27, category PM: A1 (S2) and S1's asset (no shifts, no change of life).
open_gross, additions, disposals = Decimal("60000"), Decimal("120000"), Decimal("60000")
close_gross = open_gross + additions - disposals
open_acc = before_year
charge = in_year + s1_year
on_disposal = accumulated_at_sale
close_acc = open_acc + charge - on_disposal
print("\nS8 schedule FY 2026-27 for PM")
print("    gross: opening", open_gross, "additions", additions, "disposals", disposals, "closing", close_gross)
print("    depreciation: opening", open_acc, "for the year", charge, "on disposals", on_disposal, "closing", close_acc)
print("    net block: opening", open_gross - open_acc, "closing", close_gross - close_acc)
assert close_acc == s1_year

# S9: go-live, the cap in the life's last months: typed in, put to use 1 Apr 2012, 10,000 less 500 over 180
# months; the books opened 1 Jan 2026, so Apr 2012 - Dec 2025 (165 months) is the opening depreciation.
opening = money(Fraction(9500) * 165 / 180)
left = Decimal("9500") - opening
print("\nS9 go-live: opening depreciation", opening, "left", left, "over 15 months")
rows, charged, cum = [], Decimal("0"), 0
for month in months(D(2026, 1, 1), D(2027, 3, 31)):
    cum += 1
    if month == D(2027, 3, 1):
        normal = left - charged  # the month its life ends in takes all that is left
    else:
        normal = money(Fraction(left) * cum / 15) - money(Fraction(left) * (cum - 1) / 15)
    extra = money(Fraction(left) * dim(month) / (dim(month) * 15)) if month in (D(2027, 1, 1), D(2027, 2, 1)) \
        else Decimal("0")
    remaining = left - charged
    normal = min(normal, remaining)
    extra = min(extra, remaining - normal)
    charged += normal + extra
    if month >= D(2026, 12, 1):
        rows.append((month.strftime("%b %Y"), "normal", normal, "extra", extra, "charged", charged))
show("S9 triple shift all of Jan and Feb 2027, its last two months but one", rows)
