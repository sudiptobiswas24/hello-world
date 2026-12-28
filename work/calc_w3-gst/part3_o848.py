"""
w3-gst part 3, O848: input tax on goods given away as free samples is blocked (CGST Act s.17(5)(h)) and taken back in
GSTR-3B 4(B)(1). Figures for apps/gst/tests_samples_credit.py, on the sales sample fixture (the widget: 500 on hand
at 4.00; a second item, the sack, 100 at 12.35).

READING TAKEN (question for the tax adviser in the report): the credit "in respect of" the goods is worked as the tax
the goods' own GST taxes (the item's sales taxes; CGST 9% + SGST 9% here) would put on the cost the delivery booked
to samples (each line's allocations, as samples.py moved them). Rates read at the first review that books the
delivery and kept on its reversal (`worked`); a return is given back at the kept rates. Each head rounded once a line.

NOTHING BOOKED (the refusals of this rule)
 N1 a billed sample: output tax is charged on its invoice, nothing is blocked
 N2 an order that is no sample
 N3 a free sample's delivery not posted
 N4 an item with no GST taxes
 N5 a CreditReversal is never edited or deleted; one names exactly one document (bill or delivery)
"""
from decimal import Decimal, ROUND_HALF_UP

D = Decimal
q = lambda x: x.quantize(D("0.01"), ROUND_HALF_UP)

# 1. 200 widgets shipped free on 3 Mar 2026 at 4.00 = 800.00 to samples; review on 10 Mar -> March's 3B.
cost = D("200") * D("4")
cg = sg = q(cost * 9 / 100)
print("shipped:", cost, "-> s17_5h CGST", cg, "SGST", sg, "; blocked-credit expense", cg + sg)
assert (cost, cg) == (D("800"), D("72.00"))

# 2. 40 come back on 20 Mar at the cost they went out at (160.00); review on 25 Mar.
net = cost - D("40") * D("4")
due = q(net * 9 / 100)
print("after the return, due on", net, ":", due, "each head -> s17_5h_reclaim", cg - due, "each head")
assert (cg - due) == D("14.40")
print("March 4B1 when both are in March:", cg - (cg - due), "each head")   # 57.60
assert cg - (cg - due) == D("57.60")

# 3. March's 3B filed before the review on 25 Apr: the reclaim of 14.40 goes to April, March stays at 72.00.

# 4. The item's taxes changed to 2.5% + 2.5% after the first booking: the reclaim is still 14.40 (kept 9%), not 4.00.
print("reclaim at today's 2.5% would be", q(D("160") * D("2.5") / 100), "; kept 9% gives", cg - due)

# 5. Odd paisa: 7 sacks at 12.35 = 86.45; 9% = 7.7805 -> 7.78 each head (whole cost first, rate last).
odd = D("7") * D("12.35")
print("odd:", odd, "->", q(odd * 9 / 100))
assert q(odd * 9 / 100) == D("7.78")
