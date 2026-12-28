"""
Balance confirmations (w3-acct part 2): every figure the tests assert, worked by hand.

Vendor Kosi Polymers (V-KOSI), base rupees, as at 30 Sep 2026 (no span crosses a month end by accident:
everything before the run is in September, everything after it in October).
"""
from decimal import Decimal as D

AS_AT = "2026-09-30"

# Refusals, first.
REFUSALS = [
    "R1  a run as at a day still to come (today 5 Oct, as at 6 Oct)",
    "R2  a side other than receivable or payable",
    "R3  the same party twice in one run",
    "R4  the run's as-at day or side changed once made",
    "R5  a reply recorded twice",
    "R6  'differs' without their balance; 'agreed' naming a balance other than ours",
    "R7  a reply dated before the as-at day, or on a day still to come",
    "R8  an item of theirs on a letter agreed or not answered",
    "R9  the reply withdrawn while one of its items is cleared",
    "R10 a letter emailed or answered deleted, or its run",
    "R11 an item cleared twice; an item not cleared un-cleared; a cleared item deleted",
    "R12 a letter emailed to a party with no address",
    "R13 an item cleared on a day before the reply or still to come",
    "R14 a run or a letter read or made by a role that keeps no books (Purchasing Clerk, Sales Rep)",
]

# What happened before the run (all posted).
B1 = D("118000.00")   # bill 15 Sep
B2 = D("59000.00")    # bill 22 Sep
P1 = D("50000.00")    # paid 25 Sep, applied to B1 on 25 Sep
DN1 = D("5900.00")    # debit note 28 Sep on B2, absorbed into it
P2 = D("10000.00")    # advance 29 Sep, on account

b1_open = B1 - P1
b2_open = B2 - DN1
on_account = -P2
items = [b1_open, b2_open, on_account]
ledger = B1 + B2 - P1 - DN1 - P2           # what the payable holds for Kosi at the close of 30 Sep (credit)
assert sum(items) == ledger
print("B1 open", b1_open, "B2 open", b2_open, "on account", on_account)
print("kept balance (ledger, as at 30 Sep)", ledger)        # 111100.00
assert ledger == D("111100.00")

# After the run was made (on 5 Oct):
P3 = D("68000.00")    # paid 3 Oct... dated after as-at: nothing as at 30 Sep moves
B3 = D("23600.00")    # bill dated 27 Sep, posted 6 Oct, after the letter went
# P2 applied to B2 on 4 Oct: as at 30 Sep P2 was still on account and B2 still open.
books_now = ledger + B3                       # as at 30 Sep, read on 10 Oct
print("books as at 30 Sep read on 10 Oct", books_now)       # 134700.00
assert books_now == D("134700.00")

# Their reply on 10 Oct: they say 1,34,700.00 and list their invoice KP/77 of 27 Sep, 23,600.00.
theirs = D("134700.00")
difference = theirs - ledger                  # against the KEPT balance, never books_now
print("difference (theirs - ours as told)", difference)     # 23600.00
items_theirs = [D("23600.00")]
print("unexplained", difference - sum(items_theirs))       # 0.00
assert difference == D("23600.00") and difference - sum(items_theirs) == 0
# Wrong would be: theirs - books_now = 0, saying they agree with a figure we never told them.
print("moved since the letter", books_now - ledger)        # 23600.00

# A second vendor, Ganga Sacks, agrees: one bill 28 Sep 35,400.00 open.
GANGA = D("35400.00")
print("Ganga kept", GANGA, "agreed, difference 0.00")

# Differences to clear, on 10 Oct: one row, Kosi's KP/77 23,600.00, not cleared; Ganga none.
# Cleared on 12 Oct "posted as the bill of 27 Sep": the list is empty; un-cleared it is back.

# Customer side: Acme, an invoice 1 Sep... (receivable). Invoice 1,000.00 (10 x 100) on 3 Mar in the sales
# fixture's dates is replaced here by: invoice of 1,000.00, a receipt of 400.00 applied, a receipt of 150.00 on account.
INV = D("1000.00"); R1 = D("400.00"); R2 = D("150.00")
recv = INV - R1 - R2
print("customer: invoice open", INV - R1, "on account", -R2, "balance due from them", recv)   # 600.00, -150.00, 450.00
assert recv == D("450.00")
