"""
Fixed assets.

Buying a machine is not buying stock and not incurring an expense. It is
exchanging cash for something useful for years, and the cost belongs on
the balance sheet until those years consume it. Without this a capital
purchase had two bad homes: inventory, where it would be relieved on a
sale that never comes, or an expense, which puts a decade of value into
one month's profit.
"""

import contextlib
import datetime
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TestCase

from apps.accounting.models import Account, AccountType, JournalLine
from apps.core.models import Company, Currency, Party, PartyRole, PartyRoleAssignment

from .models import (
    AssetCategory,
    AssetStatus,
    DepreciationMethod,
    FixedAsset,
    asset_register,
)


@contextlib.contextmanager
def the_plants_day(day):
    """
    Today at the plant, for a test whose story is told after its months
    have ended: depreciation is charged only through a day that has come,
    so a lathe run to December is run in January. Also a decorator.
    """
    from django.utils import timezone

    real = timezone.localdate

    def localdate(value=None, timezone=None):
        return day if value is None else real(value, timezone)

    with mock.patch("django.utils.timezone.localdate", side_effect=localdate):
        yield


class AssetTestCase(TestCase):
    def setUp(self):
        self.usd = Currency.objects.create(code="USD", name="USD", is_base=True)
        Company.objects.create(name="Test Co", base_currency=self.usd)
        acc = lambda c, n, t: Account.objects.create(code=c, name=n, account_type=t)
        self.plant = acc("1500", "Plant", AccountType.ASSET)
        self.accumulated = acc("1590", "Accumulated depreciation", AccountType.ASSET)
        self.depreciation = acc("6100", "Depreciation", AccountType.EXPENSE)
        self.disposal = acc("6200", "Disposal", AccountType.EXPENSE)
        # The books opened on 1 January 2026: an asset typed in by hand is an opening balance then.
        from apps.accounting.models import BooksOpening

        self.opening = acc("3900", "Opening balances", AccountType.EQUITY)
        self.books_opened = BooksOpening.objects.create(opened_on=datetime.date(2026, 1, 1), opening_account=self.opening)
        self.category = AssetCategory.objects.create(
            code="PLANT", name="Plant and machinery",
            asset_account=self.plant, accumulated_account=self.accumulated,
            expense_account=self.depreciation, disposal_account=self.disposal,
            default_life_months=12,
        )

    def asset(self, cost="12000", salvage="0", life=12, in_service=True):
        asset = FixedAsset.objects.create(
            name="Lathe", category=self.category,
            acquisition_date=datetime.date(2026, 1, 1),
            cost=Decimal(cost), salvage_value=Decimal(salvage), life_months=life,
        )
        if in_service:
            asset.place_in_service(on_date=datetime.date(2026, 1, 1))
        return asset

    def balance(self, account):
        rows = JournalLine.objects.filter(account=account, entry__posted=True).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))

    def as_role(self, role):
        """The API as someone setup_roles puts in `role`: a superuser proves nothing about who may."""
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        if not Group.objects.filter(name=role).exists():
            call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(f"{role.lower().replace(' ', '-')}-{User.objects.count()}")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client


class LifecycleTests(AssetTestCase):
    def test_placing_in_service_numbers_it(self):
        asset = self.asset()
        self.assertEqual(asset.number, "FA-2026-00001")
        self.assertEqual(asset.status, AssetStatus.IN_SERVICE)

    def test_a_draft_has_no_number(self):
        self.assertEqual(self.asset(in_service=False).number, "")

    def test_salvage_must_be_below_cost(self):
        asset = FixedAsset(
            name="X", category=self.category, acquisition_date=datetime.date(2026, 1, 1),
            cost=Decimal("100"), salvage_value=Decimal("100"), life_months=12,
        )
        with self.assertRaisesMessage(ValidationError, "below cost"):
            asset.clean()

    def test_it_cannot_be_in_service_before_it_was_acquired(self):
        asset = FixedAsset(
            name="X", category=self.category, acquisition_date=datetime.date(2026, 6, 1),
            in_service_date=datetime.date(2026, 1, 1),
            cost=Decimal("100"), life_months=12,
        )
        with self.assertRaisesMessage(ValidationError, "before it was acquired"):
            asset.clean()

    def test_a_draft_asset_is_not_depreciated(self):
        asset = self.asset(in_service=False)
        with self.assertRaisesMessage(ValidationError, "Only an asset in service"):
            asset.depreciate(through=datetime.date(2026, 6, 30))


class DepreciationTests(AssetTestCase):
    def test_it_charges_a_month_at_a_time(self):
        """Each month is a period somebody closed; a lump posted to the
        current one misstates every month it covers."""
        asset = self.asset("12000", life=12)

        entries = asset.depreciate(through=datetime.date(2026, 3, 31))

        self.assertEqual(len(entries), 3)
        self.assertEqual([entry.amount for entry in entries], [Decimal("1000.00")] * 3)
        self.assertEqual(
            [entry.period_end for entry in entries],
            [datetime.date(2026, 1, 31), datetime.date(2026, 2, 28),
             datetime.date(2026, 3, 31)],
        )

    def test_it_posts_expense_against_accumulated(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 3, 31))

        self.assertEqual(self.balance(self.depreciation), Decimal("3000"))
        self.assertEqual(self.balance(self.accumulated), Decimal("-3000"))

    def test_running_it_twice_charges_nothing_extra(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 3, 31))

        self.assertEqual(asset.depreciate(through=datetime.date(2026, 3, 31)), [])
        self.assertEqual(asset.accumulated(), Decimal("3000"))

    def test_it_catches_up_missed_months(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 1, 31))

        entries = asset.depreciate(through=datetime.date(2026, 5, 31))

        self.assertEqual(len(entries), 4)
        self.assertEqual(asset.accumulated(), Decimal("5000"))

    @the_plants_day(datetime.date(2028, 1, 15))
    def test_it_never_depreciates_past_salvage(self):
        """The last month takes whatever is left rather than the full
        charge."""
        asset = self.asset("10000", salvage="1000", life=12)

        asset.depreciate(through=datetime.date(2027, 12, 31))

        self.assertEqual(asset.accumulated(), Decimal("9000"))
        self.assertEqual(asset.net_book_value(), Decimal("1000"))

    @the_plants_day(datetime.date(2029, 1, 15))
    def test_a_finished_asset_charges_nothing_more(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2027, 12, 31))
        self.assertEqual(asset.depreciate(through=datetime.date(2028, 12, 31)), [])

    @the_plants_day(datetime.date(2027, 1, 15))
    def test_a_non_depreciating_category_charges_nothing(self):
        land = AssetCategory.objects.create(
            code="LAND", name="Land", asset_account=self.plant,
            accumulated_account=self.accumulated, expense_account=self.depreciation,
            method=DepreciationMethod.NONE,
        )
        asset = FixedAsset.objects.create(
            name="Yard", category=land, acquisition_date=datetime.date(2026, 1, 1),
            cost=Decimal("50000"), life_months=0,
        )
        asset.place_in_service()

        self.assertEqual(asset.depreciate(through=datetime.date(2027, 1, 1)), [])
        self.assertEqual(asset.net_book_value(), Decimal("50000"))

    def test_depreciation_starts_from_service_not_acquisition(self):
        """A machine in a crate is not being consumed."""
        asset = FixedAsset.objects.create(
            name="Press", category=self.category,
            acquisition_date=datetime.date(2026, 1, 1),
            cost=Decimal("12000"), life_months=12,
        )
        asset.place_in_service(on_date=datetime.date(2026, 4, 1))

        entries = asset.depreciate(through=datetime.date(2026, 6, 30))

        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0].period_end, datetime.date(2026, 4, 30))


class TheLastMonthOfItsLifeTests(AssetTestCase):
    """
    Each month's charge is rounded to the paisa. 10,000 over twelve months
    is 833.33 a month, which leaves 0.04 after the twelfth: it was charged
    in a thirteenth month, a month after the lathe's life ended. The last
    month of its life takes what is left, 833.37, and nothing comes after.
    """

    def setUp(self):
        super().setUp()
        self.enterContext(the_plants_day(datetime.date(2029, 1, 15)))

    def test_it_takes_what_is_left_and_nothing_is_charged_after_it(self):
        asset = self.asset("10000", life=12)
        made = asset.depreciate(through=datetime.date(2027, 12, 31))
        self.assertEqual(
            ([row.amount for row in made], made[-1].period_end, asset.accumulated()),
            ([Decimal("833.33")] * 11 + [Decimal("833.37")], datetime.date(2026, 12, 31), Decimal("10000.00")))

    def test_a_charge_rounded_up_ends_on_its_last_month_as_before(self):
        """10,000 over 36 months is 277.78 a month: the 36th takes the 277.70 left."""
        made = self.asset("10000", life=36).depreciate(through=datetime.date(2028, 12, 31))
        self.assertEqual((len(made), made[-2].amount, made[-1].amount, made[-1].period_end,
                          sum(row.amount for row in made)),
                         (36, Decimal("277.78"), Decimal("277.70"), datetime.date(2028, 12, 31), Decimal("10000.00")))

    def test_one_disposed_of_mid_life_clears_its_accounts_to_the_paisa(self):
        asset = self.asset("10000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))
        asset.dispose(on_date=datetime.date(2026, 7, 1))
        self.assertEqual((self.balance(self.accumulated), self.balance(self.depreciation), self.balance(self.disposal)),
                         (Decimal("0"), Decimal("4999.98"), Decimal("5000.02")))

    def test_one_reinstated_still_ends_on_the_last_month_of_its_life(self):
        asset = self.asset("10000", life=12)
        asset.depreciate(through=datetime.date(2026, 12, 31))
        asset.dispose(on_date=datetime.date(2026, 6, 15))
        asset.reinstate()
        later = asset.depreciate(through=datetime.date(2027, 12, 31))
        self.assertEqual((later, asset.accumulated(), self.balance(self.accumulated), self.balance(self.depreciation),
                          self.balance(self.disposal)),
                         ([], Decimal("10000.00"), Decimal("-10000.00"), Decimal("10000.00"), Decimal("0")))

class DisposalTests(AssetTestCase):
    """
    O729: the proceeds and the gain or loss are booked by the disposal itself. Until then the proceeds were only
    shown: the disposal account held the whole book value as a loss until someone invoiced the sale by hand, with
    the disposal account as revenue, and a sale nobody invoiced stayed a loss. These tests asserted that.
    """

    def setUp(self):
        super().setUp()
        self.waiting = Account.objects.create(code="1370", name="Asset sale proceeds awaiting invoice",
                                              account_type=AccountType.ASSET)
        self.bank = Account.objects.create(code="1200", name="Bank", account_type=AccountType.ASSET,
                                           holds_money=True)
        self.category.proceeds_account = self.waiting
        self.category.save()
        self.buyer = Party.objects.create(name="Scrap buyer")

    def test_selling_at_book_value_makes_neither_gain_nor_loss(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))
        plant_before = self.balance(self.plant)

        asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("6000"), buyer=self.buyer)

        # Creating an asset posts nothing — it cannot know what paid for
        # it — so only capitalisation debits the asset account. Disposal
        # takes the cost back off, whatever put it there.
        self.assertEqual(self.balance(self.plant) - plant_before, Decimal("-12000"))
        self.assertEqual(self.balance(self.accumulated), Decimal("0"))
        self.assertEqual(self.balance(self.disposal), Decimal("0"))
        self.assertEqual(self.balance(self.waiting), Decimal("6000"))

    def test_selling_above_book_value_is_a_gain(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))

        asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("7000"), buyer=self.buyer)

        # The 1,000 gain is booked whole on the disposal; the 7,000 is owed by the buyer until invoiced.
        self.assertEqual(self.balance(self.disposal), Decimal("-1000"))
        self.assertEqual(self.balance(self.waiting), Decimal("7000"))
        line = asset.disposal_entry.lines.get(account=self.waiting)
        self.assertEqual((line.party, line.debit), (self.buyer, Decimal("7000")))
        asset.refresh_from_db()
        self.assertEqual((asset.buyer, asset.proceeds_account), (self.buyer, self.waiting))
        entry = asset.disposal_entry
        self.assertEqual(sum(l.debit for l in entry.lines.all()),
                         sum(l.credit for l in entry.lines.all()))

    def test_sold_for_money_in_hand_is_banked(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))
        asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("7000"), paid_into=self.bank)
        self.assertEqual((self.balance(self.bank), self.balance(self.disposal), self.balance(self.waiting)),
                         (Decimal("7000"), Decimal("-1000"), Decimal("0")))

    def test_proceeds_with_nobody_owing_them_are_refused(self):
        asset = self.asset("12000", life=12)
        with self.assertRaisesMessage(ValidationError, "Who bought it?"):
            asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("7000"))
        with self.assertRaisesMessage(ValidationError, "is not a bank or cash account"):
            asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("7000"), paid_into=self.waiting)
        self.category.proceeds_account = None
        self.category.save()
        asset = FixedAsset.objects.get(pk=asset.pk)
        with self.assertRaisesMessage(ValidationError, "has no account for proceeds awaiting the sale invoice"):
            asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("7000"), buyer=self.buyer)
        self.assertEqual(FixedAsset.objects.get(pk=asset.pk).status, AssetStatus.IN_SERVICE)

    def test_a_bank_is_not_where_proceeds_wait(self):
        self.category.proceeds_account = self.bank
        with self.assertRaisesMessage(ValidationError, "an asset account that holds no money"):
            self.category.save()

    def invoice(self, day, amount, reverse=False):
        """What a sale invoice to the buyer books on its line (sales posts the customer on each line)."""
        from apps.accounting.models import JournalEntry

        receivable = Account.objects.get_or_create(code="1100", defaults={
            "name": "Receivables", "account_type": AccountType.ASSET})[0]
        entry = JournalEntry.objects.create(date=day, reference="CN-1" if reverse else "INV-1")
        JournalLine.objects.create(entry=entry, account=receivable, party=self.buyer,
                                   debit=Decimal("0") if reverse else amount, credit=amount if reverse else Decimal("0"))
        JournalLine.objects.create(entry=entry, account=self.waiting, party=self.buyer,
                                   debit=amount if reverse else Decimal("0"), credit=Decimal("0") if reverse else amount)
        entry.post()
        return entry

    def test_the_sale_invoice_clears_the_proceeds_and_is_named(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))
        asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("7000"), buyer=self.buyer)
        invoice = self.invoice(datetime.date(2026, 7, 3), Decimal("7000"))
        self.assertEqual(self.balance(self.waiting), Decimal("0"))
        self.assertEqual(asset.sale_invoices(), [{"entry": invoice.pk, "reference": "INV-1",
                                                  "date": datetime.date(2026, 7, 3), "invoiced": Decimal("7000.00")}])

    def test_reinstating_waits_for_the_invoice_to_be_credited(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))
        asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("7000"), buyer=self.buyer)
        self.invoice(datetime.date(2026, 7, 3), Decimal("7000"))
        with self.assertRaisesMessage(ValidationError, "has been invoiced (INV-1); credit the invoice first"):
            FixedAsset.objects.get(pk=asset.pk).reinstate()
        self.invoice(datetime.date(2026, 7, 5), Decimal("7000"), reverse=True)
        FixedAsset.objects.get(pk=asset.pk).reinstate()
        # Back as it stood before the sale: cost and depreciation on the books, nothing owed, no gain.
        self.assertEqual((self.balance(self.plant), self.balance(self.accumulated), self.balance(self.disposal),
                          self.balance(self.waiting)),
                         (Decimal("12000"), Decimal("-6000"), Decimal("0"), Decimal("0")))
        asset.refresh_from_db()
        self.assertEqual((asset.buyer, asset.proceeds_account, asset.status), (None, None, AssetStatus.IN_SERVICE))

    def test_reinstating_an_uninvoiced_sale_takes_back_what_the_buyer_owed(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))
        asset.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("7000"), buyer=self.buyer)
        FixedAsset.objects.get(pk=asset.pk).reinstate()
        self.assertEqual((self.balance(self.disposal), self.balance(self.waiting)), (Decimal("0"), Decimal("0")))

    def test_another_assets_invoice_does_not_hold_this_one(self):
        first, second = self.asset("12000", life=12), self.asset("12000", life=12)
        first.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("5000"), buyer=self.buyer)
        second.dispose(on_date=datetime.date(2026, 7, 1), proceeds=Decimal("4000"), buyer=self.buyer)
        self.invoice(datetime.date(2026, 7, 3), Decimal("5000"))  # the first's
        FixedAsset.objects.get(pk=second.pk).reinstate()
        with self.assertRaisesMessage(ValidationError, "credit the invoice first"):
            FixedAsset.objects.get(pk=first.pk).reinstate()

    def test_an_older_invoiced_sale_does_not_hide_this_ones_invoice(self):
        # Review of O729: B sold on 1 January and invoiced on the 2nd, A sold on 1 February and invoiced on the 2nd.
        # A's check netted its own 5,000 invoice against B's 5,000 proceeds and let A back, INV-A still billing.
        b, a = self.asset("12000", life=12, in_service=False), self.asset("12000", life=12, in_service=False)
        for asset in (b, a):
            asset.acquisition_date = datetime.date(2025, 12, 1)
            asset.save()
            asset.place_in_service(on_date=datetime.date(2025, 12, 1))
        FixedAsset.objects.get(pk=b.pk).dispose(on_date=datetime.date(2026, 1, 1), proceeds=Decimal("5000"),
                                                buyer=self.buyer)
        self.invoice(datetime.date(2026, 1, 2), Decimal("5000"))
        FixedAsset.objects.get(pk=a.pk).dispose(on_date=datetime.date(2026, 2, 1), proceeds=Decimal("5000"),
                                                buyer=self.buyer)
        self.invoice(datetime.date(2026, 2, 2), Decimal("5000"))
        with self.assertRaisesMessage(ValidationError, "has been invoiced (INV-1); credit the invoice first"):
            FixedAsset.objects.get(pk=a.pk).reinstate()
        with self.assertRaisesMessage(ValidationError, "credit the invoice first"):
            FixedAsset.objects.get(pk=b.pk).reinstate()
        self.assertEqual(self.balance(self.waiting), Decimal("0"))
        # Credited, A comes back and the buyer owes nothing on the account either way.
        self.invoice(datetime.date(2026, 2, 5), Decimal("5000"), reverse=True)
        FixedAsset.objects.get(pk=a.pk).reinstate()
        self.assertEqual((self.balance(self.waiting), FixedAsset.objects.get(pk=a.pk).status),
                         (Decimal("0"), AssetStatus.IN_SERVICE))

    def banked_lathe(self):
        """Cost 50,000 with 40,000 charged (book value 10,000), sold for 16,000 paid into the bank: a 6,000 gain."""
        from apps.accounting.models import BankStatement, BankStatementLine

        asset = self.asset("50000", life=10)
        asset.depreciate(through=datetime.date(2026, 8, 31))
        self.assertEqual(asset.accumulated(), Decimal("40000.00"))
        asset.dispose(on_date=datetime.date(2026, 9, 1), proceeds=Decimal("16000"), paid_into=self.bank)
        september = BankStatement.objects.create(
            bank_account=self.bank, start_date=datetime.date(2026, 9, 1), end_date=datetime.date(2026, 9, 30),
            opening_balance=Decimal("0"), closing_balance=Decimal("16000"))
        line = BankStatementLine.objects.create(statement=september, date=datetime.date(2026, 9, 2),
                                                amount=Decimal("16000"))
        return FixedAsset.objects.get(pk=asset.pk), september, line

    def test_a_sale_paid_into_the_bank_is_matched_on_its_statement(self):
        # Review of O729: the disposal was kept by the asset and registered with nothing, so its line could not be
        # matched, nor seen as unpresented; only posted, and the bank then read 32,000 for 16,000 received.
        asset, september, line = self.banked_lathe()
        self.assertEqual((self.balance(self.bank), self.balance(self.disposal)), (Decimal("16000"), Decimal("-6000")))
        client = self.as_role("Controller")
        reply = client.post(f"/api/accounting/bank-statements/{september.pk}/match/",
                            {"line": line.pk, "entry": asset.disposal_entry_id}, format="json")
        self.assertEqual(reply.status_code, 200, reply.content)
        report = september.reconciliation()
        self.assertEqual((report["difference"], report["unresolved_lines"], self.balance(self.bank)),
                         (Decimal("0"), [], Decimal("16000")))

    def test_the_cash_flow_shows_the_sale_as_received_and_takes_its_gain_out_of_operating(self):
        # Review of L30: the disposal read at book value under investing (10,000), the 6,000 gain left in operating.
        from apps.accounting import annual

        self.banked_lathe()
        report = annual.cash_flow(start=datetime.date(2026, 4, 1), end=datetime.date(2027, 3, 31))
        lines = {line["key"]: line["current"] for section in report["sections"] for line in section["lines"]}
        self.assertEqual((lines["fixed_asset_disposals"], lines["fixed_asset_proceeds"]),
                         (Decimal("-6000.00"), Decimal("16000.00")))

    def test_an_unmatched_sale_is_unpresented_and_reinstating_a_matched_one_is_refused(self):
        asset, september, line = self.banked_lathe()
        line.delete()
        september.closing_balance = Decimal("0")
        september.save()
        report = september.reconciliation()
        self.assertEqual((report["ledger_balance"], report["difference"]), (Decimal("16000"), Decimal("0")))
        from apps.accounting.models import BankStatementLine

        line = BankStatementLine.objects.create(statement=september, date=datetime.date(2026, 9, 2),
                                                amount=Decimal("16000"))
        line.match_entry(asset.disposal_entry)
        # The bank shows the money: taking the sale back would credit the bank with 16,000 still in it.
        with self.assertRaisesMessage(ValidationError, "unmatch it there before reversing it"):
            FixedAsset.objects.get(pk=asset.pk).reinstate()
        self.assertEqual(self.balance(self.bank), Decimal("16000"))
        line.unmatch()
        FixedAsset.objects.get(pk=asset.pk).reinstate()
        self.assertEqual((self.balance(self.bank), self.balance(self.disposal)), (Decimal("0"), Decimal("0")))
        # The sale and its reinstatement net to nothing and the reversal is the bank's to be matched as well.
        reinstated = FixedAsset.objects.get(pk=asset.pk).reinstatement_entry
        from apps.accounting.models import bank_movements

        self.assertEqual(set(bank_movements(self.bank).values_list("pk", flat=True)),
                         {asset.disposal_entry_id, reinstated.pk})

    def test_driven_through_the_api_by_whoever_disposes(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))
        client = self.as_role("Controller")
        reply = client.post(f"/api/assets/assets/{asset.pk}/dispose/",
                            {"on_date": "2026-07-01", "proceeds": "7000", "buyer": self.buyer.pk}, format="json")
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual((reply.json()["buyer_name"], reply.json()["proceeds_account"]), ("Scrap buyer", self.waiting.pk))
        self.invoice(datetime.date(2026, 7, 3), Decimal("7000"))
        read = client.get(f"/api/assets/assets/{asset.pk}/").json()
        self.assertEqual([(row["reference"], row["invoiced"]) for row in read["sale_invoices"]], [("INV-1", "7000.00")])
        refused = client.post(f"/api/assets/assets/{asset.pk}/reinstate/", {}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("credit the invoice first", str(refused.json()))
        rep = self.as_role("Sales Rep")
        self.assertEqual(rep.post(f"/api/assets/assets/{asset.pk}/reinstate/", {}, format="json").status_code, 403)

    def test_scrapping_writes_off_what_is_left(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 6, 30))

        asset.dispose(on_date=datetime.date(2026, 7, 1))

        self.assertEqual(self.balance(self.disposal), Decimal("6000"))
        self.assertEqual(asset.status, AssetStatus.DISPOSED)

    def test_the_entry_always_balances(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 4, 30))
        asset.dispose(on_date=datetime.date(2026, 5, 1), proceeds=Decimal("2000"), buyer=self.buyer)

        entry = asset.disposal_entry
        self.assertEqual(sum(l.debit for l in entry.lines.all()),
                         sum(l.credit for l in entry.lines.all()))

    def test_it_cannot_be_disposed_twice(self):
        asset = self.asset("12000", life=12)
        asset.dispose(on_date=datetime.date(2026, 5, 1))
        with self.assertRaisesMessage(ValidationError, "already been disposed"):
            asset.dispose(on_date=datetime.date(2026, 6, 1))

    def test_a_category_with_no_disposal_account_is_refused(self):
        """A gain or loss with nowhere to go would hide in depreciation."""
        self.category.disposal_account = None
        self.category.save()
        asset = self.asset("12000", life=12)

        with self.assertRaisesMessage(ValidationError, "no disposal account"):
            asset.dispose()


class RegisterTests(AssetTestCase):
    def test_it_reports_cost_depreciation_and_book_value(self):
        asset = self.asset("12000", life=12)
        asset.depreciate(through=datetime.date(2026, 3, 31))

        row = asset_register()[0]

        self.assertEqual(row["cost"], Decimal("12000"))
        self.assertEqual(row["accumulated"], Decimal("3000"))
        self.assertEqual(row["net_book_value"], Decimal("9000"))

    def test_drafts_are_left_out(self):
        self.asset(in_service=False)
        self.assertEqual(asset_register(), [])

    def test_a_disposed_asset_leaves_the_register(self):
        asset = self.asset("12000", life=12)
        asset.dispose(on_date=datetime.date(2026, 5, 1))
        self.assertEqual(asset_register(as_of=datetime.date(2026, 6, 1)), [])


class CapitalisationFixture(AssetTestCase):
    """A vendor, an expense account and a posted bill line to capitalise."""

    def setUp(self):
        super().setUp()
        from apps.core.models import UnitOfMeasure
        from apps.inventory.models import Item

        self.uom = UnitOfMeasure.objects.create(code="ea", name="Each")
        self.item = Item.objects.create(sku="MACH", name="Machine", uom=self.uom)
        self.payable = Account.objects.create(
            code="2000", name="AP", account_type=AccountType.LIABILITY
        )
        self.expense = Account.objects.create(
            code="5000", name="Purchases", account_type=AccountType.EXPENSE
        )
        self.vendor = Party.objects.create(
            code="V-1", name="Supplier", default_currency=self.usd
        )
        PartyRoleAssignment.objects.create(party=self.vendor, role=PartyRole.VENDOR)

    def bill_line(self, quantity="1", price="12000"):
        from apps.purchasing.models import Bill, BillLine

        bill = Bill.objects.create(
            vendor=self.vendor, bill_date=datetime.date(2026, 1, 1),
            payable_account=self.payable, currency=self.usd,
        )
        line = BillLine.objects.create(
            bill=bill, description="Machine", quantity=Decimal(quantity),
            unit_price=Decimal(price), expense_account=self.expense,
        )
        bill.post()
        return line


class CapitalisationTests(CapitalisationFixture):
    def test_capitalising_moves_the_cost_onto_the_asset_account(self):
        line = self.bill_line("1", "12000")

        assets = line.capitalise_as_asset(self.category)

        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0].cost, Decimal("12000"))
        self.assertEqual(self.balance(self.plant), Decimal("12000"))
        self.assertEqual(self.balance(self.expense), Decimal("0"))

    def test_each_unit_becomes_its_own_asset(self):
        """Assets are tracked, disposed of and depreciated individually."""
        line = self.bill_line("3", "4000")

        assets = line.capitalise_as_asset(self.category)

        self.assertEqual(len(assets), 3)
        self.assertEqual(sum(asset.cost for asset in assets), Decimal("12000"))

    def test_a_rounding_remainder_lands_on_the_last_one(self):
        line = self.bill_line("3", "3333.34")
        assets = line.capitalise_as_asset(self.category)
        self.assertEqual(sum(asset.cost for asset in assets), Decimal("10000.02"))

    def test_the_asset_remembers_the_purchase(self):
        line = self.bill_line("1", "12000")
        asset = line.capitalise_as_asset(self.category)[0]

        self.assertEqual(asset.bill_line, line)
        self.assertEqual(asset.vendor, self.vendor)
        self.assertEqual(asset.acquisition_date, datetime.date(2026, 1, 1))

    def test_it_cannot_be_capitalised_twice(self):
        line = self.bill_line("1", "12000")
        line.capitalise_as_asset(self.category)
        with self.assertRaisesMessage(ValidationError, "already been capitalised"):
            line.capitalise_as_asset(self.category)

    def test_a_fractional_quantity_is_refused(self):
        line = self.bill_line("1.5", "1000")
        with self.assertRaisesMessage(ValidationError, "whole units"):
            line.capitalise_as_asset(self.category)

    def test_the_category_default_life_is_used(self):
        line = self.bill_line("1", "12000")
        asset = line.capitalise_as_asset(self.category)[0]
        self.assertEqual(asset.life_months, 12)


class ADraftDebitNoteWaitingIsNotCapitalisedTests(CapitalisationFixture):
    """
    O353: 3 machines at 1,000.01 (3,000.03); a draft debit note for one waits. Capitalising makes two, at
    2,000.02 (1,000.01 each), and leaves the draft's 1,000.01 in purchases; the draft then posts and takes
    it, purchases at 0.00. Counted once posted only, all three were capitalised at 3,000.03 and the draft
    could never post (calc_fix_books3/o353.py).
    """

    def test_the_waiting_draft_reduces_what_is_capitalised_and_still_posts(self):
        line = self.bill_line("3", "1000.01")
        note = line.bill.create_debit_note(quantities={line: Decimal("1")}, post=False)
        assets = line.capitalise_as_asset(self.category)
        self.assertEqual(([asset.cost for asset in assets], self.balance(self.plant), self.balance(self.expense)),
                         ([Decimal("1000.01"), Decimal("1000.01")], Decimal("2000.02"), Decimal("1000.01")))
        note.post()
        self.assertEqual((self.balance(self.plant), self.balance(self.expense)), (Decimal("2000.02"), Decimal("0")))

    def test_a_draft_for_all_of_it_leaves_nothing_to_capitalise(self):
        from django.core.exceptions import ValidationError

        line = self.bill_line("2", "1000.01")
        line.bill.create_debit_note(quantities={line: Decimal("2")}, post=False)
        with self.assertRaisesMessage(ValidationError, "nothing to capitalise"):
            line.capitalise_as_asset(self.category)

    def test_a_new_draft_after_the_whole_line_is_capitalised_is_still_refused(self):
        from django.core.exceptions import ValidationError

        line = self.bill_line("2", "1000.01")
        line.capitalise_as_asset(self.category)
        with self.assertRaisesMessage(ValidationError, "was capitalised as fixed assets"):
            line.bill.create_debit_note(quantities={line: Decimal("1")}, post=False)


class ADraftCountedAtCapitalisingAndUndoneTests(CapitalisationFixture):
    """
    O353's reverse path: 3 machines at 1,000.01, a draft for one waiting, two capitalised (2,000.02), purchases
    keeping 1,000.01 for the draft. The draft deleted, or its line cut to nothing kept, gives that back: the
    third machine can be capitalised at 1,000.01 and purchases returns to 0.00. The mirror: the draft edited up
    to two after the capitalising is refused, since the account holds only the one it was counted at.
    """

    def counted(self):
        line = self.bill_line("3", "1000.01")
        note = line.bill.create_debit_note(quantities={line: Decimal("1")}, post=False)
        line.capitalise_as_asset(self.category)
        return line, note

    def test_the_draft_deleted_lets_the_third_be_capitalised(self):
        line, note = self.counted()
        note.delete()
        third = line.capitalise_as_asset(self.category)
        self.assertEqual(([asset.cost for asset in third], self.balance(self.plant), self.balance(self.expense)),
                         ([Decimal("1000.01")], Decimal("3000.03"), Decimal("0")))
        with self.assertRaisesMessage(ValidationError, "already been capitalised"):
            line.capitalise_as_asset(self.category)

    def test_the_drafts_line_removed_lets_the_third_be_capitalised(self):
        line, note = self.counted()
        note.lines.all().delete()
        line.capitalise_as_asset(self.category)
        self.assertEqual((self.balance(self.plant), self.balance(self.expense)), (Decimal("3000.03"), Decimal("0")))

    def test_the_draft_edited_up_after_the_capitalising_is_refused(self):
        line, note = self.counted()
        draft = note.lines.get()
        draft.quantity = Decimal("2")
        with self.assertRaises(ValidationError):
            draft.save()
        note.post()
        self.assertEqual((self.balance(self.plant), self.balance(self.expense)), (Decimal("2000.02"), Decimal("0")))


class APeriodClosesWithItsDepreciationTests(AssetTestCase):
    """
    O29: January closed with the lathe's January uncharged, and every
    asset's month-end run stopped on it. The close is refused until the
    month is charged (1,000 a month: 12,000 over twelve).
    """

    def setUp(self):
        super().setUp()
        from apps.accounting.models import AccountingPeriod

        self.lathe = self.asset()
        self.january = AccountingPeriod.objects.create(
            name="January 2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 1, 31))

    def test_refused_while_a_month_in_it_is_uncharged(self):
        with self.assertRaisesMessage(ValidationError, f"Depreciation is still to charge for 1 asset(s): "
                                                       f"{self.lathe} (January 2026)"):
            self.january.close()
        self.january.refresh_from_db()
        self.assertFalse(self.january.closed)

    def test_through_the_api_as_the_controller(self):
        controller = self.as_role("Controller")
        url = f"/api/accounting/periods/{self.january.pk}/close/"
        refused = controller.post(url, {}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("Run the depreciation through 2026-01-31 first", refused.content.decode())
        self.lathe.depreciate(through=datetime.date(2026, 1, 31))
        self.assertEqual(self.balance(self.accumulated), Decimal("-1000.00"))
        closed = controller.post(url, {}, format="json")
        self.assertEqual(closed.status_code, 200, closed.content)
        self.assertTrue(closed.json()["closed"])

    def test_an_asset_with_nothing_to_charge_does_not_hold_it(self):
        from apps.accounting.models import AccountingPeriod

        self.lathe.depreciate(through=datetime.date(2026, 1, 31))
        land = AssetCategory.objects.create(
            code="LAND", name="Land", asset_account=self.plant, accumulated_account=self.accumulated,
            expense_account=self.depreciation, disposal_account=self.disposal, method="none")
        plot = FixedAsset.objects.create(name="Plot", category=land, acquisition_date=datetime.date(2026, 1, 1),
                                         cost=Decimal("50000"), salvage_value=Decimal("0"), life_months=12)
        plot.place_in_service(on_date=datetime.date(2026, 1, 1))
        self.january.close()
        self.assertTrue(AccountingPeriod.objects.get(pk=self.january.pk).closed)


class TheRegisterFootsToTheLedgerTests(AssetTestCase):
    """
    O34: the daily health checks never footed the register against the
    ledger. The lathe at 12,000 with three months charged (3,000): the
    plant and accumulated accounts agree; 500 posted to plant by hand is
    reported, account by account.
    """

    def journal(self, day, debit, credit, amount):
        from apps.accounting.models import JournalEntry

        entry = JournalEntry.objects.create(date=day, memo="By hand")
        JournalLine.objects.create(entry=entry, account=debit, debit=Decimal(amount))
        JournalLine.objects.create(entry=entry, account=credit, credit=Decimal(amount))
        entry.post()

    def test_agreeing_then_a_journal_by_hand(self):
        from apps.assets.models import register_against_ledger
        from apps.web.health import integrity

        capital = Account.objects.create(code="3000", name="Capital", account_type=AccountType.EQUITY)
        # Typed in, the lathe brings its own opening balance onto plant (no journal by hand).
        lathe = self.asset()
        lathe.depreciate(through=datetime.date(2026, 3, 31))
        day = datetime.date(2026, 3, 31)
        self.assertEqual([(row["account"].code, row["register"], row["ledger"], row["difference"])
                          for row in register_against_ledger(day)],
                         [("1500", Decimal("12000.00"), Decimal("12000.00"), Decimal("0.00")),
                          ("1590", Decimal("-3000.00"), Decimal("-3000.00"), Decimal("0.00"))])
        finding = lambda: next(row for row in integrity(day, fresh=True)["findings"]  # noqa: E731
                               if row["key"] == "fixed_assets")
        self.assertEqual((finding()["ok"], finding()["count"]), (True, 0))
        self.journal(datetime.date(2026, 3, 15), self.plant, capital, "500")
        found = finding()
        self.assertEqual((found["ok"], found["count"]), (False, 1))
        self.assertEqual([row["label"] for row in found["rows"]],
                         ["1500 Plant: register 12,000.00, ledger 12,500.00, difference 500.00"])


class NotIntoServiceFromADayToComeTests(AssetTestCase):
    # O12: put into service from tomorrow, its months were charged before anyone used it.
    def test_refused(self):
        from django.utils import timezone

        lathe = self.asset(in_service=False)
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaisesMessage(ValidationError, f"is not put into service from {tomorrow}: "
                                                       "that day has not come"):
            lathe.place_in_service(on_date=tomorrow)
        self.assertEqual(FixedAsset.objects.get(pk=lathe.pk).status, AssetStatus.DRAFT)
        lathe.place_in_service(on_date=timezone.localdate())
        self.assertEqual(lathe.status, AssetStatus.IN_SERVICE)


class DepreciationBroughtInAtGoLiveTests(AssetTestCase):
    """
    O13: on a draft typed in by hand, what the old system had depreciated
    was anybody's to type at any time: to a day still to come, before the
    machine arrived, or moved after it was brought in.
    """

    def drafted(self, **kwargs):
        return FixedAsset.objects.create(name="Loom 7", category=self.category, cost=Decimal("12000"),
                                         life_months=12, acquisition_date=datetime.date(2026, 1, 1), **kwargs)

    def test_not_to_a_day_still_to_come(self):
        from django.utils import timezone

        with self.assertRaisesMessage(ValidationError, "that day has not come"):
            self.drafted(depreciated_before=timezone.localdate() + datetime.timedelta(days=1))

    def test_not_before_it_arrived_though_no_in_service_date_is_typed(self):
        with self.assertRaisesMessage(ValidationError, "Nothing was depreciated before the asset was in service"):
            self.drafted(depreciated_before=datetime.date(2025, 12, 31))

    def test_not_changed_after_it_was_brought_in(self):
        # Brought in is put into service: its opening entry read the figures and posted them.
        loom = self.drafted(depreciated_before=datetime.date(2026, 3, 31), opening_depreciation=Decimal("3000"))
        loom.place_in_service(on_date=datetime.date(2026, 1, 1))
        loom.depreciated_before = datetime.date(2026, 6, 30)
        with self.assertRaisesMessage(ValidationError, "its depreciated_before can no longer change"):
            loom.save()
        controller = self.as_role("Controller")
        refused = controller.patch(f"/api/assets/assets/{loom.pk}/", {"opening_depreciation": "6000.00"},
                                   format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertEqual(FixedAsset.objects.get(pk=loom.pk).opening_depreciation, Decimal("3000.00"))
        # The freeze is of the figures its depreciation is worked out from, not of the asset.
        renamed = controller.patch(f"/api/assets/assets/{loom.pk}/", {"name": "Loom 7A"}, format="json")
        self.assertEqual(renamed.status_code, 200, renamed.content)
        loom.refresh_from_db()
        self.assertEqual((loom.name, loom.opening_depreciation), ("Loom 7A", Decimal("3000.00")))
        self.assertEqual([row.period_end for row in loom.depreciate(through=datetime.date(2026, 4, 30))],
                         [datetime.date(2026, 4, 30)])


class ATypoOnAHandDraftIsCorrectedOnTheDraftTests(AssetTestCase):
    """
    O266: on a draft typed in by hand, what the old system had depreciated
    was refused an edit from the moment it was created, though nothing had
    read it: a typo was corrected only by registering the asset again.
    Loom 7, 12,000 over 48 months (250 a month), in service from 1 April
    2025; the books opened 1 January 2026. Typed as 3,000 to 31 December
    2025, twelve months' worth for the nine it had run: 2,250 is right.
    Corrected on the draft, its opening entry posts 2,250, and three
    months of 250 to 31 March leave it at 9,000. Once that entry has read
    the figures they are fixed; a depreciation run fixes nothing more.
    """

    def loom(self):
        return FixedAsset.objects.create(name="Loom 7", category=self.category, cost=Decimal("12000"),
                                         life_months=48, acquisition_date=datetime.date(2025, 4, 1),
                                         depreciated_before=datetime.date(2025, 12, 31),
                                         opening_depreciation=Decimal("3000"))

    def opening_lines(self, loom):
        return sorted((line.account.code, line.debit, line.credit) for line in loom.capitalisation_entry.lines.all())

    def test_corrected_on_the_draft_by_the_model(self):
        loom = self.loom()
        loom.opening_depreciation = Decimal("2250")
        loom.save()
        loom = FixedAsset.objects.get(pk=loom.pk)
        loom.place_in_service(on_date=datetime.date(2025, 4, 1))
        self.assertEqual(self.opening_lines(loom),
                         [("1500", Decimal("12000.00"), Decimal("0.00")), ("1590", Decimal("0.00"), Decimal("2250.00")),
                          ("3900", Decimal("0.00"), Decimal("12000.00")), ("3900", Decimal("2250.00"), Decimal("0.00"))])
        loom.depreciate(through=datetime.date(2026, 3, 31))
        self.assertEqual((loom.accumulated(), loom.net_book_value()), (Decimal("3000.00"), Decimal("9000.00")))

    def test_corrected_on_the_draft_through_the_api_by_the_controller(self):
        loom = self.loom()
        controller = self.as_role("Controller")
        changed = controller.patch(f"/api/assets/assets/{loom.pk}/",
                                   {"opening_depreciation": "2250.00", "depreciated_before": "2025-12-31"},
                                   format="json")
        self.assertEqual(changed.status_code, 200, changed.content)
        self.assertEqual(changed.json()["opening_depreciation"], "2250.00")
        placed = controller.post(f"/api/assets/assets/{loom.pk}/place-in-service/", {"on_date": "2025-04-01"},
                                 format="json")
        self.assertEqual(placed.status_code, 200, placed.content)
        loom.refresh_from_db()
        self.assertEqual(self.opening_lines(loom)[1], ("1590", Decimal("0.00"), Decimal("2250.00")))

    def test_the_draft_is_still_asked_what_was_taken_and_to_when(self):
        loom = self.loom()
        loom.opening_depreciation = Decimal("12000.01")
        with self.assertRaisesMessage(ValidationError, "is more than the 12000 there is to depreciate"):
            loom.save()
        loom = FixedAsset.objects.get(pk=loom.pk)
        loom.depreciated_before = datetime.date(2025, 3, 31)
        with self.assertRaisesMessage(ValidationError, "Nothing was depreciated before the asset was in service"):
            loom.save()

    def test_fixed_once_its_opening_entry_and_a_run_have_read_it(self):
        loom = self.loom()
        loom.place_in_service(on_date=datetime.date(2025, 4, 1))
        loom.depreciate(through=datetime.date(2026, 3, 31))
        self.assertEqual(loom.accumulated(), Decimal("3750.00"))
        loom.opening_depreciation = Decimal("2250")
        with self.assertRaisesMessage(ValidationError, "its opening_depreciation can no longer change"):
            loom.save()
        controller = self.as_role("Controller")
        refused = controller.patch(f"/api/assets/assets/{loom.pk}/", {"opening_depreciation": "2250.00"},
                                   format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("can no longer change", refused.content.decode())
        self.assertEqual(FixedAsset.objects.get(pk=loom.pk).opening_depreciation, Decimal("3000.00"))

    def test_an_opening_removed_does_not_make_it_a_draft_again(self):
        # The reverse path: its opening entry reversed, it is cancelled, and the reversed entry
        # still says what was posted from the figures; registered again, a new draft takes new ones.
        loom = self.loom()
        loom.place_in_service(on_date=datetime.date(2025, 4, 1))
        loom.remove_opening()
        loom.refresh_from_db()
        loom.opening_depreciation = Decimal("2250")
        with self.assertRaisesMessage(ValidationError, "its opening_depreciation can no longer change"):
            loom.save()

    def test_an_edit_waits_on_the_row_a_first_posting_holds(self):
        # The go-live figures are read again under the lock by place_in_service(), so an
        # object in hand from before a correction posts the corrected figure, not its own.
        loom = self.loom()
        in_hand = FixedAsset.objects.get(pk=loom.pk)
        loom.opening_depreciation = Decimal("2250")
        loom.save()
        in_hand.place_in_service(on_date=datetime.date(2025, 4, 1))
        self.assertEqual(self.opening_lines(in_hand)[1], ("1590", Decimal("0.00"), Decimal("2250.00")))
        self.assertEqual(FixedAsset.objects.get(pk=loom.pk).opening_depreciation, Decimal("2250.00"))


class ItsStatusIsWhatHappenedToItTests(AssetTestCase):
    # O14: the admin's status box put a draft in service with no number and no accounts kept.
    def test_a_status_set_by_hand_is_refused(self):
        lathe = self.asset(in_service=False)
        lathe.status = AssetStatus.IN_SERVICE
        with self.assertRaisesMessage(ValidationError, "its status changes by what happens to it"):
            lathe.save()
        self.assertEqual(FixedAsset.objects.get(pk=lathe.pk).status, AssetStatus.DRAFT)

    def test_the_admin_does_not_offer_it(self):
        from django.contrib import admin

        self.assertIn("status", admin.site._registry[FixedAsset].readonly_fields)

    def test_each_method_still_moves_it(self):
        lathe = self.asset()
        lathe.depreciate(through=datetime.date(2026, 1, 31))
        lathe.dispose(on_date=datetime.date(2026, 2, 15))
        lathe.reinstate()
        self.assertEqual(FixedAsset.objects.get(pk=lathe.pk).status, AssetStatus.IN_SERVICE)


class TypedInIsAnOpeningBalanceTests(AssetTestCase):
    """
    The integrator's decision: an asset entered by hand is an opening balance. The books opened
    on 1 January 2026 against 3900. Loom 7, 12,000, bought 1 April 2025, with 3,000 the old
    system had depreciated to 31 December 2025: Dr plant 12,000 / Cr 3900 12,000, and Dr 3900
    3,000 / Cr accumulated 3,000, dated 1 January 2026. The register and the ledger foot.
    """

    def loom(self, acquired=datetime.date(2025, 4, 1), **kwargs):
        return FixedAsset.objects.create(name="Loom 7", category=self.category, acquisition_date=acquired,
                                         cost=Decimal("12000"), life_months=48, **kwargs)

    def test_it_posts_its_cost_and_what_was_depreciated_on_the_opening_day(self):
        from apps.assets.models import register_against_ledger

        loom = self.loom(depreciated_before=datetime.date(2025, 12, 31), opening_depreciation=Decimal("3000"))
        loom.place_in_service(on_date=datetime.date(2025, 4, 1))
        entry = loom.capitalisation_entry
        self.assertEqual(entry.date, datetime.date(2026, 1, 1))
        self.assertEqual(sorted((line.account.code, line.debit, line.credit) for line in entry.lines.all()),
                         [("1500", Decimal("12000.00"), Decimal("0.00")), ("1590", Decimal("0.00"), Decimal("3000.00")),
                          ("3900", Decimal("0.00"), Decimal("12000.00")), ("3900", Decimal("3000.00"), Decimal("0.00"))])
        self.assertEqual([row["difference"] for row in register_against_ledger(datetime.date(2026, 1, 31))],
                         [Decimal("0.00"), Decimal("0.00")])

    def test_one_bought_after_the_books_opened_is_capitalised_from_its_bill(self):
        press = self.loom(acquired=datetime.date(2026, 2, 1))
        with self.assertRaisesMessage(ValidationError, "after the books opened on 2026-01-01: typed in, it would be "
                                                       "an opening balance it never was. Capitalise it from its bill"):
            press.place_in_service()
        self.assertEqual(FixedAsset.objects.get(pk=press.pk).status, AssetStatus.DRAFT)

    def test_removed_before_anything_else_is_posted_against_it(self):
        loom = self.loom()
        loom.place_in_service(on_date=datetime.date(2025, 4, 1))
        controller = self.as_role("Controller")
        removed = controller.post(f"/api/assets/assets/{loom.pk}/remove-opening/", {}, format="json")
        self.assertEqual(removed.status_code, 200, removed.content)
        self.assertEqual((removed.json()["status"], self.balance(self.plant), self.balance(self.opening)),
                         (AssetStatus.CANCELLED, Decimal("0"), Decimal("0")))
        again = self.loom()
        again.place_in_service(on_date=datetime.date(2025, 4, 1))
        again.depreciate(through=datetime.date(2026, 1, 31))
        refused = controller.post(f"/api/assets/assets/{again.pk}/remove-opening/", {}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("dispose of it instead", refused.content.decode())


class TheBooksOpenOnceTests(AssetTestCase):
    """Accounting's books setting: set once, changed only while nothing is posted on or before its day."""

    def test_unset_the_refusal_names_the_screen_that_sets_it(self):
        # O251: the books' opening had an admin page only; the refusal pointed at "accounting, books opening".
        from apps.accounting.models import BooksOpening

        BooksOpening.objects.all().delete()
        typed = FixedAsset.objects.create(name="Loom 8", category=self.category, acquisition_date=datetime.date(2025, 6, 1),
                                          cost=Decimal("12000"), life_months=48)
        with self.assertRaisesMessage(ValidationError, "Set it on Settings, Books opening first"):
            typed.place_in_service()

    def test_set_once_and_held_by_what_is_posted(self):
        from apps.accounting.models import BooksOpening

        with self.assertRaisesMessage(ValidationError, "The books opened once"):
            BooksOpening.objects.create(opened_on=datetime.date(2026, 2, 1), opening_account=self.opening)
        with self.assertRaisesMessage(ValidationError, "is not an equity account"):
            self.books_opened.opening_account = self.plant
            self.books_opened.save()
        self.books_opened.refresh_from_db()
        self.books_opened.opened_on = datetime.date(2025, 12, 31)
        self.books_opened.save()
        # Typed in: its opening balance posts on 31 December 2025.
        FixedAsset.objects.create(name="Loom 7", category=self.category, acquisition_date=datetime.date(2025, 6, 1),
                                  cost=Decimal("12000"), life_months=48).place_in_service()
        self.books_opened.opened_on = datetime.date(2026, 1, 1)
        with self.assertRaisesMessage(ValidationError, "on or before that day: opening balances were written against it"):
            self.books_opened.save()


class TheAuditSeesAnUnregisteredDisposalTests(TestCase):
    """`audit_invariants` reports a disposal paid into a bank whose entries no statement could be matched to."""

    def findings(self, edit=lambda path, text: text):
        from apps.core.management.commands.audit_invariants import Command, app_sources

        sources = app_sources()
        sources["assets"] = {path: edit(path, text) for path, text in sources["assets"].items()}
        return [detail.split(" ")[0] for _, detail in Command().bank_movements_unregistered(["assets"], sources)]

    def test_a_disposal_paid_into_the_bank_unregistered_is_reported(self):
        self.assertEqual(self.findings(lambda path, text: text.replace("register_bank_movements(disposals_banked)", "")
                                       if path.name == "apps.py" else text), ["assets.FixedAsset"])

    def test_as_it_stands_it_is_not(self):
        self.assertEqual(self.findings(), [])
