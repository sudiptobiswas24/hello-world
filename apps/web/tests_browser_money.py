"""
Money and the books, driven on screen as the people who do it (drive acct0, acct1, acct7, hr0):
the day book's window typed in, a held cheque taken off the register, the cheque's dates told apart,
a leaver's settlement paid from Money paid, and pay handed back by one of the staff in Money received.
"""

import datetime
import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.models import Account, JournalEntry, JournalLine, Payment, PaymentDirection
from apps.hr.tests_settlement import SettlementTestCase

from .tests_browser import BrowserMixin, BrowserTestCase


class TheDayBooksWindowTests(BrowserTestCase):
    def test_a_window_typed_into_from_and_to_stays_and_shows_its_entries(self):
        """acct0: each box snapped back to today, so no day but today could be read from the screen."""
        revenue = Account.objects.get(code="4000")
        entry = JournalEntry.objects.create(date="2026-05-10", reference="CASH-1", memo="Cash sale banked")
        JournalLine.objects.create(entry=entry, account=self.bank, debit=Decimal("1250.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("1250.00"))
        entry.post()
        page = self.sign_in(self.person("Controller"), "/app/accounts/day-book?page=2")
        expect(page.locator("footer.pager")).to_contain_text("entries")
        page.get_by_label("From").fill("2026-05-01")
        expect(page).to_have_url(re.compile(r"from=2026-05-01"))
        page.get_by_label("To", exact=True).fill("2026-05-31")
        expect(page).to_have_url(re.compile(r"/accounts/day-book\?from=2026-05-01&to=2026-05-31$"))
        expect(page.get_by_label("From")).to_have_value("2026-05-01")
        expect(page.locator("tbody tr", has_text="CASH-1")).to_contain_text("1,250.00")
        self.assertEqual(self.problems, [])


class AHeldChequeOnScreenTests(BrowserTestCase):
    def cheque(self, ahead=12):
        today = timezone.localdate()
        return Payment.objects.create(
            party=self.customer, direction=PaymentDirection.RECEIPT, payment_date=today, amount=Decimal("100000.00"),
            bank_account=self.bank, counterpart_account=self.ar, instrument="cheque", cheque_number="004512", drawn_on="HDFC",
            cheque_date=today + datetime.timedelta(days=ahead), received_on=today)

    def test_a_held_cheque_handed_back_is_deleted_from_its_screen(self):
        """acct1: its only button was Deposit; the register kept it until it was deposited."""
        held = self.cheque()
        page = self.sign_in(self.person("Controller"), f"/app/sales/receipts/{held.pk}")
        expect(page.locator(".pill", has_text="Cheque held")).to_be_visible()
        page.get_by_role("button", name="Delete").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("Cheque 004512 for 1,00,000.00 leaves the register")
        dialog.get_by_role("button", name="Delete").click()
        page.wait_for_url(re.compile(r"/sales/receipts$"))
        self.assertFalse(Payment.objects.filter(pk=held.pk).exists())
        self.assertEqual(self.problems, [])

    def test_the_cheques_two_days_are_told_apart(self):
        """acct7: two boxes both read 'Received on'; the saved one still said how to fill the date on it."""
        controller = self.person("Controller")
        page = self.sign_in(controller, "/app/sales/receipts/new")
        expect(page.get_by_label("Received on", exact=True)).to_have_count(1)  # not a cheque: the receipt's date
        page.get_by_label("How").select_option("cheque")
        expect(page.get_by_label("Recorded on", exact=True)).to_be_visible()
        expect(page.get_by_label("Cheque in hand since", exact=True)).to_be_visible()
        expect(page.get_by_label("Received on", exact=True)).to_have_count(0)
        expect(page.locator("main")).to_contain_text("Dated ahead, it is held until then")
        deposited = self.cheque(ahead=0).deposit(day=timezone.localdate())
        page = self.new_page()  # the new receipt above is a draft the leave guard would hold
        self.sign_in(controller, f"/app/sales/receipts/{deposited.pk}", page=page)
        expect(page.locator(".pill", has_text="Posted")).to_be_visible()
        expect(page.get_by_text("Deposited on", exact=True)).to_be_visible()  # deposit moved its date to the day
        expect(page.get_by_text("Cheque in hand since", exact=True)).to_be_visible()
        expect(page.locator("main")).not_to_contain_text("Dated ahead, it is held until then")
        self.assertEqual(self.problems, [])


class ALeaverPaidFromMoneyPaidTests(BrowserMixin, SettlementTestCase, StaticLiveServerTestCase):
    person = SettlementTestCase.person  # payroll's: an employee; people to sign in as come from login_for

    def test_the_controller_pays_the_net_against_net_pay_and_the_settlement_takes_it(self):
        """hr0: Money paid picked vendors only and sent no account, so no screen could pay a settlement."""
        person = self.k()
        settlement = self.settle(person)
        self.assertEqual(settlement.net, Decimal("60576.92"))
        page = self.sign_in(self.login_for("Controller"), "/app/purchasing/payments/new")
        page.get_by_label("Paid to").select_option("staff")
        page.get_by_role("combobox", name="Employee").fill("K")
        page.get_by_role("option", name=re.compile(r"^K")).first.click()
        page.get_by_role("combobox", name="Settles").fill("2300")
        page.get_by_role("option", name=re.compile(r"^2300")).click()
        page.get_by_label("Amount", exact=True).fill("60576.92")
        page.get_by_role("combobox", name="From").fill("1010")
        page.get_by_role("option", name=re.compile(r"^1010")).click()
        page.get_by_role("button", name="Record and post").click()
        page.wait_for_url(re.compile(r"/purchasing/payments/\d+$"))
        expect(page.locator(".pill", has_text="Posted")).to_be_visible()
        payment = Payment.objects.get(party=person.party, amount=Decimal("60576.92"))
        self.assertEqual((payment.posted, payment.counterpart_account_id, payment.direction),
                         (True, self.net_pay.pk, PaymentDirection.DISBURSEMENT))
        expect(page.get_by_text("2300 - Net pay payable")).to_be_visible()

        page.goto(f"{self.live_server_url}/app/payroll/final-settlements/{settlement.pk}")
        page.get_by_role("button", name="Pay", exact=True).click()
        page.get_by_role("combobox", name="Paid by").fill(payment.number)
        page.get_by_role("option", name=re.compile(re.escape(payment.number))).click()
        page.locator("form.action-form").get_by_role("button", name="Pay", exact=True).click()
        expect(page.locator(".pill", has_text=f"Paid by {payment.number}")).to_be_visible()
        settlement.refresh_from_db()
        self.assertEqual(settlement.payment_id, payment.pk)
        self.assertEqual(self.problems, [])

    def test_a_payment_to_staff_left_without_what_it_settles_is_refused_beside_the_box(self):
        """
        Review of hr0: for staff the empty box read "Net pay payable", but empty sent nothing and Payment.save booked
        it to trade payables under the employee's name. It says to choose now, and the server refuses it empty.
        """
        person = self.k()
        page = self.sign_in(self.login_for("Controller"), "/app/purchasing/payments/new")
        page.get_by_label("Paid to").select_option("staff")
        page.get_by_role("combobox", name="Employee").fill("K")
        page.get_by_role("option", name=re.compile(r"^K")).first.click()
        settles = page.get_by_role("combobox", name="Settles")
        expect(settles).to_have_attribute("placeholder", "Choose what it settles")
        page.get_by_label("Amount", exact=True).fill("60576.92")
        page.get_by_role("combobox", name="From").fill("1010")
        page.get_by_role("option", name=re.compile(r"^1010")).click()
        page.get_by_role("button", name="Record and post").click()
        expect(page.locator(".field-error", has_text="K is one of the staff, and owed nothing on what vendors or "
                                                      "customers are: say what it settles")).to_be_visible()
        self.assertFalse(Payment.objects.filter(party=person.party, amount=Decimal("60576.92")).exists())

    def test_the_ap_manager_pays_vendors_against_what_they_are_owed_and_is_not_offered_staff(self):
        """
        Review of hr0: the AP Manager, who may not post a journal entry, was offered every account not money, and
        paid an employee's net pay, inventory and sales from Money paid.
        """
        from apps.core.models import Company

        payables = Account.objects.create(code="2000", name="Trade payables", account_type="liability")
        Company.objects.update(default_payable_account=payables)
        page = self.sign_in(self.login_for("AP Manager"), "/app/purchasing/payments/new")
        settles = page.get_by_role("combobox", name="Settles")
        settles.fill("2")
        expect(page.get_by_role("option", name=re.compile(r"^2000"))).to_be_visible()
        # One answer lists both: once 2000 is drawn, net pay payable (2300) would be too.
        expect(page.get_by_role("option", name=re.compile(r"^2300"))).to_have_count(0)
        expect(page.get_by_label("Paid to")).to_have_count(0)
        self.assertEqual(self.problems, [])


class MoneyFromStaffOnScreenTests(BrowserMixin, SettlementTestCase, StaticLiveServerTestCase):
    """
    Money received had no Settles box, so a salary handed back or a shortfall repaid by one of the staff could not
    be recorded from a screen: the server refuses money from staff that does not say what it settles (review of hr0).
    """

    person = SettlementTestCase.person  # payroll's: an employee; people to sign in as come from login_for

    def test_the_controller_records_pay_handed_back_against_net_pay_payable(self):
        person = self.k()
        page = self.sign_in(self.login_for("Controller"), "/app/sales/receipts/new")
        page.get_by_label("Received from").select_option("staff")
        page.get_by_role("combobox", name="Employee").fill("K")
        page.get_by_role("option", name=re.compile(r"^K")).first.click()
        settles = page.get_by_role("combobox", name="Settles")
        expect(settles).to_have_attribute("placeholder", "Choose what it settles")
        page.get_by_label("Amount", exact=True).fill("12500.00")
        page.get_by_role("combobox", name="Into").fill("1010")
        page.get_by_role("option", name=re.compile(r"^1010")).click()
        # Left empty, refused beside the box: staff owe nothing on what customers do.
        page.get_by_role("button", name="Record and post").click()
        expect(page.locator(".field-error", has_text="K is one of the staff, and owed nothing on what vendors or "
                                                      "customers are: say what it settles")).to_be_visible()
        received = Payment.objects.filter(party=person.party, direction=PaymentDirection.RECEIPT)
        self.assertFalse(received.exists())
        self.assertEqual(len(self.problems), 1, self.problems)  # the refusal is the point here
        self.problems.clear()

        settles.fill("2300")
        page.get_by_role("option", name=re.compile(r"^2300")).click()
        page.get_by_role("button", name="Record and post").click()
        page.wait_for_url(re.compile(r"/sales/receipts/\d+$"))
        expect(page.locator(".pill", has_text="Posted")).to_be_visible()
        payment = received.get()
        self.assertEqual((payment.posted, payment.direction, payment.amount, payment.counterpart_account_id),
                         (True, PaymentDirection.RECEIPT, Decimal("12500.00"), self.net_pay.pk))
        lines = sorted((line.account.code, line.debit, line.credit, line.party_id)
                       for line in payment.journal_entry.lines.select_related("account"))
        self.assertEqual(lines, [("1010", Decimal("12500.00"), Decimal("0.00"), person.party_id),
                                 ("2300", Decimal("0.00"), Decimal("12500.00"), person.party_id)])
        expect(page.get_by_label("Received from")).to_have_text(person.party.name)
        expect(page.get_by_label("Settles")).to_have_text("2300 - Net pay payable")
        self.assertEqual(self.problems, [])

    def test_the_ar_manager_is_offered_what_customers_owe_and_not_staff(self):
        from apps.core.models import Company

        receivables = Account.objects.create(code="1100", name="Trade receivables", account_type="asset")
        Company.objects.update(default_receivable_account=receivables)
        page = self.sign_in(self.login_for("AR Manager"), "/app/sales/receipts/new")
        settles = page.get_by_role("combobox", name="Settles")
        expect(settles).to_have_attribute("placeholder", "Trade receivables")
        settles.fill("1")
        expect(page.get_by_role("option", name=re.compile(r"^1100"))).to_be_visible()
        # One answer lists both: once 1100 is drawn, advances to staff (1300) would be too.
        expect(page.get_by_role("option", name=re.compile(r"^1300"))).to_have_count(0)
        expect(page.get_by_label("Received from")).to_have_count(0)
        expect(page.get_by_role("combobox", name="Customer")).to_be_visible()
        self.assertEqual(self.problems, [])

    def test_a_saved_payment_says_once_who_it_was_paid_to(self):
        """Review of acct7: the party and the account the money went into both read 'Paid to'."""
        person = self.k()
        payment = Payment.objects.create(party=person.party, direction=PaymentDirection.DISBURSEMENT,
                                         payment_date=timezone.localdate(), amount=Decimal("60576.92"),
                                         bank_account=self.bank, counterpart_account=self.net_pay)
        payment.post()
        Payment.objects.filter(pk=payment.pk).update(paid_to_particulars="SBI, Pune, A/c 30012345678")
        page = self.sign_in(self.login_for("Controller"), f"/app/purchasing/payments/{payment.pk}")
        expect(page.locator(".pill", has_text="Posted")).to_be_visible()
        expect(page.get_by_label("Paid to")).to_have_text(person.party.name)
        expect(page.get_by_label("Their bank account")).to_have_text("SBI, Pune, A/c 30012345678")
        expect(page.get_by_label("Vendor")).to_have_count(0)
        self.assertEqual(self.problems, [])
