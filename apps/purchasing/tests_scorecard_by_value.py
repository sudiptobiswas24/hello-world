"""
O725: the vendor scorecard weighted by value, never by the unit typed, and counting what quality found: inspections
rejected, certificates of analysis outside specification, weight claims. Each figure with the records behind it.
Numbers worked in /home/user/work/calc_w2-pur/scenarios.py (S1, S2, S4, S5).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from apps.core.models import UnitOfMeasure
from apps.inventory.models import ItemUnit
from apps.inventory.tracking import Lot

from .models import (
    GoodsReceipt, GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine, ReceiptInspection, vendor_performance,
    vendor_performance_records,
)
from .tests_receiving_tolerance import ToleranceCase
from .tests_weight_claims import DAY

D = Decimal


class ScorecardCase(ToleranceCase):
    def setUp(self):
        super().setUp()
        self.half.delete()  # received to the quantity exactly: the scorecard is what is read here
        self.tonne = UnitOfMeasure.objects.create(code="MT", name="Tonne", category="weight")
        ItemUnit.objects.create(item=self.polymer, uom=self.tonne, factor=D("1000"))

    def line(self, quantity, price, uom=None, discount="0", expected=DAY + datetime.timedelta(days=10)):
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=DAY)
        line = PurchaseOrderLine.objects.create(order=order, item=self.polymer, uom=uom or self.kg,
                                                quantity=D(quantity), unit_price=D(price),
                                                discount_percent=D(discount), expected_date=expected)
        order.confirm()
        return line

    def came(self, line, quantity, days):
        receipt = GoodsReceipt.objects.create(purchase_order=line.order, receipt_date=DAY + datetime.timedelta(days=days))
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.warehouse,
                                        quantity_received=D(quantity))
        receipt.post()
        return receipt

    def tonnes_and_kilos(self, discount="0"):
        a = self.line("16", "95000", uom=self.tonne)
        b = self.line("16000", "95", discount=discount)
        self.came(a, "16", 10)  # on the day it was expected
        self.came(b, "8000", 20)  # half of it, ten days late
        return a, b


class ScorecardByValueTests(ScorecardCase, TestCase):
    def test_tonnes_and_kilos_weigh_alike(self):  # S1
        self.tonnes_and_kilos()
        [row] = vendor_performance(vendor=self.vendor)
        self.assertEqual((row["value_ordered"], row["value_received"]), (D("3040000.00"), D("2280000.00")))
        # Added as units, 16 beside 16,000: in full 50.05%, on time 0.20%.
        self.assertEqual((row["fill_rate"], row["on_time_rate"], row["average_days_late"]),
                         (D("75.00"), D("66.67"), D("10.00")))
        self.assertEqual((row["order_lines"], row["open_lines"]), (2, 1))

    def test_a_draft_is_not_yet_placed_with_the_vendor(self):  # S6
        self.tonnes_and_kilos()
        draft = PurchaseOrder.objects.create(vendor=self.vendor, order_date=DAY)
        PurchaseOrderLine.objects.create(order=draft, item=self.polymer, uom=self.kg, quantity=D("18000"),
                                         unit_price=D("95"))
        [row] = vendor_performance(vendor=self.vendor)
        # Counted, it read 3 lines, 2 open, 47,50,000.00 ordered and in full 48.00%.
        self.assertEqual((row["order_lines"], row["open_lines"], row["value_ordered"], row["fill_rate"]),
                         (2, 1, D("3040000.00"), D("75.00")))
        records = vendor_performance_records(self.vendor)["records"]
        self.assertNotIn(draft.pk, {line["order_id"] for line in records["lines"]})

    def test_at_the_price_after_its_discount(self):  # S2
        self.tonnes_and_kilos(discount="10")
        [row] = vendor_performance(vendor=self.vendor)
        self.assertEqual((row["value_ordered"], row["value_received"]),
                         (D("1520000.00") + D("1368000.00"), D("1520000.00") + D("684000.00")))

    def test_a_foreign_order_at_its_rate_on_the_day(self):  # S3
        from apps.core.models import Currency, ExchangeRate

        euro = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=euro, rate=D("90"), valid_from=DAY)
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=DAY, currency=euro)
        line = PurchaseOrderLine.objects.create(order=order, item=self.polymer, uom=self.kg, quantity=D("1000"),
                                                unit_price=D("2"), expected_date=DAY + datetime.timedelta(days=10))
        order.confirm()
        self.came(line, "1000", 10)
        [row] = vendor_performance(vendor=self.vendor)
        self.assertEqual((row["value_ordered"], row["value_received"], row["fill_rate"]),
                         (D("180000.00"), D("180000.00"), D("100.00")))

    def test_a_rate_corrected_afterwards_does_not_re_value_a_confirmed_order(self):  # O825
        """
        1,000 kg at EUR 2.00 confirmed when the euro stood at 90 for the day: 1,80,000.00 ordered. The day's rate is
        then corrected to 92. The order kept 90, and the scorecard still reads 1,80,000.00, not 1,84,000.00.
        """
        from apps.core.models import Currency, ExchangeRate

        euro = Currency.objects.create(code="EUR", name="Euro")
        rate = ExchangeRate.objects.create(currency=euro, rate=D("90"), valid_from=DAY)
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=DAY, currency=euro)
        PurchaseOrderLine.objects.create(order=order, item=self.polymer, uom=self.kg, quantity=D("1000"),
                                         unit_price=D("2"), expected_date=DAY + datetime.timedelta(days=10))
        self.assertIsNone(PurchaseOrder.objects.get(pk=order.pk).exchange_rate)
        order.confirm()
        self.assertEqual(PurchaseOrder.objects.get(pk=order.pk).exchange_rate, D("90"))
        rate.rate = D("92")
        rate.save()
        [row] = vendor_performance(vendor=self.vendor)
        self.assertEqual(row["value_ordered"], D("180000.00"))
        self.assertEqual(PurchaseOrder.objects.get(pk=self.line("10", "95").order_id).exchange_rate, D("1"))

    def test_what_came_back_by_value(self):  # S5
        a, _b = self.tonnes_and_kilos()
        receipt = a.receipt_lines.get().receipt
        receipt.create_return({receipt.lines.get(): D("1")}, debit_bills=False)
        [row] = vendor_performance(vendor=self.vendor)
        self.assertEqual((row["value_returned"], row["return_rate"]), (D("95000.00"), D("4.17")))

    def test_what_quality_found_counts_against_the_vendor(self):  # S4
        _a, b = self.tonnes_and_kilos()
        received = b.receipt_lines.get()
        ReceiptInspection.objects.create(receipt_line=received, quantity=D("500"), accepted=False, inspected_on=DAY,
                                         note="ash over limit")
        ReceiptInspection.objects.create(receipt_line=received, quantity=D("7500"), accepted=True, inspected_on=DAY)
        lot = Lot.objects.create(item=self.polymer, code="RIL-2610")
        GoodsReceiptLine.objects.filter(pk=received.pk).update(lot=lot)
        from apps.quality.certificates import SupplierCertificate

        certificate = SupplierCertificate.objects.create(lot=lot, vendor=self.vendor, supplier_number="COA-9",
                                                         issued_on=DAY, recorded_on=DAY)
        SupplierCertificate.objects.filter(pk=certificate.pk).update(posted=True, result="outside", number="SCOA-1")
        weighed = self.receipt(self.order("10000"), "9940", self.weighing())  # 60 short, 50 allowed
        self.raise_claim(weighed, against="supplier")
        [row] = vendor_performance(vendor=self.vendor)
        self.assertEqual((row["rejected_inspections"], row["value_rejected"]), (1, D("47500.00")))
        self.assertEqual((row["failed_certificates"], row["weight_claims"], row["value_claimed"]),
                         (1, 1, D("5700.00")))
        records = vendor_performance_records(self.vendor)["records"]
        self.assertEqual([(r["number"], r["quantity"], r["value"]) for r in records["inspections"]],
                         [(received.receipt.number, D("500.0000"), D("47500.00"))])
        self.assertEqual([(r["number"], r["lot"]) for r in records["certificates"]], [("SCOA-1", "RIL-2610")])
        self.assertEqual([(r["receipt_number"], r["value"]) for r in records["claims"]],
                         [(weighed.number, D("5700.00"))])
        # Voided, the certificate stands no more; withdrawn, the claim counts no more.
        SupplierCertificate.objects.filter(pk=certificate.pk).update(voided_at=datetime.datetime(2026, 10, 2,
                                                                     tzinfo=datetime.timezone.utc))
        self.assertEqual(vendor_performance(vendor=self.vendor)[0]["failed_certificates"], 0)

    def test_the_records_behind_each_figure_add_up_to_it(self):
        a, b = self.tonnes_and_kilos()
        found = vendor_performance_records(self.vendor)
        records = found["records"]
        self.assertEqual(sum(r["value_ordered"] for r in records["lines"]), found["value_ordered"])
        self.assertEqual(sum(r["value"] for r in records["receipts"] if not r["returned"]), found["value_received"])
        self.assertEqual([(r["number"], r["days_late"], r["value"]) for r in records["receipts"]],
                         [(a.receipt_lines.get().receipt.number, 0, D("1520000.00")),
                          (b.receipt_lines.get().receipt.number, 10, D("760000.00"))])
        self.assertEqual([r["open"] for r in records["lines"]], [False, True])

    def test_over_the_api_as_the_purchase_manager_and_not_as_a_rep(self):
        self.tonnes_and_kilos()
        manager = self.as_("Purchase Manager")
        summary = manager.get("/api/purchasing/purchasing-reports/vendor-performance/").json()
        self.assertEqual([(row["vendor_name"], row["fill_rate"], row["on_time_rate"]) for row in summary],
                         [("Polymer Supplier", "75.00", "66.67")])
        detail = manager.get("/api/purchasing/purchasing-reports/vendor-performance-records/",
                             {"vendor": self.vendor.pk})
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual((detail.json()["value_ordered"], len(detail.json()["records"]["receipts"])),
                         ("3040000.00", 2))
        nothing = manager.get("/api/purchasing/purchasing-reports/vendor-performance-records/",
                              {"vendor": self.vendor.pk, "start": "2026-11-01"})
        self.assertEqual(nothing.json()["records"], None)
        rep = self.as_("Sales Rep")
        self.assertEqual(rep.get("/api/purchasing/purchasing-reports/vendor-performance-records/",
                                 {"vendor": self.vendor.pk}).status_code, 403)


class ScorecardReviewTests(ScorecardCase, TestCase):
    """
    Review of w2-pur (findings 5 and 6). Figures in /home/user/work/calc_w2-pur/review_scenarios.py (F5/F6): a receipt
    of 9,940 against 10,000 invoiced is 60 short, 50 allowed: a claim of 60 x 95 = 5,700.00; a bill at 97 against 95
    on 9,940 is 19,880.00 over the price.
    """

    def test_a_claim_against_the_transporter_is_not_the_vendors_failure(self):
        from apps.core.models import PartyRole, PartyRoleAssignment

        PartyRoleAssignment.objects.get_or_create(party=self.transporter, role=PartyRole.VENDOR)
        lorry = self.receipt(self.order("10000"), "9940", self.weighing())
        claim = self.raise_claim(lorry, against="transporter", transporter=self.transporter.pk)
        self.assertEqual(claim["value"], "5700.00")
        [row] = [row for row in vendor_performance() if row["vendor"] == self.vendor]
        self.assertEqual((row["weight_claims"], row["value_claimed"]), (0, D("0.00")))
        self.assertEqual(vendor_performance_records(self.vendor)["records"]["claims"], [])
        # Against the supplier, the same shortage is the vendor's.
        short = self.receipt(self.order("10000"), "9940", self.weighing())
        self.raise_claim(short, against="supplier")
        [row] = [row for row in vendor_performance() if row["vendor"] == self.vendor]
        self.assertEqual((row["weight_claims"], row["value_claimed"]), (1, D("5700.00")))

    def test_the_records_name_bills_and_claims_only_to_whoever_reads_them(self):
        from apps.accounting.models import Account, AccountType
        from apps.core.models import Company

        line = self.order("10000")
        receipt = self.receipt(line, "9940", self.weighing())
        self.raise_claim(receipt, against="supplier")
        ppv = Account.objects.create(code="5101", name="Price variance", account_type=AccountType.EXPENSE)
        Company.objects.update(purchase_price_tolerance_percent=D("5"), purchase_price_variance_account=ppv)
        self.bill(line, "9940", price="97")
        url = "/api/purchasing/purchasing-reports/vendor-performance-records/"
        for role in ("Warehouse Staff", "Production Planner"):
            who = self.as_(role)
            self.assertEqual(who.get("/api/purchasing/bills/").status_code, 403)
            self.assertEqual(who.get("/api/purchasing/weight-claims/").status_code, 403)
            found = who.get(url, {"vendor": self.vendor.pk})
            self.assertEqual(found.status_code, 200, found.content)
            records = found.json()["records"]
            self.assertEqual((records["prices"], records["claims"]), (None, None), role)
            self.assertEqual(len(records["receipts"]), 1)
        manager = self.as_("Purchase Manager")
        records = manager.get(url, {"vendor": self.vendor.pk}).json()["records"]
        self.assertEqual([(r["number"], r["billed"], r["variance"]) for r in records["prices"]],
                         [("BILL-2026-00001", "97.00", "19880.00")])
        self.assertEqual([(r["value"], r["status"]) for r in records["claims"]], [("5700.00", "Open")])
