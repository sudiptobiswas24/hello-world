# Plain-Python check of person B's Part B in TheCertificateAndOnesOwnYearTests (two months posted at 1,10,000).
from decimal import Decimal as D
here = D("110000") * 2
standard = D("75000")
income = here - standard
# New regime 2026-27: nil to 4,00,000, so the year's tax on what two posted months make is nothing.
tax = D("0") if income <= D("400000") else None
deducted = D("3900") * 2   # O717's worked month: 3,900 on a 1,10,000 salary
print("salary_here", here, "income", income, "tax", tax, "deducted", deducted)
