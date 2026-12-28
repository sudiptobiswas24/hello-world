"""
Part 3, the demo rows O876 and O877, worked by hand. Run: python3 part3_demo.py

O876: Sahyadri's rate contract RC-SAHY (INR, SACK-CEM50 at 9.70 from 1 sack) over the financial year the demo is
loaded in, and a draft order of 20,000 sacks priced on it, with no price typed: the line takes the contract's.
Sahyadri is at Pune, in the plant's state (27): central and state tax at 9% each, the cement sack's own taxes.
Refusals first: the contract is nobody's default (is_default refused for a customer's list); a second contract of
Sahyadri's in rupees overlapping its window is refused (refuse_two_agreed_prices); the dealers' list stays the only
list with no customer.
"""
from datetime import date
from decimal import Decimal as D

def money(x):
    return x.quantize(D("0.01"))

qty, price = D("20000"), D("9.70")
sub = money(qty * price)
cgst = money(sub * D("0.09"))
sgst = money(sub * D("0.09"))
print("subtotal", sub, "cgst", cgst, "sgst", sgst, "tax", cgst + sgst, "total", sub + cgst + sgst)
assert (sub, cgst + sgst, sub + cgst + sgst) == (D("194000.00"), D("34920.00"), D("228920.00"))

def year_of(day):
    start = date(day.year if day.month >= 4 else day.year - 1, 4, 1)
    return start, date(start.year + 1, 3, 31)

for day in (date(2026, 12, 26), date(2027, 3, 31), date(2027, 4, 1), date(2026, 10, 7)):
    start, end = year_of(day)
    assert start <= day <= end
    print(day, "->", start, end)

print("O877: 'Posted invoices' kept by imran, shared with Sales Rep: priya is offered it, rohit (AR Manager) is not;")
print("      'Bills to post' kept by admin (superuser), shared with AP Manager: ravi is offered it, anita is not.")
