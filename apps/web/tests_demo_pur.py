"""
The demo plant's purchasing, wave 2 part 1 (apps/web/demo_pur.py): raffia granule agreed within half a per cent, one
lorry bringing two orders with its net split by challan, the first billed at what came, and Granule House's scorecard
read by value with the records behind it. Numbers worked in calc_w2-pur/scenarios.py ("demo_pur").
"""

from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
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

    def test_the_raffia_orders_name_their_buyer_and_the_night_counts_what_ravi_already_asked_for(self):
        """
        Part 2: the buyer on the demo's raffia orders, and the reorder rule's asker. The masterbatch rule keeps UV-MB
        between 150 and 400 kg at the plant; the demo's own requisition already asks for 200 kg of it, so the night,
        run twice, drafts nothing: what is asked for counts, as what is on order does.
        """
        from apps.inventory.models import Warehouse
        from apps.purchasing.models import PurchaseOrder, PurchaseRequisition, ReorderRule

        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())
        ravi = get_user_model().objects.get(username="ravi").employee.party
        raffia = PurchaseOrder.objects.filter(lines__item__sku="PP-RAFFIA", vendor__code="V-GRAN",
                                              lines__quantity__in=[D("6000"), D("4000")])
        self.assertEqual((raffia.count(), {order.buyer for order in raffia}), (2, {ravi}))

        rule = ReorderRule.objects.get()
        on_hand = rule.item.on_hand_at(Warehouse.objects.get(code="PLANT"))
        self.assertEqual((rule.item.sku, rule.requested_by, rule.minimum, rule.target),
                         ("UV-MB", ravi, D("150.0000"), D("400.0000")))
        self.assertEqual((rule.on_order(), rule.requisitioned(), rule.committed()), (0, D("200.0000"), 0))
        self.assertEqual(rule.projected(), D(on_hand) + D("200"))
        self.assertGreater(rule.projected(), rule.minimum)

        before, out = PurchaseRequisition.objects.count(), StringIO()
        call_command("reorder_nightly", stdout=out)
        call_command("reorder_nightly", stdout=out)
        self.assertEqual(PurchaseRequisition.objects.count(), before)
        self.assertEqual(out.getvalue().count("Nothing has fallen to its reorder point, net of what is on order or "
                                              "asked for."), 2, out.getvalue())
