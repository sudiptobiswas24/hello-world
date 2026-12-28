"""
w3-fix part 1: the expected figures of each regression test, worked apart from the code. Refusals first.
Run: python3 scenarios.py
"""
from decimal import Decimal as D, ROUND_HALF_UP
import datetime as dt

def q(x, places):
    return x.quantize(D(1).scaleb(-places), rounding=ROUND_HALF_UP)

print("== O821 release gate (refusals first)")
print("  v1 approved 21 May, v2 sent 28 May, unanswered -> customer run REFUSED, stock run REFUSED")
print("  v2 approved 30 May -> released; v2 answer withdrawn -> next run REFUSED, released run stays released")
print("  artwork retired, none in place -> customer run REFUSED (sales' rule); stock run asks what stands: none -> released")

print("== O822 design approval read off sales' artwork")
print("  design names another customer's artwork -> REFUSED")
print("  v1 approved TODAY; v2 sent day 2 -> not approved, readiness None; v2 approved day 3, v3 drafted -> approval v2,")
print("  ready on day 14 (two of four cylinders, the last due day 14: unchanged from the cylinder tests)")
print("  migration: 21 May 2026 ->", dt.date(2026, 5, 21).strftime("%d %b %Y"), "; 3 May ->", dt.date(2026, 5, 3).strftime("%d %b %Y"))

print("== O817 backdated target")
today = dt.date(2026, 6, 1)
print("  entered", today, "from", dt.date(2026, 5, 2), "-> REFUSED (before today); from", today, "-> accepted")
print("  May 31 still answers 120 (the section's from 1 May); 1 June answers the machine's 130")

print("== O816 output with no shift")
target = D("120")
for label, made, shifts in (("whole day by hand", D("240"), 2), ("by hand beside a day doff", D("90"), 1)):
    t = target * shifts
    print(f"  {label}: {made} of {t} = {q(made / t * 100, 2)}%")
print("  day doff 56 of 120 =", q(D(56) / D(120) * 100, 2), "%")
print("  the_day + 30 by hand: D", q(D(112) / 120 * 100, 2), "N", q(D(56) / 120 * 100, 2), "unplaced: no target")

print("== O813 counters across a change of run")
INCH = D("0.0254"); gpm = D("104.9869"); ppi = D("10")
def kg(picks):
    return q(picks * INCH * gpm / (ppi * 1000), 6)
def metres(picks):
    return q(picks * INCH / ppi, 6)
for p in (50000, 30000, 20000, 100000):
    print(f"  {p} picks = {metres(D(p))} m, {kg(D(p))} kg")
print("  changeover: A 50,000 (13.333336); 30,000 across the change -> nobody's; B 20,000 ->", kg(D(20000)))
print("  counted_for(A) =", q(kg(D(50000)), 3), " counted_for(B) =", q(kg(D(20000)), 3))
print("  before the fix B read", q(kg(D(30000)) + kg(D(20000)), 3))
print("  buffered: taken 09:00 (first, on A), 10:05 and 10:20 (before B's 10:30 release: nobody's),")
print("  10:45 (counts from a reading on no known run: nobody's), 11:00 -> B 30,000 =", kg(D(30000)))
print("  before the fix B read 100,000 picks =", q(kg(D(100000)), 3))
print("  refusals: taken after it arrived (a moment to come); taken before the standing reading")

print("== O818/O819 photo from the office")
print("  refusals: no permission (station login, floor without add_photocheck); run not released; check not asked;")
print("  check already taken; employee not working that day; not a photo")
print("  a run on two unnamed looms: run_on refuses, the station cannot take; the office takes it -> run closes")

print("== O820 what came off a step")
for booked, counted in ((D(600), D(400)), (D(1800), D(1500)), (D(1900), D(2100)), (D(700), D(0))):
    own = counted
    print(f"  booked {booked}, counted on the step {counted}: came off {own if own else booked}")
