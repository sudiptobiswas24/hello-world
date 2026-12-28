"""
O874: the figures each race test asserts, locked and with the lock taken away. Plain Python, no Django.
Each race is run with the first deterministically ahead (stale_behind_a_lock or asked_before_the_first_commits):
locked, the second reads after the first commits; unlocked, it reads before and writes on what it read.
"""
from decimal import Decimal as D, ROUND_HALF_UP

SIX = D("0.000001")
INCH = D("0.0254")
GPM = D("104.9869")      # F-60 as kept: g a metre (tests_counters)
PPI = D("10")


def kg(picks):
    return (picks * INCH * GPM / (PPI * 1000)).quantize(SIX, ROUND_HALF_UP)


def metres(picks):
    return (picks * INCH / PPI).quantize(SIX, ROUND_HALF_UP)


print("REFUSALS FIRST")
print("  M1 second reading, locked: never refused here (1,080,000 after 1,050,000 counts on)")
print("  M2 reading after the reset, unlocked: 30,000 after a reset buried under 1,050,000 is refused 'went backwards'")
print("  M3 re-engraving on 1 Jun behind one on 2 Jun, locked: refused 'was last re-engraved on 2026-06-02'")
print("  M4 second target same slot and day, locked: refused 'already stands'")
print("  M5 photo behind a close, locked: refused 'is closed; a photo check is taken while the run is released'")
print("  M6 photo behind a cancel, locked: refused 'is cancelled; ...'")
print("  M7 take_up behind a decline, locked: refused 'is declined; only an open request is taken up'")
print("  M9 photo void behind a close, locked: refused 'is closed; reopen it before voiding a photo it was closed on'")
print("  M8 second proposal from one run, locked: refused 'already has a change order open'; unlocked: the database's"
      " one_bom_per_item_and_version")
print("  P1 second night, locked: raises nothing")
print("  S1 second make_order, locked: refused 'has made'")
print("  S2 second pay_emd, locked: refused 'has been paid already'")
print("  S3 second broker bill, locked: refused 'is owed nothing in commission'")
print("  S4 reject behind an approval, locked: refused 'is approved by the customer: only a version sent'")
print()

start, a, b = D("1000000"), D("1050000"), D("1080000")
locked = [(a - start), (b - a)]
unlocked = [(a - start), (b - start)]
print("M1 two readings of L-17 at once, from 1,000,000: 1,050,000 first, then 1,080,000")
print("  locked   moved", [str(x) for x in locked], "sum", sum(locked), "kg", [str(kg(x)) for x in locked],
      "sum kg", sum(kg(x) for x in locked))
print("  unlocked moved", [str(x) for x in unlocked], "sum", sum(unlocked), "kg", [str(kg(x)) for x in unlocked],
      "sum kg", sum(kg(x) for x in unlocked))
assert sum(locked) == b - start == D("80000")
print()
print("M2 a reading of 1,050,000 and a reset to 0 at once (reading first); then the new counter reads 30,000")
print("  locked: the reset counts from 1,050,000 and stands last; 30,000 moves", 30000, "picks,", kg(D(30000)), "kg,",
      metres(D(30000)), "m")
print("  unlocked: the reset's read_at is before the reading's, so 1,050,000 stands last; 30,000 is refused")
print()
print("P1 one rule: minimum 20, target 100, 15 on the shelf -> short", D(100) - D(15))
print("  locked: 1 requisition of 85; unlocked: 2 requisitions, 170 asked for 85 short")
print()
emd = D("50000")
print("S2 EMD", emd, "paid twice at once: locked deposits", emd, "bank", -emd, "; unlocked deposits", 2 * emd,
      "bank", -2 * emd)
commission = (D("600000") * D("2") / 100).quantize(D("0.01"))
print("S3 broker accrued 2% of 600,000 =", commission, ": locked one bill", commission, "payable", -commission,
      "accrued 0.00; unlocked two bills, payable", -2 * commission, "accrued", commission)
print("S1 make_order twice: locked 1 order, unlocked 2 orders of 20,000 at 9.85 =",
      (D("20000") * D("9.85")).quantize(D("0.01")), "each")
print("M9 both checks taken (First metre, Selvedge), the close then a void of First metre: locked, 2 standing, owed []; "
      "unlocked, 1 standing and the closed run owes ['First metre against the standard']")
