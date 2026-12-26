"""
Wave 3, GST part 1, on the demo (w3-gst), called by its own one-line step in load_demo:

- L14: the rate the law sets for the plant's polyethylene granule (HSN 3901, 18% since 1 July 2017) as a dated GST
  rate row, confirmed by the Controller as she confirms the TDS rates; and the figures the GST set-off works at
  (interest, the late fee and its ceilings, the e-invoice window), as migration gst 0019 carries them, read once so
  a demo built without migrations shows them too. The TDS rates carry their thresholds from statutory/tds_rates.csv.
- The GSP: nothing is sent and nothing is recorded as registered. The demo's e-invoice and e-way bill wait for the
  portals, by hand, or through the GSP once the settings name one (GSP = {"provider": "fake"} for a rehearsal).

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
