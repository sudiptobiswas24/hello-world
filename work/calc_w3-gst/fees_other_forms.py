"""
s.234E fee on 24Q and 27EQ, capped at what each statement deducted or collected (refusal first: 27Q is not kept).
Figures for apps/gst/tests_duedates.py StatementFeeOfOtherFormsTests.
"""
import datetime
from decimal import Decimal as D

FEE_A_DAY = D("200")
def fee(due, to_day, ceiling):
    days = max((to_day - due).days, 0)
    return days, min(FEE_A_DAY * days, ceiling)

# 24Q, April to June 2026: B's salary 110,000 a month deducts 3,900 a month (hr.tests_salary_tax, the O717 statement).
tax_24q = D("3900") * 3
due_24q = datetime.date(2026, 7, 31)            # rule 31A(2)
print("24Q tax", tax_24q)                        # 11700
print("24Q filed 2 Aug", fee(due_24q, datetime.date(2026, 8, 2), tax_24q))     # (2, 400)
print("24Q unfiled on 31 Oct", fee(due_24q, datetime.date(2026, 10, 31), tax_24q))  # (92, 11700: 18,400 capped)

# 27EQ, July to September 2026: 2,000 kg of scrap at 45 with 18% GST = 106,200, TCS 1% = 1,062; a credit note on 500
# kg on 20 September gives back 266 (1,062 x 500/2,000 = 265.50, rounded to the rupee: 266; sales.tests_tcs reads it).
collected = D("1062") - D("266")
due_27eq = datetime.date(2026, 10, 15)          # rule 31AA(2)
print("27EQ net", collected)                     # 796
print("27EQ unfiled on 19 Oct", fee(due_27eq, datetime.date(2026, 10, 19), collected))  # (4, 796: 800 capped)
print("27EQ filed 16 Oct", fee(due_27eq, datetime.date(2026, 10, 16), collected))      # (1, 200)
