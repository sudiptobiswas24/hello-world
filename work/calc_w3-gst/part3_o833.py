"""
w3-gst part 3, O833: 194H deducted on a broker's bill reaches the challan, 26Q and the deposit check.
Numbers from the review probe (calc_review_w2-sal/probe_w2sal.py test_K), worked by hand here.

REFUSALS FIRST
 R1 a June 194H challan with nothing waiting (the bill voided first): "Nothing deducted under 194H in June 2026 is
    waiting to be paid over."
 R2 the broker bill voided while a live challan pays its 194H: "Challan 0510001/00001 194H has paid BB-... TDS of
    440.00 over; void the challan first."
 R3 June closed after 7 July with the bill's 194H unpaid: "194H 440 due 07 Jul 2026".
 R4 the counterfoil says 440.00 while 940.00 waits (bill + vendor bill, all booked today): refused, naming both.
"""
from decimal import Decimal, ROUND_HALF_UP

D = lambda x: Decimal(x)
q = lambda x: x.quantize(D("0.01"), ROUND_HALF_UP)

# Broker: an invoice of 22,000 on 5 June 2026, broker's rate 100% of the goods (the probe's), billed 10 June.
commission = D("22000") * D("100") / D("100")
threshold = D("20000")              # 194H yearly threshold (section's row)
rate = D("2")                       # 2% with a PAN
assert commission > threshold        # the year passes 20,000: the whole of it is taxed ("whole" mode)
tds_broker = q(commission * rate / 100)
print("broker bill 194H:", tds_broker)               # 440.00
assert tds_broker == D("440.00")
net_to_broker = commission - tds_broker
print("broker payable credited:", net_to_broker)     # 21560.00

# A vendor's commission bill under 194H in the same month: 25,000 at 2% (whole: the vendor's year passes 20,000)
tds_vendor = q(D("25000") * rate / 100)
print("vendor bill 194H:", tds_vendor)               # 500.00
challan_june = tds_broker + tds_vendor
print("June 194H challan, both:", challan_june)      # 940.00

# TDS payable after the challan: 440 + 500 credited, 940 debited -> 0.00
print("TDS payable after the challan:", tds_broker + tds_vendor - challan_june)

# Return rows
print("Apr-Jun 26Q: 194H rows", [str(tds_broker), str(tds_vendor)], "sum", challan_june)
# Bill voided on 5 July (after the challan was voided): Apr-Jun still lists +440.00; Jul-Sep lists -440.00
# reversing 10 June.
print("Jul-Sep 26Q after a void on 5 July: -440.00 reverses 2026-06-10")

# 26Q fee ceiling for Apr-Jun 2026: what the statement deducted = 440 + 500 = 940
print("26Q s.234E ceiling Apr-Jun:", challan_june)

# Deposit day for June: 7 July 2026 (rule 30(2)); 8 July onwards June's close is held.
