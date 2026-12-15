"""
The review panel's money controls (g98): what one person cannot do with the plant's money alone.

- A party is entered once: a GSTIN already on file, or a PAN on file where either party has no GSTIN, is refused.
  The duplicate-invoice rule is per vendor, so a second record of one vendor took the same invoice twice.
- A party's bank account is paid into only once somebody other than whoever entered or changed it has confirmed
  it, and any change to where the money goes takes the confirmation away.
- A payment out keeps the account it went to as it read that day; the remittance prints that, never the party's
  page as it reads today.
- Whoever approves purchase orders pays nothing (the Purchase Manager approves, the AP Manager pays, the
  Controller keeps the limits), and go_live_check refuses a plant where one login may do both.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Party, PartyBankAccount, PartyRole, PartyRoleAssignment
from apps.gst.tests import gstin
from apps.sales.tests_base import SalesTestCase

from .models import Account, AccountType, PartyTaxProfile, Payment, PaymentDirection

DAY = datetime.date(2026, 3, 20)


def party(code, **tax):
    made = Party.objects.create(code=code, name=f"Party {code}")
    PartyRoleAssignment.objects.create(party=made, role=PartyRole.VENDOR)
    if tax:
        PartyTaxProfile.objects.create(party=made, **tax)
    return made


class OneRegistrationIsOnePartyTests(SalesTestCase):
    def test_a_gstin_already_on_file_is_refused_on_another_party(self):
        first = party("V-1", gstin=gstin("27AABCK2222B1Z"))
        second = party("V-2")
        with self.assertRaisesMessage(ValidationError, f"is on {first} already"):
            PartyTaxProfile.objects.create(party=second, gstin=gstin("27AABCK2222B1Z"))
        # Its own profile saved again is no duplicate.
        first.tax_profile.save()

    def test_a_pan_is_one_person_except_a_gstin_in_each_state(self):
        party("V-1", pan="AABCK2222B")
        first = Party.objects.get(code="V-1")
        with self.assertRaisesMessage(ValidationError, f"PAN AABCK2222B is on {first} already"):
            party("V-2", pan="AABCK2222B")
        # One company registered in Maharashtra and in Karnataka: a party for each GSTIN, the PAN inside both.
        maharashtra = party("V-3", pan="AAACW3333C", gstin=gstin("27AAACW3333C1Z"))
        party("V-4", gstin=gstin("29AAACW3333C1Z"))
        # The same company entered again with no GSTIN is the same person twice.
        with self.assertRaisesMessage(ValidationError, f"PAN AAACW3333C is on {maharashtra} already"):
            party("V-5", pan="AAACW3333C")

    def test_through_the_api_the_refusal_stands_beside_its_field(self):
        call_command("setup_roles", verbosity=0)
        party("V-1", gstin=gstin("27AABCK2222B1Z"))
        second = party("V-2")
        controller = User.objects.create_user("controller")
        controller.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(controller)
        refused = client.post("/api/accounting/party-tax-profiles/",
                              {"party": second.pk, "gstin": gstin("27AABCK2222B1Z")}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("gstin", refused.data)


class ABankAccountNeedsASecondPersonTests(SalesTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.payable = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)
        self.vendor = party("V-1")

        def login(name, *roles):
            user = User.objects.create_user(name)
            for role in roles:
                user.groups.add(Group.objects.get(name=role))
            client = APIClient()
            client.force_authenticate(user)
            return user, client

        # The purchase officer enters vendors and pays them, as in the demo; the accountant confirms.
        self.officer, self.officer_api = login("officer", "Purchasing Clerk", "AP Manager")
        self.accountant, self.accountant_api = login("accountant", "Controller")
        self.clerk, self.clerk_api = login("clerk", "Purchasing Clerk")

    def entered(self, by_api, number="30012345678"):
        made = by_api.post("/api/core/bank-accounts/", {
            "party": self.vendor.pk, "account_name": "Granule House", "bank_name": "SBI, Pune",
            "account_number": number, "ifsc": "SBIN0000300", "is_primary": True}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        return PartyBankAccount.objects.get(pk=made.data["id"])

    def confirm(self, client, account):
        return client.post(f"/api/core/bank-accounts/{account.pk}/confirm/", {}, format="json")

    def paid(self, amount="1000", **extra):
        payment = Payment.objects.create(party=self.vendor, direction=PaymentDirection.DISBURSEMENT,
                                         payment_date=DAY, amount=Decimal(amount), bank_account=self.bank,
                                         counterpart_account=self.payable, **extra)
        payment.post()
        return payment

    # -- refusals first -------------------------------------------------------------------------------

    def test_an_account_nobody_else_confirmed_is_not_paid_into(self):
        account = self.entered(self.officer_api)
        with self.assertRaisesMessage(ValidationError, "is not confirmed"):
            self.paid()
        self.assertEqual(self.confirm(self.clerk_api, account).status_code, 403, "a clerk may not confirm")
        # Nor in code, where no API stands in front (an import, the shell).
        with self.assertRaisesMessage(ValidationError, "is for someone who may"):
            account.confirm(by=self.clerk)
        own = self.confirm(self.officer_api, account)
        self.assertEqual(own.status_code, 400, own.content)
        self.assertIn("raised or changed", str(own.data))
        account.refresh_from_db()
        self.assertIsNone(account.confirmed_at)

    def test_a_change_to_where_the_money_goes_takes_the_confirmation_away(self):
        account = self.entered(self.clerk_api)
        self.assertEqual(self.confirm(self.accountant_api, account).status_code, 200)
        first = self.paid()
        self.assertEqual((first.paid_to_id, first.paid_to_particulars),
                         (account.pk, "SBI, Pune, A/c 30012345678, IFSC SBIN0000300"))
        # Archived and made primary again: where the money goes is unchanged, and so is the confirmation.
        self.clerk_api.patch(f"/api/core/bank-accounts/{account.pk}/", {"is_primary": True}, format="json")
        account.refresh_from_db()
        self.assertIsNotNone(account.confirmed_at)
        changed = self.officer_api.patch(f"/api/core/bank-accounts/{account.pk}/", {"account_number": "99988877766"},
                                         format="json")
        self.assertEqual(changed.status_code, 200, changed.content)
        account.refresh_from_db()
        self.assertEqual((account.confirmed_at, account.confirmed_by_id), (None, None))
        with self.assertRaisesMessage(ValidationError, "is not confirmed"):
            self.paid()
        # Whoever changed it cannot confirm the change; the accountant can.
        self.assertEqual(self.confirm(self.officer_api, account).status_code, 400)
        self.assertEqual(self.confirm(self.accountant_api, account).status_code, 200)
        second = self.paid()
        # Each payment says where it went as it went: the first is not rewritten by the change.
        first.refresh_from_db()
        self.assertEqual((first.paid_to_particulars, second.paid_to_particulars),
                         ("SBI, Pune, A/c 30012345678, IFSC SBIN0000300", "SBI, Pune, A/c 99988877766, IFSC SBIN0000300"))

    def test_an_account_named_must_be_the_partys_and_money_in_names_none(self):
        from apps.core.models import Party

        other = Party.objects.create(code="V-9", name="Someone else")
        theirs = PartyBankAccount.objects.create(party=other, account_name="Someone else", account_number="111")
        with self.assertRaisesMessage(ValidationError, f"is {other}'s, not {self.vendor}'s"):
            Payment.objects.create(party=self.vendor, direction=PaymentDirection.DISBURSEMENT, payment_date=DAY,
                                   amount=Decimal("10"), bank_account=self.bank, counterpart_account=self.payable,
                                   paid_to=theirs)
        own = PartyBankAccount.objects.create(party=self.vendor, account_name="Granule House", account_number="222")
        with self.assertRaisesMessage(ValidationError, "names none of theirs"):
            Payment.objects.create(party=self.vendor, direction=PaymentDirection.RECEIPT, payment_date=DAY,
                                   amount=Decimal("10"), bank_account=self.bank, counterpart_account=self.ar,
                                   paid_to=own)

    def test_an_archived_account_named_on_the_draft_is_refused(self):
        account = self.entered(self.clerk_api)
        self.confirm(self.accountant_api, account)
        payment = Payment.objects.create(party=self.vendor, direction=PaymentDirection.DISBURSEMENT, payment_date=DAY,
                                         amount=Decimal("10"), bank_account=self.bank, counterpart_account=self.payable,
                                         paid_to=account)
        PartyBankAccount.objects.filter(pk=account.pk).update(is_active=False)
        with self.assertRaisesMessage(ValidationError, "is archived"):
            payment.post()

    # -- what goes through ----------------------------------------------------------------------------

    def test_a_party_with_no_account_on_file_is_paid_by_cheque_with_nothing_kept(self):
        payment = self.paid()
        self.assertEqual((payment.posted, payment.paid_to_id, payment.paid_to_particulars), (True, None, ""))


class WhoeverApprovesPaysNothingTests(SalesTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def test_the_purchase_manager_approves_and_the_ap_manager_pays(self):
        holds = {name: set(Group.objects.get(name=name).permissions.values_list("content_type__app_label", "codename"))
                 for name in ("AP Manager", "Purchase Manager", "Controller")}
        approve, pay = ("purchasing", "approve_purchaseorder"), ("accounting", "post_payment")
        limits = ("purchasing", "change_purchaseapprovalpolicy")
        self.assertEqual((approve in holds["AP Manager"], pay in holds["AP Manager"]), (False, True))
        self.assertEqual((approve in holds["Purchase Manager"], pay in holds["Purchase Manager"]), (True, False))
        self.assertEqual((limits in holds["Controller"], approve in holds["Controller"],
                          limits in holds["AP Manager"], limits in holds["Purchase Manager"]), (True, False, False, False))

    def test_go_live_check_refuses_no_policy_and_a_login_that_may_approve_and_pay(self):
        from apps.imports.management.commands.go_live_check import FAIL, WARN, checks
        from apps.purchasing.models import PurchaseApprovalPolicy

        both = User.objects.create_user("both")
        both.groups.add(Group.objects.get(name="Purchase Manager"), Group.objects.get(name="AP Manager"))
        vendor = party("V-1")
        PartyBankAccount.objects.create(party=vendor, account_name="V", account_number="1")
        found = {what: (level, detail) for level, what, detail in checks()}
        self.assertEqual(found["Purchase approval"][0], FAIL)
        self.assertEqual(found["Approve and pay"], (FAIL, "both may both approve a purchase order and pay it: whoever "
                                                          "approves pays nothing. Take one of the two roles away from each."))
        self.assertEqual(found["Bank accounts not confirmed"][0], WARN)
        PurchaseApprovalPolicy.objects.create(code="STD", name="Standard", max_order_value=Decimal("500000"))
        both.groups.remove(Group.objects.get(name="AP Manager"))
        found = {what for level, what, detail in checks()}
        self.assertFalse({"Purchase approval", "Approve and pay"} & found)


class MoneyMovesOnlyFromThePlantTests(SalesTestCase):
    """Staff phones reach the office from outside the plant; money moves only from a desk inside it (g98)."""

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.payable = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)
        self.vendor = party("V-1")
        user = User.objects.create_user("ap")
        user.groups.add(Group.objects.get(name="AP Manager"))
        self.api = APIClient()
        self.api.force_authenticate(user)

    def test_outside_the_plant_a_payment_is_read_and_not_posted(self):
        from django.test import override_settings

        from apps.core.permissions import MONEY_FROM_THE_PLANT

        payment = Payment.objects.create(party=self.vendor, direction=PaymentDirection.DISBURSEMENT, payment_date=DAY,
                                         amount=Decimal("10"), bank_account=self.bank, counterpart_account=self.payable)
        account = PartyBankAccount.objects.create(party=self.vendor, account_name="V", account_number="1")
        with override_settings(PLANT_NETWORKS=["10.20.0.0/16"]):
            outside = {"REMOTE_ADDR": "203.0.113.5"}
            self.assertEqual(self.api.get(f"/api/accounting/payments/{payment.pk}/", **outside).status_code, 200)
            refused = self.api.post(f"/api/accounting/payments/{payment.pk}/post_payment/", {}, format="json", **outside)
            self.assertEqual((refused.status_code, refused.json()["detail"]), (403, MONEY_FROM_THE_PLANT))
            confirm = self.api.post(f"/api/core/bank-accounts/{account.pk}/confirm/", {}, format="json", **outside)
            self.assertEqual((confirm.status_code, confirm.json()["detail"]), (403, MONEY_FROM_THE_PLANT))
            payment.refresh_from_db()
            self.assertFalse(payment.posted)
            # From a desk in the plant the same click pays, and the account is confirmed.
            inside = {"REMOTE_ADDR": "10.20.4.7"}
            self.assertEqual(self.api.post(f"/api/core/bank-accounts/{account.pk}/confirm/", {}, format="json",
                                           **inside).status_code, 200)
            posted = self.api.post(f"/api/accounting/payments/{payment.pk}/post_payment/", {}, format="json", **inside)
            self.assertEqual(posted.status_code, 200, posted.content)
        payment.refresh_from_db()
        self.assertEqual((payment.posted, payment.paid_to_id), (True, account.pk))


class TheBooksChangeOnlyFromThePlantTests(SalesTestCase):
    """
    The review panel's accounts seat (g118): a journal posted, a month closed and the old system's records brought
    in, like money paid, only from a desk in the plant. From outside, the books are read and not changed.
    """

    def setUp(self):
        super().setUp()
        from django.test import override_settings

        from .models import AccountingPeriod, JournalEntry, JournalLine

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("controller")
        user.groups.add(Group.objects.get(name="Controller"))
        self.api = APIClient()
        self.api.force_authenticate(user)
        self.entry = JournalEntry.objects.create(date=DAY, memo="Accrued rent")
        JournalLine.objects.create(entry=self.entry, account=self.bank, debit=Decimal("100"))
        JournalLine.objects.create(entry=self.entry, account=self.revenue, credit=Decimal("100"))
        self.period = AccountingPeriod.objects.create(name="Jan", start_date=datetime.date(2026, 1, 1),
                                                      end_date=datetime.date(2026, 1, 31))
        self.plant = override_settings(PLANT_NETWORKS=["10.20.0.0/16"])
        self.plant.enable()
        self.addCleanup(self.plant.disable)

    def test_outside_the_plant_a_journal_is_read_and_not_posted_a_month_not_closed_and_nothing_brought_in(self):
        from apps.core.permissions import MONEY_FROM_THE_PLANT

        outside = {"REMOTE_ADDR": "203.0.113.5"}
        self.assertEqual(self.api.get(f"/api/accounting/journal-entries/{self.entry.pk}/", **outside).status_code, 200)
        for path, body in ((f"/api/accounting/journal-entries/{self.entry.pk}/post_entry/", {}),
                           (f"/api/accounting/periods/{self.period.pk}/close/", {}),
                           ("/api/imports/records/run/", {"kind": "parties"})):
            refused = self.api.post(path, body, format="json", **outside)
            self.assertEqual((refused.status_code, refused.json()["detail"]), (403, MONEY_FROM_THE_PLANT), path)
        # Reading what may be brought in stays open.
        self.assertEqual(self.api.get("/api/imports/records/", **outside).status_code, 200)
        self.entry.refresh_from_db()
        self.period.refresh_from_db()
        self.assertEqual((self.entry.posted, self.period.closed_at), (False, None))

    def test_from_a_desk_in_the_plant_the_same_clicks_post_and_close(self):
        inside = {"REMOTE_ADDR": "10.20.4.7"}
        posted = self.api.post(f"/api/accounting/journal-entries/{self.entry.pk}/post_entry/", {}, format="json",
                               **inside)
        self.assertEqual(posted.status_code, 200, posted.content)
        closed = self.api.post(f"/api/accounting/periods/{self.period.pk}/close/", {}, format="json", **inside)
        self.assertEqual(closed.status_code, 200, closed.content)

    def test_a_schedule_that_posts_what_it_makes_is_not_run_from_outside(self):
        from apps.core.permissions import MONEY_FROM_THE_PLANT

        from .recurring import RecurringJournal, RecurringJournalLine

        schedule = RecurringJournal.objects.create(code="RENT", memo="Rent", interval="monthly", start_date=DAY,
                                                   next_run_date=DAY, auto_post=True)
        RecurringJournalLine.objects.create(schedule=schedule, account=self.bank, debit=Decimal("100"))
        RecurringJournalLine.objects.create(schedule=schedule, account=self.revenue, credit=Decimal("100"))
        refused = self.api.post(f"/api/accounting/recurring-journals/{schedule.pk}/generate/", {}, format="json",
                                REMOTE_ADDR="203.0.113.5")
        self.assertEqual((refused.status_code, refused.json()["detail"]), (403, MONEY_FROM_THE_PLANT))
