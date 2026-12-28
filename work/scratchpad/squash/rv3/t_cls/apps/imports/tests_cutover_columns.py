"""
What the review panel found the go-live files could not carry (g101): a vendor's PAN, TDS section, MSME registration
and bank account; a new employee's pay details; where opening stock sits and when each lot expires. Typed in by hand
for hundreds of rows, these are where wrong TDS, 43B(h) disallowances and pick lists that name no bin came from.
Refusals first, each named by row and column.
"""

import datetime

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command

from apps.accounting.models import PartyTaxProfile
from apps.accounting.tds import TdsSection
from apps.core.models import Party
from apps.core.sealed import FERNET_MARK
from apps.hr.tests_sealed_particulars import column
from apps.inventory.adjustments import AdjustmentReason
from apps.inventory.bins import StorageBin
from apps.inventory.models import Item, Warehouse
from apps.inventory.tracking import Lot

from .importer import run
from .tests import GO_LIVE, ImportTestCase

VENDORS = ("code,name,roles,gstin,pan,tds_section,msme_category,udyam_number,"
           "bank_account_name,bank_name,bank_account_number,bank_ifsc\n")


class VendorTaxAndBankColumnsTests(ImportTestCase):
    def setUp(self):
        super().setUp()
        TdsSection.objects.create(code="194Q", name="Purchase of goods", mode="whole")
        PartyTaxProfile.objects.create(party=Party.objects.create(code="V-OLD", name="Old vendor"), pan="ABCPP1234K")

    def test_each_problem_is_named_beside_its_column_and_nothing_is_kept(self):
        report = run("parties", VENDORS + "\n".join([
            "X-1,Customer with a section,customer,,,194Q,,,,,,",
            "X-2,No such section,vendor,,,194Z,,,,,,",
            "X-3,PAN not the GSTIN's,vendor,27AABCD1234E1Z8,AAAAA1111A,,,,,,,",
            "X-4,Short PAN,vendor,,ABCDE1234,,,,,,,",
            "X-5,Category with no Udyam,vendor,,,,micro,,,,,",
            "X-6,Bad IFSC,vendor,,,,,,X-6 Ltd,SBI,30012345678,SBIN300",
            "X-7,Account with no name,vendor,,,,,,,SBI,30012345678,SBIN0000300",
            # One PAN is one person: the old vendor's, on a party with no GSTIN. Asked as it is saved, behind the
            # numbering row, and said beside the PAN all the same.
            "X-8,Old vendor again,vendor,,ABCPP1234K,,,,,,,",
        ]) + "\n", commit=True)
        self.assertEqual(self.errors(report), [(2, "tds_section"), (3, "tds_section"), (4, "pan"), (5, "pan"),
                                               (6, "udyam_number"), (7, "bank_ifsc"), (8, "bank_account_name"),
                                               (9, "pan")])
        self.assertIn("is on V-OLD - Old vendor already", report.errors[-1][2])
        self.assertFalse(report.committed)
        self.assertFalse(Party.objects.filter(code__startswith="X-").exists())

    def test_committed_the_vendor_carries_its_pan_section_msme_and_an_unconfirmed_account(self):
        report = run("parties", VENDORS + "V-200,Granule House,vendor,,abcpg1234q,194Q,Micro,UDYAM-WB-01-0012345,"
                                          "Granule House Pvt Ltd,State Bank,30012345678,sbin0000300\n", commit=True)
        self.assertTrue(report.committed, report.errors)
        vendor = Party.objects.get(code="V-200")
        profile = vendor.tax_profile
        self.assertEqual((profile.pan, profile.tds_section.code, profile.msme_category, profile.udyam_number),
                         ("ABCPG1234Q", "194Q", "micro", "UDYAM-WB-01-0012345"))
        account = vendor.bank_accounts.get()
        self.assertEqual((account.account_name, account.account_number, account.ifsc, account.is_primary),
                         ("Granule House Pvt Ltd", "30012345678", "SBIN0000300", True))
        self.assertIsNone(account.confirmed_by)

    def test_whoever_brought_an_account_in_cannot_confirm_it(self):
        call_command("setup_roles", verbosity=0)
        controller = User.objects.create_user("controller")
        controller.groups.add(Group.objects.get(name="Controller"))
        manager = User.objects.create_user("ap")
        manager.groups.add(Group.objects.get(name="AP Manager"))
        report = run("parties", VENDORS + "V-201,Tape Mills,vendor,,,,,,Tape Mills,HDFC,50100200300,HDFC0001234\n",
                     commit=True, user=controller)
        self.assertTrue(report.committed, report.errors)
        account = Party.objects.get(code="V-201").bank_accounts.get()
        with self.assertRaisesMessage(ValidationError, "somebody else approves it"):
            account.confirm(controller)
        account.confirm(manager)
        account.refresh_from_db()
        self.assertEqual(account.confirmed_by, manager)


EMPLOYEES = "employee_number,name,hire_date,account_holder,account_number,ifsc,pan,date_of_birth,skill\n"


class NewEmployeesPayDetailsTests(ImportTestCase):
    def test_each_problem_is_named_and_nothing_is_kept(self):
        from apps.hr.models import Employee

        report = run("employees", EMPLOYEES + "\n".join([
            "E-1,No IFSC,2024-04-01,No IFSC,30012345678,,,,",
            "E-2,No such skill,2024-04-01,,,,,,expert",
            "E-3,Born after hiring,2024-04-01,,,,,2025-01-01,",
            "E-4,Short PAN,2024-04-01,,,,ABCDE1234,,",
        ]) + "\n", commit=True)
        self.assertEqual(self.errors(report), [(2, ""), (3, "skill"), (4, ""), (5, "")])
        said = [message for _row, _column, message in report.errors]
        self.assertIn("its holder's name, its number and its IFSC", said[0])
        self.assertIn("Born on or after the day they were hired", said[2])
        self.assertIn("is not a PAN", said[3])
        self.assertFalse(Employee.objects.filter(employee_number__startswith="E-").exists())

    def test_committed_a_new_person_is_paid_to_their_account_and_it_is_sealed(self):
        from apps.hr.models import Employee
        from apps.hr.pay_details import EmployeePayDetails

        report = run("employees", EMPLOYEES + "E-5,Asha Patil,2020-01-01,Asha Patil,3001 2345 678,sbin0000300,"
                                              "abcpp1234k,1990-05-01,skilled\n"
                                              "E-6,Sunil Pawar,2025-01-15,,,,,,\n", commit=True)
        self.assertTrue(report.committed, report.errors)
        details = Employee.objects.get(employee_number="E-5").pay_details
        self.assertEqual((details.account_holder, details.account_number, details.ifsc, details.pan,
                          details.date_of_birth, details.skill),
                         ("Asha Patil", "30012345678", "SBIN0000300", "ABCPP1234K", datetime.date(1990, 5, 1),
                          "skilled"))
        for field in ("account_number", "pan", "date_of_birth"):
            with self.subTest(field=field):
                self.assertTrue(column(EmployeePayDetails, field, details.pk).startswith(FERNET_MARK))
        # A row with none of them makes none.
        self.assertFalse(EmployeePayDetails.objects.filter(employee__employee_number="E-6").exists())


STOCK = "sku,warehouse,quantity,unit_cost,lot,bin,expires_on,manufactured_on\n"


class OpeningStockInItsBinWithItsDatesTests(ImportTestCase):
    def setUp(self):
        super().setUp()
        self.open_books()
        AdjustmentReason.objects.create(code="OPENING", name="Opening stock", account=self.opening)
        # A batch-tracked item with nothing on the shelf yet, as every item is on the day the books open.
        self.item = Item.objects.create(sku="RES-1", name="Resin", uom=self.uom, tracking="lot")
        aisle = StorageBin.objects.create(warehouse=self.warehouse, code="A", is_pickable=False)
        self.first = StorageBin.objects.create(warehouse=self.warehouse, code="A-01", parent=aisle)
        self.second = StorageBin.objects.create(warehouse=self.warehouse, code="A-02", parent=aisle)
        StorageBin.objects.create(warehouse=Warehouse.objects.create(code="WH2", name="Godown"), code="B-01")
        Lot.objects.create(item=self.item, code="L-OLD", expires_on=datetime.date(2027, 3, 31))

    def stock(self, text):
        return run("opening_stock", STOCK + text, commit=True, date=GO_LIVE, reason="OPENING")

    def test_each_problem_is_named_and_nothing_moves(self):
        on_hand = self.item.on_hand_at(self.warehouse)
        report = self.stock("\n".join([
            "RES-1,WH1,10,4,L-1,B-01,,",  # another warehouse's bin
            "RES-1,WH1,10,4,L-1,A,,",  # an aisle, not a place stock sits
            "RES-1,WH1,10,4,,,2027-06-30,",  # a lot's date with no lot
            "RES-1,WH1,10,4,L-1,,2026-01-01,2026-06-01",  # gone off before it was made
            "RES-1,WH1,10,4,L-OLD,,2027-06-30,",  # one lot, one expiry
        ]) + "\n")
        self.assertEqual(self.errors(report), [(2, "bin"), (3, "bin"), (4, "expires_on"), (5, "expires_on"),
                                               (6, "expires_on")])
        self.assertIn("already on file with 31 Mar 2027", report.errors[-1][2])
        self.assertEqual(self.item.on_hand_at(self.warehouse), on_hand)
        self.assertFalse(Lot.objects.filter(code="L-1").exists())

    def test_committed_each_lot_sits_in_its_bin_with_its_dates(self):
        on_hand = self.item.on_hand_at(self.warehouse)
        report = self.stock("RES-1,WH1,40,4,L-2,A-01,2027-06-30,2026-09-01\n"
                            "RES-1,WH1,5,4,L-2,A-02,2027-06-30,\n"  # the same lot again, its date the same
                            "RES-1,WH1,10,4,L-OLD,,,\n")  # a lot on file, no date given: kept as it is
        self.assertTrue(report.committed, report.errors)
        lot = Lot.objects.get(item=self.item, code="L-2")
        self.assertEqual((lot.expires_on, lot.manufactured_on), (datetime.date(2027, 6, 30), datetime.date(2026, 9, 1)))
        self.assertEqual((self.first.on_hand(self.item), self.second.on_hand(self.item)), (40, 5))
        self.assertEqual(self.item.on_hand_at(self.warehouse), on_hand + 55)
        self.assertEqual(Lot.objects.get(item=self.item, code="L-OLD").expires_on, datetime.date(2027, 3, 31))

    def test_the_same_lot_in_the_same_bin_comes_in_once(self):
        self.assertTrue(self.stock("RES-1,WH1,40,4,L-2,A-01,,\n").committed)
        report = self.stock("RES-1,WH1,40,4,L-2,A-01,,\n" "RES-1,WH1,5,4,L-2,A-02,,\n")
        self.assertEqual(self.errors(report), [(2, "sku")])
