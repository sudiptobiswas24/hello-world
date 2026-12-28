"""GSTR-9 and 9C for FY 2025-26: the test scenario worked by hand (w3-gst part 2). All intra-state, 9% + 9%."""
from decimal import Decimal as D

t = lambda v: (v * D("0.09")).quantize(D("0.01"))
A = D("100000")   # B2B invoice 10 May 2025, 10 x 10,000
B = D("20000")    # B2C invoice 15 Aug 2025 (unregistered buyer): b2cs
CN1 = D("10000")  # credit note on A 5 Aug 2025: quantity 1 -> 4I
CN2 = D("5000")   # credit note on A 10 May 2026: quantity 0.5 -> table 11 (next year, before 30 Nov)
X = D("40000")    # bill 12 May 2025, in May 2025's 2B, claimed in May 2025
Y = D("10000")    # bill 25 Mar 2026, in April 2026's 2B, claimed in April 2026 -> 8C, 13
J = D("2500")     # journal 31 Mar 2026 crediting revenue 4000, no invoice

print("Refusals first")
print(" R1 GSTR-9 of a year not ended (FY 2026-27 on 26 Dec 2026): refused")
print(" R2 annual return recorded before all 24 monthly returns recorded: refused, names the missing ones")
print(" R3 filed on a day in the year, or a day to come: refused")
print(" R4 GSTR-9C before GSTR-9: refused")
print(" R5 an annual return edited or deleted: refused; second for the year: refused")
print(" R6 year given as 'abc': 400 in words; GST Officer may, Purchasing Clerk may not (403)")
print()
print("Monthly: May 2025 3.1a", A, t(A), "| Aug 2025 3.1a", B - CN1, t(B) - t(CN1), "(no carry below nil)")
print("4A", B, t(B), t(B))
print("4B", A, t(A), t(A))
print("4H", A + B, t(A) + t(B))
print("4I", CN1, t(CN1))
print("4M", -CN1, -t(CN1))
print("4N", A + B - CN1, t(A) + t(B) - t(CN1))
print("5N = 4N + 5M - 4G", A + B - CN1)
print("6A = 6B = 6I = 6O = 7J (cgst)", t(X), "6J", 0)
print("8A (2B of the year's months: X only)", t(X), "8B", t(X), "8C", t(Y), "8D", t(X) - (t(X) + t(Y)))
print("9 payable cgst", t(A) + t(B) - t(CN1), "paid 0 (no set-off recorded)")
print("10", 0, "11", CN2, t(CN2), "12", 0, "13", t(Y))
print("17 HSN 63053300 KGS qty", D(10) + D(1) - D(1), "taxable", A + B - CN1, "cgst", t(A) + t(B) - t(CN1))
print("18 HSN 63053300 KGS qty 2 taxable", X + Y, "cgst", t(X) + t(Y))
print()
books = A + B - CN1 + J
print("9C 5A books revenue (4000 credits less debits, FY)", books)
print("9C 5E", -CN2, "5O", -J, "5P", books - CN2 - J)
print("9C 5Q = 5N + 10 - 11", A + B - CN1 - CN2, "5R", (A + B - CN1 - CN2) - (books - CN2 - J))
print("9C 7E = 5P", books - CN2 - J, "7F = 4N - 4G + 10 - 11", A + B - CN1 - CN2, "7G", 0)
print("9C 9 rate 18: taxable", A + B - CN1, "cgst", t(A) + t(B) - t(CN1), "9P", 2 * (t(A) + t(B) - t(CN1)), "9Q 0")
print("9C 12A (cgst)", t(X) + t(Y), "12B 0 12C", t(Y), "12D", t(X), "12E", t(X), "12F", 0)
print("JSON: fp 032026; table4 b2b txval", A, "camt", t(A), "; table10 cdn_amd txval", CN2, "; total_turnover",
      A + B - CN1 - CN2)
