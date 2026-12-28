"""
Review fixes for w3-trade (A to D), worked by hand. Refusals first, then what passes.
Run: python3 review_scenarios.py
"""
from decimal import Decimal as D, ROUND_HALF_UP


def money(x):
    return D(x).quantize(D("0.01"), rounding=ROUND_HALF_UP)


print("A. Re-assessment of a bill of entry under an Advance Authorisation")
cap_cif, cap_kg = D("6000000.00"), D("52000")
old_cif = money(D("2408150.94") + D("1970305.31"))
kg = D("43000")
usd_cif = old_cif / D("84.10")  # fob + freight + insurance in USD, rate-free
print("  old BE CIF", old_cif, "= USD", usd_cif, "x 84.10")
# Refusal kept: a re-assessment past the cap on its own, at 120.0000.
high = money(usd_cif * D("120"))
print("  A-refused: re-assessed at 120.0000 ->", high, "> cap", cap_cif, high > cap_cif,
      "| cleared before, old BE not counted: 0")
# Before the fix: the old BE still counted.
print("  A-bug: before = old", old_cif, "+ new", old_cif, "=", old_cif + old_cif, "> cap", old_cif * 2 > cap_cif)
# After: the old BE is not counted while its re-assessment is asked.
print("  A-pass: 0 +", old_cif, "<=", cap_cif, old_cif <= cap_cif, "| 0 +", kg, "<=", cap_kg, kg <= cap_kg)
print("  A-after: licence imported", old_cif, kg, "(old BE superseded, counted once)")

print()
print("B. A supplementary debit note to an export, on payment of IGST")
price_usd, igst_rate = D("1.37") * 1000, D("18")
igst_usd = money(price_usd * igst_rate / 100)
print("  invoice", price_usd, "IGST", igst_usd, "refund receivable", money(igst_usd * D("83.00")))
note_igst = money(D("100") * igst_rate / 100)
print("  note USD 100 + IGST", note_igst, "= total", D("100") + note_igst, "at 82.50: IGST base", money(note_igst * D("82.50")))
print("  B-refused: claim_back(note) refused (no shipping bill covers a note: rule 96 deems the SB the claim)")
print("  B-pass: no ExportIgst for the note; refund receivable stays", money(igst_usd * D("83.00")),
      "; note amount_due", D("100") + note_igst, "; IGST on the buyer", note_igst)

print()
print("C. An IGST refund claim sanctioned short")
claimed, paid = D("20467.80"), D("20000.00")
left = claimed - paid
print("  claimed", claimed, "paid", paid, "left", left)
print("  C-refused: write off", left + D("0.01"), "> left", left)
print("  C-refused: write off to a money account (bank); to the refund receivable itself; with no reason;")
print("             on a draft claim; on a void claim; dated before the claim (30 Sep)")
print("  C-pass: write off", left, "-> refund receivable", claimed - paid - left, "; rejected (expense)", left,
      "; line left", claimed - paid - left, "; claim received", paid, "written off", left)
print("  C-reverse: the write-off reversed -> receivable", left, "; line left", left, "; expense", D("0.00"))
part = D("67.80")
print("  C-part: write off", part, "then receive", left - part, "-> left", left - part - (left - part))
print("  C-void: refused while the 20,000.00 or a write-off stands; both reversed -> void")

print()
print("D. A licence's figures edited after imports and exports are recorded under it")
disc_kg = D("1000")
print("  D-refused: import_unit kg->nos; eo_unit kg->nos (43,000 kg imported, 1,000 kg discharged)")
print("  D-refused: import_cif 1000000.00 <", old_cif, D("1000000.00") < old_cif)
print("  D-refused: import_cif", old_cif - D("0.01"), "<", old_cif)
print("  D-refused: import_quantity 42999 <", kg)
print("  D-refused: eo_quantity -> none while exports carry a quantity (1,000 kg)")
print("  D-pass: import_cif", old_cif, "(exactly what is cleared); import_quantity", kg, "; import_cif 70,00,000.00 (raised)")
print("  D-pass: a licence with nothing recorded under it changes its units and caps freely")
print("  D-not refused (decided): eo_value below what is discharged: exports past the obligation are allowed on the")
print("           forward path (LicenceExport caps nothing at the obligation), so the edit allows it too")
