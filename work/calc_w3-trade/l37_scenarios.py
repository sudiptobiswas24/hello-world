"""
L37 export incentives and duty-free imports: every expected figure the tests read, worked here in plain Python.
Run: python3 l37_scenarios.py

Rates below are TEST figures, not the law: the RoDTEP rate for a tariff line is in Appendix 4R, the drawback
rate in the All Industry Rate schedule; the accountant enters each as dated data with its source.

Refusals first (each is a test), then the happy paths.

REFUSALS
 Incentive (booked on a shipping bill):
  R1  the shipping bill has no FOB or customs rate typed            -> "Type the FOB value and the customs rate"
  R2  no rate for the scheme and tariff on the shipping bill's date -> "No RoDTEP rate for 63053300 on 14 Sep 2026"
  R3  the rate in force is nil (scheme ended for the line)          -> "nothing to book"
  R4  drawback on a shipping bill filed under Advance Authorisation -> refused (AIR schedule's general notes)
  R5  the same scheme and tariff twice on one shipping bill         -> refused while the first stands
  R6  FOB across a scheme's lines beyond the bill's FOB in rupees   -> refused
  R7  quantity missing where the rate is capped per unit            -> refused
  R8  booked before the shipping bill's date, or on a day not come  -> refused
  R9  accounts not named in the sales settings                      -> refused in words
  R10 void while a scrip credit or a receipt stands                 -> refused; edit or delete of a booked row refused
  R11 a shipping bill changed (FOB, rate, filed under) while an incentive or licence export stands -> refused
  R12 the shipping bill marked "under Advance Authorisation" while a drawback stands -> refused
 Scrip:
  S1  a drawback incentive on a scrip (drawback is paid into the bank) -> refused
  S2  more on a scrip line than the incentive has outstanding        -> refused
  S3  a void incentive on a scrip                                    -> refused
  S4  credit an empty scrip; credit dated before a shipping bill     -> refused
  S5  expires_on before the scrip date                               -> refused
  S6  sell or spend more than the scrip's balance; after it expired; before it was credited -> refused
  S7  lapse before it expired; lapse with nothing left               -> refused
  S8  void a scrip while a use stands                                -> refused
 Drawback received / written off:
  D1  more than outstanding; into an account that holds no money; a RoDTEP incentive paid in cash -> refused
  D2  write off nothing outstanding                                  -> refused
 Scrip paying a duty bill (purchasing):
  P1  a bill that is not a bill of entry's duty bill                 -> refused
  P2  more than the bill owes, or more than its basic customs duty less scrip already on it -> refused
  P3  a scrip not credited, expired on the day, or short             -> refused
  P4  a BE voided while scrip pays its duty bill                     -> refused ("reverse the scrip's use first")
 Licences:
  L1  number not 10 digits; port code not six; kind changed once something is recorded under it -> refused
  L2  a BE under a licence that is closed, dated before it was issued, after its imports end -> refused
  L3  an Advance Authorisation's imports past its CIF value or quantity allowed (at posting)  -> refused
  L4  an export on a shipping bill not filed under the licence's kind                         -> refused
  L5  an export dated before the application (or issue), after the obligation ends          -> refused
  L6  an export's FOB across licences beyond the shipping bill's FOB in rupees              -> refused
  L7  an Advance Authorisation export without its quantity                                   -> refused
  L8  redeem while the obligation is short (value or quantity)                               -> refused
  L9  delete a licence anything is recorded under                                            -> refused
  L10 an export recorded or removed, or a BE voided, under a closed licence                  -> refused
"""

from decimal import ROUND_HALF_UP, Decimal as D
import calendar
import datetime


def money(x):
    return x.quantize(D("0.01"), rounding=ROUND_HALF_UP) + 0


def rupee(x):
    return x.quantize(D("1"), rounding=ROUND_HALF_UP) + 0


def add_months(day, months):
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


def incentive(fob_inr, rate, cap=None, quantity=None):
    by_rate = fob_inr * rate / 100
    if cap is not None:
        by_cap = quantity * cap
        return rupee(min(by_rate, by_cap)), by_rate, by_cap
    return rupee(by_rate), by_rate, None


print("== A. Incentives booked on the shipping bill ==")
# Export 1 (sales tests' fixture): 1,000 kg at USD 1.37 = USD 1,370.00 FOB, shipping bill 14 Sep 2026,
# customs export rate 82.90 (CBIC's, typed from the bill: not the 83.00 the invoice booked).
fob_usd = D("1370.00")
customs_rate = D("82.90")
fob_inr = money(fob_usd * customs_rate)
print("A0 FOB in rupees:", fob_inr)                                   # 113573.00
rodtep, by_rate, _ = incentive(fob_inr, D("1.40"), D("2.50"), D("1000"))
print("A1 RoDTEP 1.40% capped 2.50/kg on 1,000 kg:", by_rate, "->", rodtep)  # 1590.0220 -> 1590
drawback, by_rate, by_cap = incentive(fob_inr, D("1.50"), D("1.40"), D("1000"))
print("A2 drawback 1.50% capped 1.40/kg:", by_rate, "cap", by_cap, "->", drawback)  # 1703.595, 1400 -> 1400
# A rate change dated 1 Oct 2026 (2.00%) does not touch a bill of 14 Sep: the September rate is read.
print("A3 rate on 14 Sep stays 1.40%; a bill of 2 Oct reads 2.00%")
# Half a rupee: FOB 1,25,025.00 at 1.00% = 1,250.25 -> 1,250; at 0.02% = 25.005 -> 25. ROUND_HALF_UP 0.5:
print("A4 half a rupee up:", rupee(D("2050.50")), rupee(D("2050.49")))     # 2051, 2050
# Uncapped (no cap): 113573.00 * 0.90% = 1022.157 -> 1022
print("A5 uncapped 0.90%:", incentive(fob_inr, D("0.90"))[0])           # 1022
# Two tariff lines on one bill, FOB split 80,000.00 + 33,573.00 (sum = 113573.00); a third of 0.01 refused.
print("A6 split lines:", incentive(D("80000.00"), D("1.40"))[0], incentive(D("33573.00"), D("1.40"))[0])  # 1120, 470
# Entry: Dr RoDTEP receivable 1590 / Cr export incentive income 1590; Dr drawback receivable 1400 / Cr income 1400.
print("A7 income after both:", rodtep + drawback)                       # 2990
# Void the drawback on 20 Sep: income back to 1590; the receivable to nil.

print("== B. RoDTEP cleared by the e-scrip; the scrip sold, used, lapsed ==")
# Export 2: 2,000 kg at USD 1.37 = USD 2,740.00, bill 16 Sep, rate 82.90 -> 2,27,146.00; RoDTEP 1.40%, cap 2.50.
fob2 = money(D("2740.00") * customs_rate)
rodtep2, by_rate2, by_cap2 = incentive(fob2, D("1.40"), D("2.50"), D("2000"))
print("B0 export 2 FOB in rupees and RoDTEP:", fob2, by_rate2, by_cap2, "->", rodtep2)  # 227146.00 3180.044 5000 -> 3180
# Scrip 1 dated 20 Sep 2026, expires typed 31 Oct 2026 (a test date; ICEGATE prints the real one):
# credits export 1 in full (1,590) and export 2 short (3,100 of 3,180).
face = D("1590") + D("3100")
print("B1 scrip face:", face)                                           # 4690
print("B2 outstanding: export 1", D("1590") - D("1590"), "export 2", rodtep2 - D("3100"))  # 0, 80
# Export 2's 80 short written off on 25 Sep: Dr incentive income 80 / Cr RoDTEP receivable 80.
print("B3 income after the write-off:", D("1590") + rodtep2 - D("80"))  # 4690
# Sold 2,000.00 of face on 22 Sep at 98.00% -> 1,960.00 into the bank, 40.00 to loss on scrips.
sold_face = D("2000.00")
price = money(sold_face * D("98.00") / 100)
print("B4 sale: price", price, "loss", sold_face - price, "balance", face - sold_face)  # 1960.00 40.00 2690.00
# The sale reversed on 23 Sep: balance back to 4,690.00; sold again 2,000.00 at 1,970.00 -> loss 30.00.
print("B5 again: loss", sold_face - D("1970.00"), "balance", face - sold_face)  # 30.00 2690.00
# Paying duty (purchasing): 2,000.00 of the scrip on BE duty bill -> balance 690.00.
print("B6 after paying 2,000.00 duty:", face - sold_face - D("2000.00"))  # 690.00
# Lapse on 1 Nov 2026 (after 31 Oct): 690.00 to loss on scrips; balance 0.
print("B7 lapsed:", D("690.00"))
# A scrip sold at a premium (price 2,010.00 for 2,000.00 face): gain 10.00 credited to the same account.
print("B8 premium:", D("2010.00") - sold_face)                          # 10.00

print("== C. Drawback received ==")
# 1,400 booked; 1,350.00 credited to the bank 30 Sep; 50.00 written off 1 Oct; the receipt reversed:
print("C1 outstanding after receipt:", D("1400") - D("1350.00"))        # 50.00
print("C2 after write-off: 0; reversing the receipt leaves", D("1350.00"))  # 1350.00

print("== D. Bill of entry under a licence (L21's import, calc_fix_imports A) ==")
# Assessable 43,78,456.25: lines 24,08,150.94 and 19,70,305.31 at BCD 7.5%, SWS 10%, IGST 18%.
lines = [D("2408150.94"), D("1970305.31")]
full = []
for av in lines:
    bcd = rupee(av * D("7.5") / 100)
    sws = rupee(bcd * D("10") / 100)
    igst = rupee((av + bcd + sws) * D("18") / 100)
    full.append((av, bcd, sws, igst))
    print("D0 line at the tariff:", av, bcd, sws, igst)
# 2408150.94: 180611 18061 469228; 1970305.31: 147773 14777 383914
tbcd = sum(r[1] for r in full); tsws = sum(r[2] for r in full); tigst = sum(r[3] for r in full)
print("D1 foregone under an AA exempting IGST: BCD", tbcd, "SWS", tsws, "IGST", tigst, "total", tbcd + tsws + tigst)
# 328384 32838 853142 total 1214364; nothing assessed, no duty bill, nothing landed.
paid_igst = [rupee(av * D("18") / 100) for av in lines]
print("D2 IGST paid where the licence does not exempt it:", paid_igst, sum(paid_igst))  # 433467 354655 = 788122
fore_igst = [full[i][3] - paid_igst[i] for i in range(2)]
print("D3 IGST foregone then:", fore_igst, sum(fore_igst))             # 35761 29259 = 65020
print("D4 foregone total then:", tbcd + tsws + sum(fore_igst))         # 426242
# The duty bill then carries IGST 7,88,122 alone (input credit), no duty to land.
# The ordinary BE (no licence) as L21: duty bill = 3,61,222 duty + 8,53,142 IGST = 12,14,364.
print("D5 ordinary duty bill:", tbcd + tsws + tigst)                   # 1214364
# Scrip pays basic customs duty only: at most BCD 3,28,384 less scrip already on the bill.
# 2,000.00 paid by scrip -> the bill owes 12,12,364.00.
print("D6 duty bill owed after 2,000.00 of scrip:", tbcd + tsws + tigst - D("2000.00"))  # 1212364.00

print("== E. Advance Authorisation ==")
issued = datetime.date(2026, 9, 1)
print("E0 obligation ends (18 months from issue):", add_months(issued, 18))   # 2028-03-01
# EO 50,000 kg and FOB 75,00,000.00; imports allowed 52,000 kg CIF 60,00,000.00.
# Imports: the BE above, 43,000 kg CIF 43,78,456.25.
print("E1 imports left: kg", D("52000") - D("43000"), "CIF", D("6000000.00") - D("4378456.25"))  # 9000 1621543.75
# A second import of 10,000 kg: 53,000 > 52,000 -> refused (L3).
# Exports: shipping bill 1 (1,000 kg, 1,13,573.00) and 2 (2,000 kg, 2,27,146.00).
done_value = fob_inr + fob2
print("E2 discharged:", done_value, "kg 3000; left", D("7500000.00") - done_value, "kg", D("50000") - D("3000"))
# 340719.00; left 7159281.00 kg 47000
print("E3 value addition so far (FOB - CIF) / CIF:", money((done_value - D("4378456.25")) / D("4378456.25") * 100))
# -92.22
# Near its end: as on 15 Jan 2028, within 90 days -> 46 days left, listed. As on 1 Dec 2027 (91 days) not listed.
print("E4 days left on 15 Jan 2028:", (add_months(issued, 18) - datetime.date(2028, 1, 15)).days)  # 46
print("E5 days left on 1 Dec 2027:", (add_months(issued, 18) - datetime.date(2027, 12, 1)).days)   # 91
# A small AA: EO 3,000 kg and 3,00,000.00 FOB; exports 1 and 2: 3,000 kg, 3,40,719.00 -> met; redeemed.
print("E6 small AA met:", done_value >= D("300000.00"))

print("== F. EPCG ==")
# Duty saved authorised 5,00,000.00 -> obligation 30,00,000.00 until a capital good is imported.
print("F0 before imports:", D("500000.00") * 6)                        # 3000000.00
# The BE under EPCG (everything exempt): duty saved 12,14,364 -> obligation 72,86,184.00; first block (four
# years, half) 36,43,092.00 by 1 Sep 2030; the whole by 1 Sep 2032.
saved = tbcd + tsws + tigst
print("F1 obligation:", saved * 6, "first block", money(saved * 6 * D("50") / 100))  # 7286184 3643092.00
print("F2 first block ends:", add_months(issued, 48), "ends:", add_months(issued, 72))  # 2030-09-01 2032-09-01
# Export 1 discharges 1,13,573.00: first block short 35,29,519.00; as on 1 Jul 2030 within 90 days of the block's
# end (62 days) -> listed for the block.
print("F3 first block short:", money(saved * 6 * D("50") / 100) - fob_inr)  # 3529519.00
print("F4 days to the block's end on 1 Jul 2030:", (add_months(issued, 48) - datetime.date(2030, 7, 1)).days)  # 62

print("== G. Figures added while writing the tests ==")
# A3 worked: an export invoiced 2 Oct 2026, its bill dated 2 Oct, FOB USD 1,370.00 at 82.90 = 1,13,573.00 reads the
# October row, 2.00% capped 2.50 a kg: 2,271.46 by rate, 2,500.00 by cap -> 2,271.
print("G1 October rate:", incentive(fob_inr, D("2.00"), D("2.50"), D("1000"))[0])          # 2271
# A4 worked: a 1.000% uncapped line on 54072000 claimed on 1,05,050.00 of the bill -> 1,050.50 -> 1,051;
# the RoDTEP line on 63053300 then has 8,523.00 left: 1.40% = 119.322 -> 119 (cap 2.50 x 1,000 kg not reached).
print("G2 half up:", incentive(D("105050.00"), D("1.000"))[0], "rest", fob_inr - D("105050.00"),
      incentive(fob_inr - D("105050.00"), D("1.40"), D("2.50"), D("1000"))[0])                 # 1051 8523.00 119
# F0 listed: an EPCG licence issued 1 Sep 2026 on duty saved 5,00,000.00 authorised, no imports yet: obligation
# 30,00,000.00, first block (by 1 Sep 2030) 15,00,000.00; export 1 filed under EPCG discharges 1,13,573.00 -> first
# block short 13,86,427.00, value left 28,86,427.00. As on 1 Jul 2030 (62 days to the block's end): listed for the
# first block; as on 2 Jun 2030 (91 days): not listed.
print("G3 EPCG first block short:", D("1500000.00") - fob_inr, "left", D("3000000.00") - fob_inr)  # 1386427.00 2886427.00
print("G4 days to the block's end on 2 Jun 2030:", (add_months(issued, 48) - datetime.date(2030, 6, 2)).days)  # 91
# E6 worked: a small Advance Authorisation, EO 3,000 kg and 3,00,000.00 FOB; exports 1 and 2 (filed under it)
# 1,000 + 2,000 kg and 1,13,573.00 + 2,27,146.00 = 3,40,719.00: met; before export 2, short 1,86,427.00 and 2,000 kg.
print("G5 small AA short after export 1:", D("300000.00") - fob_inr, "and kg", D("3000") - D("1000"))  # 186427.00 2000
# G6 the scrip paying duty, purchasing side: RoDTEP on export 2 alone (2,000 kg: 3,180) credited on a scrip of 20 Sep
# 2026; 2,000.00 of it pays basic customs duty on the ordinary BE's duty bill of 12,14,364.00 on 6 Oct 2026.
print("G6 duty bill after scrip:", D("1214364.00") - D("2000.00"), "scrip left", D("3180.00") - D("2000.00"))  # 1212364.00 1180.00
# G7 the BE under an AA not exempting IGST assesses no basic duty: its duty bill (IGST 7,88,122.00) takes no scrip.
print("G7 IGST-only duty bill:", D("433467") + D("354655"), "BCD on it", D("0"))  # 788122 0
# G8 the demo (apps/web/demo_w3trade.py): SB 4471203 for USD 17,100.00 (90,000 sacks at 0.19) at 83.45; SB 4519877 for
# USD 1,140.00 (6,000 at 0.19) at 84.12, filed under the demo AA. RoDTEP 1.40% and drawback 1.20%, uncapped.
fob1, fob2 = (D("17100.00") * D("83.45")).quantize(D("0.01")), (D("1140.00") * D("84.12")).quantize(D("0.01"))
r1, r2, dbk = incentive(fob1, D("1.40"))[0], incentive(fob2, D("1.40"))[0], incentive(fob1, D("1.20"))[0]
half = (D(r1) / 2).quantize(D("0.01"))
print("G8 demo FOB", fob1, fob2, "RoDTEP", r1, r2, "drawback", dbk, "scrip half", half,
      "price", (half * D("0.98")).quantize(D("0.01")), "left", D(r1) - half,
      "AA left", D("1500000.00") - fob2, D("100000") - D("6000"))

print("== H. Browser: duty paid by scrip on the bill of entry screen, an incentive voided on screen (part 2) ==")
# The browser fixture keeps its books in dollars (SalesTestCase); the import is in EUR. 1,000 each at EUR 4.00 bought
# from an EU supplier (PO 20 Sep, received and billed 1 Oct 2026); BE 6 Oct 2026, customs rate 1.30, freight EUR
# 200.00 and insurance EUR 40.00 actual, BCD 7.5%, SWS 10%, IGST 18%.
fob_eur = D("1000") * D("4.00")
av = money((fob_eur + D("200.00") + D("40.00")) * D("1.30"))
bcd = rupee(av * D("7.5") / 100)
sws = rupee(bcd * D("10") / 100)
igst = rupee((av + bcd + sws) * D("18") / 100)
duty_bill = bcd + sws + igst
print("H0 assessable, BCD, SWS, IGST, duty bill:", av, bcd, sws, igst, duty_bill)  # 5512.00 413 41 1074 1528
# The scrip credits the RoDTEP of 1,590 (A1 at 1.40% uncapped: 113573.00 * 1.40% = 1590.022 -> 1590).
# Refusal first: 414.00 is more than the BCD 413 not yet paid by scrip.
print("H1 refused above", bcd, "; paid", bcd, "-> bill owes", duty_bill - bcd, "scrip left", D("1590") - bcd)
# 413 1115 1177
print("H2 reversed: bill owes", duty_bill, "scrip", D("1590.00"))
# Incentive voided on screen (browser test 1): booked RoDTEP 1,590 and drawback 1,400 (income 2,990); 50.00 of the
# drawback written off (income 2,940); RoDTEP voided on 20 Sep: income 1,350.00, RoDTEP receivable 0; booked again:
# 1,590 and income 2,940.00.
print("H3 income after void:", D("2990") - D("50") - D("1590"), "after booking again:", D("2990") - D("50"))  # 1350 2940
