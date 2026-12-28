"""
w3-fix review: scenario tables for the two findings, worked by hand in plain Python (no Django).

1. O813 left half: readings a bridge held through an outage, read on the run on the loom when they arrive.
   L-17 weaves at 10 picks an inch, 104.9869 g a metre (as kept, 4 places). Every interval is 20,000 picks.
2. O822 mirror: a design's artwork is the artwork of the bag it prints, checked from both sides.
"""
from decimal import Decimal, ROUND_HALF_EVEN

INCH = Decimal("0.0254")
PPI = Decimal("10")
GPM = Decimal("104.9869")


def interval(picks):
    picks = Decimal(picks)
    metres = (picks * INCH / PPI).quantize(Decimal("0.000001"), ROUND_HALF_EVEN)
    kg = (picks * INCH * GPM / (PPI * 1000)).quantize(Decimal("0.000001"), ROUND_HALF_EVEN)
    return metres, kg


m, kg = interval(20000)
print("20,000 picks:", m, "m,", kg, "kg  (508 m x 104.9869 g = 53,333.3452 g -> 5.333335 kg)")
assert (m, kg) == (Decimal("50.800000"), Decimal("5.333335"))

# Finding 1. A names L-17, released 06:00. B left to the bank, released 07:00. Live reading 09:00 on A (the counter's
# first: it starts the count). Held readings 09:30, 09:50, 10:30, 11:00 arrive after A was closed at 10:00.
# The run at a moment is the run on the loom now only if no run that could have been on it then left the floor
# (closed, cancelled) after that moment, and the run now on it came onto the floor (released, reopened) before it.
A_RELEASED, B_RELEASED, A_CLOSED = 6 * 60, 7 * 60, 10 * 60


def running(moment):
    # Bank-only B never outranks named A; A matters while it could have been on the loom.
    if A_RELEASED <= moment and A_CLOSED > moment:
        return None, "A was closed after the counter showed this"
    if B_RELEASED > moment:
        return None, "B released after"
    return "B", ""


rows = []
before = "A"  # the 09:00 live reading, read when it arrived, before A was closed
for hh, mm in ((9, 30), (9, 50), (10, 30), (11, 0)):
    run, why = running(hh * 60 + mm)
    owner = run if run is not None and run == before else None
    rows.append((f"{hh:02}:{mm:02}", run, owner, kg if owner else None))
    before = run
for row in rows:
    print("  ", row)
assert [r[2] for r in rows] == [None, None, None, "B"]
b_kg = sum(r[3] for r in rows if r[2] == "B").quantize(Decimal("0.001"))
print("counted_for(B) =", b_kg, "; counted_for(A) = 0.000 (09:00 started the count; 09:30 and 09:50 are not known)")
assert b_kg == Decimal("5.333")
print("Before the fix: 09:50, 10:30, 11:00 to B =", (3 * kg).quantize(Decimal("0.001")), "kg")
assert (3 * kg).quantize(Decimal("0.001")) == Decimal("16.000")

# Bank run C closed after the moment while named A still weaves: C never outranked A, so 09:30 stays A's.
print("A named, bank C closed 10:00, reading 09:30 after 09:00: A's", kg, "kg -> counted_for(A) =",
      kg.quantize(Decimal("0.001")))
# A run naming another loom (L-18) closed after the moment: not L-17's business; the reading stays B's.
# A run released after the moment and closed after it was never on the loom then: no effect.
# Cancelled after the moment (cancel() keeps cancelled_at = now, after a June reading): not known.
# Reopened after the moment (reopen() keeps reopened_at = now): the run now on the loom was closed then: not known.

# Finding 2 (no figures): refusals first.
CASES = [
    ("refused", "D-ULT prints the laminated sack; names the 25 kg sack's artwork", "artwork"),
    ("refused", "a spec of the laminated sack names D-25, whose artwork is the 25 kg sack's", "print_design"),
    ("refused", "the process engineer PATCHes D-ULT's artwork to the 25 kg one over the API", "400 artwork"),
    ("allowed", "D-25, printing no bag yet, names the 25 kg artwork (asked when a spec names it)", ""),
    ("allowed", "D-ULT names its own bag's artwork; a spec names a design with no artwork", ""),
    ("read", "after the refusal D-ULT still reads its own bag's v2: not approved, tooling_ready None", ""),
]
for case in CASES:
    print("  ", case)
