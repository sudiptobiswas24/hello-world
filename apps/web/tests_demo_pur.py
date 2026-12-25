"""
The demo plant's purchasing, wave 2 part 1 (apps/web/demo_pur.py): raffia granule agreed within half a per cent, one
lorry bringing two orders with its net split by challan, the first billed at what came, and Granule House's scorecard
read by value with the records behind it. Numbers worked in calc_w2-pur/scenarios.py ("demo_pur").
"""

from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.imports.tests import OnTheDay

from .tests_load_demo import load

D = Decimal


class DemoPurchasingTests(OnTheDay, TestCase):
    def test_one_lorry_two_orders_within_half_a_per_cent_and_the_scorecard_behind_it(self):
        from apps.core.models import Party
        from apps.purchasing.models import Bill, GoodsReceipt, vendor_performance_records

        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())
        receipts = list(GoodsReceipt.objects.filter(weighing__visit__carried__endswith="two orders").order_by("pk"))
        self.assertEqual([(r.documented_weight_kg, r.weighed_net_kg, r.lines.get().quantity_received, r.posted)
                          for r in receipts],
                         [(D("6000.000"), D("6018.000"), D("6018.0000"), True),
                          (D("4000.000"), D("4012.000"), D("4012.0000"), True)])
        self.assertEqual([r.lines.get().order_line.most_receivable() for r in receipts], [D("6030.0000"), D("4020.0000")])
        bill = Bill.objects.get(reference__endswith="RAF-6018")
        self.assertEqual((bill.posted, bill.subtotal()), (True, D("674016.00")))

        granule = Party.objects.get(code="V-GRAN")
        card = vendor_performance_records(granule)
        self.assertEqual((card["failed_certificates"], card["weight_claims"], card["value_claimed"]),
                         (1, 1, D("8680.00")))
        self.assertEqual([r["lot"] for r in card["records"]["certificates"]], ["PP-2610-B"])

        # The buyer reads it over the API as the demo's purchase manager.
        manager = get_user_model().objects.filter(groups__name="Purchase Manager").order_by("pk").first()
        api = APIClient()
        api.force_authenticate(manager)
        read = api.get("/api/purchasing/purchasing-reports/vendor-performance-records/", {"vendor": granule.pk})
        self.assertEqual(read.status_code, 200, read.content)
        self.assertEqual(read.json()["failed_certificates"], 1)
