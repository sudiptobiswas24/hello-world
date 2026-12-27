"""
The demo plant: loaded into an empty database through the application's
own posting paths, its books agree with themselves, its logins work and
see what their roles allow, and a second load is refused, so it can
never mix invented records into real books.
"""

import calendar
import datetime
import json
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.imports.tests import OnTheDay, TwoYearsOn
from apps.web.health import integrity


def load(**options):
    """
    load_demo, with its migration guard told the schema is complete: a test
    database built without running the migrations (TEST MIGRATE False) reads
    to it as one still being built. The guard has its own test below.
    """
    with mock.patch("apps.web.management.commands.load_demo.MigrationExecutor") as executor:
        executor.return_value.migration_plan.return_value = []
        # A section that fails writes why to stderr; a test that hands in a StringIO would hide it, and a failure
        # read "these sections failed" with nothing to say why (g39's pg-c). Said in the error instead.
        told = options.get("stderr")
        try:
            call_command("load_demo", **options)
        except CommandError as refused:
            why = told.getvalue() if isinstance(told, StringIO) else ""
            raise CommandError(f"{refused}\n{why}") from refused


class LoadDemoTests(TestCase):
    def test_a_whole_plant_loads_and_its_books_agree(self):
        out = StringIO()
        load(password="Trial-2026", stdout=out, stderr=StringIO())
        self.assertIn("The demo plant is loaded.", out.getvalue())
        self.assertEqual([finding["label"] for finding in integrity(fresh=True)["findings"] if finding["ok"] is False], [])
        self.assert_the_agings_foot_with_a_foreign_document_open()
        self.assert_every_export_went_under_the_undertaking_for_its_year()
        self.assert_the_export_incentives_and_the_licence()

        # A freight charge to put on a document from its add row (O495), taxed and booked on both sides.
        from apps.accounting.models import ChargeType

        freight = ChargeType.objects.get(code="FREIGHT")
        self.assertEqual((freight.revenue_account.code, freight.expense_account.code, freight.is_active),
                         ("4300", "5610", True))
        self.assertEqual(sorted(freight.taxes.values_list("code", flat=True)), ["CGST9", "SGST9"])

        # A rep signs in and sees only the customers they carry.
        self.assertTrue(self.client.login(username="imran", password="Trial-2026"))
        rows = self.client.get("/api/sales/sales-orders/", {"page_size": 100}).json()
        self.assertEqual({row["customer_name"] for row in rows},
                         {"Sahyadri Cement Works", "Konkan Agro Foods", "Malwa Seeds and Grains"})

        # Loaded once, the database holds records, and a second load touches nothing.
        parties = Party.objects.count()
        with self.assertRaisesMessage(CommandError, "already holds records"):
            load(stdout=StringIO())
        self.assertEqual(Party.objects.count(), parties)

    def assert_the_agings_foot_with_a_foreign_document_open(self):
        """
        O416: each aging, in rupees, is what its control accounts hold, with a dollar document open on each
        side: the export of 6,000 sacks at USD 0.19 and the second container of filler, 16,000 kg at USD 1.25.
        """
        from django.db.models import Sum
        from django.utils import timezone

        from apps.accounting.models import JournalLine
        from apps.purchasing.models import ap_aging, payable_accounts
        from apps.sales.models import ar_aging, receivable_accounts

        def held(accounts):
            rows = JournalLine.objects.filter(account__in=accounts, entry__posted=True).aggregate(
                debit=Sum("debit"), credit=Sum("credit"))
            return (rows["debit"] or 0) - (rows["credit"] or 0)

        today = timezone.localdate()
        for report, accounts, rows, sign in ((ar_aging(as_of=today), receivable_accounts(), "invoices", 1),
                                             (ap_aging(as_of=today), payable_accounts(), "bills", -1)):
            foreign = [(row["currency"], row["due_in_currency"]) for bucket in report.values() for row in bucket[rows]
                       if row["currency"] == "USD"]
            self.assertTrue(foreign, rows)
            self.assertEqual(sum(bucket["total"] for bucket in report.values()), sign * held(accounts), rows)

    def assert_every_export_went_under_the_undertaking_for_its_year(self):
        """
        O569: one LUT for each financial year from the story's first month to today, each for the whole year its
        dates fall in and filed before it opens, and each export under the one for its own day's year.
        """
        from django.utils import timezone

        from apps.accounting.gst import LetterOfUndertaking
        from apps.accounting.tds import financial_year
        from apps.sales.models import Invoice
        from apps.web.management.commands.load_demo import Story

        today = timezone.localdate()
        years, opens = [], financial_year(Story(today).on(2026, 7, 1))[0]
        while opens <= today:
            years.append(financial_year(opens))
            opens = years[-1][1] + datetime.timedelta(days=1)
        luts = LetterOfUndertaking.objects.order_by("valid_from")
        self.assertEqual([(lut.valid_from, lut.valid_to) for lut in luts], years)
        for lut in luts:
            self.assertEqual(lut.financial_year, f"{lut.valid_from.year}-{str(lut.valid_to.year)[2:]}")
            self.assertLess(lut.filed_on, lut.valid_from)
        exports = Invoice.objects.filter(customer__code="C-GULF", posted=True)
        self.assertEqual(exports.count(), 2)
        for export in exports:
            under = LetterOfUndertaking.in_force(export.invoice_date)
            self.assertEqual(financial_year(export.invoice_date), (under.valid_from, under.valid_to))
            self.assertEqual(export.issued_as["lut"]["arn"], under.arn)

    def assert_the_export_incentives_and_the_licence(self):
        """
        L37 (calc_w3-trade/l37_scenarios.py G8): RoDTEP 19,978 and 1,343 on the two shipping bills, drawback 17,124
        received on the first; the scrip of 19,978.00 half sold, 9,989.00 left; the Advance Authorisation 14,04,103.20
        and 94,000 sacks short, listed about two months from its end.
        """
        from django.utils import timezone

        from apps.purchasing.licences import Licence, obligations
        from apps.sales.incentives import ExportIncentive, IncentiveScrip

        booked = ExportIncentive.objects.order_by("shipping_bill__sb_date", "scheme")
        self.assertEqual([(row.scheme, row.fob_inr, row.amount, row.outstanding()) for row in booked],
                         [("drawback", Decimal("1426995.00"), Decimal("17124.00"), Decimal("0.00")),
                          ("rodtep", Decimal("1426995.00"), Decimal("19978.00"), Decimal("0.00")),
                          ("rodtep", Decimal("95896.80"), Decimal("1343.00"), Decimal("1343.00"))])
        scrip = IncentiveScrip.objects.get()
        self.assertEqual((scrip.face(), scrip.balance()), (Decimal("19978.00"), Decimal("9989.00")))
        position = Licence.objects.get().position()
        self.assertEqual((position["value_left"], position["quantity_left"]), (Decimal("1404103.20"), Decimal("94000")))
        self.assertEqual([row["number"] for row in obligations(as_of=timezone.localdate())], ["0310987654"])

    def test_a_database_with_anything_in_it_is_refused(self):
        customer = Party.objects.create(code="C-1", name="A real customer")
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        with self.assertRaisesMessage(CommandError, "The demo is for an empty installation only"):
            load(stdout=StringIO())
        self.assertEqual(list(Party.objects.values_list("code", flat=True)), ["C-1"])

    def test_a_database_still_being_built_is_told_to_wait(self):
        """Run during the first start, before the migrations finish: refused in words, nothing made."""
        with mock.patch("apps.web.management.commands.load_demo.MigrationExecutor") as executor:
            executor.return_value.migration_plan.return_value = [("hr.0018_people", False)]
            with self.assertRaisesMessage(CommandError, "still being built: 1 migration(s) to go"):
                call_command("load_demo", stdout=StringIO())
        self.assertFalse(Party.objects.exists())


class LoadDemoTestsTwoYearsOn(TwoYearsOn, LoadDemoTests):
    """
    The plant loaded two years on (O569). The story's dates move with the calendar; anything in it written down
    as a year does not. Its letter of undertaking kept "2026-27" while its dates moved, and every load from April
    2027 was refused: worked month by month in /home/user/work/calc_g41_kept/o569_lut.py.
    """


class LoadDemoTestsInMay(OnTheDay, LoadDemoTests):
    """
    Loaded on 15 May two calendar years on: the story's two exports fall either side of 1 April (O569). Worked out
    as each test starts from the plant's day (OnTheDay); it was worked out from the machine's date as the module was
    read, which a moved clock did not move and which is the day before the plant's until 05:30 in Kolkata.
    """

    ON = (5, 15)


class LoadDemoTestsOnTheFirst(OnTheDay, LoadDemoTests):
    """
    Loaded on 1 March two calendar years on, the plant's day: yesterday is the last of February, in the period before
    today's. A section is one transaction, and one that posted today's document before yesterday's locked the later
    period first: the stores counted on the day and then wrote off and moved stock dated the day before, refused on
    the first of every month (g57's pg-c and ist, run on 24 November, 800 days on from it being 1 February).
    """

    ON = (3, 1)


class LoadDemoTestsAtTheYearEnd(OnTheDay, LoadDemoTests):
    """
    Loaded on 26 December two calendar years on: Lakshmi's leave, dated five to seven days on, crossed into the next
    year and was refused, so the plant loaded only in part from 25 to 31 December (seen 25 December 2026).
    """

    ON = (12, 26)


class TheDemosLeaveStaysInsideOneYearTests(TestCase):
    """A leave request may not cross a year end; the demo's are dated from the day it is loaded."""

    def test_a_span_crossing_the_year_end_is_moved_back_to_end_on_the_31st(self):
        from apps.web.management.commands.load_demo import inside_one_year

        on = datetime.date
        self.assertEqual(inside_one_year(on(2026, 12, 30), on(2027, 1, 1)), (on(2026, 12, 29), on(2026, 12, 31)))
        self.assertEqual(inside_one_year(on(2026, 12, 31), on(2027, 1, 1)), (on(2026, 12, 30), on(2026, 12, 31)))

    def test_a_span_inside_one_year_is_kept(self):
        from apps.web.management.commands.load_demo import inside_one_year

        on = datetime.date
        self.assertEqual(inside_one_year(on(2027, 1, 1), on(2027, 1, 3)), (on(2027, 1, 1), on(2027, 1, 3)))
        self.assertEqual(inside_one_year(on(2026, 12, 29), on(2026, 12, 31)), (on(2026, 12, 29), on(2026, 12, 31)))


class WhatTheDemoShowsTests(TestCase):
    """O405: the plant's own features the demo could not show, each with the figure it should come to."""

    @classmethod
    def setUpTestData(cls):
        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())

    def test_professional_tax_is_maharashtras_and_a_womans_salary_up_to_25000_pays_none(self):
        from apps.hr.payroll import Payslip

        slips = Payslip.objects.filter(run__status="posted")
        posted = {slip.employee.employee_number: [line.amount for line in slip.lines.all() if line.component.code == "PT"]
                  for slip in slips}
        # The story's months move with today (Story): the posted run is two months back, and February's band is 300.
        due = [Decimal("300.00") if slips.first().run.period_start.month == 2 else Decimal("200.00")]
        # Lakshmi: 17,800 basic and 5,000 HRA is 22,800, under a woman's 25,000. Sunita: 27,000, over it.
        self.assertEqual(posted["303"], [])
        self.assertEqual(posted["202"], due)
        # A man over 10,000 pays it; the security guard's 20,500 is over it.
        self.assertEqual(posted["203"], due)

    def test_provident_fund_is_taken_on_basic_up_to_the_ceiling_as_the_plants_own_setup_takes_it(self):
        """
        O532, worked in /home/user/work/calc_g37_demo/o532.py. The demo took 12% of basic and HRA with no ceiling:
        Rohit's 62,000 basic and 18,000 HRA paid 9,600 a side, and the plant 69,060. As setup_payroll seeds it, PF is
        12% of basic up to the EPF wage ceiling standing on the run's last day: 25,000 from 17 September 2026
        (statutory/provident_fund.csv), which every run the demo can now post ends after. Nine people are over
        the ceiling at 3,000 each and five under it on their basic (2,520, 1,920, 2,220, 2,136, 2,064): 37,860.
        """
        from django.db.models import Sum

        from apps.hr.models import PayRun
        from apps.hr.payroll import PayComponent, PayslipLine

        self.assertEqual(sorted(PayComponent.objects.filter(statutory__in=["pf", "pf_employer"]).values_list(
            "code", "ceiling_figure", "base_components__code")),
            [("PF", "epf_ceiling", "BASIC"), ("PF", "epf_ceiling", "DA"),
             ("PF-ER", "epf_ceiling", "BASIC"), ("PF-ER", "epf_ceiling", "DA")])
        run = PayRun.objects.get(status="posted")
        self.assertGreaterEqual(run.period_end, datetime.date(2026, 9, 30))
        share = {line.payslip.employee.employee_number: line.amount
                 for line in PayslipLine.objects.filter(payslip__run=run, component__code="PF")}
        self.assertEqual(share, {
            "101": Decimal("3000.00"), "102": Decimal("3000.00"), "103": Decimal("3000.00"), "201": Decimal("3000.00"),
            "202": Decimal("2520.00"), "203": Decimal("1920.00"), "301": Decimal("3000.00"), "302": Decimal("2220.00"),
            "303": Decimal("2136.00"), "304": Decimal("2064.00"), "401": Decimal("3000.00"), "501": Decimal("3000.00"),
            "601": Decimal("3000.00"), "602": Decimal("3000.00")})
        totals = dict(PayslipLine.objects.filter(payslip__run=run).values_list("component__code").annotate(Sum("amount")))
        self.assertEqual((totals["PF"], totals["PF-ER"]), (Decimal("37860.00"), Decimal("37860.00")))
        # Rohit's 80,000 less 3,000 of PF and the professional tax band, February's 300 (the story's months move with
        # today: on 1 April 2027 the posted run was February's, seen with the clock moved, calc_g58).
        band = Decimal("300") if run.period_start.month == 2 else Decimal("200")
        self.assertEqual(run.payslips.get(employee__employee_number="101").net(), Decimal("80000.00") - 3000 - band)
        # The run's journal: wages 575,500 and the employer's 37,860 of PF with 667 of ESI, against what is owed.
        # Professional tax is 13 at 200, and February's band is 300 (the story's months move with today).
        # The gratuity provision, 21,524.75 (O560), is the employer's own cost: net pay is as it was.
        tax = 13 * band
        booked = {row["account__code"]: row["debit"] - row["credit"] for row in run.journal_entry.lines.values(
            "account__code").annotate(debit=Sum("debit"), credit=Sum("credit"))}
        self.assertEqual(booked, {"6000": Decimal("575500"), "6100": Decimal("38527"), "2410": Decimal("-75720"),
                                  "2420": Decimal("-821"), "2430": -tax, "2400": tax - Decimal("537486"),
                                  "6120": Decimal("21524.75"), "2470": Decimal("-21524.75")})

    def test_everyone_is_given_the_gratuity_provision_and_the_posted_run_accrues_it(self):
        """
        O560, worked in /home/user/work/calc_g40_people/o560.py. The demo seeded GRATUITY and gave it to nobody:
        go_live_check's Gratuity line named all fourteen people and no run accrued a rupee. Given as setup_payroll
        gives it, 4.81% of each basic (the demo pays no DA), at the paisa: 2,982.20 on Rohit's 62,000 and 856.18
        on Lakshmi's 17,800; 4.81% of the 447,500 of basic is 21,524.75, into 2470 against 6120.
        """
        from django.db.models import Sum

        from apps.hr.models import PayRun
        from apps.hr.payroll import PayslipLine
        from apps.imports.management.commands.go_live_check import OK, checks

        run = PayRun.objects.get(status="posted")
        accrued = {line.payslip.employee.employee_number: line.amount
                   for line in PayslipLine.objects.filter(payslip__run=run, component__code="GRATUITY")}
        self.assertEqual(len(accrued), 14)
        self.assertEqual((accrued["101"], accrued["303"], accrued["302"]),
                         (Decimal("2982.20"), Decimal("856.18"), Decimal("889.85")))
        self.assertEqual(sum(accrued.values()), Decimal("21524.75"))
        held = run.journal_entry.lines.filter(account__code="2470").aggregate(debit=Sum("debit"), credit=Sum("credit"))
        self.assertEqual((held["debit"], held["credit"]), (Decimal("0"), Decimal("21524.75")))
        # go_live_check's line, which named all fourteen.
        lines = {what: (level, detail) for level, what, detail in checks()}
        self.assertEqual(lines["Statutory: Gratuity"], (OK, "confirmed figures cover today"))

    def test_the_specifications_build_the_recipes_and_the_tapes_lots_are_inspected_and_released(self):
        from apps.manufacturing.models import BillOfMaterials
        from apps.quality.models import Disposition, Inspection
        from apps.quality.release import release_status

        tape = BillOfMaterials.objects.get(item__sku="TAPE-1000")
        self.assertTrue(tape.is_computed)
        self.assertEqual({row.item.sku: row.quantity for row in tape.components.all()},
                         {"PP-RAFFIA": Decimal("78"), "REGRIND": Decimal("5"), "CACO3-MB": Decimal("16"),
                          "UV-MB": Decimal("1")})
        for sku, made_of in (("FAB-50-87", "TAPE-1000"), ("SACK-ATTA25", "FAB-50-87"), ("FILM-LF40", "LDPE-GRAN")):
            bom = BillOfMaterials.objects.get(item__sku=sku)
            self.assertTrue(bom.is_computed, sku)
            self.assertIn(made_of, {row.item.sku for row in bom.components.all()}, sku)
        inspections = Inspection.objects.filter(lot__item__sku="TAPE-1000", posted=True).order_by("lot__code")
        self.assertEqual([(i.lot.code, i.disposition, release_status(i.lot)) for i in inspections],
                         [("TP-1000-01", Disposition.ACCEPT, "released"), ("TP-1000-02", Disposition.ACCEPT, "released")])

    def test_the_executives_earn_commission_the_meters_are_read_and_leave_carries(self):
        from django.utils import timezone

        from apps.hr.models import Employee, LeavePolicy
        from apps.manufacturing.energy import MeterReading
        from apps.sales.models import SalesRep

        self.assertEqual({rep.party.name: rep.plan and rep.plan.percent for rep in SalesRep.objects.all()},
                         {"Rohit Bhosale": None, "Imran Shaikh": Decimal("1.50"), "Priya Nair": Decimal("1.50")})
        self.assertEqual(MeterReading.objects.filter(meter__code="EM-LOOMS").count(), 7)
        # Earned leave on 1 July: six months of 18 a year is 9, and the 6 carried from last year.
        year = timezone.localdate().year
        lakshmi = Employee.objects.get(employee_number="303")
        self.assertEqual(LeavePolicy.objects.get(code="EL").entitlement_for(lakshmi, year, as_of=datetime.date(year, 7, 1)),
                         Decimal("15.00"))

    def test_the_office_views_are_shared_each_is_told_their_checks_and_sign_ins_are_listed(self):
        """demo_plat: views kept and shared, each login told its morning checks, a few days of sign-ins."""
        from django.contrib.auth import get_user_model

        from apps.core.notifications import Notification
        from apps.core.saved_filters import SavedFilter
        from apps.core.sign_ins import SignInEvent
        from apps.web.checks import inbox

        self.assertEqual(sorted((view.user.username, view.name, view.shared_with.name if view.shared_with else "")
                                for view in SavedFilter.objects.all()),
                         [("admin", "Bills to post", "AP Manager"), ("imran", "Posted invoices", "Sales Rep"),
                          ("rohit", "Drafts to post", "")])
        told = 0
        for user in get_user_model().objects.filter(is_active=True):
            expected = {f"check:{row['key']}": f"{row['label']}: {row['count']}" for row in inbox(user)}
            self.assertEqual(dict(Notification.objects.filter(user=user).values_list("key", "text")), expected,
                             user.username)
            told += len(expected)
        self.assertGreater(told, 0, "nobody was told anything on a whole plant's morning")
        self.assertEqual(SignInEvent.objects.count(), 7)
        self.assertEqual(list(SignInEvent.objects.filter(kind="failed").values_list("username", "detail")),
                         [("rohit", "Wrong password")])


class SignsInAsTheDemo:
    def as_(self, username):
        """The demo person, signed in by the demo password, with the second factor their role is asked for."""
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient

        from apps.core.tests_second_factor import for_tests

        client = APIClient()
        self.assertTrue(client.login(username=username, password="Trial-2026"), username)
        for_tests(client, get_user_model().objects.get(username=username))
        return client


class TheStatutoryOutputsComeOutTests(SignsInAsTheDemo, TestCase):
    """
    O537: every statutory output comes out of the demo as loaded, by its API route, for the person whose work it
    is. Until g37 six of them could not: no UAN or date of birth for the ECR; no e-invoicing date, company address,
    state or country for an e-invoice or e-way bill; no section, rate or payable account for TDS; no challan for
    ITC-04 and no statement for the 2B match. Each figure is worked in /home/user/work/calc_g37_demo/o537.py
    (and o532.py for the ECR), from the story's own quantities and prices.
    """

    @classmethod
    def setUpTestData(cls):
        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())

    def invoice_of(self, customer, taxable):
        from apps.sales.models import Invoice

        found = [invoice for invoice in Invoice.objects.filter(customer__code=customer, posted=True, credits=None)
                 if invoice.subtotal() == Decimal(taxable)]
        self.assertEqual(len(found), 1, (customer, taxable))
        return found[0]

    def test_the_pf_ecr_names_all_fourteen_members_at_the_ceiling(self):
        from apps.hr.models import PayRun

        run = PayRun.objects.get(status="posted")
        self.assertGreaterEqual(run.period_end, datetime.date(2026, 9, 30))  # the 25,000 ceiling, as o532.py
        answer = self.as_("kiran").get(f"/api/hr/pay-runs/{run.pk}/ecr/")
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        rows = [row.split("#~#") for row in answer.content.decode().splitlines() if row]
        self.assertEqual(len(rows), 14)
        # Rohit: 80,000 gross; EPF, EPS and EDLI wages 25,000; 3,000; 8.33% is 2,082.50, 2,083; the rest 917.
        self.assertEqual(rows[0], ["100900000101", "Rohit Bhosale", "80000", "25000", "25000", "25000", "3000",
                                   "2083", "917", "0", "0"])
        self.assertEqual([sum(int(row[column]) for row in rows) for column in (2, 3, 4, 6, 7, 8)],
                         [575500, 315500, 315500, 37860, 26286, 11574])

    def test_an_e_invoice_is_built_for_a_sale_in_another_state_and_for_an_export(self):
        accountant = self.as_("anita")
        # Kaveri Feeds at Mysuru: 30,000 at 14.20 and 18,000 at 11.20, integrated tax at 18%.
        answer = accountant.post("/api/gst/e-invoices/", {"invoice": self.invoice_of("C-KAVR", "627600").pk}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content[:300])
        payload = json.loads(answer.content, parse_float=Decimal)["payload"]
        self.assertEqual((payload["SellerDtls"]["Stcd"], payload["SellerDtls"]["Pin"], payload["BuyerDtls"]["Stcd"],
                          payload["BuyerDtls"]["Pin"]), ("27", 410501, "29", 570016))
        self.assertEqual([payload["ValDtls"][key] for key in ("AssVal", "IgstVal", "CgstVal", "TotInvVal")],
                         [Decimal("627600"), Decimal("112968"), Decimal("0"), Decimal("740568")])
        # Gulf Bulk at Dubai, under LUT: USD 17,100 at 83.45, no tax, the country the goods leave for, and the
        # shipping bill demo_w3trade records for it on its own day (4471203 at INNSA1), sent once recorded (O923).
        gulf = self.invoice_of("C-GULF", "17100")
        answer = accountant.post("/api/gst/e-invoices/", {"invoice": gulf.pk}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content[:300])
        payload = json.loads(answer.content, parse_float=Decimal)["payload"]
        self.assertEqual((payload["TranDtls"]["SupTyp"], payload["ExpDtls"]),
                         ("EXPWOP", {"ForCur": "USD", "CntCode": "AE", "ShipBNo": "4471203",
                                     "ShipBDt": gulf.invoice_date.strftime("%d/%m/%Y"), "Port": "INNSA1"}))
        self.assertEqual([payload["ValDtls"][key] for key in ("AssVal", "IgstVal", "TotInvVal")],
                         [Decimal("1426995"), Decimal("0"), Decimal("1426995")])

    def test_an_e_way_bill_is_built_within_the_state_and_across_a_state_line(self):
        accountant = self.as_("anita")
        moving = {"mode": "1", "distance_km": 840, "vehicle_number": "MH12AB1234"}
        # Sahyadri Cement at Pune: 165,000 sacks at 9.80; central and state tax at 9% each.
        answer = accountant.post("/api/gst/eway-bills/", {"invoice": self.invoice_of("C-SAHY", "1617000").pk, **moving},
                                 format="json")
        self.assertEqual(answer.status_code, 201, answer.content[:300])
        payload = json.loads(answer.content, parse_float=Decimal)["payload"]
        self.assertEqual([payload[key] for key in ("fromStateCode", "fromPincode", "toStateCode", "toPincode", "totalValue",
                                                   "cgstValue", "sgstValue", "igstValue", "totInvValue")],
                         [27, 410501, 27, 411019, Decimal("1617000"), Decimal("145530"), Decimal("145530"), Decimal("0"),
                          Decimal("1908060")])
        answer = accountant.post("/api/gst/eway-bills/", {"invoice": self.invoice_of("C-KAVR", "627600").pk, **moving},
                                 format="json")
        self.assertEqual(answer.status_code, 201, answer.content[:300])
        payload = json.loads(answer.content, parse_float=Decimal)["payload"]
        self.assertEqual([payload[key] for key in ("toStateCode", "totalValue", "igstValue", "totInvValue")],
                         [29, Decimal("627600"), Decimal("112968"), Decimal("740568")])

    def test_tax_deducted_from_the_contractor_is_on_the_quarters_list_with_its_challan(self):
        from apps.purchasing.tds import TdsDeduction

        deduction = TdsDeduction.objects.get()
        # 60,000 of lamination and 10,800 of GST; 2% of the 60,000 is 1,200, and 69,600 is left to pay.
        self.assertEqual((deduction.bill.total(), deduction.bill.amount_due()), (Decimal("70800.00"), Decimal("69600.00")))
        start = deduction.date.replace(month=(deduction.date.month - 1) // 3 * 3 + 1, day=1)
        end = start.replace(month=start.month + 2, day=calendar.monthrange(start.year, start.month + 2)[1])
        buyer = self.as_("ravi")
        answer = buyer.get("/api/purchasing/tds-deductions/quarter/", {"from": start.isoformat(), "to": end.isoformat()})
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        self.assertEqual([(row["vendor"], row["pan"], row["base"], row["rate_percent"], row["amount"], row["challan"])
                          for row in answer.json()["rows"]],
                         [("Shree Lamination Works", "AAQFS6141H", "60000.00", "2.0000", "1200.00", "0510308/00417")])
        answer = buyer.get("/api/purchasing/tds-challans/")
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        self.assertEqual([(row["amount"], row["challan_number"], row["voided"]) for row in answer.json()],
                         [("1200.00", "00417", None)])

    def test_itc_04_lists_the_fabric_out_at_the_job_worker(self):
        from apps.manufacturing.jobwork import JobWorkChallan

        day = JobWorkChallan.objects.get().challan_date
        year = day.year if day.month >= 4 else day.year - 1
        start, end = ((datetime.date(year, 4, 1), datetime.date(year, 9, 30)) if 4 <= day.month <= 9
                      else (datetime.date(year, 10, 1), datetime.date(year + 1, 3, 31)))
        answer = self.as_("anita").get("/api/gst/itc04/", {"start": start.isoformat(), "end": end.isoformat()})
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        # 600 kg at the fabric's cost of 139 a kg, to a job worker in Maharashtra: 9% and 9% had it been a supply.
        self.assertEqual([(row["name"], row["state"], row["hsn"], row["uqc"], row["quantity"], row["taxable_value"],
                           row["rates"]["central"], row["rates"]["state"]) for row in answer.json()["sent"]],
                         [("Shree Lamination Works", "27", "54074200", "KGS", "600.0000", "83400.00", "9.00", "9.00")])

    def test_the_2b_match_shows_two_bills_matched_and_the_rest_not_filed(self):
        from apps.gst.gstr2b import Gstr2bStatement

        period = Gstr2bStatement.objects.get().period
        answer = self.as_("anita").get("/api/gst/gstr2b/match/", {"period": period})
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        found = answer.json()
        # In the statement and matched to the paisa: the polymer (1,816,000) and the inks (84,000).
        self.assertEqual([(row["bill"]["vendor"], row["bill"]["taxable"], row["difference"]["value"])
                          for row in found["matched"]],
                         [("V-GRAN - Granule House Polymers", "1816000.00", "0.00"),
                          ("V-INK - Bharat Printing Inks", "84000.00", "0.00")])
        self.assertEqual(found["differs"], [])
        # Not filed by the supplier: the month's liner film (312,500) and the three bills of the month before.
        self.assertEqual(sorted(Decimal(row["bill"]["taxable"]) for row in found["not_in_2b"]),
                         [Decimal("65000"), Decimal("198500"), Decimal("312500"), Decimal("1680000")])
        self.assertEqual((found["totals"]["filed"], found["totals"]["matched"], found["totals"]["waiting"]),
                         ("342000.00", "342000.00", "406080.00"))


class TheFloorScreensShowTheDemoTests(SignsInAsTheDemo, TestCase):
    """
    O605: the floor's screens had nothing on the demo, so a person trying them saw them do nothing. The demo now
    weaves F-50 on LOOM-05 and weighs five rolls at the loom exit yesterday, one typed while the scale was being
    calibrated; cuts two of them into atta sacks, the press counting 1,050 and the stitching tables two bundles of
    500 and 30 spoiled; bales the bundles; books the crews' hours; keeps the floor's attendance for the week; gives
    one of the crew an advance against salary; and keeps the contract labour register.
    Each screen is read by its route as the person who reads it. Figures worked in
    /home/user/work/calc_g53/o605.py.
    """

    @classmethod
    def setUpTestData(cls):
        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())

    def window(self):
        from django.utils import timezone

        today = timezone.localdate()
        return f"?start={today - datetime.timedelta(days=7)}&end={today}"

    def read(self, username, path):
        answer = self.as_(username).get(path)
        self.assertEqual(answer.status_code, 200, (path, answer.content[:300]))
        return json.loads(answer.content)

    def test_the_counters_have_read_twice_and_the_looms_picks_count_for_its_run(self):
        """O875: the demo showed no counter readings. Figures in /home/user/work/calc_w3-portal/part3_counters.py."""
        from apps.manufacturing.orders import WorkOrder, WorkOrderStatus

        rows = self.read("suresh", "/api/manufacturing/counter-readings/?ordering=read_at")
        rows = sorted(rows, key=lambda row: (row["machine_code"] != "LOOM-05", row["id"]))  # the loom's, then the extruder's
        self.assertEqual([(row["machine_code"], row["value"], row["moved"]) for row in rows],
                         [("LOOM-05", "1204000.000", "0.000"), ("LOOM-05", "1250000.000", "46000.000"),
                          ("EXT-1", "58210.500", "0.000"), ("EXT-1", "58630.250", "419.750")])
        self.assertEqual(rows[0]["no_run"], "The counter's first reading: it starts the count.")
        woven = rows[1]
        (weave,) = WorkOrder.objects.filter(status=WorkOrderStatus.RELEASED,
                                            operations__machine__code="LOOM-05").distinct()
        self.assertEqual((woven["work_order"], weave.item.sku), (weave.pk, "FAB-50-87"))
        self.assertEqual((woven["picks_per_inch"], woven["grams_per_metre"], woven["metres"], woven["kg"]),
                         ("10.00", "87.4891", "116.840000", "10.222226"))
        self.assertEqual(rows[3]["kg"], "419.750000")  # counted whether or not one run is on the line

    def test_the_morning_report_has_yesterdays_five_rolls_and_the_typed_one(self):
        report = self.read("suresh", "/api/manufacturing/station-reports/LOOM-EXIT/")
        self.assertEqual((report["rolls"], report["by_shift"], report["from_scale"], report["manual"]),
                         (5, {"A": 5}, 4, 1))
        self.assertEqual(report["looms"], [{"loom": "LOOM-05", "rolls": 5, "from_weight": "4997.72",
                                            "declared": "5070.00", "variance_percent": "1.45",
                                            "tolerance_percent": "2.00", "over": False}])
        self.assertEqual([(row["reason"], row["net_kg"]) for row in report["overrides"]],
                         [("Scale under calibration", "88.100")])
        rolls = self.read("suresh", "/api/manufacturing/fabric-rolls/")
        self.assertEqual(sorted((row["length_m"], row["net_weight_kg"], row["within_tolerance"]) for row in rolls),
                         [("1000.00", "87.600", True), ("1005.00", "88.100", True), ("1010.00", "88.900", True),
                          ("1060.00", "86.000", False), ("995.00", "86.700", True)])
        # F-50 has a code and no name: the Fabric column reads the code rather than nothing.
        self.assertEqual({row["specification_name"] for row in rolls}, {"F-50"})

    def test_the_sacks_were_counted_at_each_step_scrapped_by_reason_and_baled(self):
        steps = self.read("suresh", "/api/manufacturing/operation-reports/")
        self.assertEqual([(row["step"].split(" · ")[1], row["quantity_good"]) for row in steps],
                         [("10 Print", "1050.0000")])
        scrap = self.read("suresh", "/api/manufacturing/run-flow/scrap/" + self.window())
        self.assertEqual([(row["item"], row["operation"], row["reason"], row["quantity"]) for row in scrap],
                         [("SACK-ATTA25", "Cut and stitch", "EDGE", "12"),
                          ("SACK-ATTA25", "Cut and stitch", "STITCH", "18")])
        bales = self.read("suresh", "/api/manufacturing/bales/")
        self.assertEqual([(bale["item"], bale["status"], bale["bags"], [line["bags"] for line in bale["lines"]])
                          for bale in bales], [("SACK-ATTA25", "sealed", "1000", ["500", "500"])])

    def test_the_crews_hours_read_as_time_booked_and_operator_yield(self):
        self.assertEqual(len(self.read("suresh", "/api/manufacturing/time-bookings/")), 4)
        rows = self.read("suresh", "/api/manufacturing/operator-yield/" + self.window())
        self.assertEqual(sorted((row["operator"], row["work_centre"], row["minutes"], row["ideal_minutes"],
                                 row["performance"]) for row in rows),
                         [("302", "EXT", "300.00", "258.67", "0.8622"), ("302", "PRINT", "13.00", "10.50", "0.8077"),
                          ("303", "LOOM", "86.00", "72.88", "0.8475"), ("304", "CONV", "14.00", "12.00", "0.8571")])

    def test_an_advance_waits_for_this_months_run_and_the_contract_gang_is_on_its_register(self):
        from django.utils import timezone

        today = timezone.localdate()
        (advance,) = self.read("kiran", "/api/hr/salary-advances/")
        # 12,000 given, 3,000 a month from the run for the month it was given in, nothing recovered yet.
        self.assertEqual([advance[key] for key in ("amount", "instalment", "recovered", "balance", "recover_from")],
                         ["12000.00", "3000.00", "0.00", "12000.00",
                          str(today.replace(day=calendar.monthrange(today.year, today.month)[1]))])
        (contractor,) = self.read("kiran", "/api/hr/labour-contractors/")
        self.assertEqual((contractor["party_name"], contractor["max_workers"]), ("Shramik Manpower Services", 20))
        self.assertEqual(sorted((worker["name"], worker["designation"]) for worker in
                                self.read("kiran", "/api/hr/contract-workers/")),
                         [("Rekha Gaikwad", "Bale packer"), ("Santosh Jadhav", "Loader")])

    def test_the_floor_kept_its_attendance_for_the_week(self):
        from django.utils import timezone

        today = timezone.localdate()
        worked = [today - datetime.timedelta(days=back) for back in range(7, 0, -1)
                  if (today - datetime.timedelta(days=back)).weekday() != 6]
        rows = self.read("kiran", "/api/hr/attendance/?page_size=100")
        self.assertEqual(sorted({(row["employee_number"], row["on"]) for row in rows}),
                         sorted((number, str(on)) for on in worked for number in ("301", "302", "303", "304")))
        self.assertEqual({row["status"] for row in rows}, {"present"})
        self.assertEqual([(row["employee_number"], row["late_minutes"]) for row in rows if row["late_minutes"]],
                         [("304", 25)] if today - datetime.timedelta(days=3) in worked else [])


class TheStoresAndPlanningShowTheDemoTests(SignsInAsTheDemo, TestCase):
    """
    O613 (stores and planning): the stores' documents, the gate and planning answered nothing on the demo. The demo
    now counts the spares cupboard two bearings short, writes off 150 rice sacks spoilt by a leak, moves 10,000
    cement sacks to the godown's first bay, has the lorry that brought the copolymer weighed in and out, sends a
    laptop out on a returnable pass with a visitor still on site, takes in two tonnes of Konkan Agro's own granule and sends 150 kg of it back,
    and plans the plant once from a year of shipments, a forecast and a build ahead. Each is read by its route as
    the person whose screen it is.
    """

    @classmethod
    def setUpTestData(cls):
        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())

    def read(self, username, path):
        answer = self.as_(username).get(path)
        self.assertEqual(answer.status_code, 200, (path, answer.content[:300]))
        return json.loads(answer.content)

    def test_the_store_counted_wrote_off_and_moved(self):
        (count,) = self.read("sunita", "/api/inventory/stock-counts/")
        self.assertEqual((count["posted"], count["reason_name"], [(line["item_label"].split(" ")[0], line["variance"])
                                                                   for line in count["lines"]]),
                         (True, "Short on count", [("SP-6205", "-2.0000")]))
        spoilt = [row for row in self.read("sunita", "/api/inventory/stock-adjustments/")
                  if row["reason_name"] == "Damaged or spoilt"]
        self.assertEqual([(row["posted"], [(line["item_label"].split(" ")[0], line["quantity"]) for line in row["lines"]])
                          for row in spoilt], [(True, [("SACK-RICE25", "-150.0000")])])
        (move,) = self.read("sunita", "/api/inventory/stock-transfers/")
        self.assertEqual((move["status"], move["to_name"], [(line["item_label"].split(" ")[0], line["quantity"])
                                                            for line in move["lines"]]),
                         ("received", "Finished goods godown", [("SACK-CEM50", "10000.0000")]))

    def test_a_customers_own_granule_came_in_at_no_value_and_what_was_not_used_went_back(self):
        from apps.inventory.models import Item, Warehouse

        (theirs,) = self.read("sunita", "/api/manufacturing/customer-material-receipts/")
        self.assertEqual((theirs["customer_name"], theirs["their_challan"], theirs["posted"],
                          [(line["item_label"].split(" ")[0], line["quantity"]) for line in theirs["lines"]]),
                         ("Konkan Agro Foods", "KAF/JW/0417", True, [("PP-RAFFIA", "2000.0000")]))
        (back,) = self.read("sunita", "/api/manufacturing/customer-material-returns/")
        self.assertEqual((back["posted"], [(line["receipt_line"], line["quantity"]) for line in back["lines"]]),
                         (True, [(theirs["lines"][0]["id"], "150.0000")]))
        # 2,000 in, 150 back: 1,850 of Konkan's on the premises, in the bay held for it and on no books.
        self.assertEqual(Item.objects.get(sku="PP-RAFFIA").on_hand_at(Warehouse.objects.get(code="KONK")),
                         Decimal("1850"))

    def test_the_gate_weighed_a_lorry_passed_a_laptop_out_and_has_a_visitor_in(self):
        visits = self.read("raju", "/api/inventory/gate-visits/")
        # Two lorries in with goods: the copolymer's, and the raffia lorry with two orders (apps/web/demo_pur.py).
        self.assertEqual(sorted((visit["purpose"], visit["status"]) for visit in visits),
                         [("gate_pass", "out"), ("inward_order", "out"), ("inward_order", "out"), ("visitor", "in")])
        weighings = self.read("sunita", "/api/inventory/weighings/")
        # The copolymer's lorry: 19,450 in, 9,380 out, 10,070 kg net (the claim on it is read with the trading lists).
        # The raffia lorry: 26,050 in, 16,020 out, 10,030 kg net, split over its two orders' receipts (tests_demo_pur).
        self.assertEqual(sorted((weighing["gross_kg"], weighing["tare_kg"], weighing["net_kg"], weighing["state"])
                                for weighing in weighings),
                         [("19450.000", "9380.000", "10070.000", "weighed"),
                          ("26050.000", "16020.000", "10030.000", "weighed")])
        (laptop,) = self.read("sunita", "/api/inventory/gate-passes/")
        self.assertEqual((laptop["kind"], laptop["status"], laptop["approved_by_name"],
                          [line["outstanding"] for line in laptop["lines"]]),
                         ("returnable", "out", "sunita", ["1.0000"]))

    def test_the_plan_ran_on_a_years_shipments_a_forecast_and_a_build_ahead(self):
        self.assertEqual(len(self.read("suresh", "/api/planning/shipment-history/")), 12)
        (forecast,) = self.read("suresh", "/api/planning/forecasts/")
        self.assertEqual((forecast["item_label"].split(" ")[0], forecast["quantity"]), ("SACK-CEM50", "200000.0000"))
        (ahead,) = self.read("suresh", "/api/planning/master-schedule/")
        self.assertEqual((ahead["item_label"].split(" ")[0], ahead["quantity"]), ("SACK-FERT50", "30000.0000"))
        (run,) = self.read("suresh", "/api/planning/runs/")
        self.assertTrue(run["is_complete"])
        orders = self.read("suresh", "/api/planning/planned-orders/")
        # The cement sacks the open sales orders want, made: the plan answers from the orders the demo holds.
        self.assertIn(("SACK-CEM50", "make", "sales"),
                      {(order["item_sku"], order["kind"], demand["source"]) for order in orders
                       for demand in order["demands"]})
        self.assertTrue(self.read("suresh", "/api/planning/actions/"))
        self.assertEqual(len(self.read("suresh", "/api/planning/settings/")), 1)


class TheTradingListsShowTheDemoTests(SignsInAsTheDemo, TestCase):
    """
    O613 (prices, dunning, recurring invoices, blanket agreements, reorder rules): each answered nothing on the demo.
    The dealers' price list is kept and given to nobody, so no order's price moves under it; the reminders run once
    for post, so nothing is emailed; the monthly charge for Sahyadri's printing cylinders starts next month. The
    year's raffia granule is on a blanket agreement with the first 18,000 kg called off as a draft, and the UV
    masterbatch has a reorder rule. The latest invoice in rupees has its e-invoice and e-way bill built, waiting for
    the portals. An atta sack is costed for a quote from the month's rates, and next year's standards are drafted.
    The imported container's bill of entry is entered as a draft for the accountant to post. Read by the AR Manager,
    the buyer and the accountant.
    """

    @classmethod
    def setUpTestData(cls):
        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())

    def read(self, path, username="rohit"):
        answer = self.as_(username).get(path)
        self.assertEqual(answer.status_code, 200, (path, answer.content[:300]))
        return json.loads(answer.content)

    def test_narmadas_buyer_reads_what_narmada_owes_on_the_portal_and_nothing_of_the_office(self):
        """w3-portal (demo_w3portal): Sanjay signs in with the demo's password; what he is shown owing is the books'."""
        from apps.core.models import Party
        from apps.sales.models import Invoice, outstanding_balance

        self.assertEqual([(row["email"], row["party_name"], row["status"]) for row in self.read("/api/portal/accounts/")],
                         [("sanjay@narmada.example", "Narmada Sugar Mills", "open")])
        summary = self.read("/api/portal/summary/", "sanjay@narmada.example")
        self.assertEqual((summary["party"], summary["amount_due"]),
                         ("Narmada Sugar Mills", str(outstanding_balance(Party.objects.get(code="C-NARM")))))
        invoices = self.read("/api/portal/invoices/", "sanjay@narmada.example")
        self.assertTrue(invoices)
        self.assertEqual({row["number"] for row in invoices},
                         set(Invoice.objects.filter(customer__code="C-NARM", posted=True)
                             .values_list("number", flat=True)))
        self.assertEqual(self.as_("sanjay@narmada.example").get("/api/sales/invoices/").status_code, 403)

    def test_narmadas_buyer_agreed_to_whatsapp_and_a_rule_for_each_template_waits_for_a_provider(self):
        """w3-portal part 2 (demo_w3portal): Sanjay's opt-in on a signed form; the four rules are off, the demo having
        no WhatsApp provider, so nothing is sent until one is set up and they are switched on."""
        from apps.core.rules import Rule

        self.assertEqual([(row["contact_name"], row["party_name"], row["mobile"], row["how"], row["standing"])
                          for row in self.read("/api/core/whatsapp-opt-ins/")],
                         [("Sanjay Patil", "Narmada Sugar Mills", "919825041122", "form", True)])
        self.assertEqual(sorted(Rule.objects.filter(action="whatsapp").values_list(
            "name", "whatsapp_template__name", "active")), [
            ("Dispatched on WhatsApp", "dispatched", False), ("Invoice sent on WhatsApp", "invoice_sent", False),
            ("Order confirmed on WhatsApp", "order_confirmed", False),
            ("Payment reminder on WhatsApp", "payment_reminder", False)])
        self.assertEqual(self.read("/api/core/whatsapp-messages/"), [])

    def test_the_posted_invoices_come_out_in_excel_and_grouped_as_the_books_hold_them(self):
        """
        Rohit (AR Manager) downloads the demo's posted invoices as Excel and groups them by customer: each total in
        the workbook is the invoice's own, a number at two places; each day Excel's day; each customer's total the
        sum of their invoices; and the whole totalled only if every invoice is in one currency.
        """
        from collections import defaultdict

        from apps.core import xlsx
        from apps.sales.models import Invoice

        from .tests_export import read_workbook

        rows = self.read("/api/sales/invoices/?posted=true&page_size=500")
        invoices = {invoice.number: invoice for invoice in Invoice.objects.filter(posted=True)}
        self.assertEqual(sorted(row["number"] for row in rows), sorted(invoices))
        body = {"endpoint": "/api/sales/invoices/", "query": {"posted": "true"}, "title": "Invoices",
                # Each column names its field, as the screen sends it: a figure is compared with that field alone.
                "columns": [{"label": "Number", "kind": "text", "key": "number"},
                            {"label": "Date", "kind": "date", "key": "invoice_date"},
                            {"label": "Total", "kind": "money", "key": "total"},
                            {"label": "Currency", "kind": "text", "key": "foreign_currency"}],
                "rows": [[row["number"], {"d": row["invoice_date"]}, {"n": row["total"]}, row["foreign_currency"]]
                         for row in rows], "ids": [row["id"] for row in rows]}
        answer = self.as_("rohit").post("/api/web/export/", body, format="json")
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        header, *written = read_workbook(answer.content)["Invoices"]
        self.assertEqual(len(written), len(invoices))
        for number, day, total, *currency in written:
            invoice = invoices[number[0]]
            self.assertEqual(day, (Decimal(xlsx.day_number(invoice.invoice_date)), "dd-mm-yyyy"))
            self.assertEqual(total, (invoice.total(), "#,##0.00"))

        grouped = self.read("/api/web/summary/?endpoint=/api/sales/invoices/&by=customer&posted=true")
        by_customer, currencies = defaultdict(Decimal), defaultdict(set)
        for invoice in invoices.values():
            by_customer[str(invoice.customer_id)] += invoice.total()
            currencies[str(invoice.customer_id)].add(invoice.currency_id)
        for group in grouped["rows"]:
            expected = by_customer[group["key"]] if len(currencies[group["key"]]) == 1 else None
            self.assertEqual(group["sums"]["total"], None if expected is None else str(expected), group["label"])
        one = len({invoice.currency_id for invoice in invoices.values()}) == 1
        self.assertEqual(grouped["total"]["sums"]["total"],
                         str(sum(invoice.total() for invoice in invoices.values())) if one else None)

    def test_the_dealers_list_is_kept_and_is_nobodys_default(self):
        # The lists with no customer: a customer's own is their rate contract (O876, the next test).
        (dealers,) = [row for row in self.read("/api/sales/price-lists/") if row["customer"] is None]
        self.assertEqual((dealers["code"], dealers["is_default"]), ("DEALER-26", False))
        self.assertEqual(sorted((entry["item_label"].split(" ")[0], entry["min_quantity"], entry["unit_price"])
                                for entry in dealers["entries"]),
                         [("SACK-CEM50", "1.0000", "7.95"), ("SACK-CEM50", "50000.0000", "7.80"),
                          ("SACK-FERT50", "1.0000", "11.40"), ("SACK-RICE25", "1.0000", "9.10")])

    def test_sahyadris_rate_contract_prices_imrans_draft_order(self):
        """O876: the demo showed no rate contract. Figures in /home/user/work/calc_w3-portal/part3_demo.py."""
        from django.utils import timezone

        from apps.core.models import Party

        sahyadri = Party.objects.get(code="C-SAHY")
        (contract,) = [row for row in self.read("/api/sales/price-lists/") if row["customer"] is not None]
        today = timezone.localdate()
        start = datetime.date(today.year if today.month >= 4 else today.year - 1, 4, 1)
        self.assertEqual((contract["code"], contract["customer"], contract["customer_name"], contract["is_default"],
                          contract["valid_from"], contract["valid_to"]),
                         ("RC-SAHY", sahyadri.pk, "Sahyadri Cement Works", False, start.isoformat(),
                          datetime.date(start.year + 1, 3, 31).isoformat()))
        self.assertEqual([(entry["item_label"].split(" ")[0], entry["min_quantity"], entry["unit_price"])
                          for entry in contract["entries"]], [("SACK-CEM50", "1.0000", "9.70")])
        # Imran, the rep who carries Sahyadri, reads his draft priced on it.
        drafts = self.read(f"/api/sales/sales-orders/?customer={sahyadri.pk}&status=draft", "imran")
        (order,) = [row for row in drafts if any(line["rate_contract_code"] == "RC-SAHY" for line in row["lines"])]
        (line,) = order["lines"]
        self.assertEqual((line["quantity"], line["unit_price"], line["contract_price"], line["rate_contract_code"]),
                         ("20000.0000", "9.70", "9.70", "RC-SAHY"))
        self.assertEqual((order["subtotal"], order["tax_total"], order["total"]), ("194000.00", "34920.00", "228920.00"))

    def test_each_shared_view_is_offered_to_someone_beside_its_keeper(self):
        """O877: both shared views were shared with roles only their makers held, so nobody could pick them up."""
        def offered(username, screen):
            return [(row["name"], row["kept_by"], row["mine"]) for row in
                    self.as_(username).get("/api/core/saved-filters/", {"screen": screen}).json()]

        self.assertEqual(offered("priya", "/sales/invoices"), [("Posted invoices", "Imran Shaikh", False)])
        self.assertEqual(offered("ravi", "/purchasing/bills"), [("Bills to post", "Plant Administrator", False)])
        # Shared with a role, not with everyone: the AR Manager and the accountant are offered neither.
        self.assertEqual(offered("rohit", "/sales/invoices"), [("Drafts to post", "Rohit Bhosale", True)])
        self.assertEqual(offered("anita", "/purchasing/bills"), [])

    def test_what_is_overdue_has_its_reminder_recorded_for_post_not_emailed(self):
        self.assertEqual([level["days_overdue"] for level in self.read("/api/sales/dunning-levels/")], [7, 30, 60])
        notices = self.read("/api/sales/dunning-notices/")
        self.assertTrue(notices)
        for notice in notices:
            self.assertEqual((notice["sent_to"], notice["sent_at"]), ("", None), notice)
            self.assertGreaterEqual(notice["days_overdue"], 7, notice)
            self.assertGreater(Decimal(notice["amount_due"]), 0, notice)

    def test_the_monthly_charge_waits_for_next_month(self):
        from django.utils import timezone

        today = timezone.localdate()
        (cylinders,) = self.read("/api/sales/recurring-invoices/")
        self.assertEqual((cylinders["code"], cylinders["next_run_date"], cylinders["auto_post"]),
                         ("RI-CYL", str((today.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)), False))
        self.assertEqual([(line["total"], line["charged_taxes"]) for line in cylinders["lines"]],
                         [("2950.00", ["CGST9", "SGST9"])])

    def test_the_years_granule_is_on_a_blanket_agreement_and_its_first_lorry_called_off(self):
        (agreement,) = self.read("/api/purchasing/blanket-orders/", "ravi")
        self.assertEqual((agreement["vendor_name"], agreement["status"]), ("Granule House Polymers", "confirmed"))
        # 120,000 kg at 109: 13,080,000; from Gujarat, so integrated tax at 18%.
        self.assertEqual([(line["quantity"], line["quantity_released"], line["quantity_remaining"], line["net_amount"],
                           line["charged_taxes"]) for line in agreement["lines"]],
                         [("120000.0000", "18000.0000", "102000.0000", "13080000.00", ["IGST18"])])
        called = self.read("/api/purchasing/purchase-orders/?status=draft", "ravi")
        self.assertEqual([(order["vendor_name"], [line["quantity"] for line in order["lines"]]) for order in called],
                         [("Granule House Polymers", ["18000.0000"])])
        (rule,) = self.read("/api/purchasing/reorder-rules/", "ravi")
        self.assertEqual((rule["item_label"].split(" ")[0], rule["minimum"], rule["target"], rule["vendor_name"]),
                         ("UV-MB", "150.0000", "400.0000", "Western Masterbatch Pvt Ltd"))

    def test_the_latest_invoice_has_its_e_invoice_and_e_way_bill_built_and_waiting_for_the_portals(self):
        from apps.sales.models import Invoice

        latest = Invoice.objects.filter(posted=True, credits__isnull=True, currency__is_base=True).order_by(
            "-invoice_date", "-pk").first()
        (built,) = self.read("/api/gst/e-invoices/", "anita")
        # Built and kept, with no IRN: registering it is the portal's answer, and nothing it could not be refused.
        self.assertEqual((built["invoice_number"], built["irn"], built["warnings"]), (latest.number, "", []))
        self.assertEqual(Decimal(str(built["payload"]["ValDtls"]["TotInvVal"])), latest.total())
        (bill,) = self.read("/api/gst/eway-bills/", "anita")
        self.assertEqual((bill["document_number"], bill["number"], bill["required"], bill["vehicle_number"]),
                         (latest.number, "", True, "MH12RT5508"))

    def test_an_atta_sack_is_costed_for_a_quote_and_next_years_standards_drafted(self):
        (sheet,) = self.read("/api/manufacturing/cost-sheets/")
        # Material 8.560159 (the rate sheet over the walked recipe), conversion 2.798376 (four stages a kilogramme
        # and packing a sack), less 0.258835 of regrind back: 11.099700; 8% overhead 0.887976; cost 11.987676;
        # 12% margin, 13.426197, quoted at 13.43.
        self.assertEqual([sheet[key] for key in ("specification_code", "quantity", "material", "conversion", "credit",
                                                 "overhead", "cost", "price", "quoted_price")],
                         ["B-ATTA25", "100000.00", "8.560159", "2.798376", "0.258835", "0.887976", "11.987676",
                          "13.426197", "13.43"])
        (version,) = self.read("/api/manufacturing/cost-versions/", "anita")
        self.assertEqual((version["is_published"], version["effective_from"][5:]), (False, "04-01"))
        self.assertGreater(version["items"], 0)
        self.assertEqual(len(self.read("/api/manufacturing/standard-costs/", "anita")), version["items"])

    def test_the_imported_containers_bill_of_entry_is_entered_for_the_accountant_to_post(self):
        (entry,) = self.read("/api/purchasing/bills-of-entry/", "anita")
        # USD 50,000 FOB, 1,150 freight and 52 insurance at 84.10: 4,306,088.20. Duty to the rupee, line by line
        # (calc_g53/o613_boe.py): BCD 322,956, social welfare surcharge 32,296, IGST 839,041.
        self.assertEqual([entry[key] for key in ("status", "fob_total", "assessable_total", "bcd_total", "sws_total",
                                                 "duty_total", "igst_total", "duty_bill")],
                         ["draft", "50000.00", "4306088.20", "322956.00", "32296.00", "355252.00", "839041.00", None])


class TheBooksAndTheFloorsMastersShowTheDemoTests(SignsInAsTheDemo, TestCase):
    """
    O613 (the last of it): bank statements, salary files, remittances and the floor's masters answered nothing on the
    demo. HDFC is reconciled from the month after going live, a cheque from the old books outstanding at that cut-off;
    September's statement is matched and closed, October's carries the bank's charges and is left open; the posted run's salary file is paid and its provident fund paid
    over to the EPFO; the press has its setup families and changeovers, the looms and the extruder their critical
    positions, the day shift its crew, the plant its power tariff and its lane to the godown; the runs on the floor
    name the tools they wear. Read by the accountant, the payroll officer, the production supervisor and maintenance.
    """

    @classmethod
    def setUpTestData(cls):
        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())

    def read(self, path, username):
        answer = self.as_(username).get(path)
        self.assertEqual(answer.status_code, 200, (path, answer.content[:300]))
        return json.loads(answer.content)

    def test_reconciled_from_its_cut_off_september_closes_and_october_differs_by_the_charges_alone(self):
        statements = sorted(self.read("/api/accounting/bank-statements/", "anita"), key=lambda row: row["start_date"])
        self.assertEqual(len(statements), 2)
        first, last = statements
        self.assertEqual(last["opening_balance"], first["closing_balance"])
        self.assertEqual((first["closed"], last["closed"]), (True, False))
        (hdfc,) = [row for row in self.read("/api/accounting/accounts/?holds_money=true", "anita")
                   if row["id"] == first["bank_account"]]
        self.assertEqual(hdfc["reconciled_from"], first["start_date"])
        # The cheque from the old books, outstanding at the cut-off, paid on September's statement (O615).
        (cheque,) = self.read("/api/accounting/bank-cut-off-items/", "anita")
        self.assertEqual((cheque["reference"], cheque["amount"], cheque["shown_on"]),
                         ("000431", "-25000.00", f"{hdfc['code']} to {datetime.date.fromisoformat(first['end_date']):%d %b %Y}"))
        september = self.read(f"/api/accounting/bank-statement-lines/?statement={first['id']}", "anita")
        self.assertEqual([line["description"] for line in september if not line["resolved"]], [])
        # The journals typed through the bank are matched too (O614): the power bill among them.
        self.assertTrue(any(line["booked_entry"] and "power" in line["description"].lower() for line in september),
                        september)
        lines = self.read(f"/api/accounting/bank-statement-lines/?statement={last['id']}", "anita")
        self.assertEqual(Decimal(last["closing_balance"]) - Decimal(last["opening_balance"]),
                         sum(Decimal(line["amount"]) for line in lines))
        self.assertEqual([(line["description"], line["amount"]) for line in lines if not line["resolved"]],
                         [("Charges incl GST: NEFT, statement", "-590.00")])
        self.assertTrue(any(line["payment"] for line in lines), lines)
        # What the bank took that the books have not booked is the whole difference.
        report = self.read(f"/api/accounting/bank-statements/{last['id']}/reconciliation/", "anita")
        self.assertEqual((report["unpresented"], report["difference"], report["reconciled"]), ([], "590.00", False))

    def test_a_split_batch_the_laminators_trim_and_a_shipments_certificate(self):
        # O613: rebatches, job-work losses and test certificates answered nothing. Read by the supervisor who
        # splits batches and sends certificates, and by the stores manager who keeps what is out at job work.
        (split,) = self.read("/api/manufacturing/rebatches/", "suresh")
        self.assertEqual((split["reason"], split["posted"]), ("Split for the two looms on the night shift", True))
        (trim,) = self.read("/api/manufacturing/job-work-losses/", "sunita")
        self.assertEqual((trim["quantity"], trim["voided_at"]), ("9.5000", None))
        (certificate,) = self.read("/api/manufacturing/test-certificates/", "suresh")
        self.assertTrue(certificate["number"] and certificate["content"], certificate)
        calls = self.read("/api/sales/call-offs/", "rohit")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len({row["line"] for row in calls}), 1)

    def test_the_posted_run_is_paid_by_its_salary_file_and_its_provident_fund_paid_over(self):
        from apps.hr.payroll import PayRun, _deducted, remitted

        (paid,) = self.read("/api/hr/salary-files/", "kiran")
        self.assertIsNotNone(paid["payment"])
        run = PayRun.objects.get(status="posted")
        remittances = self.read("/api/hr/statutory-remittances/", "kiran")
        self.assertTrue(remittances)
        for remittance in remittances:
            from apps.accounting.models import Account

            account = Account.objects.get(pk=remittance["liability_account"])
            self.assertEqual(remitted(account, run.period_start), _deducted(account, run.period_start), account)

    def test_the_floor_has_its_families_changeovers_positions_crew_tariff_and_tools(self):
        def read(path):
            return self.read(f"/api/manufacturing/{path}/", "suresh")

        self.assertEqual(sorted({row["family"] for row in read("setup-families")}),
                         ["2C-CEMENT", "2C-FOOD", "4C-FOOD"])
        self.assertEqual(len(read("changeover-rules")), 4)
        self.assertEqual(sorted(row["code"] for row in read("machine-positions")),
                         ["BRG-SHUTTLE", "BRG-SHUTTLE", "HEATER-Z3"])
        self.assertEqual(len(read("crew-assignments")), 3)
        self.assertEqual([row["rate"] for row in self.read("/api/manufacturing/energy-tariffs/", "vikas")],
                         ["8.6500"])
        # O822: approved by the customer's artwork in sales, v1, not by a date typed on the design.
        self.assertEqual([(row["code"], row["is_approved"], row["approved_version"], row["approved_by"])
                          for row in read("print-designs")], [("D-ATTA25", True, 1, "V. Joshi, purchase head")])
        self.assertEqual(len(read("tape-run-settings")), 1)
        from apps.manufacturing.tooling import Tool, ToolUsage

        self.assertEqual(sorted(row["code"] for row in read("tools")),
                         ["CYL-ATTA-1", "CYL-ATTA-2", "DIE-5080", "REED-50"])
        worn = set(ToolUsage.objects.values_list("tool__code", flat=True))
        self.assertEqual(worn, set(Tool.objects.values_list("code", flat=True)))

    def test_the_lane_to_the_godown_the_tagged_customers_and_two_suppliers_banks(self):
        (lane,) = self.read("/api/planning/transfer-routes/", "suresh")
        self.assertEqual(lane["lead_days"], 1)
        self.assertEqual(sorted(tag["name"] for tag in self.read("/api/core/party-tags/", "anita")),
                         ["Export", "Key account"])
        self.assertEqual(sorted((row["bank_name"].split(",")[0], row["ifsc"], row["is_primary"])
                                for row in self.read("/api/core/bank-accounts/", "ravi")),
                         [("ICICI Bank", "ICIC0000004", True), ("State Bank of India", "SBIN0000575", True)])

    def test_a_short_weight_claimed_and_a_circular_revised_back_dated_drafts_both_differences(self):
        """
        O613 (weight claims, rate differences, price clauses): worked in calc_g57/cases.py. The copolymer's challan
        said 10,140 kg and the weighbridge 10,070 net: 70 kg short, beyond the 50.70 allowed, claimed at the receipt's
        124 a kg, 8,680.00, open until the bill comes. The raffia circular revised from 100 to 104: 4.00 a kg on the
        6,000, 7,000 and 5,000 kg on the circular, 72,000.00, drafted as a bill with IGST 12,960.00; and 0.296 a sack
        on the 135,000 cement sacks shipped since, under a clause at 74 g, 39,960.00, drafted as an invoice with CGST
        and SGST of 3,596.40 each. Nothing posted: read by the buyer and the AR Manager.
        """
        (claim,) = self.read("/api/purchasing/weight-claims/", "ravi")
        self.assertEqual((claim["vendor_name"], claim["against"], claim["quantity"], claim["value"], claim["status"]),
                         ("Granule House Polymers", "supplier", "70.0000", "8680.00", "open"))
        (note,) = self.read("/api/purchasing/rate-differences/", "ravi")
        self.assertEqual((note["vendor_name"], note["status"], note["total"], note["supplier_reference"]),
                         ("Granule House Polymers", "draft", "72000.00", "GRAN/RD/26/0412"))
        rows = self.read(f"/api/purchasing/rate-difference-lines/?note={note['id']}", "ravi")
        self.assertEqual(sorted((row["quantity_kg"], row["index_was"], row["index_now"], row["amount"]) for row in rows),
                         [("5000.000", "100.0000", "104.0000", "20000.00"), ("6000.000", "100.0000", "104.0000", "24000.00"),
                          ("7000.000", "100.0000", "104.0000", "28000.00")])
        bill = self.read(f"/api/purchasing/bills/{note['bill']}/", "ravi")
        self.assertEqual((bill["posted"], bill["subtotal"], bill["tax_total"], bill["total"]),
                         (False, "72000.00", "12960.00", "84960.00"))
        (clause,) = self.read("/api/sales/price-clauses/", "rohit")
        self.assertEqual((clause["base_value"], clause["polymer_kg_per_unit"], clause["threshold_percent"]),
                         ("100.0000", "0.074000", "2.00"))
        (varied,) = self.read("/api/sales/price-variation-bills/", "rohit")
        self.assertEqual((varied["total"], varied["credit_note"], varied["cancelled"]), ("39960.00", None, False))
        self.assertEqual([(row["quantity"], row["index_value"], row["variation_per_unit"], row["amount"])
                          for row in varied["lines"]], [("135000.0000", "104.0000", "0.296000", "39960.00")])
        invoice = self.read(f"/api/sales/invoices/{varied['invoice']}/", "rohit")
        self.assertEqual((invoice["customer_name"], invoice["posted"], invoice["subtotal"], invoice["tax_total"],
                          invoice["total"]), ("Sahyadri Cement Works", False, "39960.00", "7192.80", "47152.80"))

    def test_the_circular_bill_is_numbered_apart_from_the_bills_the_story_makes(self):
        """
        O564: the bill for the raffia bought on the circular was typed as "GRAN/2610/118", the shape buy() gives every
        bill it makes (vendor code, the month, the order's number). Whenever October's Granule House order was order
        118, as it can be on PostgreSQL, whose sequences no rollback resets, the section was refused as a second bill
        of that invoice and the whole demo with it, the lane deciding by what ran before it. Its number is its own.
        """
        import re

        from apps.purchasing.models import Bill

        (bill,) = Bill.objects.filter(lines__order_line__rate_contract__isnull=False).distinct()
        self.assertIsNone(re.fullmatch(r"[A-Z]{4}/\d{4}/\d{3,}", bill.reference), bill.reference)
        self.assertTrue(bill.reference.startswith("GRAN/"), bill.reference)

    def test_the_second_tape_line_is_on_schedule_ii_with_its_screw_and_a_double_shift(self):
        """
        w3: EXT-2 on Schedule II, 42,00,000 less 2,10,000 over 180 months from the first of the story's July; its screw
        and barrel 6,00,000 less 30,000 over 60. Three whole months each by last month: the line's total to date is
        39,90,000 x 3 / 180 = 66,500.00, the screw's 5,70,000 / 60 = 9,500.00 a month. The double shift runs from the
        20th of the month before last to the 10th of last month, and those months move with the day the demo is
        loaded, so each month's extra is worked from its days: base x (days / 2) / (days in the month x life).
        """
        from fractions import Fraction

        from django.utils import timezone

        def extra(base, life, days_double, days_in_month):
            value = Fraction(base) * Fraction(days_double, 2) / (days_in_month * life)
            return str((Decimal(value.numerator) / Decimal(value.denominator)).quantize(Decimal("0.01"), "ROUND_HALF_UP"))

        today = timezone.localdate()
        last = today.replace(day=1) - datetime.timedelta(days=1)
        before = last.replace(day=1) - datetime.timedelta(days=1)
        assets = self.read("/api/assets/assets/?search=EXT-2", "anita")
        (line,) = [row for row in assets if not row["parent"]]
        (screw,) = [row for row in assets if row["parent"] == line["id"]]
        self.assertEqual((line["status"], line["cost"], line["salvage_value"], line["life_months"]),
                         ("in_service", "4200000.00", "210000.00", 180))
        self.assertEqual((screw["status"], screw["cost"], screw["salvage_value"], screw["life_months"]),
                         ("in_service", "600000.00", "30000.00", 60))
        for asset, base, life, normal in ((line, 3990000, 180, "66500.00"), (screw, 570000, 60, "28500.00")):
            charges = self.read(f"/api/assets/depreciation/?asset={asset['id']}", "anita")
            self.assertEqual(sum(Decimal(row["amount"]) for row in charges if row["kind"] == "normal"), Decimal(normal))
            self.assertEqual(sorted((row["period_end"], row["amount"]) for row in charges if row["kind"] == "extra_shift"),
                             [(str(before), extra(base, life, before.day - 19, before.day)),
                              (str(last), extra(base, life, 10, last.day))])
        # The schedule for the notes foots, opening to closing, for the category.
        start = datetime.date(today.year - (today.month < 4), 4, 1)
        schedule = self.read(f"/api/assets/assets/schedule/?start={start}&end={today}", "anita")
        (row,) = [row for row in schedule["rows"] if row["category"] == "PM-S2"]
        for opening, closing, more, less, moved in (
                ("gross_opening", "gross_closing", "additions", "disposals", "gross_adjustments"),
                ("depreciation_opening", "depreciation_closing", "depreciation_for_period", "depreciation_on_disposals",
                 "depreciation_adjustments")):
            self.assertEqual(Decimal(row[opening]) + Decimal(row[more]) - Decimal(row[less]) + Decimal(row[moved]),
                             Decimal(row[closing]), row)
        self.assertEqual(row["gross_closing"], "4800000.00")

    def test_vendor_balances_are_confirmed_and_a_neft_file_waits_to_be_sent(self):
        """
        w3: vendors confirmed as at the end of last month; Granule House differs by its invoice GH/2291 for
        11,800.00, which is all their list says, so nothing is left unexplained. A NEFT file of today pays Granule
        House 1,18,000.00 and Western Masterbatch 35,400.00 (1,53,400.00) from HDFC's account 50200012345678.
        """
        from django.utils import timezone

        today = timezone.localdate()
        (granule,) = self.read("/api/accounting/balance-confirmations/?status=differs", "anita")
        self.assertEqual((granule["party_code"], granule["as_at"], granule["difference"], granule["unexplained"]),
                         ("V-GRAN", str(today.replace(day=1) - datetime.timedelta(days=1)), "11800.00", "0.00"))
        self.assertEqual(Decimal(granule["their_balance"]) - Decimal(granule["balance"]), Decimal("11800.00"))
        rows = self.read("/api/accounting/balance-confirmations/differences/", "anita")["results"]
        self.assertEqual([(row["party"], row["reference"], row["amount"]) for row in rows],
                         [("V-GRAN", "GH/2291", "11800.00")])
        (made,) = self.read("/api/accounting/vendor-transfer-files/", "anita")
        self.assertEqual((made["total"], made["sent"], made["mode"], made["value_date"]),
                         ("153400.00", False, "neft", str(today)))
        self.assertEqual(sorted((row["party"], row["amount"]) for row in made["rows"]),
                         [("V-GRAN", "118000.00"), ("V-WMB", "35400.00")])
        csv = self.as_("anita").get(f"/api/accounting/vendor-transfer-files/{made['id']}/csv/").content.decode()
        self.assertIn(f"NEFT,{today:%d/%m/%Y},50200012345678,Granule House Polymers,000405012345,ICIC0000004,"
                      "118000.00,", csv)
        self.assertIn("Total,,,,,,153400.00,,2 transfers", csv)


class TheCementVariationWhateverTheDayTests(SignsInAsTheDemo, TestCase):
    """
    The demo's price variation bills Sahyadri's last cement order, 135,000 sacks at 0.296, 39,960.00, on any day it
    is loaded. Its revision is dated from today and the story's orders by whole months, and the clause went on the
    first sacks shipped since the revision: on the 1st to the 7th that was Sahyadri's 150,000 (44,400.00), on the 5th
    to the 13th Narmada's 54,000, and on 31 January and 31 August nothing had shipped and the demo stopped. Every day
    for two years in /home/user/work/calc_g58/variation_days.py; here one day of each kind, two years on. On 1 March
    the order ships that day, so the bill runs to it.
    """

    def loaded_on(self, month, day):
        from django.utils import timezone

        today = timezone.localdate()
        days_on = datetime.date(today.year + 2, month, day) - today
        real = timezone.now
        moved = mock.patch("django.utils.timezone.now", side_effect=lambda: real() + days_on)
        moved.start()
        self.addCleanup(moved.stop)
        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())
        self.assertEqual(timezone.localdate(), datetime.date(today.year + 2, month, day))
        return self.as_("rohit")

    def assert_the_variation(self, client):
        (varied,) = json.loads(client.get("/api/sales/price-variation-bills/").content)
        self.assertEqual([(row["quantity"], row["variation_per_unit"], row["amount"]) for row in varied["lines"]],
                         [("135000.0000", "0.296000", "39960.00")])
        invoice = json.loads(client.get(f"/api/sales/invoices/{varied['invoice']}/").content)
        self.assertEqual((invoice["customer_name"], invoice["posted"], invoice["subtotal"]),
                         ("Sahyadri Cement Works", False, "39960.00"))
        (note,) = json.loads(self.as_("ravi").get("/api/purchasing/rate-differences/").content)
        self.assertEqual(note["total"], "72000.00")

    def test_on_the_first_of_march_the_order_ships_that_day_and_is_billed_to_it(self):
        self.assert_the_variation(self.loaded_on(3, 1))

    def test_on_the_tenth_it_is_sahyadris_order_not_narmadas(self):
        self.assert_the_variation(self.loaded_on(6, 10))

    def test_on_the_thirty_first_of_january_the_demo_loads_and_bills_it(self):
        self.assert_the_variation(self.loaded_on(1, 31))
