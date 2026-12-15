"""
A truck leaves with the bales its weighbridge net says it carries (the review panel's supply chain seat, g103): a
short load was otherwise found by the customer. Worked by hand: one bale of 1,000 bags weighed 111.4 kg on the floor
(nominally 110.000 kg), and the tolerance 2%, so the truck's net may be 2.228 kg either side of 111.4. Refusals
first.
"""

from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command

from apps.core.models import Company
from apps.inventory.gate import GateVisit

from .bales import load, weight_against_the_load
from .tests_bales import BaleTestCase


class TheTruckWeighsWhatItsBalesWeighTests(BaleTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.weigher = User.objects.create_user("stores_head")
        self.weigher.groups.add(Group.objects.get(name="Stores Manager"))
        company = Company.get()
        company.weighbridge_tolerance_percent = Decimal("2")
        company.save()

    def truck(self, net, *bales, loose=False):
        """A truck out weighed at `net` kilogrammes, carrying `bales` on one delivery (and a loose line, `loose`)."""
        visit = GateVisit.objects.create(vehicle_number="MH12AB1234", driver_name="Ramesh", purpose="outward_delivery")
        weighing = visit.start_weighing("WB-1")
        weighing.record("tare", "typed", "9000", reason="power", by=self.weigher)
        weighing.record("gross", "typed", str(Decimal("9000") + Decimal(net)), reason="power", by=self.weigher)
        delivery = self.delivery("1400" if loose else "1000")
        load(delivery, list(bales))
        if loose:
            from apps.sales.models import DeliveryLine

            order_line = delivery.sales_order.lines.get()
            DeliveryLine.objects.create(delivery=delivery, order_line=order_line, warehouse=self.plant,
                                        quantity_shipped=Decimal("400"))
        delivery.record_weighing(weighing)
        return visit

    def test_a_truck_more_than_the_tolerance_off_its_bales_is_held_naming_both(self):
        heavy = self.truck("120.000", self.bale(gross_kg="111.4"))
        said = weight_against_the_load(heavy)
        self.assertEqual(len(said), 1)
        self.assertIn("weighs 120.000 kg net and its 1 bales 111.400 kg: 8.600 kg more, past the 2.00% allowed",
                      said[0])
        # Asked as the papers are, as it checks out.
        self.assertIn(said[0], heavy.papers_missing())

    def test_short_by_more_than_the_tolerance_is_held_too(self):
        light = self.truck("109.000", self.bale(gross_kg="111.4"))
        self.assertIn("2.400 kg less", weight_against_the_load(light)[0])

    def test_within_the_tolerance_either_side_it_goes(self):
        bale = self.bale(gross_kg="111.4")
        self.assertEqual(weight_against_the_load(self.truck("113.628", bale)), [])

    def test_a_bale_not_weighed_on_the_floor_counts_at_its_bags_nominal_weight(self):
        # 400 bags at 110 g: 44.000 kg, so 0.880 kg either side. A truck at 45.000 is 1.000 kg over.
        self.assertIn("1.000 kg more", weight_against_the_load(self.truck("45.000", self.bale((self.b3, 400))))[0])

    def test_at_its_bags_nominal_weight_it_goes(self):
        self.assertEqual(weight_against_the_load(self.truck("110.000", self.bale())), [])

    def test_not_asked_without_a_tolerance(self):
        company = Company.get()
        company.weighbridge_tolerance_percent = None
        company.save()
        self.assertEqual(weight_against_the_load(self.truck("150.000", self.bale(gross_kg="111.4"))), [])

    def test_not_asked_of_a_truck_with_loose_bags_beside_its_bales(self):
        # 400 bags loose beside the bale: what they weigh nothing here knows, so the truck is not judged on it.
        self.assertEqual(weight_against_the_load(self.truck("150.000", self.bale(gross_kg="111.4"), loose=True)), [])


class GoLiveCheckAsksForThemTests(BaleTestCase):
    def check(self):
        from io import StringIO

        from django.core.management import CommandError, call_command

        out = StringIO()
        try:
            call_command("go_live_check", stdout=out)
        except CommandError:
            pass
        return out.getvalue()

    def test_a_vendor_with_no_pan_and_a_plant_with_no_tolerance_are_named(self):
        from apps.accounting.models import PartyTaxProfile
        from apps.core.models import Party, PartyRole, PartyRoleAssignment

        for code, profile in (("V-NOPAN", None), ("V-PAN", {"pan": "ABCPV1234K"}),
                              ("V-GST", {"gstin": "27AABCD1234E1Z8"})):
            vendor = Party.objects.create(code=code, name=code)
            PartyRoleAssignment.objects.create(party=vendor, role=PartyRole.VENDOR)
            if profile:
                PartyTaxProfile.objects.create(party=vendor, **profile)
        said = self.check()
        self.assertIn("WARN  Vendors with no PAN: 1: V-NOPAN.", said)
        self.assertIn("WARN  Weighbridge tolerance", said)
        company = Company.get()
        company.weighbridge_tolerance_percent = Decimal("2")
        company.save()
        self.assertNotIn("Weighbridge tolerance", self.check())
