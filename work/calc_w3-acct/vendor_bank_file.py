"""
Vendor payments by bank file (w3-acct part 2), worked by hand. Value date 7 Oct 2026; today in the tests 7 Oct.
"""
from decimal import Decimal as D

REFUSALS = [
    "F1  a file of no payments",
    "F2  a payment already posted (it left the bank already)",
    "F3  money in, not out",
    "F4  a cheque (paid on paper), cash or a draft",
    "F5  a payment through another bank account than the file's",
    "F6  a payment in a foreign currency (NEFT and RTGS move rupees)",
    "F7  a payment already on another file",
    "F8  a party with no bank account; F9 an account not confirmed; F10 one archived; F11 one with no IFSC (IBAN only)",
    "F12 RTGS under its floor on the value date: 2,00,000.00 (RBI); NEFT has none",
    "F13 a value date gone by",
    "F14 a payment on a file not yet sent: posted on its own, its amount/party/account changed, or deleted",
    "F15 the file sent before its value date, sent twice, or sent after a payee's account changed",
    "F16 a sent file deleted",
    "F17 a row returned from a file not sent, returned twice, dated before the value date or on a day to come",
    "F18 a salary file's refusals word as they did (shared code)",
    "F19 a role that does not pay (Purchasing Clerk) writes, sends or returns nothing",
]

KOSI = D("236000.00")    # Kosi Polymers, HDFC0000123, account 50100012345678
GANGA = D("59000.00")    # Ganga Sacks, SBIN0001234, account 30098765432
RTGS_FLOOR = D("200000.00")

total = KOSI + GANGA
print("NEFT file total", total, "rows 2")                     # 295000.00
assert total == D("295000.00")
print("RTGS: Ganga under the floor?", GANGA < RTGS_FLOOR, "Kosi?", KOSI < RTGS_FLOOR)   # True False

# The NEFT file, as text, rows in the order of the payments' keys (Kosi first, made first):
rows = [
    "Payment type,Value date,Debit account,Beneficiary name,Account number,IFSC,Amount,Reference,Narration",
    "NEFT,07/10/2026,00601234567890,Kosi Polymers,50100012345678,HDFC0000123,236000.00,VBF-1/1,Payment from Test Co",
    "NEFT,07/10/2026,00601234567890,Ganga Sacks,30098765432,SBIN0001234,59000.00,VBF-1/2,Payment from Test Co",
    "Total,,,,,,295000.00,,2 transfers",
]
print("\n".join(rows))

# Sent on 7 Oct: each payment posted on 7 Oct, the bank credited 2,95,000.00.
bank = -total
print("bank after sending", bank)                              # -295000.00
# Kosi's payment applied to its bill of 2,36,000.00: bill due 0.00.
# The bank sends Kosi's transfer back on 9 Oct with 250.00 charged:
charges = D("250.00")
bank_after = bank + KOSI - charges
print("bank after the return", bank_after)                     # -59250.00
assert bank_after == D("-59250.00")
print("Kosi's bill due again", KOSI)                           # 236000.00 (the allocation stands, its payment void)
payable_kosi = KOSI          # owed again: bill 2,36,000 less nothing that stands
print("payable for Kosi after the return", payable_kosi)
# Charges booked Dr Bank charges 250.00 / Cr bank 250.00; the void Dr bank 2,36,000.00 / Cr payable 2,36,000.00, dated 9 Oct.
