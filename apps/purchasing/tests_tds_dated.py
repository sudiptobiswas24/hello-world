"""
L14: a TDS section's thresholds are dated, on the rate row (accounting.tds.TdsRate), and a bill is worked at the
row standing on its day. Every figure from calc_w3-gst/scenarios.py ("L14: TDS thresholds mid-year"):

  194C 2%: the old row from 1 Apr 2000 (one bill 30,000, the year 1,00,000); a new row from 15 Jun 2026 at
  (50,000, 2,00,000), test figures and not the law.
    contractor A, 10 Jun 2026, 40,000 -> 40,000 at 2% = 800 (old row)
    contractor A, 12 Jun 2026, 40,000, deducted after the 15 Jun row is entered -> 800 (old row)
    contractor B, 16 Jun 2026, 40,000 -> nothing (new row); under the old row it would have been 800
  194Q 0.1%: the old row's 50 lakh; a new row from 15 Jun 2026 at 1 crore.
    10 Jun, 30 lakh + 30 lakh -> 10 lakh over -> 1,000
    16 Jun, 30 lakh + 30 lakh, another vendor -> nothing

Refusals first, then the forward path, the edit path (a new row, never an edit of a taken one) and the delete path.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.accounting.models import PartyTaxProfile, TdsRate
from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .models import Bill
from .tests_tds import TdsTestCase

JUNE_10, JUNE_12, JUNE_15, JUNE_16 = (datetime.date(2026, 6, day) for day in (10, 12, 15, 16))


class DatedThresholdsCase(TdsTestCase):
    def party(self, code, section, pan, **profile):
        party = Party.objects.create(code=code, name=f"Vendor {code}")
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.VENDOR)
        PartyTaxProfile.objects.create(party=party, tds_section=section, pan=pan, **profile)
        return party

    def new_contract_row(self, confirmed=True):
        return TdsRate.objects.create(section=self.contract, applies_from=JUNE_15, rate_percent=Decimal("2"),
                                      no_pan_rate_percent=Decimal("20"), single_threshold=Decimal("50000"),
                                      annual_threshold=Decimal("200000"),
                                      confirmed_on=JUNE_15 if confirmed else None)


class RefusalTests(DatedThresholdsCase):
    def test_an_excess_section_row_without_the_years_threshold(self):
        with self.assertRaisesMessage(ValidationError, "give the year's threshold from 15 Jun 2026"):
            TdsRate.objects.create(section=self.goods, applies_from=JUNE_15, rate_percent=Decimal("0.1"),
                                   no_pan_rate_percent=Decimal("5"), single_threshold=Decimal("1"))

    def test_a_threshold_below_nothing(self):
        with self.assertRaisesMessage(ValidationError, "A threshold is nothing or more"):
            TdsRate.objects.create(section=self.contract, applies_from=JUNE_15, rate_percent=Decimal("2"),
                                   no_pan_rate_percent=Decimal("20"), single_threshold=Decimal("-1"))

    def test_the_thresholds_of_a_row_a_deduction_was_made_at_are_not_edited(self):
        vendor = self.party("V-A", self.contract, "AAAPA1234C")
        self.bill("40000", day=JUNE_10, vendor=vendor).deduct_tds()
        row = TdsRate.objects.get(pk=self.contract_rate.pk)
        row.single_threshold = Decimal("50000")
        with self.assertRaisesMessage(ValidationError, "Bills were deducted at this rate; a new rate is a new row"):
            row.save()
        with self.assertRaisesMessage(ValidationError, "Bills were deducted at this rate; it stays"):
            row.delete()

    def test_nor_those_a_deduction_at_a_partys_own_rate_was_worked_at(self):
        # A certificate's 1% names no row, but its base was worked at the row's thresholds (THRESHOLD_USES).
        vendor = self.party("V-O", self.contract, "AAAPO1234C", tds_rate_percent=Decimal("1"),
                            tds_rate_reference="Individual", tds_rate_basis="deductee")
        deduction = self.bill("40000", day=JUNE_10, vendor=vendor).deduct_tds()
        self.assertEqual((deduction.rate_id, deduction.base, deduction.amount),
                         (None, Decimal("40000.00"), Decimal("400.00")))
        row = TdsRate.objects.get(pk=self.contract_rate.pk)
        row.annual_threshold = Decimal("200000")
        with self.assertRaisesMessage(ValidationError, "a new rate is a new row"):
            row.save()

    def test_a_confirmation_that_read_other_thresholds(self):
        row = self.new_contract_row(confirmed=False)
        TdsRate.objects.filter(pk=row.pk).update(single_threshold=Decimal("60000"))
        seen = {"section_id": row.section_id, "applies_from": "2026-06-15", "rate_percent": "2",
                "no_pan_rate_percent": "20", "single_threshold": "50000", "annual_threshold": "200000"}
        with self.assertRaisesMessage(ValidationError, "single threshold"):
            TdsRate.objects.get(pk=row.pk).confirm(None, seen=seen)


class WorkedAtItsDaysRowTests(DatedThresholdsCase):
    def test_a_row_made_without_thresholds_takes_the_sections_and_keeps_them(self):
        row = TdsRate.objects.create(section=self.contract, applies_from=JUNE_15, rate_percent=Decimal("2"),
                                     no_pan_rate_percent=Decimal("20"))
        self.assertEqual((row.single_threshold, row.annual_threshold), (Decimal("30000"), Decimal("100000")))
        self.contract.single_threshold = Decimal("1")
        self.contract.save()
        row.refresh_from_db()
        self.assertEqual(row.single_threshold, Decimal("30000.00"))
        self.assertEqual(self.contract.thresholds_on(JUNE_16), (Decimal("30000.00"), Decimal("100000.00")))

    def test_a_bill_before_the_new_row_is_worked_at_the_old_one(self):
        vendor = self.party("V-A", self.contract, "AAAPA1234C")
        first = self.bill("40000", day=JUNE_10, vendor=vendor).deduct_tds()
        self.assertEqual((first.base, first.amount), (Decimal("40000.00"), Decimal("800.00")))
        second = self.bill("40000", day=JUNE_12, vendor=vendor)
        # The next budget's row is entered and confirmed after the 12 June bill posted: it never applies to it.
        self.new_contract_row()
        deduction = second.deduct_tds()
        self.assertEqual((deduction.base, deduction.amount, deduction.rate_id),
                         (Decimal("40000.00"), Decimal("800.00"), self.contract_rate.pk))

    def test_a_bill_on_or_after_it_is_worked_at_the_new_one(self):
        self.new_contract_row()
        vendor = self.party("V-B", self.contract, "AAAPB1234C")
        bill = self.bill("40000", day=JUNE_16, vendor=vendor)
        with self.assertRaisesMessage(ValidationError, "Nothing to deduct"):
            bill.deduct_tds()

    def test_194q_counts_the_year_past_its_days_limit(self):
        self.bill("3000000", day=JUNE_10)
        deduction = self.bill("3000000", day=JUNE_10).deduct_tds()
        self.assertEqual((deduction.base, deduction.amount), (Decimal("1000000.00"), Decimal("1000.00")))
        TdsRate.objects.create(section=self.goods, applies_from=JUNE_15, rate_percent=Decimal("0.1"),
                               no_pan_rate_percent=Decimal("5"), annual_threshold=Decimal("10000000"),
                               confirmed_on=JUNE_15)
        other = self.party("V-Q", self.goods, "AAACQ1234F")
        self.bill("3000000", day=JUNE_16, vendor=other)
        with self.assertRaisesMessage(ValidationError, "Nothing to deduct"):
            self.bill("3000000", day=JUNE_16, vendor=other).deduct_tds()

    def test_an_unconfirmed_new_row_refuses_the_bill_its_thresholds_tax(self):
        # Posting reads the row's thresholds to say a bill is taxed, and asks a confirmed rate of it (g22).
        row = self.new_contract_row(confirmed=False)
        vendor = self.party("V-U", self.contract, "AAAPU1234C")
        with self.assertRaisesMessage(ValidationError, "no confirmed 194C rate stands on 16 Jun 2026"):
            self.bill("60000", day=JUNE_16, vendor=vendor)
        # Under its 50,000 it needs none: the old row's 30,000 is not read on the 16th.
        self.assertTrue(Bill.objects.filter(pk=self.bill("40000", day=JUNE_16, vendor=vendor).pk, posted=True).exists())
        self.assertIsNone(row.confirmed_on)


class EditAndDeletePathTests(DatedThresholdsCase):
    def test_an_untaken_row_edited_waits_to_be_confirmed_again(self):
        row = self.new_contract_row()
        row.single_threshold = Decimal("45000")
        row.save()
        row.refresh_from_db()
        self.assertEqual((row.single_threshold, row.confirmed_on), (Decimal("45000.00"), None))

    def test_an_untaken_row_is_deleted_and_the_old_one_stands_again(self):
        row = self.new_contract_row()
        row.delete()
        self.assertEqual(self.contract.thresholds_on(JUNE_16), (Decimal("30000.00"), Decimal("100000.00")))

    def test_a_confirmation_from_a_caller_that_names_no_thresholds_is_taken(self):
        # An older caller, written before the thresholds were dated, is not refused for not knowing them.
        row = self.new_contract_row(confirmed=False)
        row.confirm(None, seen={"section_id": row.section_id, "applies_from": "2026-06-15", "rate_percent": "2",
                                "no_pan_rate_percent": "20"})
        self.assertIsNotNone(TdsRate.objects.get(pk=row.pk).confirmed_on)
