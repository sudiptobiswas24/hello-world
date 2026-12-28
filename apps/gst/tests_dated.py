"""
L14: the GST figures (gst.figures) and rates (gst.rates) the law sets from a day, as dated rows. Every figure from
calc_w3-gst/scenarios.py ("L14: GST figures as dated rows", "L14: GST rate in force by HSN"):

  10,000 of CGST paid in cash for September 2026 (due 20 Oct 2026) on 19 Nov 2026: 30 days late.
    at 18% throughout                                      147.95
    18% to 4 Nov, 12% from 5 Nov (test row): 15 + 15 days  123.29
    a 24% row from 20 Nov, after the day                   147.95: a figure dated after a day never applies to it
    late fee 25 a day x 30                                 750.00 under each of CGST and SGST
    a nil return: 10 a day x 30, to its ceiling            250.00
    25 a day to 4 Nov, then 50 a day (test row)            1,125.00
  HSN 6305 at 18% from 1 Jul 2017, 5% from 11 Sep 2026 (test row, not seeded law):
    an invoice of 10 Sep 2026 at 18%   registers: the 11 Sep row never applies to it
    one of 11 Sep 2026 at 18%          refused in words
    one of 11 Sep 2026 at 5%           in force
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.sales.models import Invoice

from .einvoice import prepare
from .figures import FigureKind, GstFigure, figure_on, spans
from .rates import GstRate, rate_in_force, refuse_rates_not_in_force
from .setoff import GstSetOff, interest, late_fee
from .tests_einvoice import EInvoiceTestCase

D = Decimal
PAID = datetime.date(2026, 11, 19)
NOV_5, NOV_20 = datetime.date(2026, 11, 5), datetime.date(2026, 11, 20)
SEP_10, SEP_11 = datetime.date(2026, 9, 10), datetime.date(2026, 9, 11)
CASH = {"igst": D("0"), "cgst": D("10000"), "sgst": D("0"), "cess": D("0")}


def figure(kind, day, value, confirmed=True):
    return GstFigure.objects.create(kind=kind, applies_from=day, value=D(value), authority="test row, not the law",
                                    confirmed_on=day if confirmed else None)


class FigureRefusalTests(TestCase):
    def test_a_figure_standing_and_not_confirmed_works_nothing(self):
        interest(CASH, "2026-09", PAID)  # seeds the kind from the statutory file, as the migration carries it
        figure(FigureKind.INTEREST, NOV_5, "12", confirmed=False)
        with self.assertRaisesMessage(ValidationError, "is not confirmed by the accountant"):
            interest(CASH, "2026-09", PAID)

    def test_a_day_no_row_covers(self):
        # The kind's rows start on 5 Nov here. A migrated database carries the statutory file's 2017 row (gst 0003)
        # and one built without migrations seeds it on first use: take it away on both. Nothing was worked at it.
        figure_on(FigureKind.INTEREST, PAID)
        for row in GstFigure.objects.filter(kind=FigureKind.INTEREST):
            row.delete()
        figure(FigureKind.INTEREST, NOV_5, "12")  # the kind has rows, so nothing is seeded under it
        with self.assertRaisesMessage(ValidationError, "has no figure from 21 Oct 2026 or before"):
            interest(CASH, "2026-09", PAID)

    def test_below_nothing(self):
        with self.assertRaisesMessage(ValidationError, "nothing or more"):
            figure(FigureKind.LATE_FEE, NOV_5, "-1")

    def test_a_figure_a_set_off_was_worked_at_is_not_edited_or_deleted(self):
        interest(CASH, "2026-09", PAID)  # seeds the kind from the statutory file
        GstSetOff.objects.create(period="2026-09", date=PAID)
        row = GstFigure.objects.get(kind=FigureKind.INTEREST, applies_from=datetime.date(2017, 7, 1))
        row.value = D("24")
        with self.assertRaisesMessage(ValidationError, "A GST set-off was worked at this rate; a new rate is a new row"):
            row.save()
        with self.assertRaisesMessage(ValidationError, "A GST set-off was worked at this rate; it stays"):
            GstFigure.objects.get(pk=row.pk).delete()

    def test_a_confirmation_that_read_another_figure(self):
        row = figure(FigureKind.INTEREST, NOV_5, "12", confirmed=False)
        with self.assertRaisesMessage(ValidationError, "its value differ"):
            row.confirm(None, seen={"kind": "interest_percent", "applies_from": "2026-11-05", "value": "18"})


class FiguresByTheirDaysTests(TestCase):
    def test_the_statutory_file_is_carried_where_a_kind_has_no_rows(self):
        for row in GstFigure.objects.all():  # a migrated database carries them already (gst 0003)
            row.delete()
        self.assertEqual(figure_on(FigureKind.INTEREST, PAID), D("18.0000"))
        row = GstFigure.objects.get(kind=FigureKind.INTEREST)
        self.assertEqual((row.applies_from, row.confirmed_by), (datetime.date(2017, 7, 1), None))
        self.assertIsNotNone(row.confirmed_on)
        self.assertIn("s.50(1)", row.authority)
        # The ceiling a period's due date reads: Notification 19/2021-CT's from the period of June 2021.
        self.assertEqual(figure_on(FigureKind.CEILING_1_5, datetime.date(2021, 6, 20)), D("5000.0000"))
        self.assertEqual(figure_on(FigureKind.CEILING_1_5, datetime.date(2021, 7, 20)), D("1000.0000"))

    def test_interest_at_one_rate_throughout(self):
        owed, days = interest(CASH, "2026-09", PAID)
        self.assertEqual((days, owed["cgst"], owed["sgst"]), (30, D("147.95"), D("0.00")))

    def test_interest_split_where_the_rate_changes(self):
        interest(CASH, "2026-09", PAID)
        figure(FigureKind.INTEREST, NOV_5, "12")
        self.assertEqual(spans(FigureKind.INTEREST, datetime.date(2026, 10, 21), PAID),
                         [(D("18.0000"), 15), (D("12.0000"), 15)])
        self.assertEqual(interest(CASH, "2026-09", PAID)[0]["cgst"], D("123.29"))

    def test_a_rate_dated_after_the_day_never_applies_to_it(self):
        interest(CASH, "2026-09", PAID)
        figure(FigureKind.INTEREST, NOV_20, "24")
        self.assertEqual(interest(CASH, "2026-09", PAID)[0]["cgst"], D("147.95"))
        late_fee("2026-09", PAID, False, "above")  # seeds the late fee's kinds
        figure(FigureKind.LATE_FEE, NOV_20, "100")
        self.assertEqual(late_fee("2026-09", PAID, False, "above"), {"cgst": D("750.00"), "sgst": D("750.00")})

    def test_the_late_fee_a_day_to_its_ceiling(self):
        self.assertEqual(late_fee("2026-09", PAID, False, "above"), {"cgst": D("750.00"), "sgst": D("750.00")})
        self.assertEqual(late_fee("2026-09", PAID, True, "above"), {"cgst": D("250.00"), "sgst": D("250.00")})
        late_fee("2026-09", PAID, False, "above")
        figure(FigureKind.LATE_FEE, NOV_5, "50")
        self.assertEqual(late_fee("2026-09", PAID, False, "above")["sgst"], D("1125.00"))

    def test_an_untaken_figure_edited_waits_to_be_confirmed_again_and_deleted_stands_down(self):
        interest(CASH, "2026-09", PAID)
        row = figure(FigureKind.INTEREST, NOV_5, "12")
        row.value = D("15")
        row.save()
        row.refresh_from_db()
        self.assertIsNone(row.confirmed_on)
        row.delete()
        self.assertEqual(interest(CASH, "2026-09", PAID)[0]["cgst"], D("147.95"))


class RatesByHsnTests(EInvoiceTestCase):
    def rate(self, hsn, day, percent, confirmed=True):
        return GstRate.objects.create(hsn=hsn, applies_from=day, rate_percent=D(percent),
                                      authority="test row, not the law", confirmed_on=day if confirmed else None)

    def test_refused_where_the_rate_standing_differs(self):
        self.rate("6305", datetime.date(2017, 7, 1), "18")
        self.rate("6305", SEP_11, "5")
        invoice = self.invoice(self.ka, [(self.sack, "100", "150", "0", self.pair)], day=SEP_11)
        with self.assertRaisesMessage(ValidationError, "Line 1 (HSN 63053300) is taxed at 18%, and from 11 Sep 2026 "
                                                       "the law sets 5% (test row, not the law)"):
            prepare(invoice)

    def test_refused_while_the_row_standing_is_not_confirmed(self):
        self.rate("6305", SEP_10, "18", confirmed=False)
        invoice = self.invoice(self.ka, [(self.sack, "100", "150", "0", self.pair)])
        with self.assertRaisesMessage(ValidationError, "is not confirmed by the accountant"):
            prepare(invoice)

    def test_a_rate_dated_after_the_invoice_never_applies_to_it(self):
        self.rate("6305", datetime.date(2017, 7, 1), "18")
        invoice = self.invoice(self.ka, [(self.sack, "100", "150", "0", self.pair)])
        # The next notification is entered and confirmed after the invoice: it decides nothing about it.
        self.rate("6305", SEP_11, "5")
        self.assertEqual(prepare(Invoice.objects.get(pk=invoice.pk)).payload["ItemList"][0]["GstRt"], 18.0)

    def test_the_longest_heading_decides_and_an_hsn_with_no_row_is_not_asked(self):
        self.rate("63", datetime.date(2017, 7, 1), "12")
        self.rate("6305", datetime.date(2017, 7, 1), "18")
        self.assertEqual(rate_in_force("63053300", SEP_10).hsn, "6305")
        self.assertEqual(rate_in_force("63011000", SEP_10).rate_percent, D("12.0000"))
        self.assertIsNone(rate_in_force("996511", SEP_10))
        refuse_rates_not_in_force([("Line 1", "63053300", D("18")), ("Line 2", "996511", D("28"))], SEP_10, "S1")

    def test_in_force_at_the_new_rate_from_its_day(self):
        self.rate("6305", datetime.date(2017, 7, 1), "18")
        self.rate("6305", SEP_11, "5")
        refuse_rates_not_in_force([("Line 1", "63053300", D("5"))], SEP_11, "S2")
        with self.assertRaisesMessage(ValidationError, "taxed at 5%, and from 01 Jul 2017 the law sets 18%"):
            refuse_rates_not_in_force([("Line 1", "63053300", D("5"))], SEP_10, "S1")

    def test_a_rate_an_invoice_was_registered_at_is_not_edited_or_deleted(self):
        row = self.rate("6305", datetime.date(2017, 7, 1), "18")
        self.registered(self.invoice(self.ka, [(self.sack, "100", "150", "0", self.pair)]))
        row.rate_percent = D("12")
        with self.assertRaisesMessage(ValidationError, "An invoice was registered on the portal at this rate"):
            row.save()
        with self.assertRaisesMessage(ValidationError, "it stays"):
            GstRate.objects.get(pk=row.pk).delete()

    def test_an_untaken_rate_edited_waits_to_be_confirmed_and_deleted_asks_nothing(self):
        row = self.rate("6305", SEP_10, "18")
        row.rate_percent = D("12")
        row.save()
        row.refresh_from_db()
        self.assertIsNone(row.confirmed_on)
        row.delete()
        self.assertIsNone(rate_in_force("63053300", SEP_10))

    def test_an_hsn_is_digits(self):
        with self.assertRaisesMessage(ValidationError, "two to eight digits"):
            self.rate("63A5", SEP_10, "18")
