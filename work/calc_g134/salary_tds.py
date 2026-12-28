"""
O716 scenario table, worked by hand in plain Python before any code: TDS on salary (section 392 of the Income-tax
Act 2025, 192 of the 1961 Act), tax year 2026-27, figures as the secondary sources give them (to be confirmed by
the accountant, as g24's are):

  new regime: nil to 4L, 5% to 8L, 10% to 12L, 15% to 16L, 20% to 20L, 25% to 24L, 30% above; standard deduction
  75,000; rebate up to 60,000 where total income is 12L or less, and above 12L the tax is at most the income over
  12L (marginal relief); health and education cess 4%.
  old regime: nil to 2.5L, 5% to 5L, 20% to 10L, 30% above; standard deduction 50,000; rebate up to 12,500 where
  income is 5L or less; deductions the accountant verified (Chapter VI-A, exemptions) as one figure.

Monthly TDS (the employer's estimate, as Circular 3/2025-style practice): the year's tax on (salary paid in the year,
here and at a previous employer + this month's + this month's regular salary for each month left after it), less
the tax already deducted in the year, here and before, spread over the months left including this one; to the rupee.
"""
from decimal import ROUND_HALF_UP, Decimal as D

NEW = dict(slabs=[(400000, 0), (800000, 5), (1200000, 10), (1600000, 15), (2000000, 20), (2400000, 25), (None, 30)],
           standard=D(75000), rebate_upto=D(1200000), rebate_max=D(60000))
OLD = dict(slabs=[(250000, 0), (500000, 5), (1000000, 20), (None, 30)],
           standard=D(50000), rebate_upto=D(500000), rebate_max=D(12500))


def slab_tax(income, slabs):
    tax, below = D(0), D(0)
    for upto, rate in slabs:
        top = income if upto is None else min(income, D(upto))
        if top > below:
            tax += (top - below) * D(rate) / 100
        if upto is None or income <= upto:
            break
        below = D(upto)
    return tax


def year_tax(gross, regime, deductions=D(0)):
    income = max(D(0), gross - regime["standard"] - deductions)
    tax = slab_tax(income, regime["slabs"])
    if income <= regime["rebate_upto"]:
        tax = max(D(0), tax - regime["rebate_max"])
    elif regime is NEW:
        tax = min(tax, income - regime["rebate_upto"])  # marginal relief just above the rebate's limit
    return (tax * D("1.04")).quantize(D("1"), ROUND_HALF_UP), income


def monthly(paid_before, deducted_before, this_month, regular, months_left_after, regime=NEW, deductions=D(0)):
    gross = paid_before + this_month + regular * months_left_after
    tax, income = year_tax(gross, regime, deductions)
    due = max(D(0), tax - deducted_before)
    return (due / (months_left_after + 1)).quantize(D("1"), ROUND_HALF_UP), tax, income


cases = {}
# A. 50,000 a month from April: 6L less 75,000 is 5.25L, under 12L: nothing.
cases["A 50,000 a month, April"] = monthly(D(0), D(0), D(50000), D(50000), 11)
# B. 1,10,000 a month: 13.2L - 75k = 12.45L; slabs 66,750, marginal relief to 45,000, cess: 46,800; 3,900 a month.
cases["B 1,10,000 a month, April"] = monthly(D(0), D(0), D(110000), D(110000), 11)
# C. 2,00,000 a month: 24L - 75k = 23.25L: 2,81,250 + cess = 2,92,500; 24,375 a month.
cases["C 2,00,000 a month, April"] = monthly(D(0), D(0), D(200000), D(200000), 11)
# D. Joins in October at 2,00,000, declares 12L and 1,00,000 of tax from the previous employer.
cases["D October joiner with a previous employer"] = monthly(D(1200000), D(100000), D(200000), D(200000), 5)
# E. Go-live in December: the old payroll paid 16L (April to November) and deducted 1,95,000.
cases["E December go-live, year to date brought in"] = monthly(D(1600000), D(195000), D(200000), D(200000), 3)
# F. A rise in October, 1,10,000 to 2,00,000: April to September deducted 6 x 3,900 = 23,400.
cases["F October rise"] = monthly(D(660000), D(23400), D(200000), D(200000), 5)
# G. A bonus of 1,00,000 in March on B's salary: not projected (paid once), counted in the month paid.
paid_feb = D(110000) * 11
cases["G B's March with a 1,00,000 bonus"] = monthly(paid_feb, D(3900) * 11, D(210000), D(110000), 0)
# H. Old regime, 1,10,000 a month, 1,50,000 deductions verified: 13.2L - 50k - 1.5L = 11.2L.
cases["H old regime, 1,50,000 verified deductions"] = monthly(D(0), D(0), D(110000), D(110000), 11, OLD, D(150000))
# I. 12,75,000 exactly (1,06,250 a month): 12L after the standard deduction, the rebate's edge: nothing.
cases["I 12,75,000 a year, the rebate's edge"] = monthly(D(0), D(0), D(106250), D(106250), 11)

for name, (month, tax, income) in cases.items():
    print(f"{name:48} income {income:>12,} year's tax {tax:>10,} this month {month:>8,}")

# The refusals, before the happy path:
#  R1 a month in a tax year with no confirmed figures for the employee's regime: the run is refused, naming the year
#     and the Controller's confirmation (go_live_check names it too), not computed at last year's figures.
#  R2 tax due and no PAN on record: deducted at the higher of the average rate and 20% (section 206AA's salary
#     rule, carried into the 2025 Act), and go_live_check names every employee without a PAN.
#  R3 a regime changed after the year's first slip was posted: refused (an employee chooses once a year).
#  R4 a previous employer's figures entered after a slip of the year was posted: taken from the next slip on; the
#     posted ones are not changed (posted is immutable).
