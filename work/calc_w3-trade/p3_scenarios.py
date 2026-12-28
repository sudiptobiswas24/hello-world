"""
w3-trade part 3: the wave 2 register rows of sales and purchasing. Every expected figure a test asserts is worked
here by hand, refusals first for each row. Run: python3 p3_scenarios.py (prints each table; asserts the sums).
"""
from decimal import Decimal as D, ROUND_HALF_UP


def money(x):
    return (x + 0).quantize(D("0.01"), rounding=ROUND_HALF_UP)


def show(title, rows):
    print(f"\n== {title}")
    for row in rows:
        print("  ", row)


# ---------------------------------------------------------------- O834: met within its tolerance bills what shipped
ordered, under, price = D("10000"), D("2"), D("10.00")
least = ordered * (1 - under / 100)
assert least == D("9800")
shipped = D("9850")
met_short = shipped >= least and shipped < ordered
limit = shipped if met_short else max(ordered, shipped)
show("O834", [
    "refused: invoicing 10,000 on a line met short at 9,850 (limit 9,850; 0 invoiced)",
    f"least accepted {least}; shipped {shipped}; met short {met_short}; limit {limit}; open 0",
    f"invoice {limit} x {price} = {money(limit * price)}",
    f"just short: 9,790 shipped -> open {ordered - D('9790')}, limit {ordered}",
])
assert limit == D("9850") and money(limit * price) == D("98500.00")
assert D("9790") < least and ordered - D("9790") == D("210")

# ---------------------------------------------------------------- O826: the tolerance a draft's vendor agreed
q = D("10000")
show("O826", [f"vendor A 2%: {q * D('1.02')}", f"moved to B, item's 0.50%: {q * D('1.005')}",
              "a 3% typed on the line stays 3%"])
assert q * D("1.02") == D("10200") and q * D("1.005") == D("10050")

# ---------------------------------------------------------------- O827: one truck, two orders
net, a_inv, b_inv = D("9940"), D("6000"), D("4000")
a_share = net * a_inv / (a_inv + b_inv)
b_share = net - a_share
show("O827", ["refused: cancel order 2 while B sits on a truck whose net was split counting it (A posted)",
              "refused: cancel order 2 while B shares the truck with a draft (delete B first)",
              f"A keeps {a_share}; B posts {b_share}, returned, then order 2 cancels"])
assert (a_share, b_share) == (D("5964"), D("3976"))

# ---------------------------------------------------------------- O825: the order keeps its rate
show("O825", [f"1,000 kg x EUR 2.00 x 90 = {money(1000 * D('2') * 90)}",
              f"rate corrected to 92 would read {money(1000 * D('2') * 92)}; the order kept 90"])
assert money(1000 * D("2") * 90) == D("180000.00")

# ---------------------------------------------------------------- O830: on hand, not available
on_hand, reserved, committed = D("150"), D("140"), D("140")
available = on_hand - reserved
projected = on_hand + 0 + 0 - committed
show("O830", [f"available {available}; projected {projected}; row 150 + 0 + 0 - 140 = {projected}",
              f"before: 10 + 0 + 0 - 140 = {available - committed} != {projected}"])
assert projected == D("10") and available - committed == D("-130")

# ---------------------------------------------------------------- O838: as of a past day (purchasing P1)
# P1: 1,000 ordered 5 Mar, due 10 Mar; 500 received 12 Mar, 100 returned 13 Mar, 300 billed 14 Mar.
rows = []
for day, rec, billed in ((11, 0, 0), (12, 500, 0), (14, 400, 300)):
    rows.append((f"{day} Mar", rec, billed, 1000 - rec))
show("O838 purchasing P1 (received, billed, open)", rows)
assert rows[2] == ("14 Mar", 400, 300, 600)
# sales SO-1: 1,000 ordered, delivered 400 and invoiced 400 on 3 Mar
show("O838 sales SO-1 as of 2 Mar", [("delivered", 0), ("invoiced", 0), ("due", 1000)])

# ---------------------------------------------------------------- O828: put back on consignment
qty, price = D("500"), D("80.00")
bill_net = money(qty * price)
gst = money(bill_net * D("0.18"))
show("O828", [
    "refused: put back on an order that drew from no bay; on a bay no longer that vendor's; more than is held (501)",
    f"draw 500 kg at 80.00: bill {bill_net} + GST {gst} = {bill_net + gst}",
    f"put back 200: debit note {money(200 * price)} + GST {money(money(200 * price) * D('0.18'))}; "
    "our store -200 at cost of removing (80.00 a kg: 16,000.00), the bay +200 at nothing",
    "the rest (300) put back later: 24,000.00 + 4,320.00; the receipt then holds nothing",
])
assert bill_net == D("40000.00") and gst == D("7200.00")
assert money(200 * price) == D("16000.00") and money(money(200 * price) * D("0.18")) == D("2880.00")
assert money(300 * price) == D("24000.00") and money(money(300 * price) * D("0.18")) == D("4320.00")

# ---------------------------------------------------------------- O832: freight the customer pays
show("O832", ["refused: carrying a delivery sent to pay or ex works on the transporter's bill",
              "listed and carried: paid, FOR, none named"])

# ---------------------------------------------------------------- O844: brokerage on a debit note
rate = D("2")
show("O844", [
    "per unit: a debit note ships no more goods, so accrues nothing",
    f"debit note 10,000.00 at 2%: accrues {money(D('10000') * rate / 100)}",
    f"its credit note of 4,000.00 takes back {money(D('200') * D('4000') / D('10000'))}, the rest (6,000.00) "
    f"{money(D('200')) - money(D('200') * D('4000') / D('10000'))}",
])
assert money(D("10000") * rate / 100) == D("200.00")
assert money(D("200") * D("4000") / D("10000")) == D("80.00")

# ---------------------------------------------------------------- O845: a drop-shipped sample
cost = money(D("100") * D("50.00"))
back = money(D("40") * D("50.00"))
show("O845", [f"the vendor's receipt: Dr cost of sales {cost} / Cr GRNI; the sample moves it: Dr samples {cost} / "
              "Cr cost of sales",
              f"40 kg back to the vendor: Cr cost of sales {back}; the sample's return: Dr cost of sales {back} / "
              "Cr samples", f"samples left {cost - back}"])
assert (cost, back, cost - back) == (D("5000.00"), D("2000.00"), D("3000.00"))

# ---------------------------------------------------------------- O836: a return credited by hand
show("O836", [
    "shipped 100, invoiced 100 at 10.00; 20 come back without credit",
    "refused: replacing it after INV-1 credited 20 by hand (billed 80 < shipped 80 + 20)",
    "refused: crediting the return from the invoice for 25 (only 20 came back)",
    "the invoice credited for the return by name (settles_return): reads credited, never replaced",
    "a hand credit for goods billed ahead and never sent (billed 100, shipped 90, credit 10): billed 90, "
    "return 20, replace 20 -> shipped 90 <= billed 90, allowed",
])

# ---------------------------------------------------------------- O842: quotation acceptance with two stages
total = money(D("50000") * D("12.00"))
show("O842", [f"quotation {total} >= stage 2 from 5,00,000.00: accepted by a Sales Manager, order a draft, "
              "stage 1 approved; the AR Manager approves stage 2 and the order confirms"])
assert total == D("600000.00")

# ---------------------------------------------------------------- O846: a registered broker's GST
commission = D("10000.00")
cgst = sgst = money(commission * D("0.09"))
igst = money(commission * D("0.18"))
tds = money(commission * D("0.02"))  # 194H at 2% from 1 Oct 2024 (Finance (No. 2) Act 2024)
show("O846", [
    "refused: GST on the bill of a broker with no GSTIN; a rate not 18% is the adviser's question, taken as typed",
    f"intra-state: Dr accrued {commission}, Dr input CGST {cgst}, Dr input SGST {sgst}; "
    f"Cr TDS {tds}; Cr broker {commission + cgst + sgst - tds}",
    f"inter-state: input IGST {igst}; broker {commission + igst - tds}",
    "TDS on the commission alone, GST shown apart (CBDT Circular 23/2017)",
])
assert commission + cgst + sgst - tds == D("11600.00")

# ---------------------------------------------------------------- O847: freight on a mixed-rate invoice
a, b, freight = D("100000"), D("50000"), D("3000")
principal = money(freight * D("0.18"))
share_a = money(freight * a / (a + b))
share_b = freight - share_a
apportioned = money(share_a * D("0.18")) + money(share_b * D("0.12"))
show("O847", [f"principal line's rate: {principal}", f"apportioned by value: {share_a} at 18% + {share_b} at 12% "
                                                       f"= {apportioned}"])
assert (principal, apportioned) == (D("540.00"), D("480.00"))

# ---------------------------------------------------------------- O852: two agreed prices
show("O852", ["refused: a contract with no currency and one in INR carrying one item over overlapping windows",
              "refused: no currency beside EUR (both offered to a EUR order)",
              "allowed: EUR beside INR (never both offered to one order)"])

# ---------------------------------------------------------------- O851: where returned goods wait
show("O851", ["refused into: in transit, out for repair, a vendor's consignment bay, a customer's held bay",
              "accepted: the company's quarantine bay"])
print("\nall sums check")
