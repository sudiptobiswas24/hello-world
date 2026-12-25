"""
Bank reconciliation rules propose, a person accepts (apps/accounting/bank_rules.py). Figures in
calc_w1-acct/bank_rules.py: a December statement of SBI with charges of 59.00, interest of 1,234.00, Hooghly's
50,000.00 (no receipt keyed) and 20,000.00 (a receipt keyed), and charges of 750.00 above the rule's 500.00.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.core.models import Company, Currency, Party, PartyRole, PartyRoleAssignment

from .bank_rules import BankRule, RuleAction, RuleDirection, accept, proposals
from .models import (Account, AccountType, BankStatement, BankStatementLine, JournalLine, Payment,
                     PaymentDirection)

D = datetime.date


class BankRuleTests(TestCase):
    def setUp(self):
        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)
        self.bank = Account.objects.create(code="1200", name="SBI", account_type=AccountType.ASSET, holds_money=True)
        self.ar = Account.objects.create(code="1100", name="Receivables", account_type=AccountType.ASSET)
        self.charges = Account.objects.create(code="5600", name="Bank charges", account_type=AccountType.EXPENSE)
        self.interest = Account.objects.create(code="4800", name="Interest", account_type=AccountType.INCOME)
        Company.objects.create(name="Plant", base_currency=inr, default_bank_account=self.bank,
                               default_receivable_account=self.ar)
        self.hooghly = Party.objects.create(code="C-HJ", name="Hooghly Jute")
        PartyRoleAssignment.objects.create(party=self.hooghly, role=PartyRole.CUSTOMER)
        self.charge_rule = BankRule.objects.create(name="Bank charges", narration_contains="chrgs",
                                                   amount_to=Decimal("500.00"), direction=RuleDirection.OUT,
                                                   account=self.charges, priority=10)
        self.interest_rule = BankRule.objects.create(name="Interest", narration_contains="INT CR",
                                                     direction=RuleDirection.IN, account=self.interest)
        self.hooghly_rule = BankRule.objects.create(name="Hooghly", narration_contains="HOOGHLY",
                                                    direction=RuleDirection.IN, action=RuleAction.PARTY,
                                                    party=self.hooghly)
        self.keyed = Payment.objects.create(party=self.hooghly, direction=PaymentDirection.RECEIPT,
                                            payment_date=D(2026, 12, 18), amount=Decimal("20000.00"),
                                            bank_account=self.bank, counterpart_account=self.ar)
        self.keyed.post()
        self.statement = BankStatement.objects.create(
            bank_account=self.bank, start_date=D(2026, 12, 1), end_date=D(2026, 12, 20), opening_balance=0,
            closing_balance=Decimal("70425.00"))
        line = lambda day, words, amount: BankStatementLine.objects.create(
            statement=self.statement, date=D(2026, 12, day), description=words, amount=Decimal(amount))
        self.charge = line(2, "NEFT CHRGS INCL GST", "-59.00")
        self.interest_line = line(5, "INT CR Q3", "1234.00")
        self.part = line(10, "NEFT-HOOGHLY JUTE MILLS", "50000.00")
        self.matched = line(18, "NEFT-HOOGHLY JUTE MILLS", "20000.00")
        self.big = line(19, "CHRGS DD ISSUE", "-750.00")

    def balance(self, account):
        return sum((line.debit - line.credit for line in JournalLine.objects.filter(
            account=account, entry__posted=True)), Decimal("0"))

    def test_it_proposes_and_changes_nothing(self):
        found = {line.pk: (rule.pk, said["does"]) for line, rule, said in proposals(self.statement)}
        self.assertEqual(found, {
            self.charge.pk: (self.charge_rule.pk, "post"),
            self.interest_line.pk: (self.interest_rule.pk, "post"),
            self.part.pk: (self.hooghly_rule.pk, "record"),  # 50,000: no receipt keyed of that amount
            self.matched.pk: (self.hooghly_rule.pk, "match"),  # 20,000: the receipt keyed
        })
        self.assertFalse(BankStatementLine.objects.filter(statement=self.statement, journal_entry__isnull=False)
                         .exists())
        self.assertEqual(self.balance(self.bank), Decimal("20000.00"))

    def test_accepted_each_is_done_and_the_statement_reconciles_but_for_the_line_no_rule_fits(self):
        for line, rule, _said in proposals(self.statement):
            accept(line, rule)
        self.assertEqual(self.balance(self.charges), Decimal("59.00"))
        self.assertEqual(self.balance(self.interest), Decimal("-1234.00"))
        self.assertEqual(self.balance(self.ar), Decimal("-70000.00"))
        self.assertEqual(self.balance(self.bank), Decimal("71175.00"))
        self.assertEqual(BankStatementLine.objects.get(pk=self.matched.pk).payment_id, self.keyed.pk)
        recorded = BankStatementLine.objects.get(pk=self.part.pk).payment
        self.assertEqual((recorded.amount, recorded.payment_date, recorded.posted), (Decimal("50000.00"),
                                                                                       D(2026, 12, 10), True))
        self.assertEqual([line.pk for line, _rule, _said in proposals(self.statement)], [])
        with self.assertRaisesMessage(ValidationError, "1 statement line(s) are still unexplained"):
            BankStatement.objects.get(pk=self.statement.pk).close()

    def test_a_rule_that_no_longer_fits_and_a_line_explained_are_refused(self):
        with self.assertRaisesMessage(ValidationError, "does not fit this line"):
            accept(self.big, self.charge_rule)
        accept(self.charge, self.charge_rule)
        with self.assertRaisesMessage(ValidationError, "already explained"):
            accept(self.charge, self.charge_rule)

    def test_the_reverse_is_the_lines_own(self):
        accept(self.charge, self.charge_rule)
        BankStatementLine.objects.get(pk=self.charge.pk).reverse_posting()
        self.assertEqual(self.balance(self.charges), Decimal("0"))
        self.assertIn(self.charge.pk, [line.pk for line, _rule, _said in proposals(self.statement)])

    def test_a_rule_says_enough_to_be_a_rule(self):
        with self.assertRaisesMessage(ValidationError, "Say the narration's text or an amount range"):
            BankRule.objects.create(name="Any", account=self.charges)
        with self.assertRaisesMessage(ValidationError, "names the account"):
            BankRule.objects.create(name="No account", narration_contains="x")
        with self.assertRaisesMessage(ValidationError, "is a bank or cash account"):
            BankRule.objects.create(name="Transfer", narration_contains="x", account=self.bank)
        with self.assertRaisesMessage(ValidationError, "names the party"):
            BankRule.objects.create(name="No party", narration_contains="x", action=RuleAction.PARTY)
        with self.assertRaisesMessage(ValidationError, "not less than the least"):
            BankRule.objects.create(name="Range", amount_from=Decimal("10"), amount_to=Decimal("5"),
                                    account=self.charges)

    def test_over_the_api_as_the_controller_and_what_a_bookkeeper_may_not_accept(self):
        call_command("setup_roles", verbosity=0)
        controller = User.objects.create_user("controller")
        controller.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(controller)
        made = client.post("/api/accounting/bank-rules/", {
            "name": "Cash deposit charges", "narration_contains": "CASH DEP", "direction": "out",
            "action": "post", "account": self.charges.pk}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        listed = client.get("/api/accounting/bank-rules/proposals/", {"statement": self.statement.pk})
        self.assertEqual(listed.status_code, 200, listed.content)
        self.assertEqual([(row["line"], row["does"], row["amount"]) for row in listed.json()][0],
                         (self.charge.pk, "post", "-59.00"))
        keeper = User.objects.create_user("keeper")
        keeper.groups.add(Group.objects.get(name="Bookkeeper"))
        client.force_authenticate(keeper)
        refused = client.post("/api/accounting/bank-rules/accept/", {"line": self.part.pk,
                                                                     "rule": self.hooghly_rule.pk}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("not yours to do", refused.content.decode())
        client.force_authenticate(controller)
        done = client.post("/api/accounting/bank-rules/accept/", {"line": self.part.pk, "rule": self.hooghly_rule.pk},
                           format="json")
        self.assertEqual(done.status_code, 200, done.content)
        self.assertTrue(done.json()["resolved"])
        rep = User.objects.create_user("rep")
        rep.groups.add(Group.objects.get(name="Sales Rep"))
        client.force_authenticate(rep)
        self.assertEqual(client.get("/api/accounting/bank-rules/").status_code, 403)


class ARuleForALineTheBooksCarryTests(TestCase):
    """
    Drive acct5: a returned cheque's charges are booked when it is returned (59.00 to bank charges, from the bank,
    on 2 December), and the statement shows them that day. The charges rule offered 'Post 59.00 to 5600', which
    Accept always refused (BankStatementLine.post_to: already moved); it proposes matching the entry instead.
    """

    balance = BankRuleTests.balance

    def setUp(self):
        BankRuleTests.setUp(self)  # the same statement and rules, without BankRuleTests' own tests
        from .models import JournalEntry

        self.booked = JournalEntry.objects.create(date=D(2026, 12, 2), reference="PAY-7", memo="Cheque 004601 returned")
        JournalLine.objects.create(entry=self.booked, account=self.charges, debit=Decimal("59.00"))
        JournalLine.objects.create(entry=self.booked, account=self.bank, credit=Decimal("59.00"))
        self.booked.post()

    def test_it_proposes_the_match_and_accepted_the_line_is_matched_not_posted_again(self):
        said = {line.pk: said for line, _rule, said in proposals(self.statement)}[self.charge.pk]
        self.assertEqual((said["does"], said["entry"], said["says"]),
                         ("match_entry", self.booked.pk,
                          f"Match JE-{self.booked.pk} (PAY-7), which already moved 59.00 through the bank"))
        call_command("setup_roles", verbosity=0)
        controller = User.objects.create_user("controller")
        controller.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(controller)
        listed = client.get("/api/accounting/bank-rules/proposals/", {"statement": self.statement.pk}).json()
        self.assertIn((self.charge.pk, "match_entry"), [(row["line"], row["does"]) for row in listed])
        done = client.post("/api/accounting/bank-rules/accept/", {"line": self.charge.pk, "rule": self.charge_rule.pk},
                           format="json")
        self.assertEqual(done.status_code, 200, done.content)
        self.assertTrue(done.json()["resolved"])
        self.charge.refresh_from_db()
        self.assertEqual((self.charge.booked_entry_id, self.charge.journal_entry_id), (self.booked.pk, None))
        self.assertEqual(self.balance(self.bank), Decimal("19941.00"))  # 20,000.00 received less the 59.00, once
        # A rule for any bank names none, not None's own __str__.
        rules = client.get("/api/accounting/bank-rules/").json()
        rows = rules["results"] if isinstance(rules, dict) else rules
        self.assertEqual({row["bank_account_name"] for row in rows}, {""})


class ARuleForOneOfTheStaffTests(TestCase):
    """
    Review of hr0: a rule's payment took the company's receivable or payable, as one keyed by hand with the box left
    empty does, so a rule for a staff member's refund or a leaver's NEFT booked it to trade receivables or payables
    under the employee's name. A rule now says what the money settles, asked as any payment is. Figures in
    calc_w1g-acct/item5_bank_rule.py.
    """

    balance = BankRuleTests.balance

    def setUp(self):
        BankRuleTests.setUp(self)  # the same statement and rules, without BankRuleTests' own tests
        call_command("setup_roles", verbosity=0)
        self.net_pay = Account.objects.create(code="2300", name="Net pay payable", account_type=AccountType.LIABILITY)
        Company.objects.update(net_pay_account=self.net_pay)
        self.ganesh = Party.objects.create(code="E-1", name="Ganesh More")
        PartyRoleAssignment.objects.create(party=self.ganesh, role=PartyRole.EMPLOYEE)
        self.staff_rule = BankRule.objects.create(name="Ganesh", narration_contains="GANESH MORE",
                                                  action=RuleAction.PARTY, party=self.ganesh, account=self.net_pay)
        line = lambda day, words, amount: BankStatementLine.objects.create(
            statement=self.statement, date=D(2026, 12, day), description=words, amount=Decimal(amount))
        self.paid = line(15, "NEFT-GANESH MORE FNF", "-60576.92")
        self.handed_back = line(16, "NEFT-GANESH MORE REFUND", "12500.00")

    def as_(self, role, *more):
        user = User.objects.create_user(f"{role.lower().replace(' ', '-')}-{User.objects.count()}")
        user.groups.add(Group.objects.get(name=role))
        from django.contrib.auth.models import Permission

        for codename in more:
            user.user_permissions.add(Permission.objects.get(codename=codename))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def accept(self, client, line, rule):
        return client.post("/api/accounting/bank-rules/accept/", {"line": line.pk, "rule": rule.pk}, format="json")

    # -- refusals first -------------------------------------------------------------------------------

    def test_kept_without_what_it_settles_or_against_what_they_are_never_owed_it_is_refused(self):
        controller = self.as_("Controller")
        body = {"name": "Ganesh again", "narration_contains": "GANESH", "action": "party", "party": self.ganesh.pk}
        refused = controller.post("/api/accounting/bank-rules/", body, format="json")
        self.assertEqual((refused.status_code, refused.json()), (400, {"account": [
            "Ganesh More is one of the staff, and owed nothing on what vendors or customers are: say what it settles "
            "(net pay payable for pay or a leaver's settlement, staff advances for an advance)."]}))
        refused = controller.post("/api/accounting/bank-rules/", {**body, "account": self.ar.pk}, format="json")
        self.assertEqual((refused.status_code, refused.json()), (400, {"account": [
            "Ganesh More is one of the staff, and owed nothing on 1100 - Receivables: net pay payable for pay or a "
            "leaver's settlement, staff advances for an advance."]}))
        refused = controller.post("/api/accounting/bank-rules/", {**body, "account": self.interest.pk}, format="json")
        self.assertEqual((refused.status_code, refused.json()), (400, {"account": [
            "4800 - Interest is income: a payment settles what somebody owes or is owed. Post a journal entry for "
            "anything else."]}))
        self.assertEqual(BankRule.objects.filter(party=self.ganesh).count(), 1)

    def test_a_rule_kept_before_it_said_is_refused_as_it_is_accepted(self):
        BankRule.objects.filter(pk=self.staff_rule.pk).update(account=None)  # as one kept before this was asked
        refused = self.accept(self.as_("Controller"), self.paid, self.staff_rule)
        self.assertEqual((refused.status_code, refused.json()), (400, [
            "The rule Ganesh records no payment: Ganesh More is one of the staff, and owed nothing on what vendors or "
            "customers are: say what it settles (net pay payable for pay or a leaver's settlement, staff advances "
            "for an advance)."]))
        self.assertFalse(Payment.objects.filter(party=self.ganesh).exists())
        self.assertIsNone(BankStatementLine.objects.get(pk=self.paid.pk).payment_id)

    def test_against_net_pay_it_is_accepted_only_by_whoever_may_post_journal_entries(self):
        keeper = self.as_("Bookkeeper", "post_payment")  # records payments, posts no journal entry
        refused = self.accept(keeper, self.paid, self.staff_rule)
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("The rule Ganesh records no payment: Booked against 2300 - Net pay payable, a payment is a "
                      "journal entry through the bank", refused.json()[0])
        self.assertFalse(Payment.objects.filter(party=self.ganesh).exists())
        # A customer's money, against what customers owe, is the same person's to accept.
        done = self.accept(keeper, self.part, self.hooghly_rule)
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(Payment.objects.get(pk=done.json()["payment"]).counterpart_account, self.ar)

    # -- what it does ---------------------------------------------------------------------------------

    def test_naming_net_pay_both_ways_it_records_each_payment_there(self):
        said = {line.pk: (rule.pk, proposal["does"], proposal["says"])
                for line, rule, proposal in proposals(self.statement) if rule == self.staff_rule}
        self.assertEqual(said, {
            self.paid.pk: (self.staff_rule.pk, "record",
                           "Record a payment to E-1 - Ganesh More of 60576.92 against 2300 - Net pay payable and "
                           "match it"),
            self.handed_back.pk: (self.staff_rule.pk, "record",
                                  "Record a receipt from E-1 - Ganesh More of 12500.00 against 2300 - Net pay payable "
                                  "and match it"),
        })
        controller = self.as_("Controller")
        for line in (self.paid, self.handed_back):
            done = self.accept(controller, line, self.staff_rule)
            self.assertEqual(done.status_code, 200, done.content)
            self.assertTrue(done.json()["resolved"])
        made = {payment.direction: (payment.amount, payment.counterpart_account_id, payment.posted)
                for payment in Payment.objects.filter(party=self.ganesh)}
        self.assertEqual(made, {
            PaymentDirection.DISBURSEMENT: (Decimal("60576.92"), self.net_pay.pk, True),
            PaymentDirection.RECEIPT: (Decimal("12500.00"), self.net_pay.pk, True),
        })
        self.assertEqual(self.balance(self.net_pay), Decimal("48076.92"))
        self.assertEqual(self.balance(self.ar), Decimal("-20000.00"))  # the keyed receipt alone: nothing of Ganesh's
        self.assertEqual(self.balance(self.bank), Decimal("-28076.92"))

    def test_it_matches_only_a_payment_against_what_it_settles(self):
        controller = self.as_("Controller")
        made = controller.post("/api/accounting/payments/", {
            "party": self.ganesh.pk, "direction": "disbursement", "payment_date": "2026-12-15", "amount": "60576.92",
            "bank_account": self.bank.pk, "counterpart_account": self.net_pay.pk}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        Payment.objects.get(pk=made.json()["id"]).post()
        said = {line.pk: proposal["does"] for line, rule, proposal in proposals(self.statement)
                if rule == self.staff_rule}
        self.assertEqual(said, {self.paid.pk: "match", self.handed_back.pk: "record"})
        advances = Account.objects.create(code="1290", name="Advances to staff", account_type=AccountType.ASSET)
        BankRule.objects.filter(pk=self.staff_rule.pk).update(account=advances)
        self.staff_rule.refresh_from_db()
        said = {line.pk: proposal["does"] for line, rule, proposal in proposals(self.statement)
                if rule == self.staff_rule}
        self.assertEqual(said, {self.paid.pk: "record", self.handed_back.pk: "record"})
