"""
O639, found by the mechanical half of shared rule D: a month's depreciation charged and a tax year's schedule
filed kept nothing they recorded. A charge saved with another amount read it beside an entry that posted the
first, and a filed year with another day than the one it was filed on. Core's kept_as_made keeps each, and still
lets through what their own methods write after: the disposal's reversal of a charge, a year withdrawn.
"""
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import DepreciationEntry
from .tax import TaxDepreciationYear
from .tests_posted_facts import MAR_31, CategoryMovedTestCase
from .tests_tax import YEAR, TaxDepreciationTestCase


class AChargeIsKeptAsChargedTests(CategoryMovedTestCase):
    def test_its_amount_stands_and_the_disposal_still_reverses_it(self):
        asset = self.lathe()
        asset.depreciate(through=MAR_31)
        charge = DepreciationEntry.objects.filter(asset=asset).order_by("period_end").last()
        for update_fields in (None, ["amount", "updated_at"]):
            with self.subTest(update_fields=update_fields):
                edited = DepreciationEntry.objects.get(pk=charge.pk)
                edited.amount = Decimal("1")
                with self.assertRaisesMessage(ValidationError, "is kept as it was made, and this would change its "
                                                               "amount"):
                    edited.save(update_fields=update_fields)
        with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted"):
            DepreciationEntry.objects.get(pk=charge.pk).delete()
        self.assertEqual(DepreciationEntry.objects.get(pk=charge.pk).amount, charge.amount)
        asset.dispose(on_date=datetime.date(2026, 3, 1))
        self.assertIsNotNone(DepreciationEntry.objects.get(pk=charge.pk).reversal_id)


class AFiledYearIsKeptAsFiledTests(TaxDepreciationTestCase):
    def test_its_filing_stands_and_it_is_still_withdrawn(self):
        self.the_year()
        self.confirm_all()
        year = TaxDepreciationYear.file(YEAR)
        edited = TaxDepreciationYear.objects.get(pk=year.pk)
        edited.filed_on = datetime.date(2020, 1, 1)
        with self.assertRaisesMessage(ValidationError, "is kept as it was made, and this would change its filed on"):
            edited.save()
        self.assertEqual(TaxDepreciationYear.objects.get(pk=year.pk).filed_on, year.filed_on)
        year.withdraw(note="Revised return")
        withdrawn = TaxDepreciationYear.objects.get(pk=year.pk)
        self.assertEqual((withdrawn.withdrawn_on is not None, withdrawn.note), (True, "Revised return"))
