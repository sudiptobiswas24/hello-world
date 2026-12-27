"""
Wave 3, GST part 1, on the demo (w3-gst), called by its own one-line step in load_demo:

- L14: the rate the law sets for the plant's polyethylene granule (HSN 3901, 18% since 1 July 2017) as a dated GST
  rate row, confirmed by the Controller as she confirms the TDS rates; and the figures the GST set-off works at
  (interest, the late fee and its ceilings, the e-invoice window), as gst 0003_squashed_2026_special carries them,
  read once so a demo built without migrations shows them too. The TDS rates carry their thresholds from
  statutory/tds_rates.csv.
- The GSP: nothing is sent and nothing is recorded as registered. The demo's e-invoice and e-way bill wait for the
  portals, by hand, or through the GSP once the settings name one (GSP = {"provider": "fake"} for a rehearsal).

Part 2: the due dates the law sets (statutory/due_dates.csv) and the figures it charges on TDS paid or filed late
(statutory/tds_figures.csv) as dated rows, carried as the first read carries them, so the statutory calendar, the
due-date screen and the TDS charges read them at once. No annual return is recorded filed: the demo has no year of
filed monthly returns, so GSTR-9 compiles 2025-26 from the books and says, month by month, that none was filed.

Part 3: the TAN register names Sahyadri Cement Works' TAN, so the Form 26AS screen pairs its lines with Sahyadri's
deductions once a 26AS from TRACES is kept. No 26AS is kept: the demo's customers deducted no TDS, and a made-up
TRACES file would read as the plant's own.

No sales line is given a rate row: the sack's rate (HSN 6305) is a question for the tax adviser (the w3-gst report),
and a row that disagreed with the demo's invoices would refuse their e-invoices.
"""

import datetime
from decimal import Decimal as D

from django.apps import apps


def M(label):
    return apps.get_model(label)


def load(controller):
    from apps.gst.figures import FigureKind, figure_or_none

    for kind in FigureKind.values:
        figure_or_none(kind, datetime.date(2026, 4, 1))  # seeded where the migration did not run; read otherwise
    granule = M("gst.GstRate").objects.create(
        hsn="3901", description="Polymers of ethylene, in primary forms (the raffia granule)",
        applies_from=datetime.date(2017, 7, 1), rate_percent=D("18"),
        authority="Notification 1/2017-Central Tax (Rate), Schedule III: plastics in primary forms, 3901 to 3914")
    granule.confirm(controller)

    # Part 2: the statutory calendar's days and the TDS charges' figures, as the statutory files carry them.
    from apps.accounting.dated_rates import Obligation, due_date_rows
    from apps.accounting.tds import TdsFigureKind, tds_figure_rows

    for obligation in Obligation.values:
        due_date_rows(obligation)
    for kind in TdsFigureKind.values:
        tds_figure_rows(kind)

    # Part 3: one deductor's TAN, the customer it is.
    sahyadri = M("core.Party").objects.filter(code="C-SAHY").first()
    if sahyadri is not None:
        M("gst.DeductorTan").objects.create(tan="PNES04410C", customer=sahyadri, name="SAHYADRI CEMENT WORKS")
