"""
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The GST figures the set-off and the e-invoice held in their code until L14 (gst 0019), each from the day its
  source sets, confirmed on the day of the build: the plant has paid at them. Frozen here as gst 0019 froze them,
  so a later edit of statutory/gst_figures.csv changes no database; a kind with no row here is read from that file
  when first asked (gst/figures.py).
"""

from decimal import Decimal

from django.db import migrations
from django.utils import timezone

# The figures the set-off and the e-invoice held in their code until L14, as they stood (statutory/gst_figures.csv on
# the day this was written): frozen here, so a later edit of the file changes no database this has run on.
CARRIED = [
    ("interest_percent", "2017-07-01", "18",
     "s.50(1) CGST Act 2017 read with Notification 13/2017-CT dated 28 June 2017: 18% a year on tax paid late, from "
     "the day after the due date. The figure the set-off held in its code until L14."),
    ("late_fee_per_day", "2017-07-01", "25",
     "s.47(1) CGST Act 2017 as waived by Notification 76/2018-CT dated 31 December 2018 (GSTR-3B): 25 a day under "
     "each of CGST and SGST. The figure the set-off held in its code until L14."),
    ("nil_late_fee_per_day", "2017-07-01", "10",
     "Notification 76/2018-CT dated 31 December 2018: 10 a day under each of CGST and SGST where the tax payable in "
     "the return is nil. The figure the code held until L14."),
    ("late_fee_ceiling_1_5", "2017-07-01", "5000",
     "s.47(1) CGST Act 2017: at most 5,000 under each Act. Read at the return's due date."),
    ("late_fee_ceiling_1_5", "2021-07-01", "1000",
     "Notification 19/2021-CT dated 1 June 2021: aggregate turnover up to 1.5 crore, 1,000 under each Act, for "
     "periods from June 2021 (due 20 July 2021, the first due date on or after this row's day)."),
    ("late_fee_ceiling_5", "2017-07-01", "5000",
     "s.47(1) CGST Act 2017: at most 5,000 under each Act. Read at the return's due date."),
    ("late_fee_ceiling_5", "2021-07-01", "2500",
     "Notification 19/2021-CT dated 1 June 2021: aggregate turnover above 1.5 crore up to 5 crore, 2,500 under each "
     "Act, for periods from June 2021 (due 20 July 2021)."),
    ("late_fee_ceiling_above", "2017-07-01", "5000",
     "s.47(1) CGST Act 2017 and Notification 19/2021-CT dated 1 June 2021: aggregate turnover above 5 crore, 5,000 "
     "under each Act."),
    ("nil_late_fee_ceiling", "2017-07-01", "5000",
     "s.47(1) CGST Act 2017: at most 5,000 under each Act. Read at the return's due date."),
    ("nil_late_fee_ceiling", "2021-07-01", "250",
     "Notification 19/2021-CT dated 1 June 2021: a nil return, 250 under each Act, for periods from June 2021 (due "
     "20 July 2021)."),
    ("einvoice_report_days", "2023-11-01", "30",
     "GSTN advisory of 13 September 2023: from 1 November 2023 a taxpayer at or above the turnover below cannot "
     "report an invoice on the IRP more than 30 days after its date."),
    ("einvoice_report_turnover", "2023-11-01", "1000000000",
     "GSTN advisory of 13 September 2023: the 30-day limit applies to aggregate turnover of 100 crore or more, from "
     "1 November 2023."),
    ("einvoice_report_turnover", "2025-04-01", "100000000",
     "GSTN advisory of 5 November 2024: the 30-day limit applies to aggregate turnover of 10 crore or more, from 1 "
     "April 2025."),
]


def carry_todays_figures(apps, schema_editor):
    """Each figure from the day its source sets, confirmed on the day of the build, unless that row is there."""
    GstFigure = apps.get_model("gst", "GstFigure")
    today = timezone.localdate()
    for kind, applies_from, value, source in CARRIED:
        if not GstFigure.objects.filter(kind=kind, applies_from=applies_from).exists():
            GstFigure.objects.create(kind=kind, applies_from=applies_from, value=Decimal(value),
                                     authority=source[:255], confirmed_on=today)


def forget_them(apps, schema_editor):
    GstFigure = apps.get_model("gst", "GstFigure")
    for kind, applies_from, _value, source in CARRIED:
        GstFigure.objects.filter(kind=kind, applies_from=applies_from, authority=source[:255]).delete()


class Migration(migrations.Migration):
    replaces = [
        ("gst", "0019_dated_figures_and_rates"),
    ]

    dependencies = [
        ("gst", "0002_squashed_2026_links"),
    ]

    operations = [migrations.RunPython(carry_todays_figures, forget_them)]
