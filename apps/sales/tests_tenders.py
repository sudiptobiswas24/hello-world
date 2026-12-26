"""
The tender register (w2-sal, part 2; calc_w2-sal/part2_scenarios.py, TENDER).

EMD 50,000 paid as a deposit (Dr EMD deposits / Cr bank), refunded (the reverse) or forfeited (Dr EMD forfeited /
Cr EMD deposits), each undone by reversal, the latest first. Our bid 20,000 sacks at 9.85: 197,000.00, ranked L1
against 199,400.00 and 201,000.00. Won at L1 or with a reason; lost with one; a won tender makes its draft order
or its rate contract at the rates bid, and the result is undone only once that is deleted.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType

from .models import PriceList, SalesSettings
from .tenders import EmdKind, Tender, TenderBid, TenderLine, TenderStatus
from .tests_base import SalesTestCase, carries_every_customer

MAY = datetime.date(2026, 5, 4)
DUE = datetime.date(2026, 5, 20)
OPENED = datetime.date(2026, 5, 22)


class TenderTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.deposits = Account.objects.create(code="1450", name="EMD deposits", account_type=AccountType.ASSET)
        self.forfeited = Account.objects.create(code="5650", name="EMD forfeited", account_type=AccountType.EXPENSE)
        settings = SalesSettings.get()
        settings.emd_deposit_account, settings.emd_forfeit_account = self.deposits, self.forfeited
        settings.save()

    def tender(self, emd="50000", rate="9.85", quantity="20000"):
        tender = Tender.objects.create(customer=self.customer, reference="BSNL/2026/114", title="HDPE sacks, 50 kg",
                                       due_on=DUE, emd_amount=Decimal(emd))
        TenderLine.objects.create(tender=tender, item=self.item, quantity=Decimal(quantity), rate=Decimal(rate))
        return tender

    def opened(self, our_rank=1):
        tender = self.tender()
        tender.submit(on_date=DUE)
        TenderBid.objects.create(tender=tender, bidder="Rival A", amount=Decimal("199400"),
                                 rank=2 if our_rank == 1 else 1)
        TenderBid.objects.create(tender=tender, bidder="Rival B", amount=Decimal("201000"), rank=3)
        tender.refresh_from_db()
        tender.our_rank = our_rank
        tender.save()
        return tender


class TheBidTests(TenderTestCase):
    def test_a_bid_with_no_rate_is_not_submitted(self):
        tender = self.tender(rate="0")
        with self.assertRaisesMessage(ValidationError, "each with a quantity and a rate"):
            tender.submit(on_date=DUE)

    def test_our_bid_is_its_lines_and_fixed_once_submitted(self):
        tender = self.tender()
        self.assertEqual(tender.our_total(), Decimal("197000.00"))
        tender.submit(on_date=DUE)
        with self.assertRaisesMessage(ValidationError, "what we bid stands"):
            TenderLine.objects.create(tender=tender, item=self.item, quantity=Decimal("1"), rate=Decimal("1"))
        tender.refresh_from_db()
        tender.reference = "Another"
        with self.assertRaisesMessage(ValidationError, "its customer, reference and due day stand"):
            tender.save()

    def test_reopened_only_before_the_bids_are_entered(self):
        tender = self.tender()
        tender.submit(on_date=DUE)
        tender.reopen()
        self.assertEqual(tender.status, TenderStatus.OPEN)
        tender.submit(on_date=DUE)
        TenderBid.objects.create(tender=tender, bidder="Rival A", amount=Decimal("199400"), rank=2)
        with self.assertRaisesMessage(ValidationError, "what we bid stands"):
            tender.reopen()

    def test_ranked_l1_against_two_and_no_two_bidders_share_a_rank(self):
        tender = self.opened()
        self.assertEqual([(row["bidder"], row["amount"], row["rank"]) for row in tender.ranking()],
                         [("Our bid", Decimal("197000.00"), 1), ("Rival A", Decimal("199400"), 2),
                          ("Rival B", Decimal("201000"), 3)])
        with self.assertRaisesMessage(ValidationError, "Our bid stands at L1"):
            TenderBid.objects.create(tender=tender, bidder="Rival C", amount=Decimal("196000"), rank=1)
        tender.our_rank = 2
        with self.assertRaisesMessage(ValidationError, "Another bidder stands at L2"):
            tender.save()

    def test_a_rank_waits_for_the_bids_to_be_opened(self):
        tender = self.tender()
        tender.our_rank = 1
        with self.assertRaisesMessage(ValidationError, "submit it first"):
            tender.save()


class TheResultTests(TenderTestCase):
    def test_won_at_l2_needs_a_reason_and_lost_needs_one(self):
        tender = self.opened(our_rank=2)
        with self.assertRaisesMessage(ValidationError, "We were L2: say why it was won"):
            tender.record_result(True, on_date=OPENED)
        with self.assertRaisesMessage(ValidationError, "Say why it was lost"):
            tender.record_result(False, on_date=OPENED)
        tender.record_result(True, "L1 declined; matched at the L1 rate", on_date=OPENED)
        self.assertEqual((tender.status, tender.result_on), (TenderStatus.WON, OPENED))

    def test_a_result_before_submission_is_refused(self):
        tender = self.opened()
        with self.assertRaisesMessage(ValidationError, "was submitted on 20 May 2026"):
            tender.record_result(True, on_date=MAY)

    def test_won_makes_its_draft_order_at_the_rates_bid_and_undone_once_it_is_deleted(self):
        tender = self.opened()
        tender.record_result(True, on_date=OPENED)
        order = tender.make_order(on_date=OPENED)
        line = order.lines.get()
        self.assertEqual((order.status, order.customer, order.reference, line.quantity, line.unit_price),
                         ("draft", self.customer, "BSNL/2026/114", Decimal("20000.0000"), Decimal("9.85")))
        with self.assertRaisesMessage(ValidationError, "has made"):
            tender.make_rate_contract("RC-BSNL", OPENED, datetime.date(2027, 3, 31))
        with self.assertRaisesMessage(ValidationError, "take it back first"):
            tender.undo_result()
        tender.take_back_what_it_made()
        self.assertFalse(type(order).objects.filter(pk=order.pk).exists())
        tender.undo_result()
        self.assertEqual((tender.status, tender.result_reason), (TenderStatus.SUBMITTED, ""))

    def test_an_order_confirmed_is_not_taken_back(self):
        tender = self.opened()
        tender.record_result(True, on_date=OPENED)
        tender.make_order(on_date=OPENED).confirm()
        with self.assertRaisesMessage(ValidationError, "cancel it on its own page"):
            tender.take_back_what_it_made()

    def test_won_makes_its_rate_contract_over_the_window_agreed(self):
        tender = self.opened()
        tender.record_result(True, on_date=OPENED)
        contract = tender.make_rate_contract("RC-BSNL", datetime.date(2026, 6, 1), datetime.date(2027, 3, 31))
        entry = contract.entries.get()
        self.assertEqual((contract.customer, entry.item, entry.unit_price), (self.customer, self.item, Decimal("9.85")))
        tender.take_back_what_it_made()
        self.assertFalse(PriceList.objects.filter(pk=contract.pk).exists())
        self.assertIsNone(tender.rate_contract)

    def test_a_lost_tender_makes_nothing(self):
        tender = self.opened(our_rank=2)
        tender.record_result(False, "L2 by 2,400.00", on_date=OPENED)
        with self.assertRaisesMessage(ValidationError, "only a won tender makes"):
            tender.make_order()
        with self.assertRaisesMessage(ValidationError, "the ranking it was decided on stands"):
            tender.our_rank = 1
            tender.save()


class ReviewOfWhatAWinMakesTests(TenderTestCase):
    """Review of w2-sal: a rate contract per stocking unit (probe test_C); a won tender's order cancelled frees it
    (test_D). Figures in calc_w2-sal/review_fix.py, C and D."""

    def won(self, quantity, rate, uom=None):
        tender = Tender.objects.create(customer=self.customer, reference="T-2", title="Sacks", due_on=DUE)
        TenderLine.objects.create(tender=tender, item=self.item, uom=uom, quantity=Decimal(quantity),
                                  rate=Decimal(rate))
        tender.submit(on_date=DUE)
        tender.refresh_from_db()
        tender.our_rank = 1
        tender.save()
        tender.record_result(True, on_date=OPENED)
        return tender

    def dozen(self):
        from apps.core.models import UnitOfMeasure

        return UnitOfMeasure.objects.create(code="dozen", name="Dozen", base_unit=self.uom,
                                            conversion_factor=Decimal("12"))

    def test_a_bid_per_dozen_that_is_no_price_an_each_at_two_places_makes_no_contract(self):
        tender = self.won("100", "100", uom=self.dozen())  # 8.3333 an each
        with self.assertRaisesMessage(ValidationError, "was bid at 100.00 a dozen: 8.3333 a"):
            tender.make_rate_contract("RC-T1", datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))
        self.assertFalse(PriceList.objects.exists())

    def test_a_bid_per_dozen_makes_a_contract_per_each_and_an_order_of_12_comes_to_120(self):
        from .models import SalesOrder, SalesOrderLine

        tender = self.won("100", "120", uom=self.dozen())
        self.assertEqual(tender.our_total(), Decimal("12000.00"))
        contract = tender.make_rate_contract("RC-T1", datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))
        self.assertEqual(contract.entries.get().unit_price, Decimal("10.00"))
        order = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 6, 2),
                                          currency=self.usd)
        line = SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("12"),
                                             revenue_account=self.revenue)
        self.assertEqual((line.unit_price, line.net_amount()), (Decimal("10.00"), Decimal("120.00")))

    def test_its_order_cancelled_the_tender_stays_won_and_makes_its_order_again_or_is_undone(self):
        tender = self.won("100", "9")
        order = tender.make_order(on_date=OPENED)
        order.confirm()
        order.refresh_from_db()
        order.cancel()
        self.assertIn(f"{tender.number} is still won", " ".join(order.reopened))
        tender.refresh_from_db()
        self.assertEqual((tender.status, tender.sales_order), (TenderStatus.WON, None))
        again = tender.make_order(on_date=OPENED)
        self.assertNotEqual(again.pk, order.pk)
        self.assertEqual(again.total(), Decimal("900.00"))  # 100 at 9.00
        tender.take_back_what_it_made()
        tender.undo_result()
        self.assertEqual(tender.status, TenderStatus.SUBMITTED)


class TheDepositTests(TenderTestCase):
    def test_paid_then_refunded_and_each_undone_the_latest_first(self):
        tender = self.tender()
        with self.assertRaisesMessage(ValidationError, "has not been paid"):
            tender.refund_emd(self.bank, on_date=MAY)
        tender.pay_emd(self.bank, on_date=MAY)
        self.assertEqual((self.balance(self.deposits), self.balance(self.bank)),
                         (Decimal("50000.00"), Decimal("-50000.00")))
        with self.assertRaisesMessage(ValidationError, "has been paid already"):
            tender.pay_emd(self.bank, on_date=MAY)
        tender.emd_amount = Decimal("40000")
        with self.assertRaisesMessage(ValidationError, "undo the payment first"):
            tender.save()
        tender.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "was paid on 04 May 2026"):
            tender.refund_emd(self.bank, on_date=datetime.date(2026, 5, 1))
        tender.refund_emd(self.bank, on_date=OPENED)
        self.assertEqual((self.balance(self.deposits), self.balance(self.bank)), (Decimal("0.00"), Decimal("0.00")))
        with self.assertRaisesMessage(ValidationError, "was refunded on 22 May 2026"):
            tender.forfeit_emd("Withdrew", on_date=OPENED)
        refund = tender.undo_emd("Bank returned it", on_date=OPENED)
        self.assertEqual((refund.kind, refund.reversed_on), (EmdKind.REFUNDED, OPENED))
        self.assertEqual(self.balance(self.deposits), Decimal("50000.00"))
        paid = tender.undo_emd("Paid to the wrong tender", on_date=OPENED)
        self.assertEqual(paid.kind, EmdKind.PAID)
        self.assertEqual((self.balance(self.deposits), self.balance(self.bank)), (Decimal("0.00"), Decimal("0.00")))
        with self.assertRaisesMessage(ValidationError, "nothing standing to undo"):
            tender.undo_emd("Again", on_date=OPENED)

    def test_forfeited_is_a_loss_booked_from_the_deposit(self):
        tender = self.tender()
        tender.pay_emd(self.bank, on_date=MAY)
        with self.assertRaisesMessage(ValidationError, "Say why the deposit was forfeited"):
            tender.forfeit_emd("", on_date=OPENED)
        tender.forfeit_emd("Did not sign the contract", on_date=OPENED)
        self.assertEqual((self.balance(self.deposits), self.balance(self.forfeited)),
                         (Decimal("0.00"), Decimal("50000.00")))

    def test_a_tender_asking_no_deposit_pays_none_and_undo_is_dated_after_what_it_undoes(self):
        with self.assertRaisesMessage(ValidationError, "asks no deposit"):
            self.tender(emd="0").pay_emd(self.bank, on_date=MAY)
        tender = self.tender()
        tender.pay_emd(self.bank, on_date=MAY)
        with self.assertRaisesMessage(ValidationError, "is not undone on 2026-05-01: it was paid on 2026-05-04"):
            tender.undo_emd("Wrong", on_date=datetime.date(2026, 5, 1))

    def test_a_tender_with_a_deposit_moved_is_not_deleted(self):
        tender = self.tender()
        tender.pay_emd(self.bank, on_date=MAY)
        with self.assertRaisesMessage(ValidationError, "it stays"):
            tender.delete()


def person(role, name):
    user = User.objects.create_user(name)
    user.groups.add(Group.objects.get(name=role))
    return User.objects.get(pk=user.pk)


class TendersOverTheApiTests(TenderTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def test_a_rep_prepares_and_records_and_accounts_move_the_deposit(self):
        rep = APIClient()
        rita = person("Sales Rep", "rita")
        stranger = APIClient()
        stranger.force_authenticate(person("Sales Rep", "sunil"))
        carries_every_customer(rita)
        rep.force_authenticate(rita)
        made = rep.post("/api/sales/tenders/", {"customer": self.customer.pk, "reference": "BSNL/2026/114",
                                                "title": "HDPE sacks", "due_on": "2026-05-20", "emd_amount": "50000"},
                        format="json")
        self.assertEqual(made.status_code, 201, made.content)
        tender = made.json()["id"]
        line = rep.post("/api/sales/tender-lines/", {"tender": tender, "item": self.item.pk, "quantity": "20000",
                                                      "rate": "9.85"}, format="json")
        self.assertEqual(line.status_code, 201, line.content)
        self.assertEqual(rep.get(f"/api/sales/tenders/{tender}/").json()["our_total"], "197000.00")
        # A rep who does not carry the customer does not see its tenders.
        self.assertEqual(stranger.get(f"/api/sales/tenders/{tender}/").status_code, 404)
        self.assertEqual(rep.post(f"/api/sales/tenders/{tender}/pay_emd/", {"bank_account": self.bank.pk},
                                  format="json").status_code, 403)
        accounts = APIClient()
        accounts.force_authenticate(person("AR Manager", "anil"))
        paid = accounts.post(f"/api/sales/tenders/{tender}/pay_emd/", {"bank_account": self.bank.pk,
                                                                        "on_date": "2026-05-04"}, format="json")
        self.assertEqual((paid.status_code, paid.json()["emd_state"]), (200, "paid"), paid.content)
        submitted = rep.post(f"/api/sales/tenders/{tender}/submit/", {"on_date": "2026-05-20"}, format="json")
        self.assertEqual(submitted.json()["status"], "submitted")
        rep.post("/api/sales/tender-bids/", {"tender": tender, "bidder": "Rival A", "amount": "199400", "rank": 2},
                 format="json")
        self.assertEqual(rep.patch(f"/api/sales/tenders/{tender}/", {"our_rank": 1}, format="json").status_code, 200)
        won = rep.post(f"/api/sales/tenders/{tender}/record_result/", {"won": "true", "on_date": "2026-05-22"},
                       format="json")
        self.assertEqual((won.status_code, won.json()["status"]), (200, "won"), won.content)
        # Taking back deletes what was made, so it asks the permission to delete it (review of w2-sal, probe
        # test_E): a rep, who may only read price lists, cannot delete the sales manager's rate contract through it.
        manager = APIClient()
        manager.force_authenticate(person("Sales Manager", "meena"))
        contract = manager.post(f"/api/sales/tenders/{tender}/make_rate_contract/",
                                {"code": "RC-T2", "valid_from": "2026-06-01", "valid_to": "2026-06-30"}, format="json")
        self.assertEqual(contract.status_code, 200, contract.content)
        made = contract.json()["rate_contract"]
        self.assertEqual(rep.delete(f"/api/sales/price-lists/{made}/").status_code, 403)
        refused = rep.post(f"/api/sales/tenders/{tender}/take_back_what_it_made/", {}, format="json")
        self.assertEqual(refused.status_code, 403, refused.content)
        self.assertIn("you may not delete price lists", refused.json()["detail"])
        self.assertTrue(PriceList.objects.filter(pk=made).exists())
        taken = manager.post(f"/api/sales/tenders/{tender}/take_back_what_it_made/", {}, format="json")
        self.assertEqual(taken.status_code, 200, taken.content)
        self.assertFalse(PriceList.objects.filter(pk=made).exists())
        ordered = rep.post(f"/api/sales/tenders/{tender}/make_order/", {}, format="json")
        self.assertEqual(ordered.status_code, 200, ordered.content)
        self.assertTrue(ordered.json()["sales_order"])
        self.assertFalse(PriceList.objects.exists())
