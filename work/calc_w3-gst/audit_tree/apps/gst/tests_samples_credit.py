"""
O848: input tax on goods given away as free samples is blocked (CGST Act s.17(5)(h)) and the credit review takes it
back in GSTR-3B 4(B)(1), giving back the share of goods that came back. Figures from
/home/user/work/calc_w3-gst/part3_o848.py, on the sales sample fixture: the widget, 500 on hand at 4.00.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.gst import GstReturnFiled, GstSettings
from apps.accounting.models import (Account, AccountType, FiscalPosition, FiscalPositionTaxMapping, JournalLine,
                                    PartyTaxProfile, Tax)
from apps.inventory.models import Item, MovementType, StockMovement
from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.purchasing.models import Bill, BillLine, GoodsReceipt
from apps.purchasing.tests_drop_ship import DropShipTestCase
from apps.sales.models import Delivery, DeliveryLine, SalesOrder, SalesOrderLine
from apps.sales.samples import SampleKind
from apps.sales.tests_samples import SHIPPED, SampleTestCase
from apps.sales.tests_tenders import person

from .models import GstLedgers
from .returns import gstr3b, month
from .tests import gstin
from .reversals import CreditReversal, free_sample_due, review

D = Decimal
ZERO = D("0")
TENTH = datetime.date(2026, 3, 10)
BACK = datetime.date(2026, 3, 20)
REVIEWED = datetime.date(2026, 3, 25)


def on(day):
    return mock.patch("django.utils.timezone.localdate", return_value=day)


class FreeSampleCreditTestCase(SampleTestCase):
    """The sales sample fixture with GST: the widget bears CGST 9% and SGST 9%, and the credit ledger is set up."""

    def setUp(self):
        super().setUp()

        def account(code, kind):
            return Account.objects.create(code=code, name=code, account_type=kind)

        def tax(code, rate, head, out, into):
            return Tax.objects.create(code=code, name=code, rate=D(rate), gst_head=head,
                                      collected_account=account(out, AccountType.LIABILITY),
                                      paid_account=account(into, AccountType.ASSET))

        self.cgst = tax("CGST9", "9", "cgst", "2201", "1311")
        self.sgst = tax("SGST9", "9", "sgst", "2202", "1312")
        self.igst = tax("IGST18", "18", "igst", "2203", "1313")
        self.item.sales_taxes.set([self.cgst, self.sgst])
        inter = FiscalPosition.objects.create(code="INTER", name="Inter-state")
        FiscalPositionTaxMapping.objects.create(fiscal_position=inter, source_tax=self.cgst, target_tax=self.igst)
        FiscalPositionTaxMapping.objects.create(fiscal_position=inter, source_tax=self.sgst, target_tax=None)
        GstSettings.objects.create(gstin=gstin("27AABCD1234E1Z"), interstate_position=inter)
        PartyTaxProfile.objects.create(party=self.customer, gstin=gstin("27AABCA1234F1Z"), gst_registration="regular")
        self.ledgers = GstLedgers.objects.create(
            input_igst=self.igst.paid_account, input_cgst=self.cgst.paid_account, input_sgst=self.sgst.paid_account,
            output_igst=self.igst.collected_account, output_cgst=self.cgst.collected_account,
            output_sgst=self.sgst.collected_account, cash_ledger=account("1395", AccountType.ASSET),
            credit_on_hold=account("1396", AccountType.ASSET), blocked_credit=account("5810", AccountType.EXPENSE),
            lapsed_credit=account("5811", AccountType.EXPENSE), interest=account("5820", AccountType.EXPENSE),
            late_fee=account("5821", AccountType.EXPENSE))

    def balance(self, account):
        lines = JournalLine.objects.filter(account=account, entry__posted=True)
        return sum((line.debit - line.credit for line in lines), ZERO)

    def shipped_free(self, quantity="200"):
        return self.ship(self.sample_order(SampleKind.FREE, quantity=quantity), quantity)

    def take_back(self, delivery, quantity, day=BACK):
        with on(day):
            return delivery.create_return(quantities={delivery.lines.get(): D(quantity)})

    def bought(self, taxes, state="29", day=datetime.date(2026, 3, 1), quantity="200", price="4.00"):
        """A posted purchase bill for the widget from a vendor in `state` (27 is the plant's own), with `taxes`."""
        number = Bill.objects.count() + 1
        if not hasattr(self, "ap"):
            self.ap = Account.objects.create(code="2991", name="Payables", account_type=AccountType.LIABILITY)
            self.purchases = Account.objects.create(code="5991", name="Purchases", account_type=AccountType.EXPENSE)
        vendor = Party.objects.create(code=f"V-{number}", name=f"Vendor {number}")
        PartyRoleAssignment.objects.create(party=vendor, role=PartyRole.VENDOR)
        PartyTaxProfile.objects.create(party=vendor, gstin=gstin(f"{state}AABCV{1233 + number}F1Z"),
                                       gst_registration="regular")
        bill = Bill.objects.create(vendor=vendor, bill_date=day, payable_account=self.ap, reference=f"INV/{number}")
        line = BillLine.objects.create(bill=bill, item=self.item, quantity=D(quantity), unit_price=D(price),
                                       expense_account=self.purchases)
        line.taxes.set(taxes)
        bill.post()
        return Bill.objects.get(pk=bill.pk)


class NothingIsBlockedTests(FreeSampleCreditTestCase):
    """What 17(5)(h) does not reach: a billed sample, an order that is no sample, a draft, an untaxed item."""

    def test_a_billed_sample_and_an_order_that_is_no_sample_take_nothing_back(self):
        self.ship(self.sample_order(SampleKind.BILLED, price="12", quantity="50"), "50")
        self.ship(self.make_order(quantity="50", price="12"), "50")
        with on(TENTH):
            self.assertEqual(review(), [])

    def test_a_free_sample_not_yet_shipped_takes_nothing_back(self):
        order = self.sample_order(SampleKind.FREE, quantity="200")
        delivery = Delivery.objects.create(sales_order=order, delivery_date=SHIPPED)
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=D("200"))
        with on(TENTH):
            self.assertEqual(review(), [])

    def test_goods_that_bear_no_gst_take_nothing_back(self):
        self.item.sales_taxes.clear()
        self.shipped_free()
        with on(TENTH):
            self.assertEqual(review(), [])

    def test_a_reversal_names_one_document_and_is_never_edited_or_deleted(self):
        delivery = self.shipped_free()
        with on(TENTH):
            (row,) = review()
        with self.assertRaises(ValidationError):
            row.reason = "typed over"
            row.save()
        with self.assertRaises(ValidationError):
            row.delete()
        # On no document at all, the database refuses it (credit_reversal_on_one_document).
        with self.assertRaises(IntegrityError), transaction.atomic():
            CreditReversal.objects.filter(pk=row.pk).update(delivery=None)
        self.assertEqual(CreditReversal.objects.get(pk=row.pk).delivery, delivery)


class FreeSampleTakenBackTests(FreeSampleCreditTestCase):
    def test_a_free_sample_shipped_takes_its_goods_credit_back_in_4b1(self):
        delivery = self.shipped_free()
        with on(TENTH):
            self.assertEqual([(row["delivery"], row["bill"], row["kind"], row["cgst"], row["sgst"])
                              for row in review(dry_run=True)],
                             [(delivery.pk, None, "s17_5h", D("72.00"), D("72.00"))])
            (row,) = review()
            march = gstr3b(*month("2026-03"))
        self.assertEqual((row.delivery, row.bill, row.kind, row.period, row.date, row.igst, row.cgst, row.sgst),
                         (delivery, None, "s17_5h", "2026-03", TENTH, ZERO, D("72.00"), D("72.00")))
        self.assertIn("Given away as a free sample", row.reason)
        self.assertIn("costing 800.00", row.reason)
        worked = row.worked["lines"][str(delivery.lines.get().pk)]
        self.assertEqual((D(worked["cost"]), {head: D(rate) for head, rate in worked["rates"].items()}),
                         (D("800"), {"cgst": D("9"), "sgst": D("9")}))
        self.assertEqual(march["4B1"], {"igst": ZERO, "cgst": D("72.00"), "sgst": D("72.00"), "cess": ZERO})
        # Dr the blocked-credit expense / Cr each input account.
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("144.00"))
        self.assertEqual(self.balance(self.cgst.paid_account), D("-72.00"))
        self.assertEqual(self.balance(self.sgst.paid_account), D("-72.00"))
        # Booked once: a second review finds nothing more.
        with on(TENTH):
            self.assertEqual(review(), [])

    def test_goods_that_come_back_give_their_share_back_to_the_accounts_it_was_taken_from(self):
        delivery = self.shipped_free()
        with on(TENTH):
            review()
        self.take_back(delivery, "40")
        with on(REVIEWED):
            (back,) = review()
            march = gstr3b(*month("2026-03"))
        self.assertEqual((back.delivery, back.kind, back.period, back.cgst, back.sgst),
                         (delivery, "s17_5h_reclaim", "2026-03", D("14.40"), D("14.40")))
        self.assertEqual(back.account, self.ledgers.blocked_credit)
        self.assertEqual(march["4B1"]["cgst"], D("57.60"))
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("115.20"))
        self.assertEqual(self.balance(self.cgst.paid_account), D("-57.60"))
        with on(REVIEWED):
            self.assertEqual(review(), [])

    def test_a_filed_month_is_not_moved_the_give_back_goes_to_the_next_open_one(self):
        delivery = self.shipped_free()
        with on(TENTH):
            review()
        self.take_back(delivery, "40")
        with on(datetime.date(2026, 4, 20)):
            GstReturnFiled.objects.create(return_name="gstr3b", period="2026-03", filed_on=datetime.date(2026, 4, 20))
        with on(datetime.date(2026, 4, 25)):
            (back,) = review()
            april = gstr3b(*month("2026-04"))
        self.assertEqual((back.kind, back.period, back.cgst), ("s17_5h_reclaim", "2026-04", D("14.40")))
        self.assertEqual(april["4B1"]["cgst"], D("-14.40"))

    def test_the_rates_it_was_taken_back_at_are_the_rates_it_is_given_back_at(self):
        delivery = self.shipped_free()
        with on(TENTH):
            review()
        lower = [Tax.objects.create(code=f"{head.upper()}2.5", name=head, rate=D("2.5"), gst_head=head,
                                    collected_account=self.cgst.collected_account,
                                    paid_account=self.cgst.paid_account) for head in ("cgst", "sgst")]
        self.item.sales_taxes.set(lower)
        self.take_back(delivery, "40")
        with on(REVIEWED):
            (back,) = review()
        self.assertEqual((back.cgst, back.sgst), (D("14.40"), D("14.40")))  # 9% of 160.00, not 2.5%

    def test_the_whole_cost_is_taxed_then_rounded_once(self):
        sack = Item.objects.create(sku="SACK-1", name="Sack", uom=self.uom, sale_price=D("20"))
        sack.sales_taxes.set([self.cgst, self.sgst])
        StockMovement.objects.create(item=sack, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=sack.uom, quantity=D("100"), unit_cost=D("12.35"),
                                     occurred_at=timezone.now())
        order = SalesOrder.objects.create(customer=self.customer, order_date=SHIPPED, currency=self.usd,
                                          sample=SampleKind.FREE)
        SalesOrderLine.objects.create(order=order, item=sack, uom=self.uom, quantity=D("7"), unit_price=ZERO,
                                      revenue_account=self.revenue)
        order.confirm()
        self.ship(order, "7")
        with on(TENTH):
            (row,) = review()
        self.assertEqual((row.cgst, row.sgst), (D("7.78"), D("7.78")))  # 9% of 86.45 = 7.7805


class FreeSampleOverTheApiTests(FreeSampleCreditTestCase):
    def test_the_gst_officer_sees_it_due_books_it_and_finds_the_delivery_and_customer_on_it(self):
        call_command("setup_roles", verbosity=0)
        delivery = self.shipped_free()
        officer = APIClient()
        officer.force_authenticate(person("GST Officer", "gita"))
        with on(TENTH):
            due = officer.get("/api/gst/credit-reversals/due/")
            self.assertEqual(due.status_code, 200, due.content)
            self.assertEqual([(row["delivery"], row["number"], row["kind"], row["cgst"]) for row in due.json()],
                             [(delivery.pk, delivery.number, "s17_5h", "72.00")])
            booked = officer.post("/api/gst/credit-reversals/review/", {}, format="json")
        self.assertEqual(booked.status_code, 201, booked.content)
        (made,) = booked.json()
        self.assertEqual((made["delivery"], made["delivery_number"], made["number"], made["party_name"],
                          made["bill"], made["bill_number"], made["kind"], made["sgst"]),
                         (delivery.pk, delivery.number, delivery.number, "Acme", None, "", "s17_5h", "72.00"))
        found = officer.get("/api/gst/credit-reversals/", {"search": delivery.number})
        self.assertEqual(found.status_code, 200, found.content)
        rows = found.json()
        self.assertEqual([row["id"] for row in (rows["results"] if isinstance(rows, dict) else rows)], [made["id"]])

    def test_a_sales_rep_may_not_book_the_review(self):
        call_command("setup_roles", verbosity=0)
        self.shipped_free()
        rep = APIClient()
        rep.force_authenticate(person("Sales Rep", "rita"))
        with on(TENTH):
            self.assertEqual(rep.post("/api/gst/credit-reversals/review/", {}, format="json").status_code, 403)
        self.assertFalse(CreditReversal.objects.exists())


class TakenBackInTheHeadsClaimedTests(FreeSampleCreditTestCase):
    """
    Review of w3-gst (calc_w3-gst/review_fix.py F5): the credit is taken back in the heads the purchase claimed it in.
    The widget, 200 at 4.00 = 800.00, bought from another state with IGST 18%: 144.00 claimed as IGST. Given away as a
    free sample within the state, 4(B)(1) shows IGST 144.00, and the IGST input account gives it up, not CGST and SGST.
    """

    def test_credit_claimed_as_igst_is_taken_back_as_igst(self):
        bill = self.bought([self.igst])
        self.assertEqual(self.balance(self.igst.paid_account), D("144.00"))
        delivery = self.shipped_free()
        with on(TENTH):
            self.assertEqual([(row["delivery"], row["kind"], row["igst"], row["cgst"], row["sgst"])
                              for row in review(dry_run=True)],
                             [(delivery.pk, "s17_5h", D("144.00"), ZERO, ZERO)])
            (row,) = review()
            march = gstr3b(*month("2026-03"))
        self.assertEqual((row.igst, row.cgst, row.sgst, row.input_accounts),
                         (D("144.00"), ZERO, ZERO, {"igst": self.igst.paid_account_id}))
        worked = row.worked["lines"][str(delivery.lines.get().pk)]
        self.assertEqual(({head: D(rate) for head, rate in worked["rates"].items()}, worked["from"]),
                         ({"igst": D("18")}, f"{bill.number}, bought on 01 Mar 2026"))
        self.assertEqual(march["4B1"], {"igst": D("144.00"), "cgst": ZERO, "sgst": ZERO, "cess": ZERO})
        self.assertEqual([self.balance(tax.paid_account) for tax in (self.igst, self.cgst, self.sgst)],
                         [ZERO, ZERO, ZERO])
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("144.00"))
        # Forty come back: their share is given back to the IGST account it was taken from.
        self.take_back(delivery, "40")
        with on(REVIEWED):
            (back,) = review()
        self.assertEqual((back.kind, back.igst, back.cgst, back.sgst), ("s17_5h_reclaim", D("28.80"), ZERO, ZERO))
        self.assertEqual(self.balance(self.igst.paid_account), D("28.80"))

    def test_goods_bought_without_gst_take_nothing_back(self):
        self.bought([])
        self.shipped_free()
        with on(TENTH):
            self.assertEqual(review(dry_run=True), [])

    def test_the_purchase_that_last_brought_them_in_by_the_delivery_s_day_decides(self):
        self.bought([self.igst], day=datetime.date(2026, 3, 1))
        last = self.bought([self.cgst, self.sgst], state="27", day=datetime.date(2026, 3, 2))
        self.bought([self.igst], day=datetime.date(2026, 3, 5))  # after the sample went on 3 March: not read
        delivery = self.shipped_free()
        with on(TENTH):
            (row,) = review()
        self.assertEqual((row.igst, row.cgst, row.sgst), (ZERO, D("72.00"), D("72.00")))
        self.assertEqual(row.worked["lines"][str(delivery.lines.get().pk)]["from"],
                         f"{last.number}, bought on 02 Mar 2026")

    def test_goods_no_bill_brought_in_take_the_item_s_own_taxes(self):
        delivery = self.shipped_free()
        with on(TENTH):
            (row,) = review()
        self.assertEqual((row.igst, row.cgst, row.sgst), (ZERO, D("72.00"), D("72.00")))
        self.assertEqual(row.worked["lines"][str(delivery.lines.get().pk)]["from"],
                         "the item's GST taxes: no purchase bill brought it in")


class DropShippedFreeSampleTests(DropShipTestCase):
    """
    Review of w3-gst, probe A (calc_w3-gst/review_fix.py F1): a free sample the vendor ships straight to the customer.
    Ten widgets at 6.00 = 60.00 booked to cost of sales by the vendor's receipt; the vendor's bill claims CGST 9% and
    SGST 9% on them, 5.40 each, and 17(5)(h) takes it back. Nothing is due until that bill is posted.
    """

    def setUp(self):
        super().setUp()
        from apps.sales.sales_settings import SalesSettings

        def account(code, kind):
            return Account.objects.create(code=code, name=code, account_type=kind)

        def tax(code, rate, head, out, into):
            return Tax.objects.create(code=code, name=code, rate=D(rate), gst_head=head,
                                      collected_account=account(out, AccountType.LIABILITY),
                                      paid_account=account(into, AccountType.ASSET))

        settings = SalesSettings.get()
        settings.samples_account = account("5700", AccountType.EXPENSE)
        settings.save()
        self.cgst = tax("CGST9", "9", "cgst", "2201", "1311")
        self.sgst = tax("SGST9", "9", "sgst", "2202", "1312")
        self.igst = tax("IGST18", "18", "igst", "2203", "1313")
        self.item.sales_taxes.set([self.cgst, self.sgst])
        inter = FiscalPosition.objects.create(code="INTER", name="Inter-state")
        FiscalPositionTaxMapping.objects.create(fiscal_position=inter, source_tax=self.cgst, target_tax=self.igst)
        FiscalPositionTaxMapping.objects.create(fiscal_position=inter, source_tax=self.sgst, target_tax=None)
        GstSettings.objects.create(gstin=gstin("27AABCD1234E1Z"), interstate_position=inter)
        PartyTaxProfile.objects.create(party=self.customer, gstin=gstin("27AABCA1234F1Z"), gst_registration="regular")
        self.ledgers = GstLedgers.objects.create(
            input_igst=self.igst.paid_account, input_cgst=self.cgst.paid_account, input_sgst=self.sgst.paid_account,
            output_igst=self.igst.collected_account, output_cgst=self.cgst.collected_account,
            output_sgst=self.sgst.collected_account, cash_ledger=account("1395", AccountType.ASSET),
            credit_on_hold=account("1396", AccountType.ASSET), blocked_credit=account("5810", AccountType.EXPENSE),
            lapsed_credit=account("5811", AccountType.EXPENSE), interest=account("5820", AccountType.EXPENSE),
            late_fee=account("5821", AccountType.EXPENSE))

    def shipped_free(self, state="27"):
        from apps.purchasing.models import PurchaseOrder

        PartyTaxProfile.objects.create(party=self.vendor, gstin=gstin(f"{state}AABCV1234F1Z"),
                                       gst_registration="regular")
        sale = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 1, 1),
                                         currency=self.usd, sample=SampleKind.FREE)
        SalesOrderLine.objects.create(order=sale, item=self.item, uom=self.uom, quantity=D("10"), unit_price=ZERO,
                                      revenue_account=self.revenue)
        sale.confirm()
        order = PurchaseOrder.create_for_drop_ship(sale, self.vendor, order_date=datetime.date(2026, 1, 2))
        order.confirm()
        receipt = self.receive(order, "10")
        return Delivery.objects.get(sales_order=sale, reverses__isnull=True), order, receipt

    def billed(self, order, taxes):
        bill = order.create_bill(self.payable, bill_date=datetime.date(2026, 1, 15), reference="INV/2601")
        for line in bill.lines.all():
            line.taxes.set(taxes)
        bill.post()
        return Bill.objects.get(pk=bill.pk)

    def test_nothing_is_due_until_the_vendor_bills_it(self):
        delivery, order, _receipt = self.shipped_free()
        self.assertTrue(delivery.is_drop_ship and delivery.posted)
        due, worked = free_sample_due(delivery)
        self.assertEqual((due, worked["lines"][str(delivery.lines.get().pk)]["awaiting"]),
                         ({head: ZERO for head in ("igst", "cgst", "sgst", "cess")}, True))
        with on(datetime.date(2026, 1, 20)):
            self.assertEqual(review(dry_run=True), [])

    def test_a_drop_shipped_free_sample_takes_the_vendor_bill_s_credit_back(self):
        delivery, order, _receipt = self.shipped_free()
        bill = self.billed(order, [self.cgst, self.sgst])
        with on(datetime.date(2026, 1, 20)):
            self.assertEqual([(row["delivery"], row["kind"], row["igst"], row["cgst"], row["sgst"])
                              for row in review(dry_run=True)],
                             [(delivery.pk, "s17_5h", ZERO, D("5.40"), D("5.40"))])
            (row,) = review()
            january = gstr3b(*month("2026-01"))
        worked = row.worked["lines"][str(delivery.lines.get().pk)]
        self.assertEqual((row.period, D(worked["cost"]), {head: D(rate) for head, rate in worked["rates"].items()},
                          worked["from"]),
                         ("2026-01", D("60.00"), {"cgst": D("9"), "sgst": D("9")}, f"{bill.number}, the vendor's bill"))
        self.assertIn("costing 60.00", row.reason)
        self.assertEqual(january["4B1"], {"igst": ZERO, "cgst": D("5.40"), "sgst": D("5.40"), "cess": ZERO})
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("10.80"))
        self.assertEqual((self.balance(self.cgst.paid_account), self.balance(self.sgst.paid_account)), (ZERO, ZERO))
        with on(datetime.date(2026, 1, 20)):
            self.assertEqual(review(), [])

    def test_billed_as_igst_from_another_state_it_is_taken_back_as_igst(self):
        delivery, order, _receipt = self.shipped_free(state="29")
        self.billed(order, [self.igst])
        with on(datetime.date(2026, 1, 20)):
            (row,) = review()
        self.assertEqual((row.delivery, row.igst, row.cgst, row.sgst), (delivery, D("10.80"), ZERO, ZERO))
        self.assertEqual(self.balance(self.igst.paid_account), ZERO)

    def test_goods_the_customer_sends_back_to_the_vendor_give_their_share_back(self):
        delivery, order, receipt = self.shipped_free()
        self.billed(order, [self.cgst, self.sgst])
        with on(datetime.date(2026, 1, 20)):
            review()
        with on(datetime.date(2026, 1, 25)):
            GoodsReceipt.objects.get(pk=receipt.pk).create_return(quantities={receipt.lines.get(): D("4")},
                                                                  debit_bills=False)
        with on(datetime.date(2026, 1, 31)):
            (back,) = review()
        self.assertEqual((back.delivery, back.kind, back.cgst, back.sgst), (delivery, "s17_5h_reclaim", D("2.16"),
                                                                             D("2.16")))
        self.assertEqual(self.balance(self.ledgers.blocked_credit), D("6.48"))

    def test_a_billed_sample_drop_shipped_takes_nothing_back(self):
        PartyTaxProfile.objects.create(party=self.vendor, gstin=gstin("27AABCV1234F1Z"), gst_registration="regular")
        sale = self.sales_order("10", "10")
        sale.sample = SampleKind.BILLED
        sale.save()
        from apps.purchasing.models import PurchaseOrder

        order = PurchaseOrder.create_for_drop_ship(sale, self.vendor, order_date=datetime.date(2026, 1, 2))
        order.confirm()
        self.receive(order, "10")
        self.billed(order, [self.cgst, self.sgst])
        with on(datetime.date(2026, 1, 20)):
            self.assertEqual(review(dry_run=True), [])
