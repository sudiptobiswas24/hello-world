"""
L20 export papers: every case and its expected figure, worked apart from the code.

Run: python3 l20_scenarios.py   (plain Python, no Django)

Fixture: base INR; USD 83.00 from 1 Jan 2026 (GstReturnTestCase), 84.10 from 15 Oct 2026, 82.50 from 20 Nov 2026.
Invoice INV on 10 Sep 2026 to a Dubai buyer: 1,000 kg of sacks at USD 1.37, IGST 18% (export ON payment of IGST).
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal as D

P = D("0.01")


def money(x):
    return (x.quantize(P, rounding=ROUND_HALF_UP)) + 0


def add_months(day, months):
    import calendar

    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


print("== REFUSALS (asked before anything is recorded) ==")
refusals = [
    ("SB on a draft invoice", "refused: post it first"),
    ("SB on a domestic invoice (Maharashtra buyer)", "refused: not an export of goods"),
    ("SB on a credit note", "refused: the invoice's shipping bill, not a note's"),
    ("SB port code 'INNSA' (5 chars)", "refused: six characters"),
    ("SB number '12A4567'", "refused: digits"),
    ("SB dated 9 Sep 2026, invoice 10 Sep 2026", "refused: before the invoice"),
    ("SB dated tomorrow", "refused: that day has not come"),
    ("second SB for the same invoice", "refused: one shipping bill an invoice (OneToOne)"),
    ("same port and number, another date", "refused: entered already with date X"),
    ("same port, number and date on a second invoice", "ALLOWED: one SB covers both invoices"),
    ("edit or delete an SB once GSTR-1 of the invoice's month is recorded filed", "refused: amend in table 9A"),
    ("edit or delete an SB on a standing (draft or lodged) refund claim", "refused: take it off the claim first"),
    ("eBRC on a receipt applied to a domestic invoice", "refused: not an export invoice"),
    ("eBRC dated before the money was applied", "refused"),
    ("eBRC number used twice", "refused (unique)"),
    ("eBRC on an allocation of a voided (returned) receipt", "refused"),
    ("realisation applying more than the buyer owes (USD 1,370.01)", "refused by the allocation's own check"),
    ("refund claim line for an SB whose invoice bore no IGST (LUT)", "refused: nothing to claim back"),
    ("refund claim line for an SB whose invoice's IGST is still on the buyer (no refund account at posting)",
     "refused: move it first"),
    ("refund claim line for an SB already on another standing claim", "refused"),
    ("lodge an empty claim", "refused"),
    ("refund received on a draft claim", "refused: lodge it first"),
    ("refund received above what is left to receive on the line", "refused"),
    ("refund received dated before the claim was lodged", "refused (correction_date)"),
    ("void a claim with refund received standing", "refused: reverse the receipts first"),
    ("realisation period row with months 0", "refused"),
    ("posting an export with IGST when no refund account is named", "posts as before; listed 'IGST on the buyer'"),
]
for case, answer in refusals:
    print(f"  {case}: {answer}")

print("\n== A1 the export ON payment of IGST posts; its IGST moves off the buyer ==")
rate = D("83")
net = money(D("1000") * D("1.37"))
igst = money(net * D("18") / 100)
total = net + igst
print(f"  net USD {net}, IGST USD {igst}, total USD {total}")
revenue_base = money(net * rate)
igst_base = money(igst * rate)
ar_booked = revenue_base + igst_base
print(f"  invoice entry: Dr AR {ar_booked} / Cr revenue {revenue_base} / Cr output IGST {igst_base}")
print(f"  claim entry:   Dr IGST refund receivable {igst_base} / Cr AR {igst_base}   (USD {igst})")
print(f"  buyer owes USD {total - igst}; AR carries {ar_booked - igst_base}")
assert (net, igst, total) == (D("1370.00"), D("246.60"), D("1616.60"))
assert (revenue_base, igst_base, ar_booked) == (D("113710.00"), D("20467.80"), D("134177.80"))
due = total - igst
assert due == D("1370.00")

print("\n== A2 no refund account named at posting: posts as before; mended later ==")
print(f"  buyer owes USD {total} until moved; claim_back(on_date=2026-10-01) books Dr refund / Cr AR {igst_base}")

print("\n== A3 full credit note gives the IGST back to the buyer's account first ==")
print(f"  note entry: Dr revenue {revenue_base} Dr output IGST {igst_base} / Cr AR {ar_booked}")
print(f"  give-back:  Dr AR {igst_base} / Cr IGST refund receivable {igst_base}")
claimed_net = igst - igst
settled = claimed_net
offset = min(total, max(total - settled, D("0")))
print(f"  invoice due {total - settled - offset}; note refund due {total - min(total, total - settled)}")
assert total - settled - offset == 0

print("\n== A4 half the goods credited (500 kg) on the unpaid invoice ==")
note_net = money(D("500") * D("1.37"))
note_igst = money(note_net * D("18") / 100)
note_total = note_net + note_igst
note_igst_base = money(note_igst * rate)
claimed_net = igst - note_igst
settled = claimed_net
offset = min(note_total, max(total - settled, D("0")))
due4 = total - settled - offset
print(f"  note USD {note_net} + {note_igst} = {note_total}; give-back USD {note_igst} / INR {note_igst_base}")
print(f"  IGST still claimed USD {claimed_net} / INR {igst_base - note_igst_base}; buyer owes USD {due4}")
assert (note_total, note_igst_base, due4) == (D("808.30"), D("10233.90"), D("685.00"))

print("\n== A4b paid in full (USD 1,370) then half credited: USD 685 owed back to the buyer ==")
paid = D("1370")
settled = paid + (igst - note_igst)
offset = min(note_total, max(total - settled, D("0")))
due = total - settled - offset
absorbed = max(total - settled, D("0"))
refund = note_total - absorbed
print(f"  invoice due {due}; note absorbed {absorbed}; refund owed {refund}")
assert (due, absorbed, refund) == (D("0.00"), D("123.30"), D("685.00"))

print("\n== A5 realised in one receipt: USD 1,370 at 84.10 on 15 Oct 2026, eBRC ==")
received_base = money(D("1370") * D("84.10"))
document_base = ar_booked - igst_base
fx = received_base - document_base
print(f"  bank {received_base}; cleared off AR {document_base}; exchange gain {fx}")
assert (received_base, document_base, fx) == (D("115217.00"), D("113710.00"), D("1507.00"))

print("\n== A6 realised in two: USD 1,000 at 84.10 (15 Oct), USD 370 at 82.50 (20 Nov) ==")
first_base = money(D("1000") * D("84.10"))
after = total - (total - igst - D("1000"))  # settled after the first part: IGST claimed + 1000
part_one = money(ar_booked * after / total) - igst_base
fx1 = first_base - part_one
second_base = money(D("370") * D("82.50"))
part_two = ar_booked - igst_base - part_one
fx2 = second_base - part_two
print(f"  first: bank {first_base}, cleared {part_one}, gain {fx1}")
print(f"  second: bank {second_base}, cleared {part_two}, loss {-fx2}")
assert (part_one, fx1) == (D("83000.00"), D("1100.00"))
assert (second_base, part_two, fx2) == (D("30525.00"), D("30710.00"), D("-185.00"))

print("\n== A7 the FEMA period: nine months from shipment (FEMA 23(R)/2015-RB reg. 9(1)) ==")
for shipped, why in ((date(2026, 9, 14), "SB date"), (date(2026, 9, 10), "no SB: the invoice date"),
                     (date(2026, 5, 31), "a 31st"), (date(2026, 3, 31), "a 31st, into a 30-day month")):
    print(f"  shipped {shipped} ({why}) -> realise by {add_months(shipped, 9)}")
assert add_months(date(2026, 9, 14), 9) == date(2027, 6, 14)
assert add_months(date(2026, 5, 31), 9) == date(2027, 2, 28)
assert add_months(date(2026, 3, 31), 9) == date(2026, 12, 31)
print("  overdue list on 2027-06-14 (due that day): not overdue; on 2027-06-15: overdue 1 day,")
print("  outstanding USD 370.00 after A6's first receipt only")

print("\n== A9 a realisation withdrawn that applied the money: the allocation goes, its gain reversed ==")
print(f"  reversal of the exchange entry: Dr exchange gain {fx} / Cr AR {fx}; buyer owes USD 1370.00 again")

print("\n== C1-C5 the IGST refund claim (Rule 96: the shipping bill is the claim) ==")
print(f"  C1 claim line for INV's SB: IGST {igst_base} (net of notes: A4 would be {igst_base - note_igst_base})")
print(f"  C3 refund received 5 Nov 2026 into the bank: Dr Bank {igst_base} / Cr IGST refund receivable {igst_base}")
print("     refund receivable after: 0.00")
part_received = D("20000.00")
print(f"  C3b short refund {part_received}: left to receive {igst_base - part_received}; a second receipt of "
      f"{igst_base - part_received + P} refused")
assert igst_base - part_received == D("467.80")
print(f"  C4 the receipt reversed: Dr refund receivable {igst_base} / Cr Bank {igst_base}; line received 0.00")
print("  C5 void with nothing received: lines freed, the SB can go on another claim")

print("\n== GSTR-1 table 6A, the export row (WPAY) ==")
sb_value = money(total * rate)
print(f"  inum INV, idt 10-09-2026, val {sb_value}, sbpcode INNSA1, sbnum 1234567, sbdt 14-09-2026")
print(f"  item: txval {revenue_base}, rt 18, iamt {igst_base}, csamt 0")
assert sb_value == D("134177.80")
print("  an export with no SB: the row goes without the three, and a warning names the invoice")

print("\n== Packing list and certificate of origin (from the invoice's deliveries) ==")
bales = [("BL-0001", 500, D("26.500"), D("25.000")), ("BL-0002", 500, D("26.400"), D("25.000"))]
print(f"  2 bales, 1,000 bags, gross {sum(b[2] for b in bales)} kg, net {sum(b[3] for b in bales)} kg")
assert sum(b[2] for b in bales) == D("52.900")
print("  certificate of origin: country of origin India; destination United Arab Emirates; 2 bales;")
print("  HS 63053300; gross 52.900 kg; invoice INV of 10 Sep 2026; port of loading INNSA1")

print("\n== B the browser test's export: EUR, the books in USD (the sales fixture's base) ==")
eur_in, eur_out = D("1.20"), D("1.25")  # EUR 1.20 from 1 Jan 2026, 1.25 from 1 Oct 2026
b_net = money(D("1000") * D("1.37"))
b_igst = money(b_net * D("0.18"))
b_revenue, b_igst_base = money(b_net * eur_in), money(b_igst * eur_in)
b_bank = money(b_net * eur_out)
b_gain = b_bank - b_revenue
print(f"  invoice 10 Sep 2026: EUR {b_net} + IGST {b_igst} = {b_net + b_igst}; revenue USD {b_revenue}, "
      f"IGST USD {b_igst_base}, AR {b_revenue + b_igst_base}; the claim moves {b_igst_base} to the refund")
print(f"  shipping bill 1234567 of 14 Sep 2026 at INNSA1: realise by 14 Jun 2027")
print(f"  realised EUR {b_net} on 15 Oct 2026 at {eur_out}: bank {b_bank}, cleared {b_revenue}, gain {b_gain}")
print(f"  withdrawn: the gain reversed, EUR {b_net} owed again")
print(f"  refund claim line {b_igst_base}; refund received {b_igst_base}: to come 0.00; reversed: {b_igst_base}")
print(f"  as on 15 Jun 2027 past the FEMA period: owed EUR {b_net}, 1 day over")
assert (b_net, b_igst, b_revenue, b_igst_base, b_bank, b_gain) == (
    D("1370.00"), D("246.60"), D("1644.00"), D("295.92"), D("1712.50"), D("68.50"))

print("\n== P the packing list read from a bale (the bale fixture of apps/manufacturing/tests_bales.py) ==")
bags = 500 + 500
net = (D(bags) * D("110") / D("1000")).quantize(D("0.001"))
print(f"  two bundles of 500 at a 110 g target pressed into one bale: {bags} bags, net {net} kg, "
      f"floor scale 111.400 kg")
assert net == D("110.000")
