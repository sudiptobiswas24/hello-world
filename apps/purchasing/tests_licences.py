"""
Advance Authorisation and EPCG licences (L37): the obligation read off its rule, the bills of entry under it with the
duty they did not pay, the exports that discharge it, the list of obligations near their end, the licence redeemed and
reopened, and basic customs duty paid from a RoDTEP scrip and reversed.

Every figure is worked in /home/user/work/calc_w3-trade/l37_scenarios.py (D, E, F, G). The import is tests_imports'
USD 50,000 of polymer (assessable 24,08,150.94 and 19,70,305.31 at 84.10, 43,000 kg); the exports are 1,000 kg and
2,000 kg of sacks at USD 1.37 a kg, FOB at the customs rate 82.90: 1,13,573.00 and 2,27,146.00, shipped on 14 and 16
September 2026.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import tag

from apps.accounting.models import Account, AccountType, PartyTaxProfile
from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.core.tests_squash_guard import ThroughTheSquashCase
from apps.inventory.models import Item

from .imports import BillOfEntry, EntryStatus
from .licences import RULES, BillScripPayment, Licence, LicenceExport, ObligationRule, obligations, pay_duty_with_scrip
from .models import Bill, bills_still_owed
from .tests_imports import ImportPlantTestCase

D = Decimal
ISSUED = datetime.date(2026, 9, 1)
SEP_10 = datetime.date(2026, 9, 10)
SEP_14 = datetime.date(2026, 9, 14)
SEP_16 = datetime.date(2026, 9, 16)
SEP_20 = datetime.date(2026, 9, 20)
BE_DAY = datetime.date(2026, 10, 6)


class LicenceTestCase(ImportPlantTestCase):
    def setUp(self):
        super().setUp()
        # Loaded by purchasing 0002_squashed_2026_special; the fast test settings build the tables without running
        # it.
        for rule in RULES:
            ObligationRule.objects.get_or_create(kind=rule["kind"], valid_from=rule["valid_from"], defaults=rule)
        self.ar = Account.objects.create(code="1100", name="Debtors", account_type=AccountType.ASSET)
        self.revenue = Account.objects.create(code="4000", name="Sales", account_type=AccountType.INCOME)
        self.sack = Item.objects.create(sku="SACK", name="Woven sack", uom=self.kg, hsn_code="63053300")
        self.abroad = Party.objects.create(code="GULF", name="Gulf Packaging LLC", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.abroad, role=PartyRole.CUSTOMER)
        PartyTaxProfile.objects.create(party=self.abroad, gst_registration="overseas")

    def advance(self, number="0310123456", **more):
        """EO 50,000 kg and 75,00,000.00 FOB; inputs of 52,000 kg and 60,00,000.00 CIF; issued 1 September 2026."""
        fields = {"kind": "advance", "number": number, "issued_on": ISSUED, "port_code": "INCCU1",
                  "export_product": "PP woven sacks", "eo_value": D("7500000.00"), "eo_quantity": D("50000"),
                  "eo_unit": self.kg, "import_cif": D("6000000.00"), "import_quantity": D("52000"),
                  "import_unit": self.kg} | more
        return Licence.objects.create(**fields)

    def epcg(self, number="0330123456", **more):
        return Licence.objects.create(**{"kind": "epcg", "number": number, "issued_on": ISSUED, "port_code": "INCCU1",
                                         "duty_saved_authorised": D("500000.00")} | more)

    def entry(self, licence=None, be_number="4417823"):
        entry = BillOfEntry.objects.create(
            be_number=be_number, be_date=BE_DAY, port_code="INCCU1", currency=self.usd, customs_rate=D("84.1000"),
            freight=D("1500.00"), insurance=None, bcd_rate=D("7.5"), customs_party=self.customs,
            payable_account=self.duty_payable, duty_account=self.duty, igst_account=self.igst_in, licence=licence)
        entry.clear_receipt(self.receipt_a, self.bill)
        entry.clear_receipt(self.receipt_b, self.bill)
        return entry

    def shipped(self, quantity="1000", number="1234567", day=SEP_14, filed_under="advance"):
        """An export of sacks at USD 1.37 a kg, invoiced on 10 September, with its shipping bill at 82.90."""
        from apps.sales.exports import ShippingBill
        from apps.sales.models import Invoice, InvoiceLine
        from apps.sales.tests_base import port_for

        invoice = Invoice.objects.create(customer=self.abroad, invoice_date=SEP_10, receivable_account=self.ar,
                                         currency=self.usd, port_address=port_for(self.abroad))
        InvoiceLine.objects.create(invoice=invoice, item=self.sack, quantity=D(quantity), unit_price=D("1.37"),
                                   revenue_account=self.revenue)
        invoice.post()
        return ShippingBill.objects.create(invoice=invoice, sb_number=number, sb_date=day, port_code="INCCU1",
                                           fob=D(quantity) * D("1.37"), customs_rate=D("82.90"),
                                           filed_under=filed_under)

    def discharge(self, licence, bill, quantity="1000", **more):
        return LicenceExport.objects.create(licence=licence, shipping_bill=bill,
                                            quantity=D(quantity) if quantity else None, **more)


class TheLicenceTests(LicenceTestCase):
    def test_its_obligation_read_off_the_rule_in_force_when_issued(self):
        """E0, F0: an AA of 1 Sep 2026 exports by 1 Mar 2028; EPCG six times by 1 Sep 2032, half by 1 Sep 2030."""
        advance = self.advance()
        self.assertEqual((advance.eo_ends, advance.multiple, advance.first_block_ends, advance.rule.months),
                         (datetime.date(2028, 3, 1), None, None, 18))
        epcg = self.epcg()
        self.assertEqual((epcg.eo_ends, epcg.multiple, epcg.first_block_ends, epcg.first_block_percent),
                         (datetime.date(2032, 9, 1), D("6.00"), datetime.date(2030, 9, 1), D("50.00")))
        position = epcg.position(as_of=datetime.date(2026, 12, 1))
        self.assertEqual((position["obligation_value"], position["first_block_due"], position["value_left"]),
                         (D("3000000.00"), D("1500000.00"), D("3000000.00")))
        extended = self.advance(number="0310123457", eo_ends=datetime.date(2028, 9, 1),
                                extension_reference="DGFT/KOL/2028/114")
        self.assertEqual(extended.eo_ends, datetime.date(2028, 9, 1))
        rule = ObligationRule.objects.get(kind="advance")
        rule.months = 24
        with self.assertRaisesMessage(ValidationError, "was issued under this rule: it is not changed"):
            rule.save()
        with self.assertRaisesMessage(ValidationError, "was issued under this rule: it is not deleted"):
            rule.delete()

    def test_refused_as_it_is_entered(self):
        """L1-L6."""
        with self.assertRaisesMessage(ValidationError, "An authorisation number is its ten digits"):
            self.advance(number="31012345")
        with self.assertRaisesMessage(ValidationError, "Give the FOB value the authorisation has to export"):
            self.advance(eo_value=None)
        with self.assertRaisesMessage(ValidationError, "not a multiple of duty"):
            self.advance(duty_saved_authorised=D("100000"))
        with self.assertRaisesMessage(ValidationError, "Give the duty saved the EPCG licence states"):
            self.epcg(duty_saved_authorised=None)
        with self.assertRaisesMessage(ValidationError, "it names no value, quantity or inputs of its own"):
            self.epcg(eo_value=D("100000"))
        with self.assertRaisesMessage(ValidationError, "Say what the quantity is in"):
            self.advance(eo_unit=None)
        with self.assertRaisesMessage(ValidationError, "No rule says how long an Advance Authorisation issued on "
                                                       "01 Mar 2023 has to export"):
            self.advance(issued_on=datetime.date(2023, 3, 1))
        with self.assertRaisesMessage(ValidationError, "The obligation ends after the licence was issued"):
            self.advance(eo_ends=ISSUED)
        self.assertFalse(Licence.objects.exists())


class UnderTheLicenceTests(LicenceTestCase):
    def test_a_bill_of_entry_under_an_advance_authorisation_pays_nothing(self):
        """D: nothing assessed, no duty bill; foregone 3,28,384 + 32,838 + 8,53,142 = 12,14,364; voided, gone."""
        self.import_order()
        licence = self.advance()
        entry = self.entry(licence)
        entry.post()
        entry.refresh_from_db()
        self.assertEqual((entry.status, entry.duty_bill, entry.number[:4]), (EntryStatus.POSTED, None, "BOE-"))
        lines = entry.lines_in_order()
        self.assertEqual([(l.bcd, l.sws, l.igst) for l in lines], [(D("0"), D("0"), D("0"))] * 2)
        self.assertEqual([(l.bcd_foregone, l.sws_foregone, l.igst_foregone) for l in lines],
                         [(D("180611"), D("18061"), D("469228")), (D("147773"), D("14777"), D("383914"))])
        self.assertEqual((self.balance(self.duty_payable), self.balance(self.igst_in)), (D("0"), D("0")))
        position = Licence.objects.get(pk=licence.pk).position(as_of=datetime.date(2026, 12, 1))
        self.assertEqual((position["imported_cif"], position["imported_quantity"], position["duty_saved"]),
                         (D("4378456.25"), D("43000"), D("1214364")))
        self.assertEqual((licence.import_cif - position["imported_cif"], licence.import_quantity -
                          position["imported_quantity"]), (D("1621543.75"), D("9000")))
        with self.assertRaisesMessage(ValidationError, "its kind and date of issue stand"):
            licence.issued_on = datetime.date(2026, 8, 31)
            licence.save()
        with self.assertRaisesMessage(ValidationError, "Imports or exports are recorded under"):
            Licence.objects.get(pk=licence.pk).delete()
        entry.void(on_date=BE_DAY, reason="Filed against the wrong licence")
        self.assertEqual(Licence.objects.get(pk=licence.pk).imported()["cif"], D("0"))

    def test_igst_paid_where_the_licence_exempts_duty_alone(self):
        """D: IGST 4,33,467 + 3,54,655 = 7,88,122 paid on the duty bill; 65,020 of it foregone; 4,26,242 in all."""
        self.import_order()
        licence = self.advance(exempts_igst=False)
        entry = self.entry(licence)
        entry.post()
        lines = entry.lines_in_order()
        self.assertEqual([l.igst for l in lines], [D("433467"), D("354655")])
        self.assertEqual([l.igst_foregone for l in lines], [D("35761"), D("29259")])
        self.assertEqual(entry.duty_bill.total(), D("788122.00"))
        self.assertEqual((self.balance(self.duty_payable), self.balance(self.igst_in)),
                         (D("-788122.00"), D("788122.00")))
        self.assertFalse(entry.landings.exists())
        self.assertEqual(licence.imported()["duty_saved"], D("426242"))

    def test_the_inputs_held_within_the_licence(self):
        """E: CIF and quantity caps, the unit, the dates, a redeemed licence; nothing posted."""
        self.import_order()
        licence = self.advance(import_cif=D("4000000.00"))
        entry = self.entry(licence)
        with self.assertRaisesMessage(ValidationError, "allows inputs of 4000000.00 CIF; 0 is cleared under it, and "
                                                       "this bill of entry's 4378456.25 would take it past"):
            entry.post()
        Licence.objects.filter(pk=licence.pk).update(import_cif=D("6000000.00"), import_quantity=D("40000"))
        with self.assertRaisesMessage(ValidationError, "allows 40000 kg of inputs; 0 is cleared under it, and this "
                                                       "bill of entry's 43000 would take it past"):
            BillOfEntry.objects.get(pk=entry.pk).post()
        Licence.objects.filter(pk=licence.pk).update(import_quantity=D("52000"), import_unit=self.nos)
        with self.assertRaisesMessage(ValidationError, "counts its inputs in nos"):
            BillOfEntry.objects.get(pk=entry.pk).post()
        Licence.objects.filter(pk=licence.pk).update(import_unit=self.kg, imports_until=datetime.date(2026, 10, 5))
        with self.assertRaisesMessage(ValidationError, "05 Oct 2026"):
            BillOfEntry.objects.get(pk=entry.pk).save()
        self.assertEqual(BillOfEntry.objects.get(pk=entry.pk).status, EntryStatus.DRAFT)
        self.assertEqual(self.balance(self.duty_payable), D("0"))

    def reassessment(self, old, licence, rate="84.1000"):
        """Customs re-assess BE 4417823 (the number stays): the same two receipts, at `rate`."""
        new = BillOfEntry.objects.create(
            be_number=old.be_number, be_date=old.be_date, port_code="INCCU1", currency=self.usd,
            customs_rate=D(rate), freight=D("1500.00"), insurance=None, bcd_rate=D("7.5"),
            customs_party=self.customs, payable_account=self.duty_payable, duty_account=self.duty,
            igst_account=self.igst_in, licence=licence, supersedes=old)
        new.clear_receipt(self.receipt_a, self.bill)
        new.clear_receipt(self.receipt_b, self.bill)
        return new

    def test_a_reassessment_is_not_counted_beside_what_it_replaces(self):
        """
        Review A: the AA allows 60,00,000.00 CIF and 52,000 kg. BE 4417823 cleared 43,78,456.25 and 43,000 kg; its
        re-assessment clears the same goods, so the licence has 0 cleared beside it: 0 + 43,78,456.25 and 0 + 43,000
        are inside both caps. Posted, the old BE is superseded and the licence counts the goods once. Counting the
        old one too (43,78,456.25 + 43,78,456.25 = 87,56,912.50) refused it, and every BE above half a cap.
        """
        self.import_order()
        licence = self.advance()
        old = self.entry(licence)
        old.post()
        # Refused still past the cap on its own: re-assessed at 120.0000, USD 52,062.50 is 62,47,500.00; nothing else
        # is cleared under the licence beside it.
        too_high = self.reassessment(old, licence, rate="120.0000")
        with self.assertRaisesMessage(ValidationError, "allows inputs of 6000000.00 CIF; 0 is cleared under it, and "
                                                       "this bill of entry's 6247500.00 would take it past"):
            too_high.post()
        self.assertEqual(BillOfEntry.objects.get(pk=old.pk).status, EntryStatus.POSTED)
        BillOfEntry.objects.get(pk=too_high.pk).delete()
        new = self.reassessment(old, licence)
        new.post()
        self.assertEqual((BillOfEntry.objects.get(pk=old.pk).status, BillOfEntry.objects.get(pk=new.pk).status),
                         (EntryStatus.SUPERSEDED, EntryStatus.POSTED))
        imported = Licence.objects.get(pk=licence.pk).imported()
        self.assertEqual((imported["cif"], imported["quantity"], imported["entries"]),
                         (D("4378456.25"), D("43000"), 1))


class EditedUnderWhatIsRecordedTests(LicenceTestCase):
    def edited(self, licence, **fields):
        row = Licence.objects.get(pk=licence.pk)
        for name, value in fields.items():
            setattr(row, name, value)
        row.save()
        return Licence.objects.get(pk=licence.pk)

    def test_its_units_caps_and_counted_quantity_stand(self):
        """
        Review D: BE 4417823 cleared 43,000 kg at 43,78,456.25 CIF and 1,000 kg is discharged. Its units stand (each
        refused alone); the CIF cap not below 43,78,456.25, the quantity cap not below 43,000 kg; the obligation keeps
        counting a quantity while an export carries one. Exactly what is cleared, and a raised cap, are kept.
        Before, kg read as nos (43,000 nos imported) and a cap of 10,00,000.00 stood under 43,78,456.25 cleared.
        """
        self.import_order()
        licence = self.advance()
        self.entry(licence).post()
        self.discharge(licence, self.shipped())
        with self.assertRaisesMessage(ValidationError, "counted in its units: they stand"):
            self.edited(licence, import_unit=self.nos)
        with self.assertRaisesMessage(ValidationError, "counted in its units: they stand"):
            self.edited(licence, eo_unit=self.nos)
        with self.assertRaisesMessage(ValidationError, "4378456.25 CIF is cleared under Advance Authorisation "
                                                       "0310123456 already: its cap is not set below it"):
            self.edited(licence, import_cif=D("1000000.00"))
        with self.assertRaisesMessage(ValidationError, "4378456.25 CIF is cleared"):
            self.edited(licence, import_cif=D("4378456.24"))
        with self.assertRaisesMessage(ValidationError, "43000 kg of inputs is cleared under"):
            self.edited(licence, import_quantity=D("42999"))
        with self.assertRaisesMessage(ValidationError, "with a quantity: whether its obligation counts one stands"):
            self.edited(licence, eo_quantity=None)
        stood = Licence.objects.get(pk=licence.pk)
        self.assertEqual((stood.import_unit, stood.eo_unit, stood.import_cif, stood.import_quantity, stood.eo_quantity),
                         (self.kg, self.kg, D("6000000.00"), D("52000"), D("50000")))
        self.assertEqual((stood.position()["imported_quantity"], stood.position()["discharged_quantity"]),
                         (D("43000"), D("1000")))
        kept = self.edited(licence, import_cif=D("4378456.25"), import_quantity=D("43000"))
        self.assertEqual((kept.import_cif, kept.import_quantity), (D("4378456.25"), D("43000")))
        self.assertEqual(self.edited(licence, import_cif=D("7000000.00")).import_cif, D("7000000.00"))

    def test_a_quantity_cap_added_reads_the_unit_the_goods_cleared_in(self):
        """Inputs capped by value alone, in nos: BE 4417823's kg posted unasked; a cap on nos is then refused."""
        self.import_order()
        licence = self.advance(import_quantity=None, import_unit=self.nos)
        self.entry(licence).post()
        with self.assertRaisesMessage(ValidationError, "cleared goods under Advance Authorisation 0310123456 in kg: its "
                                                       "inputs are not counted in nos"):
            self.edited(licence, import_quantity=D("52000"))
        self.assertIsNone(Licence.objects.get(pk=licence.pk).import_quantity)

    def test_before_anything_is_recorded_it_is_typed_again_freely(self):
        licence = self.advance()
        typed = self.edited(licence, import_unit=self.nos, eo_unit=self.nos, import_cif=D("1000000.00"),
                            eo_quantity=None)
        self.assertEqual((typed.import_unit, typed.eo_unit, typed.import_cif, typed.eo_quantity),
                         (self.nos, self.nos, D("1000000.00"), None))


class DischargedTests(LicenceTestCase):
    def test_the_exports_that_discharge_it(self):
        """E: 3,40,719.00 and 3,000 kg discharged; 71,59,281.00 and 47,000 kg left; value addition -92.22%."""
        self.import_order()
        licence = self.advance()
        self.entry(licence).post()
        first = self.discharge(licence, self.shipped())
        second = self.discharge(licence, self.shipped("2000", number="1234568", day=SEP_16), quantity="2000")
        self.assertEqual((first.fob_inr, second.fob_inr), (D("113573.00"), D("227146.00")))
        position = Licence.objects.get(pk=licence.pk).position(as_of=datetime.date(2028, 1, 15))
        self.assertEqual((position["discharged_value"], position["discharged_quantity"], position["value_left"],
                          position["quantity_left"], position["value_addition"], position["days_left"],
                          position["met"]),
                         (D("340719.00"), D("3000"), D("7159281.00"), D("47000"), D("-92.22"), 46, False))

    def test_refused_against_the_licence(self):
        """E: the SB's licence kind, its FOB, its date, more than it is worth, the quantity, a change."""
        licence = self.advance()
        with self.assertRaisesMessage(ValidationError, "SB 1234567 was not filed under an Advance Authorisation"):
            self.discharge(licence, self.shipped(filed_under=""))
        bare = self.shipped(number="1234568")
        type(bare).objects.filter(pk=bare.pk).update(fob=None, customs_rate=None)
        with self.assertRaisesMessage(ValidationError, "Type the FOB value and the customs rate on SB 1234568 first"):
            self.discharge(licence, type(bare).objects.get(pk=bare.pk))
        later = self.advance(number="0310123457", issued_on=datetime.date(2026, 9, 15))
        bill = self.shipped(number="1234569")
        with self.assertRaisesMessage(ValidationError, "SB 1234569 is dated 14 Sep 2026, before Advance Authorisation "
                                                       "0310123457 was issued"):
            self.discharge(later, bill)
        with self.assertRaisesMessage(ValidationError, "is worth 113573.00 FOB in rupees, 113573.00 of it not counted"):
            self.discharge(licence, bill, fob_inr=D("113573.01"))
        with self.assertRaisesMessage(ValidationError, "Say how many kg of Advance Authorisation 0310123456's "
                                                       "product SB 1234569"):
            self.discharge(licence, bill, quantity=None)
        with self.assertRaisesMessage(ValidationError, "SB 1234569 shipped 1000 kg; 0 of it is counted under another "
                                                       "licence"):
            self.discharge(licence, bill, quantity="1000.001")
        done = self.discharge(licence, bill)
        done.licence = later
        with self.assertRaisesMessage(ValidationError, "An export stays on its licence and shipping bill"):
            done.save()
        bill.refresh_from_db()
        bill.fob = D("1000.00")
        with self.assertRaisesMessage(ValidationError, "stands on SB 1234569"):
            bill.save()
        epcg = self.epcg()
        with self.assertRaisesMessage(ValidationError, "obligation counts value alone"):
            self.discharge(epcg, self.shipped(number="1234570", filed_under="epcg"))
        LicenceExport.objects.get(pk=done.pk).delete()
        bill.refresh_from_db()
        bill.fob = D("1000.00")
        bill.save()
        self.assertEqual(bill.fob_inr(), D("82900.00"))

    def test_redeemed_once_met_and_reopened(self):
        """E6, G5: EO 3,000 kg and 3,00,000.00: short 1,86,427.00 and 2,000 kg after export 1; met after export 2."""
        licence = self.advance(eo_value=D("300000.00"), eo_quantity=D("3000"))
        self.discharge(licence, self.shipped())
        with self.assertRaisesMessage(ValidationError, "is 186427.00 FOB in rupees and 2000 kg short of its "
                                                       "obligation: it is not redeemed"):
            licence.redeem(eodc_number="EODC/KOL/2026/0042", on_date=datetime.date(2026, 12, 1))
        second = self.discharge(licence, self.shipped("2000", number="1234568", day=SEP_16), quantity="2000")
        licence = Licence.objects.get(pk=licence.pk)
        with self.assertRaisesMessage(ValidationError, "Give the number of the discharge certificate"):
            licence.redeem(on_date=datetime.date(2026, 12, 1))
        licence.redeem(eodc_number="EODC/KOL/2026/0042", on_date=datetime.date(2026, 12, 1))
        licence.refresh_from_db()
        self.assertEqual((licence.status, licence.eodc_number, licence.redeemed_on),
                         ("redeemed", "EODC/KOL/2026/0042", datetime.date(2026, 12, 1)))
        self.assertEqual(obligations(as_of=datetime.date(2028, 2, 1)), [])
        with self.assertRaisesMessage(ValidationError, "is redeemed: its exports stand. Reopen it first."):
            LicenceExport.objects.get(pk=second.pk).delete()
        with self.assertRaisesMessage(ValidationError, "is redeemed: reopen it to change it"):
            licence.export_product = "Sacks"
            licence.save()
        with self.assertRaisesMessage(ValidationError, "Say why it is reopened"):
            Licence.objects.get(pk=licence.pk).reopen()
        Licence.objects.get(pk=licence.pk).reopen(reason="Certificate withdrawn by DGFT")
        licence.refresh_from_db()
        self.assertEqual((licence.status, licence.eodc_number, licence.reopened_because),
                         ("open", "", "Certificate withdrawn by DGFT"))
        LicenceExport.objects.get(pk=second.pk).delete()
        self.assertEqual(licence.position()["value_left"], D("186427.00"))


class NearTheEndTests(LicenceTestCase):
    def test_an_obligation_near_its_end_is_listed(self):
        """E: 46 days to 1 Mar 2028 on 15 Jan 2028, listed; 91 days on 1 Dec 2027, not listed (within 90)."""
        licence = self.advance()
        self.discharge(licence, self.shipped())
        rows = obligations(as_of=datetime.date(2028, 1, 15))
        self.assertEqual([(row["number"], row["what"], row["due"], row["days_to_due"], row["value_left"],
                           row["quantity_left"]) for row in rows],
                         [("0310123456", "obligation", datetime.date(2028, 3, 1), 46, D("7386427.00"), D("49000"))])
        self.assertEqual(obligations(as_of=datetime.date(2027, 12, 1)), [])
        self.assertEqual(len(obligations(as_of=datetime.date(2027, 12, 1), within_days=91)), 1)

    def test_the_epcg_first_block_is_listed_before_its_end(self):
        """G3, G4: first block 15,00,000.00 short 13,86,427.00; 62 days to 1 Sep 2030 on 1 Jul 2030; 91 on 2 Jun."""
        licence = self.epcg()
        self.discharge(licence, self.shipped(filed_under="epcg"), quantity=None)
        rows = obligations(as_of=datetime.date(2030, 7, 1))
        self.assertEqual([(row["what"], row["due"], row["days_to_due"], row["first_block_due"],
                           row["first_block_short"], row["value_left"]) for row in rows],
                         [("first block", datetime.date(2030, 9, 1), 62, D("1500000.00"), D("1386427.00"),
                           D("2886427.00"))])
        self.assertEqual(obligations(as_of=datetime.date(2030, 6, 2)), [])

    def test_the_epcg_obligation_from_the_duty_its_imports_saved(self):
        """F: 12,14,364 saved, six times 72,86,184.00; first block 36,43,092.00, short 35,29,519.00 after export 1."""
        self.import_order()
        licence = self.epcg()
        self.entry(licence).post()
        self.discharge(licence, self.shipped(filed_under="epcg"), quantity=None)
        position = Licence.objects.get(pk=licence.pk).position(as_of=datetime.date(2030, 7, 1))
        self.assertEqual((position["duty_saved"], position["obligation_value"], position["first_block_due"],
                          position["first_block_short"]),
                         (D("1214364"), D("7286184.00"), D("3643092.00"), D("3529519.00")))


class ScripPaysDutyTests(LicenceTestCase):
    def setUp(self):
        super().setUp()
        from apps.sales.incentives import ExportIncentive, IncentiveRate, IncentiveScrip, ScripLine
        from apps.sales.sales_settings import SalesSettings

        def account(code, kind):
            return Account.objects.create(code=code, name=code, account_type=kind)

        self.rodtep_due, self.scrips = account("1330", AccountType.ASSET), account("1335", AccountType.ASSET)
        settings = SalesSettings.get()
        settings.rodtep_receivable_account, settings.rodtep_scrip_account = self.rodtep_due, self.scrips
        settings.export_incentive_income_account = account("4950", AccountType.INCOME)
        settings.save()
        IncentiveRate.objects.create(scheme="rodtep", tariff_code="63053300", valid_from=datetime.date(2026, 4, 1),
                                     rate_percent=D("1.40"), cap_per_unit=D("2.50"), cap_unit="kg",
                                     citation="Test figure")
        incentive = ExportIncentive.objects.create(shipping_bill=self.shipped("2000", filed_under=""),
                                                   scheme="rodtep", quantity=D("2000"), booked_on=SEP_14)
        self.scrip = IncentiveScrip.objects.create(scrip_number="RD2026000123", scrip_date=SEP_20,
                                                   expires_on=datetime.date(2027, 9, 19))
        ScripLine.objects.create(scrip=self.scrip, incentive=incentive)
        self.scrip.credit()

    def test_basic_duty_paid_from_the_scrip_and_reversed(self):
        """G6: 2,000.00 of the 3,180.00 scrip pays duty: the bill owes 12,12,364.00 and the scrip holds 1,180.00."""
        self.import_order()
        entry = self.entry()
        entry.post()
        duty_bill = entry.duty_bill
        with self.assertRaisesMessage(ValidationError, "is not a bill of entry's duty bill"):
            pay_duty_with_scrip(self.bill, self.scrip, D("2000"), on_date=BE_DAY)
        with self.assertRaisesMessage(ValidationError, "was assessed on 06 Oct 2026"):
            pay_duty_with_scrip(duty_bill, self.scrip, D("2000"), on_date=datetime.date(2026, 10, 5))
        with self.assertRaisesMessage(ValidationError, "has 3180.00 left"):
            pay_duty_with_scrip(duty_bill, self.scrip, D("3180.01"), on_date=BE_DAY)
        paid = pay_duty_with_scrip(duty_bill, self.scrip, D("2000.00"), on_date=BE_DAY)
        duty_bill = Bill.objects.get(pk=duty_bill.pk)
        self.assertEqual((duty_bill.amount_due(), duty_bill.amount_paid_by_scrip(), self.scrip.balance()),
                         (D("1212364.00"), D("2000.00"), D("1180.00")))
        self.assertEqual((self.balance(self.duty_payable), self.balance(self.scrips)),
                         (D("-1212364.00"), D("1180.00")))
        self.assertEqual(list(bills_still_owed(Bill.objects.filter(pk=duty_bill.pk))), [duty_bill])
        with self.assertRaisesMessage(ValidationError, "paid duty on"):
            BillOfEntry.objects.get(pk=entry.pk).void(on_date=BE_DAY, reason="Re-assessed")
        with self.assertRaisesMessage(ValidationError, "is booked: reverse it"):
            paid.delete()
        paid.reverse(on_date=datetime.date(2026, 10, 7))
        duty_bill = Bill.objects.get(pk=duty_bill.pk)
        self.assertEqual((duty_bill.amount_due(), self.scrip.balance(), self.balance(self.duty_payable)),
                         (D("1214364.00"), D("3180.00"), D("-1214364.00")))
        BillOfEntry.objects.get(pk=entry.pk).void(on_date=datetime.date(2026, 10, 7), reason="Re-assessed")

    def duty_bill_for_a_customs_house_in_dollars(self):
        """A customs party carrying a foreign default currency, as O966 found possible: its entry posted on 6 Oct."""
        self.customs.default_currency = self.usd
        self.customs.save()
        self.import_order()
        entry = self.entry()
        entry.post()
        return Bill.objects.get(pk=entry.duty_bill_id)

    def test_a_duty_bill_is_in_rupees_and_no_restatement_refuses_it(self):
        """
        O966: the duty bill is raised in rupees, rate 1, whatever the customs party's default, so a restatement of
        8 Oct (the overseas supplier's dollars open) leaves the scrip's payment and its take-back of 7 Oct alone (the
        review, F2): 2,000.00 paid and taken back, the bill owing 12,14,364.00 again and the scrip 3,180.00.
        """
        from apps.accounting.restatement import Restatement

        duty_bill = self.duty_bill_for_a_customs_house_in_dollars()
        self.assertEqual((duty_bill.currency, duty_bill.exchange_rate, duty_bill.amount_due()),
                         (self.inr, D("1"), D("1214364.00")))
        Restatement.make(datetime.date(2026, 10, 8))
        paid = pay_duty_with_scrip(duty_bill, self.scrip, D("2000.00"), on_date=datetime.date(2026, 10, 7))
        self.assertEqual((Bill.objects.get(pk=duty_bill.pk).amount_due(), self.scrip.balance()),
                         (D("1212364.00"), D("1180.00")))
        paid.reverse(on_date=datetime.date(2026, 10, 7))
        self.assertEqual((Bill.objects.get(pk=duty_bill.pk).amount_due(), self.scrip.balance()),
                         (D("1214364.00"), D("3180.00")))

    def test_a_dollar_duty_bill_raised_before_o966_is_paid_and_taken_back_after_the_restatement(self):
        """
        O881, the review's F2: a duty bill posted before O966's fix in a customs party's dollars stays as posted, and
        a restatement of 8 Oct valued it. The scrip pays none of it on 7 Oct, and the payment of 6 Oct is not taken
        back on 7 Oct: nothing reversed, the bill and the scrip as they were. Taken back on 9 Oct, it is.
        """
        from apps.accounting.restatement import Restatement

        duty_bill = self.duty_bill_for_a_customs_house_in_dollars()
        Bill.objects.filter(pk=duty_bill.pk).update(currency=self.usd)  # as raised before O966's fix
        paid = pay_duty_with_scrip(duty_bill, self.scrip, D("2000.00"), on_date=BE_DAY)
        restated = Restatement.make(datetime.date(2026, 10, 8))
        refused = "restated the foreign balances as they stood on 08-10-2026"
        owed = Bill.objects.get(pk=duty_bill.pk).amount_due()

        def as_it_was():
            self.assertEqual((Bill.objects.get(pk=duty_bill.pk).amount_due(), self.scrip.balance(),
                              BillScripPayment.objects.count()), (owed, D("1180.00"), 1))
            self.assertIsNone(BillScripPayment.objects.get(pk=paid.pk).use.reversed_entry_id)

        with self.assertRaisesMessage(ValidationError, refused):
            pay_duty_with_scrip(duty_bill, self.scrip, D("500.00"), on_date=datetime.date(2026, 10, 7))
        as_it_was()
        with self.assertRaisesMessage(ValidationError, f"is not taken back on 2026-10-07: {restated.number} {refused}"):
            BillScripPayment.objects.get(pk=paid.pk).reverse(on_date=datetime.date(2026, 10, 7))
        as_it_was()
        BillScripPayment.objects.get(pk=paid.pk).reverse(on_date=datetime.date(2026, 10, 9))
        self.assertEqual((Bill.objects.get(pk=duty_bill.pk).amount_due(), self.scrip.balance()),
                         (owed + D("2000.00"), D("3180.00")))

    def test_a_scrip_pays_no_igst(self):
        """G7: under an AA not exempting IGST, the duty bill is IGST alone and no scrip pays it."""
        self.import_order()
        entry = self.entry(self.advance(exempts_igst=False))
        entry.post()
        with self.assertRaisesMessage(ValidationError, "assessed basic customs duty of 0.00, 0.00 of it not yet paid by "
                                                       "scrip"):
            pay_duty_with_scrip(entry.duty_bill, self.scrip, D("100"), on_date=BE_DAY)
        self.assertFalse(BillScripPayment.objects.exists())

    def test_the_sales_side_cannot_reverse_or_spend_it(self):
        from apps.sales.incentives import spend_on_duty

        self.import_order()
        entry = self.entry()
        entry.post()
        paid = pay_duty_with_scrip(entry.duty_bill, self.scrip, D("1000"), on_date=BE_DAY)
        rep = self.client_as("AR Manager")
        answer = rep.post(f"/api/sales/scrip-uses/{paid.use_id}/reverse/", {}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertIn("reversed on the bill of entry", str(answer.data))
        with self.assertRaisesMessage(ValidationError, "from the bill of entry"):
            spend_on_duty(self.scrip, D("10"), BE_DAY, self.duty_payable, self.customs)


class LicenceApiTests(LicenceTestCase):
    def test_accounts_payable_keep_the_licence_and_others_read_or_nothing(self):
        ap = self.client_as("AP Manager")
        answer = ap.post("/api/purchasing/licences/", {
            "kind": "advance", "number": "0310123456", "issued_on": "2026-09-01", "port_code": "inccu1",
            "eo_value": "300000.00", "eo_quantity": "3000", "eo_unit": self.kg.pk}, format="json")
        self.assertEqual(answer.status_code, 201, answer.data)
        shown = answer.json()
        self.assertEqual((shown["eo_ends"], shown["port_code"], shown["obligation_value"], shown["value_left"],
                          shown["met"]), ("2028-03-01", "INCCU1", "300000.00", "300000.00", False))
        licence = shown["id"]
        bill = self.shipped()
        export = ap.post("/api/purchasing/licence-exports/", {"licence": licence, "shipping_bill": bill.pk,
                                                              "quantity": "1000"}, format="json")
        self.assertEqual((export.status_code, export.json()["fob_inr"]), (201, "113573.00"))
        refused = ap.post(f"/api/purchasing/licences/{licence}/redeem/", {"eodc_number": "EODC/1",
                                                                          "date": "2026-12-01"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("186427.00 FOB in rupees and 2000 kg short", str(refused.data))
        listed = ap.get("/api/purchasing/export-obligations/?as_of=2028-01-15")
        self.assertEqual([(row["number"], row["days_to_due"], row["value_left"]) for row in listed.json()],
                         [("0310123456", 46, "186427.00")])
        buyer = self.client_as("Purchase Manager")
        self.assertEqual(buyer.get(f"/api/purchasing/licences/{licence}/").status_code, 200)
        self.assertEqual(buyer.get("/api/purchasing/export-obligations/").status_code, 200)
        self.assertEqual(buyer.post("/api/purchasing/licences/", {}, format="json").status_code, 403)
        self.assertEqual(buyer.post(f"/api/purchasing/licences/{licence}/reopen/", {"reason": "x"},
                                    format="json").status_code, 403)
        rep = self.client_as("Sales Rep")
        self.assertEqual(rep.get("/api/purchasing/licences/").status_code, 403)
        self.assertEqual(rep.get("/api/purchasing/export-obligations/").status_code, 403)
        bad = ap.get("/api/purchasing/export-obligations/?within=soon")
        self.assertEqual(bad.status_code, 400)
        # Review D: an export is recorded under it, so its unit stands, refused beside the field.
        unit = ap.patch(f"/api/purchasing/licences/{licence}/", {"eo_unit": self.nos.pk}, format="json")
        self.assertEqual(unit.status_code, 400, unit.content)
        self.assertIn("counted in its units", str(unit.json()["eo_unit"]))

    def test_the_bill_of_entry_names_its_licence_and_scrip_pays_its_duty_over_the_api(self):
        self.import_order()
        licence = self.advance()
        ap = self.client_as("AP Manager")
        entry = self.entry()
        answer = ap.patch(f"/api/purchasing/bills-of-entry/{entry.pk}/", {"licence": licence.pk}, format="json")
        self.assertEqual(answer.status_code, 200, answer.data)
        posted = ap.post(f"/api/purchasing/bills-of-entry/{entry.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.data)
        shown = posted.json()
        self.assertEqual((shown["licence_number"], shown["foregone_total"], shown["duty_bill"]),
                         ("Advance Authorisation 0310123456", "1214364.00", None))


@tag("migration")
class SeedsCarriedMigrationTests(ThroughTheSquashCase):
    """
    purchasing 0002_squashed_2026_special carries two seeds (O879): the customs valuation default of 26 September
    2017 (from 0087) and the Foreign Trade Policy 2023's two obligation rules (from 0111), each unconfirmed. Back past
    it, none; forward, each once; back again, none; forward again, each once (squash review SQ1; the 0111 test at
    the tag pre-squash-2026).
    """

    def test_loaded_once_and_unloaded(self):
        def seeds(apps):
            rules = apps.get_model("purchasing", "ObligationRule").objects.order_by("kind").values_list(
                "kind", "valid_from", "months", "multiple", "first_block_months", "first_block_percent", "confirmed")
            defaults = apps.get_model("purchasing", "CustomsValuationDefault").objects.values_list(
                "valid_from", "freight_percent", "insurance_percent", "confirmed")
            return list(rules), list(defaults)

        before, carried, again, restored = self.through(("purchasing", "0001_squashed_2026"), seeds)
        self.assertEqual((before, again, restored), (([], []), ([], []), carried))
        self.assertEqual(carried, (
            [("advance", datetime.date(2023, 4, 1), 18, None, None, None, False),
             ("epcg", datetime.date(2023, 4, 1), 72, Decimal("6.00"), 48, Decimal("50.00"), False)],
            [(datetime.date(2017, 9, 26), Decimal("20.000"), Decimal("1.125"), False)]))
