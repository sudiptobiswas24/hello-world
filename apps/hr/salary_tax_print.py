"""Each person's tax year on paper (O718): the certificate's Part B, as the payroll worked it, from core's layout."""

import datetime

from reportlab.lib.units import mm

from apps.core.documents import grouped, render_document


def tax_year_pdf(employee, year_start):
    """
    The certificate of tax deducted from `employee`'s salary in the tax year from `year_start` (Form 16, Form 130
    from 1 April 2026), its Part B: what was paid, deducted, taxable and taxed, read off the posted slips by
    salary_tax_year. Part A, the tax deposited against their PAN, is the department's, downloaded from TRACES.
    Refused for a year the person was paid nothing in.
    """
    from django.core.exceptions import ValidationError

    from apps.accounting.statutory_names import name_on

    from .salary_tax import Regime, salary_tax_year

    rows = salary_tax_year(year_start, employee=employee)
    if not rows:
        raise ValidationError(f"{employee} was paid nothing in the tax year from {year_start:%d %b %Y}.")
    row = rows[0]
    end = year_start.replace(year=year_start.year + 1) - datetime.timedelta(days=1)
    certificate, act = name_on("salary_tds_certificate", end), name_on("act", end)
    year = f"{year_start.year}-{(year_start.year + 1) % 100:02d}"
    meta = [["Employee", employee.employee_number], ["PAN", row["pan"]], ["Tax year", year],
            ["Regime", Regime(row["regime"]).label.split(" (")[0].split(",")[0]]]
    if employee.job_title:
        meta.insert(1, ["Job", employee.job_title])
    figures = [
        ("Salary paid by this employer", row["salary_here"]),
        ("Salary paid elsewhere in the year (a previous employer, the old payroll)", row["salary_outside"]),
        ("Standard deduction", row["standard_deduction"]),
        ("Deductions and exemptions verified (old regime)", row["deductions"]),
        ("Taxable income", row["income"]),
        ("Tax deducted elsewhere in the year", row["deducted_outside"]),
    ]
    table = [[label, grouped(amount)] for label, amount in figures]
    note = (f"{certificate}, Part B, under the {act}, as the payroll worked it from the posted payslips. Part A, "
            "the tax deposited against this PAN, is downloaded from TRACES and goes with it.")
    return render_document(
        heading=f"{certificate}, Part B", document=None, party=employee.party, address=None, meta=meta,
        totals=[["The year's tax, with rebate, surcharge and cess", row["tax"]],
                ["Tax deducted by this employer", row["deducted_here"]]],
        party_label="EMPLOYEE", note=note, number=f"{year}-{employee.employee_number}",
        table=(["", "Amount"], table, [130 * mm, 44 * mm]))
