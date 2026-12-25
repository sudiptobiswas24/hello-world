"""
What a payment may be booked against, and by whom (review of hr0).

Money paid's Settles picker offered any active account that was not money, and the server took any counterpart but
the bank itself. So the AP Manager, who may not post a journal entry, posted Dr 1400 Inventory 50,000.00, Dr 4000
Sales 100.00 and an employee's Dr 2300 Net pay payable 60,576.92 against the bank from a screen, and a payment against
the books' opening account was read by the cash flow as part of the opening position. A payment to one of the staff
with the box left empty went to trade payables.
"""

import datetime

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, BooksOpening, Payment
from apps.core.models import Company, Currency, Party, PartyRole, PartyRoleAssignment

PAYMENTS = "/api/accounting/payments/"
ACCOUNTS = "/api/accounting/accounts/"


class WhatAPaymentMaySettleTests(TestCase):
    def setUp(self):
        call_command("setup_roles", verbosity=0)
        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)
        acc = lambda c, n, t, **more: Account.objects.create(code=c, name=n, account_type=t, **more)  # noqa: E731
        self.bank = acc("1010", "Bank", AccountType.ASSET, holds_money=True)
        self.ap = acc("2000", "Trade payables", AccountType.LIABILITY)
        self.ar = acc("1100", "Trade receivables", AccountType.ASSET)
        self.inventory = acc("1400", "Inventory", AccountType.ASSET)
        self.advances = acc("1290", "Advances to staff", AccountType.ASSET)
        self.sales = acc("4000", "Sales", AccountType.INCOME)
        self.net_pay = acc("2300", "Net pay payable", AccountType.LIABILITY)
        self.opening = acc("3900", "Opening balances", AccountType.EQUITY)
        Company.objects.create(name="Sacks Ltd", base_currency=inr, default_payable_account=self.ap,
                               default_receivable_account=self.ar, default_bank_account=self.bank,
                               net_pay_account=self.net_pay)
        BooksOpening.objects.create(opened_on=datetime.date(2026, 4, 1), opening_account=self.opening)
        self.vendor = self.party("V-1", "Polymer Co", PartyRole.VENDOR)
        self.employee = self.party("E-1", "Ganesh More", PartyRole.EMPLOYEE)

    @staticmethod
    def party(code, name, role):
        party = Party.objects.create(code=code, name=name)
        PartyRoleAssignment.objects.create(party=party, role=role)
        return party

    @staticmethod
    def as_(role):
        user = User.objects.create_user(role.lower().replace(" ", "-"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def pay(self, client, party, account=None, amount="1000.00"):
        body = {"party": party.pk, "direction": "disbursement", "payment_date": "2026-06-30", "amount": amount,
                "bank_account": self.bank.pk}
        if account is not None:
            body["counterpart_account"] = account.pk
        return client.post(PAYMENTS, body, format="json")

    def offered(self, client, settled_by_payment="true"):
        listed = client.get(ACCOUNTS, {"settled_by_payment": settled_by_payment, "is_active": "true"})
        self.assertEqual(listed.status_code, 200, listed.content)
        body = listed.json()
        return sorted(row["code"] for row in (body["results"] if isinstance(body, dict) else body))

    def test_the_ap_manager_is_offered_and_may_book_only_what_vendors_and_customers_are_owed(self):
        ap_manager = self.as_("AP Manager")
        self.assertEqual(self.offered(ap_manager), ["1100", "2000"])

        for account in (self.inventory, self.net_pay, self.advances):
            refused = self.pay(ap_manager, self.vendor, account)
            self.assertEqual(refused.status_code, 400, (account.code, refused.content))
            self.assertIn("whoever may post journal entries", refused.json()["counterpart_account"][0])
        self.assertIn("is income", self.pay(ap_manager, self.vendor, self.sales).json()["counterpart_account"][0])
        refused = self.pay(ap_manager, self.employee, self.net_pay, amount="60576.92")
        self.assertEqual(refused.status_code, 400, refused.content)

        self.assertEqual(self.pay(ap_manager, self.vendor, self.ap).status_code, 201)
        self.assertEqual(self.pay(ap_manager, self.vendor).status_code, 201)
        self.assertEqual(Payment.objects.filter(counterpart_account=self.ap).count(), 2)
        self.assertFalse(Payment.objects.exclude(counterpart_account=self.ap).exists())

    def test_the_controller_pays_staff_against_what_payroll_owes_and_never_income_or_the_opening(self):
        controller = self.as_("Controller")
        self.assertEqual(self.offered(controller), ["1100", "1290", "1400", "2000", "2300"])
        self.assertEqual(self.offered(controller, "staff"), ["1290", "1400", "2300"])

        paid = self.pay(controller, self.employee, self.net_pay, amount="60576.92")
        self.assertEqual(paid.status_code, 201, paid.content)
        self.assertEqual(self.pay(controller, self.employee, self.advances).status_code, 201)
        self.assertIn("is income", self.pay(controller, self.vendor, self.sales).json()["counterpart_account"][0])
        self.assertIn("position the books opened on",
                      self.pay(controller, self.vendor, self.opening).json()["counterpart_account"][0])

    def test_a_payment_to_one_of_the_staff_says_what_it_settles(self):
        """Left empty, it went to trade payables under the employee's name; named so, too."""
        controller = self.as_("Controller")
        empty = self.pay(controller, self.employee, amount="60576.92")
        self.assertEqual(empty.status_code, 400, empty.content)
        self.assertEqual(empty.json()["counterpart_account"], [
            "Ganesh More is one of the staff, and owed nothing on what vendors or customers are: say what it settles "
            "(net pay payable for pay or a leaver's settlement, staff advances for an advance)."])
        trade = self.pay(controller, self.employee, self.ap)
        self.assertEqual(trade.json()["counterpart_account"], [
            "Ganesh More is one of the staff, and owed nothing on 2000 - Trade payables: net pay payable for pay or a "
            "leaver's settlement, staff advances for an advance."])
        self.assertFalse(Payment.objects.exists())

    def test_a_draft_moved_to_another_account_is_asked_again(self):
        ap_manager = self.as_("AP Manager")
        made = self.pay(ap_manager, self.vendor, self.ap)
        moved = ap_manager.patch(f"{PAYMENTS}{made.json()['id']}/", {"counterpart_account": self.inventory.pk},
                                 format="json")
        self.assertEqual(moved.status_code, 400, moved.content)
        self.assertEqual(Payment.objects.get().counterpart_account, self.ap)

    def test_a_settlements_pay_is_offered_only_payments_against_net_pay_payable(self):
        controller = self.as_("Controller")
        wages = self.pay(controller, self.employee, self.net_pay, amount="60576.92").json()["id"]
        self.pay(controller, self.employee, self.advances)
        self.pay(controller, self.vendor, self.ap)
        listed = controller.get(PAYMENTS, {"net_pay": "true"}).json()
        rows = listed["results"] if isinstance(listed, dict) else listed
        self.assertEqual([row["id"] for row in rows], [wages])

    def test_a_settlements_pay_is_offered_the_employees_posted_unapplied_net_pay_disbursements(self):
        """
        What the settlement screen's Pay picker asks (hr0, left for the HR fixer): money paid out, posted and not
        voided, applied to nothing, against net pay payable, to the employee whose settlement it is. Asked as the
        Controller, who pays a leaver's settlement.
        """
        controller = self.as_("Controller")
        other = self.party("E-2", "Sunil Patil", PartyRole.EMPLOYEE)

        def made(party, account, amount="60576.92", post=True, direction="disbursement"):
            body = {"party": party.pk, "direction": direction, "payment_date": "2026-06-30", "amount": amount,
                    "bank_account": self.bank.pk, "counterpart_account": account.pk}
            reply = controller.post(PAYMENTS, body, format="json")
            self.assertEqual(reply.status_code, 201, reply.content)
            payment = Payment.objects.get(pk=reply.json()["id"])
            if post:
                payment.post()
            return payment

        wages = made(self.employee, self.net_pay)
        made(self.employee, self.net_pay, post=False)  # a draft
        made(self.employee, self.net_pay, amount="1000.00").void(memo="Recalled", on_date=datetime.date(2026, 6, 30))
        made(other, self.net_pay)  # another person's
        made(self.employee, self.advances, amount="5000.00")  # an advance
        made(self.employee, self.net_pay, amount="2500.00", direction="receipt")  # pay handed back
        listed = controller.get(PAYMENTS, {"direction": "disbursement", "unapplied": "true", "net_pay": "true",
                                           "party": self.employee.pk})
        self.assertEqual(listed.status_code, 200, listed.content)
        body = listed.json()
        rows = body["results"] if isinstance(body, dict) else body
        self.assertEqual([(row["id"], row["amount"], row["unallocated"]) for row in rows],
                         [(wages.pk, "60576.92", "60576.92")])
