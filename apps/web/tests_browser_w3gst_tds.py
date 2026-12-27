"""
w3-gst part 2 in the browser: interest on TDS paid over late, booked from what is owed and paid by challan, then the
challan voided and the charge taken back, as the AP Manager; the due dates kept and confirmed by the Controller and
read by the GST Officer, who books no charge. Figures from calc_w3-gst/part2.py:

  1,234 deducted from a contractor on 31 Jan 2026 (a February of 28 days), due by 7 Feb, paid over on 8 Feb:
  one month or part at 1.5% on 1,200 = 18.00; TRACES, counting calendar months, would ask 36.00.

  26Q for April to June 2026 (1,000 deducted on 15 May), due 31 Jul 2026, filed 2 Aug: 2 days at 200 = 400.00, under
  the statement's tax of 1,000.00. The quarter is the 2025 Act's, so the screens name it Form 140 (O967).
"""

import datetime
import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.dated_rates import DueDateRule, statutory_due
from apps.accounting.tds import TdsFigure, TdsFigureKind, TdsStatement, tds_figure_on
from apps.purchasing.models import TdsChallan
from apps.purchasing.tds import TdsCharge
from apps.purchasing.tests_tds_charges import ChargesCase

from .tests_browser import BrowserMixin

D = datetime.date


class TdsInterestInTheBrowserTests(BrowserMixin, ChargesCase, StaticLiveServerTestCase):
    def test_owed_booked_paid_then_voided_and_taken_back(self):
        deduction = self.deducted("1234", D(2026, 1, 31))
        self.pay(deduction, D(2026, 2, 8))
        page = self.sign_in(self.login_for("AP Manager"), "/app/accounts/tds-charges-owed?as_of=2026-02-09")
        row = page.locator("tbody tr", has_text=deduction.bill.number)
        expect(row).to_contain_text("18.00")
        expect(row).to_contain_text("36.00")
        row.get_by_role("link", name="Book").click()
        page.wait_for_url(re.compile(r"/accounts/tds-charges/new\?"))
        page.get_by_role("combobox", name="Expense account").fill("6810")
        page.get_by_role("option", name=re.compile("6810")).click()
        page.get_by_label("Booked on").fill("2026-02-09")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/tds-charges/\d+$"))
        expect(page.locator("main")).to_contain_text("Booked")
        charge = TdsCharge.objects.get()
        self.assertEqual((charge.amount, charge.kind, charge.deduction_id, charge.months),
                         (Decimal("18.00"), "late_deposit", deduction.pk, 1))
        expect(page.locator("main")).to_contain_text("18.00")

        page.goto(f"{self.live_server_url}/app/accounts/tds-charge-challans/new")
        page.get_by_label("Booked under").select_option(label="194C · Contractors")
        page.get_by_label("Paid on").fill("2026-02-10")
        page.get_by_role("combobox", name="From").fill("1010")
        page.get_by_role("option", name=re.compile("1010")).click()
        page.get_by_label("Challan number").fill("00099")
        page.get_by_label("BSR code").fill("0510001")
        page.get_by_label("Amount", exact=True).fill("18.00")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/tds-challans/\d+$"))
        challan = TdsChallan.objects.get(challan_number="00099")
        self.assertEqual((challan.amount, TdsCharge.objects.get().challan_id), (Decimal("18.00"), challan.pk))
        expect(page.locator("main")).to_contain_text("18.00")

        # Back: the payment did not go through, so the charge is owed again, and then taken back.
        page.get_by_role("button", name="Void").click()
        expect(page.locator("main")).to_contain_text("Voided")
        page.goto(f"{self.live_server_url}/app/accounts/tds-charges/{charge.pk}")
        expect(page.get_by_role("button", name="Reverse")).to_be_visible()
        page.get_by_role("button", name="Reverse").click()
        expect(page.get_by_role("button", name="Reverse")).to_have_count(0)
        expect(page.locator("main")).to_contain_text("Reversed")
        self.assertIsNotNone(TdsCharge.objects.get().reversed_on)
        self.assertEqual(self.balance(self.interest), Decimal("0"))
        self.assertEqual(self.problems, [])

    def test_the_controller_keeps_a_due_date_and_the_officer_reads_it(self):
        statutory_due("gstr1", D(2026, 11, 1))  # the statutory file's rows, carried as a first read leaves them
        controller = self.sign_in(self.login_for("Controller"), "/app/settings/due-dates")
        expect(controller.locator("tbody tr", has_text="GSTR-1")).to_contain_text("11")
        controller.goto(f"{self.live_server_url}/app/settings/due-dates/new")
        controller.get_by_label("Obligation").select_option(label="GSTR-1")
        controller.get_by_label("First period from").fill("2027-04-01")
        controller.get_by_label("Months after the period").fill("1")
        controller.get_by_label("Day", exact=True).fill("13")
        controller.get_by_label("Authority").fill("Test notification extending the day")
        controller.get_by_role("button", name="Create", exact=True).click()
        controller.wait_for_url(re.compile(r"/settings/due-dates/\d+$"))
        expect(controller.locator("main")).to_contain_text("To confirm")
        rule = DueDateRule.objects.get(obligation="gstr1", applies_from=D(2027, 4, 1))

        officer = self.sign_in(self.login_for("GST Officer"), f"/app/settings/due-dates/{rule.pk}", page=self.new_page())
        expect(officer.locator("main")).to_contain_text("To confirm")
        expect(officer.get_by_role("button", name="Confirm")).to_have_count(0)

        controller.get_by_role("button", name="Confirm").click()
        expect(controller.get_by_role("button", name="Confirm")).to_have_count(0)
        self.assertEqual(statutory_due("gstr1", D(2027, 4, 1)), D(2027, 5, 13))
        self.assertEqual(statutory_due("gstr1", D(2027, 3, 1)), D(2027, 4, 11))
        self.assertEqual(self.problems, [])


class StatementFeeInTheBrowserTests(BrowserMixin, ChargesCase, StaticLiveServerTestCase):
    def test_a_statement_filed_late_its_fee_booked_and_taken_back(self):
        self.deducted("1000", D(2026, 5, 15))
        page = self.sign_in(self.login_for("AP Manager"), "/app/accounts/tds-statements/new")
        page.get_by_label("Statement", exact=True).select_option(label="Tax deducted from residents")
        page.get_by_label("Quarter from").fill("2026-04-01")
        page.get_by_label("Filed on").fill("2026-08-02")
        page.get_by_label("Receipt number").fill("123456789012345")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/tds-statements/\d+$"))
        expect(page.locator("main")).to_contain_text("2 day(s) late")
        expect(page.locator("main")).to_contain_text("Form 140, tax deducted from residents")
        statement = TdsStatement.objects.get()
        self.assertEqual((statement.form, statement.quarter_start, statement.filed_on, statement.due()),
                         ("26Q", D(2026, 4, 1), D(2026, 8, 2), D(2026, 7, 31)))
        expect(page.get_by_role("button", name="Delete")).to_have_count(0)

        page.goto(f"{self.live_server_url}/app/accounts/tds-charges-owed?as_of=2026-08-03")
        fee = page.locator("tbody tr", has_text="Form 140")
        expect(fee).to_contain_text("2 day(s)")
        expect(fee).to_contain_text("1,000.00")
        expect(fee).to_contain_text("400.00")
        fee.get_by_role("link", name="Book").click()
        page.wait_for_url(re.compile(r"/accounts/tds-charges/new\?kind=late_filing"))
        expect(page.get_by_label("Quarter from")).to_have_value("2026-04-01")
        page.get_by_label("Owed under").select_option(label="194C · Contractors")
        page.get_by_role("combobox", name="Expense account").fill("6810")
        page.get_by_role("option", name=re.compile("6810")).click()
        page.get_by_label("Booked on").fill("2026-08-03")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/tds-charges/\d+$"))
        expect(page.locator("main")).to_contain_text("Booked")
        charge = TdsCharge.objects.get()
        self.assertEqual((charge.kind, charge.form, charge.quarter_start, charge.days, charge.base, charge.amount),
                         ("late_filing", "26Q", D(2026, 4, 1), 2, Decimal("1000.00"), Decimal("400.00")))
        expect(page.locator("main")).to_contain_text("400.00")
        self.assertEqual(self.balance(self.interest), Decimal("400.00"))

        # Back: booked to the wrong section, say; taken back while no challan has paid it, and owed again.
        page.get_by_role("button", name="Reverse").click()
        expect(page.locator("main")).to_contain_text("Reversed")
        expect(page.get_by_role("button", name="Reverse")).to_have_count(0)
        self.assertEqual(self.balance(self.interest), Decimal("0"))

        # The Controller reads what is owed and is not offered to book it.
        controller = self.sign_in(self.login_for("Controller"), "/app/accounts/tds-charges-owed?as_of=2026-08-03",
                                  page=self.new_page())
        row = controller.locator("tbody tr", has_text="Form 140")
        expect(row).to_contain_text("400.00")
        expect(self.links(row, "Book")).to_have_count(0)
        # And whoever books is offered it again, now that it is owed once more.
        page.goto(f"{self.live_server_url}/app/accounts/tds-charges-owed?as_of=2026-08-03")
        expect(self.links(page.locator("tbody tr", has_text="Form 140"), "Book")).to_have_count(1)
        self.assertEqual(self.problems, [])

    def test_the_controller_keeps_a_tds_figure_and_the_ap_manager_reads_it(self):
        tds_figure_on(TdsFigureKind.LATE_DEPOSIT, D(2026, 9, 10))  # the statutory file's rows, as a first read leaves them
        controller = self.sign_in(self.login_for("Controller"), "/app/settings/tds-figures")
        expect(controller.locator("tbody tr", has_text="deposited late")).to_contain_text("1.5")
        controller.goto(f"{self.live_server_url}/app/settings/tds-figures/new")
        controller.get_by_label("Figure").select_option(label="Interest on tax deposited late, % a month or part")
        controller.get_by_label("Applies from").fill("2027-04-01")
        controller.get_by_label("Value").fill("1.75")
        controller.get_by_label("Authority").fill("Test: a later Finance Act")
        controller.get_by_role("button", name="Create", exact=True).click()
        controller.wait_for_url(re.compile(r"/settings/tds-figures/\d+$"))
        expect(controller.locator("main")).to_contain_text("To confirm")
        figure = TdsFigure.objects.get(applies_from=D(2027, 4, 1))

        reader = self.sign_in(self.login_for("AP Manager"), f"/app/settings/tds-figures/{figure.pk}", page=self.new_page())
        expect(reader.locator("main")).to_contain_text("To confirm")
        expect(reader.get_by_role("button", name="Confirm")).to_have_count(0)

        controller.get_by_role("button", name="Confirm").click()
        expect(controller.get_by_role("button", name="Confirm")).to_have_count(0)
        self.assertEqual(tds_figure_on(TdsFigureKind.LATE_DEPOSIT, D(2027, 4, 1)).value, Decimal("1.7500"))
        self.assertEqual(tds_figure_on(TdsFigureKind.LATE_DEPOSIT, D(2027, 3, 31)).value, Decimal("1.5000"))
        # Nothing was worked at it: deleted, the figure before stands again.
        with self.answering(controller, ""):
            controller.get_by_role("button", name="Delete").click()
            controller.wait_for_url(f"{self.live_server_url}/app/settings/tds-figures")
        self.assertFalse(TdsFigure.objects.filter(pk=figure.pk).exists())
        self.assertEqual(tds_figure_on(TdsFigureKind.LATE_DEPOSIT, D(2027, 4, 1)).value, Decimal("1.5000"))
        self.assertEqual(self.problems, [])
