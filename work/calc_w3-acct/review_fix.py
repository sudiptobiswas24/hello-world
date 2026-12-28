"""
Scenario table for the w3-acct review fixes (findings 1 to 9 of the review), worked by hand in plain Python.
Refusals first, then the figures each fixed path must show. Rule from apps/assets/schedule_ii.py's module words:
straight line within a span: charge through a month = round(B x served / N), less what the months before took;
extra shift = round(B x weight / (days in month x N)), weight = days double / 2 + days triple.
"""
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction as F


def money(fr):
    return (Decimal(fr.numerator) / Decimal(fr.denominator)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


print("REFUSALS")
print("R1 (finding 1) a part split off a capitalised draft keeps its machine: PATCH parent null -> 400;")
print("   uncapitalise of an asset standing on an entry another asset (not its own draft part) stands on -> refused.")
print("R2 (finding 2) the same days keyed twice at once on PostgreSQL: one done, one refused (overlap asked under the lock).")
print("R3 (finding 3) a replacement reinstated while a part of its slot (the part it replaced) is in service again -> refused;")
print("   also down a chain: A replaced by B replaced by C, C in service: A reinstated -> refused.")
print("R4 (finding 4) a component reinstated while its machine is disposed of -> refused (scrapped alone; replaced and")
print("   its replacement went with the machine).")
print("R5 (finding 5) a CategoryLife moved off a category whose assets were charged at it -> refused (400 over the API).")
print("R6 (finding 6) none: a letter added after an unsent one was deleted takes a new number, never one used.")
print()

# Finding 1: machine 1,00,000 residual 5,000; screw 20,000 for 60 months.
machine, residual, screw = Decimal("100000"), Decimal("5000"), Decimal("20000")
screw_res = (residual * screw / machine).quantize(Decimal("0.01"))
print("F1 machine after split:", machine - screw, residual - screw_res, "screw residual", screw_res,
      "; plant account stays", machine)

# Finding 2: 1,20,000 residual 6,000, 180 months, in service 15 Apr 2026; January 2027 double shift 31 days.
B, N = Decimal("114000"), 180
print("F2 January extra shift once:", money(F(B) * F(31, 2) / (31 * N)), "(twice it read", money(F(B) * 31 / (31 * N)), ")")

# Finding 4 (a): screw 19,000 depreciable over 60 months, April to October 2026.
print("F4 screw charged to October:", money(F(19000) * 7 / 60))

# Finding 5: PLANT 180 months from 2012, a row of 120 months from 1 Jun 2026. Machine 1,20,000 (6,000), 15 Apr 2026.
apr = money(F(114000) * F(16, 30) / 180)
may = money(F(114000) * (F(16, 30) + 1) / 180) - apr
left_b = Decimal("114000") - apr - may
left_n = 120 - (F(16, 30) + 1)
charges, before = [], Decimal("0")
for k in range(1, 9):  # Jun .. Jan
    through = money(F(left_b) * k / left_n)
    charges.append(through - before)
    before = through
print("F5 Apr", apr, "May", may, "base from June", left_b, "over", left_n, "months:", [str(c) for c in charges])
print("   December", charges[6], "January (at the 120-month life it stays on)", charges[7])

# Finding 7: machine 80,000 residual 4,000, 180 months from 1 Apr 2026; double shift all of November (30 days).
print("F7 machine November extra shift:", money(F(76000) * 15 / (30 * 180)),
      "(16-30 Nov only:", money(F(76000) * F(15, 2) / (30 * 180)), ")")
# New screw 24,000 residual 1,200, 60 months, in service 16 Nov: its November normal and extra (16-30 Nov double).
print("F7 new screw November normal", money(F(22800) * F(15, 30) / 60), "extra", money(F(22800) * F(15, 2) / (30 * 60)))
# The old screw disposed of on 16 Nov: charged to 15 Nov, 2,375.00 in all (s4), no extra for 1-15 Nov (charged before
# the shift record was keyed; stands as charged).
print("F7 old screw to 15 Nov:", money(F(19000) * 7 / 60) + money(F(19000) * F(15, 30) / 60), "(316.67 x 7 + 158.33)")

# Finding 8: residual percent of an asset = salvage / cost x 100.
print("F8 residual percent 6,000 of 1,20,000:", (Decimal("6000") / Decimal("120000") * 100).quantize(Decimal("0.01")),
      "; 12,000 of 1,20,000:", (Decimal("12000") / Decimal("120000") * 100).quantize(Decimal("0.01")))
# Finding 9 (outside these files): 5% of 1,20,000.
print("F9 default residual 5% of 1,20,000:", (Decimal("120000") * 5 / 100).quantize(Decimal("0.01")))
