"""
Consignment stock.

The vendor's goods standing on the company's floor. On the premises,
not on the books — booking them would put the vendor's inventory on the
company's balance sheet and accrue a bill nobody owes yet.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum

from apps.accounting.models import Account, AccountType, JournalLine
from apps.core.models import Company, Party, PartyRole, PartyRoleAssignment
from apps.inventory.models import Warehouse
from apps.sales.models import Delivery, DeliveryLine, SalesOrder, SalesOrderLine

from .models import (
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    VendorPrice,
    consignment_on_hand,
    draw_consignment,
)
from .tests_lifecycle import PurchasingLifecycleTestCase


class ConsignmentTestCase(PurchasingLifecycleTestCase):
    def setUp(self):
        super().setUp()
        self.store = Warehouse.objects.create(
            code="CON", name="Vendor stock", consignment_vendor=self.vendor
        )
        company = Company.get()
        company.default_purchase_expense_account = self.expense
        company.save()
        VendorPrice.objects.create(
            vendor=self.vendor, item=self.item, currency=self.usd, unit_price=Decimal("4")
        )

    def deliver(self, quantity="100"):
        order = PurchaseOrder.objects.create(
            vendor=self.vendor, order_date=datetime.date(2026, 1, 1)
        )
        line = PurchaseOrderLine.objects.create(
            order=order, item=self.item, uom=self.uom,
            quantity=Decimal(quantity), unit_price=Decimal("4"),
        )
        order.confirm()
        receipt = GoodsReceipt.objects.create(
            purchase_order=order, receipt_date=datetime.date(2026, 1, 5)
        )
        GoodsReceiptLine.objects.create(
            receipt=receipt, order_line=line, warehouse=self.store,
            quantity_received=Decimal(quantity),
        )
        receipt.post()
        return order, receipt

    def balance(self, account):
        rows = JournalLine.objects.filter(account=account, entry__posted=True).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))


class ConsignmentDeliveryTests(ConsignmentTestCase):
    def test_delivered_stock_is_present_but_not_owned(self):
        self.deliver("100")

        self.assertEqual(self.item.on_hand_at(self.store), Decimal("100"))
        self.assertEqual(self.balance(self.inventory), Decimal("0"))
        self.assertEqual(self.balance(self.grni), Decimal("0"))

    def test_it_is_not_available_to_ship(self):
        self.deliver("100")
        self.assertEqual(self.item.available_at(self.store), 0)

    def test_it_carries_no_value(self):
        self.deliver("100")
        self.assertEqual(self.item.stock_value_at(self.store), Decimal("0.00"))

    def test_the_report_shows_what_is_being_held(self):
        self.deliver("100")
        rows = consignment_on_hand()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["vendor"], self.vendor)
        self.assertEqual(rows[0]["quantity"], Decimal("100"))

    def test_it_can_be_sent_back_without_a_ledger_entry(self):
        order, receipt = self.deliver("100")

        receipt.create_return()

        self.assertEqual(self.item.on_hand_at(self.store), Decimal("0"))
        self.assertEqual(self.balance(self.inventory), Decimal("0"))

    def test_what_was_drawn_cannot_also_be_sent_back(self):
        # Thirty of the hundred became the company's; the vendor can have
        # the seventy back, not the hundred.
        order, receipt = self.deliver("100")
        draw_consignment(
            self.item, self.store, self.warehouse, Decimal("30"),
            self.payable, on_date=datetime.date(2026, 2, 1),
        )
        with self.assertRaisesMessage(ValidationError, "cannot send back 100"):
            receipt.create_return()
        self.assertEqual(self.item.on_hand_at(self.store), Decimal("70"))


class ShippingConsignmentTests(ConsignmentTestCase):
    def test_nothing_ships_straight_off_consignment(self):
        self.deliver("100")
        customer = Party.objects.create(
            code="C-1", name="Acme", default_currency=self.usd
        )
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        revenue = Account.objects.create(
            code="4000", name="Revenue", account_type=AccountType.INCOME
        )
        sale = SalesOrder.objects.create(
            customer=customer, order_date=datetime.date(2026, 1, 6), currency=self.usd
        )
        sale_line = SalesOrderLine.objects.create(
            order=sale, item=self.item, uom=self.uom, quantity=Decimal("10"),
            unit_price=Decimal("9"), revenue_account=revenue,
        )
        sale.confirm()
        delivery = Delivery.objects.create(
            sales_order=sale, delivery_date=datetime.date(2026, 1, 7)
        )
        DeliveryLine.objects.create(
            delivery=delivery, order_line=sale_line,
            warehouse=self.store, quantity_shipped=Decimal("10"),
        )

        with self.assertRaisesMessage(ValidationError, "draw it into your own"):
            delivery.post()


class WhatComesOnConsignmentIsBilledOnceTests(ConsignmentTestCase):
    """
    O612: another vendor's goods received into this vendor's consignment store went in at no value as this vendor's,
    and their order then billed 400 that was never accrued. And the consignment vendor's own delivery could be billed
    on its order, for goods the company did not own, then billed again when drawn.
    """

    def test_another_vendors_goods_are_refused_from_a_consignment_store(self):
        other = Party.objects.create(code="V-OTHER", name="Other Supplies", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.VENDOR)
        order = PurchaseOrder.objects.create(vendor=other, order_date=datetime.date(2026, 1, 1))
        line = PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom,
                                                quantity=Decimal("100"), unit_price=Decimal("4"))
        order.confirm()
        receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=datetime.date(2026, 1, 5))
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.store,
                                        quantity_received=Decimal("100"))
        with self.assertRaisesMessage(ValidationError, "'s stock on consignment. What "):
            receipt.post()
        self.assertEqual(self.item.on_hand_at(self.store), Decimal("0"))

    def test_the_consignment_delivery_is_not_billed_on_its_order(self):
        order, _receipt = self.deliver("100")
        with self.assertRaisesMessage(ValidationError, "is on consignment"):
            order.create_bill(self.payable, bill_date=datetime.date(2026, 1, 10))
        line = order.lines.get()
        self.assertEqual((line.quantity_on_consignment(), line.bill_limit(), line.ordered_limit()),
                         (Decimal("100"), Decimal("0"), Decimal("100")))

    def test_a_bill_typed_against_it_is_refused_naming_the_consignment(self):
        from .models import Bill, BillLine

        order, _receipt = self.deliver("100")
        bill = Bill.objects.create(vendor=self.vendor, bill_date=datetime.date(2026, 1, 10),
                                   payable_account=self.payable, purchase_order=order)
        with self.assertRaisesMessage(ValidationError, "the 100 that came on consignment"):
            BillLine.objects.create(bill=bill, order_line=order.lines.get(), item=self.item, quantity=Decimal("30"),
                                    unit_price=Decimal("4"))
            bill.post()

    def test_drawing_still_bills_once(self):
        order, _receipt = self.deliver("100")
        _drawn, bill = draw_consignment(self.item, self.store, self.warehouse, Decimal("30"), self.payable,
                                        on_date=datetime.date(2026, 2, 1))
        self.assertEqual(bill.total(), Decimal("120"))
        self.assertEqual(self.balance(self.payable), Decimal("-120"))
        with self.assertRaisesMessage(ValidationError, "is on consignment"):
            order.create_bill(self.payable, bill_date=datetime.date(2026, 2, 2))


class DrawTests(ConsignmentTestCase):
    def test_drawing_takes_ownership_and_raises_the_bill(self):
        """Both facts land together, or the stock appears without a
        liability or the liability without the stock."""
        self.deliver("100")

        order, bill = draw_consignment(
            self.item, self.store, self.warehouse, Decimal("30"),
            self.payable, on_date=datetime.date(2026, 2, 1),
        )

        self.assertEqual(self.item.on_hand_at(self.store), Decimal("70"))
        self.assertEqual(self.item.available_at(self.warehouse), Decimal("30"))
        self.assertEqual(bill.total(), Decimal("120"))
        self.assertEqual(self.balance(self.payable), Decimal("-120"))

    def test_the_drawn_stock_is_valued(self):
        self.deliver("100")
        draw_consignment(
            self.item, self.store, self.warehouse, Decimal("30"),
            self.payable, on_date=datetime.date(2026, 2, 1),
        )
        self.assertEqual(self.item.stock_value_at(self.warehouse), Decimal("120.00"))
        self.assertEqual(self.balance(self.inventory), Decimal("120"))

    def test_the_accrual_clears(self):
        self.deliver("100")
        draw_consignment(
            self.item, self.store, self.warehouse, Decimal("30"),
            self.payable, on_date=datetime.date(2026, 2, 1),
        )
        self.assertEqual(self.balance(self.grni), Decimal("0"))

    def test_it_takes_the_agreed_price(self):
        self.deliver("100")
        order, bill = draw_consignment(
            self.item, self.store, self.warehouse, Decimal("10"),
            self.payable, on_date=datetime.date(2026, 2, 1),
        )
        self.assertEqual(order.lines.get().unit_price, Decimal("4"))

    def test_an_explicit_price_wins(self):
        self.deliver("100")
        order, bill = draw_consignment(
            self.item, self.store, self.warehouse, Decimal("10"),
            self.payable, unit_price=Decimal("6"), on_date=datetime.date(2026, 2, 1),
        )
        self.assertEqual(bill.total(), Decimal("60"))

    def test_drawing_more_than_is_there_is_refused(self):
        self.deliver("100")
        with self.assertRaisesMessage(ValidationError, "on consignment at"):
            draw_consignment(
                self.item, self.store, self.warehouse, Decimal("150"), self.payable
            )

    def test_an_ordinary_warehouse_holds_no_consignment(self):
        with self.assertRaisesMessage(ValidationError, "does not hold consignment stock"):
            draw_consignment(
                self.item, self.warehouse, self.store, Decimal("1"), self.payable
            )

    def test_drawing_into_consignment_owns_nothing(self):
        second = Warehouse.objects.create(
            code="CON2", name="Other", consignment_vendor=self.vendor
        )
        self.deliver("100")
        with self.assertRaisesMessage(ValidationError, "owns nothing"):
            draw_consignment(self.item, self.store, second, Decimal("1"), self.payable)

    def test_no_agreed_price_is_refused_rather_than_guessed(self):
        VendorPrice.objects.all().delete()
        self.deliver("100")
        with self.assertRaisesMessage(ValidationError, "a price nobody has stated"):
            draw_consignment(
                self.item, self.store, self.warehouse, Decimal("10"), self.payable
            )

    def test_drawn_stock_can_then_be_shipped(self):
        self.deliver("100")
        draw_consignment(
            self.item, self.store, self.warehouse, Decimal("30"),
            self.payable, on_date=datetime.date(2026, 2, 1),
        )
        self.assertEqual(self.item.available_at(self.warehouse), Decimal("30"))


class PutBackOnConsignmentTests(ConsignmentTestCase):
    """
    O828: draw_consignment's reverse. 1,000 kg stand in the vendor's bay; 500 drawn in error at 80.00 raise an
    order and a bill of 40,000.00. 200 go back: a receipt return takes them off our shelf at what removing them costs
    (80.00 a kg, 16,000.00), its debit note takes 16,000.00 off the bill, and the bay holds them again off the books
    (700). The other 300 later: 24,000.00 more; nothing is owed and nothing of the draw is ours. Refusals first:
    an order that drew from no bay, a bay no longer the vendor's, more than is still held. Over the API as AP.
    """

    def drawn(self):
        self.deliver("1000")
        order, bill = draw_consignment(self.item, self.store, self.warehouse, Decimal("500"), self.payable,
                                       unit_price=Decimal("80.00"), on_date=datetime.date(2026, 2, 2))
        self.assertEqual((bill.total(), self.balance(self.payable)), (Decimal("40000.00"), Decimal("-40000.00")))
        return order

    def test_what_is_put_back_stands_in_the_bay_again_and_the_bill_is_debited(self):
        from .models import put_back_on_consignment

        order = self.drawn()
        # An order that drew from no bay (received nothing: deliver() would put 10 more in the vendor's bay).
        ordinary = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 2, 2))
        with self.assertRaisesMessage(ValidationError, "did not draw goods from a vendor's consignment bay"):
            put_back_on_consignment(ordinary, Decimal("1"))
        with self.assertRaisesMessage(ValidationError, "Only 500 of WDG-1 - Widget drawn on"):
            put_back_on_consignment(order, Decimal("501"))
        returned = put_back_on_consignment(order, Decimal("200"), on_date=datetime.date(2026, 2, 3))
        self.assertEqual([note.total() for note in returned.debit_notes_created], [Decimal("16000.00")])
        self.assertEqual((self.item.on_hand_at(self.warehouse), self.item.on_hand_at(self.store)),
                         (Decimal("300"), Decimal("700")))
        self.assertEqual((self.balance(self.inventory), self.balance(self.payable)),
                         (Decimal("24000.00"), Decimal("-24000.00")))
        self.assertEqual(sum((row["quantity"] for row in consignment_on_hand(vendor=self.vendor)), Decimal("0")),
                         Decimal("700"))
        returned = put_back_on_consignment(order, on_date=datetime.date(2026, 2, 4))
        self.assertEqual([note.total() for note in returned.debit_notes_created], [Decimal("24000.00")])
        self.assertEqual((self.item.on_hand_at(self.warehouse), self.item.on_hand_at(self.store)),
                         (Decimal("0"), Decimal("1000")))
        self.assertEqual((self.balance(self.inventory), self.balance(self.payable)), (Decimal("0"), Decimal("0")))
        with self.assertRaisesMessage(ValidationError, "Only 0 of WDG-1 - Widget drawn on"):
            put_back_on_consignment(order, Decimal("1"))

    def test_a_bay_no_longer_the_vendors_takes_nothing_back(self):
        from .models import put_back_on_consignment

        order = self.drawn()
        other = Party.objects.create(code="V-OTHER", name="Other consignor")
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.VENDOR)
        # The bay cannot change hands once stock has moved through it (Warehouse.save), which is what the put-back
        # relies on; planted past that rule, the put-back refuses rather than give the vendor's goods to another.
        self.store.consignment_vendor = other
        with self.assertRaisesMessage(ValidationError, "whose it holds cannot change"):
            self.store.save()
        Warehouse.objects.filter(pk=self.store.pk).update(consignment_vendor=other)
        with self.assertRaisesMessage(ValidationError, "no longer holds"):
            put_back_on_consignment(PurchaseOrder.objects.get(pk=order.pk), Decimal("100"))
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("500"))

    def test_over_the_api_ap_puts_back_and_a_clerk_may_not(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        order = self.drawn()

        def client(name, role):
            user = User.objects.create_user(name)
            user.groups.add(Group.objects.get(name=role))
            api = APIClient()
            api.force_authenticate(User.objects.get(pk=user.pk))
            return api

        url = "/api/purchasing/purchasing-reports/put-back-on-consignment/"
        clerk = client("pc", "Purchasing Clerk")
        self.assertEqual(clerk.post(url, {"order": order.pk, "quantity": "200"}, format="json").status_code, 403)
        ap = client("apm", "AP Manager")
        refused = ap.post(url, {"order": order.pk, "quantity": "501"}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        made = ap.post(url, {"order": order.pk, "quantity": "200", "on_date": "2026-02-03"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual([note["total"] for note in made.json()["debit_notes"]], ["16000.00"])
        self.assertEqual(self.item.on_hand_at(self.store), Decimal("700"))
