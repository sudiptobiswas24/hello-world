"""
O736, the run analytics: the analysis functions no screen showed, each shown to the people whose data it is, on the
RunTestCase tape recipe (100 kg from 75 virgin, 15 regrind, 8 filler and 2 colour net, 3% lost on each input, 2.474227
kg of regrind coming back). Figures worked in /home/user/work/calc_w2-mfg/c_analysis.py:

- The process engineer reads a batch of the recipe: virgin 77.3196 kg needed against 2,000 on the shelves; regrind
  15.4639 needed against 2.4742 coming back, 12.9897 to find.
- The supervisor reads a run of 100 kg that drew 5 kg of virgin over its recipe (77.3196 should have, 82.3196 took,
  +5) and weighed 2 kg of regrind where 2.4742 was expected (-0.4742).
- The planner reads a customer line of 4,000 kg nobody is making, then 3,000 once a run of 1,000 is raised for it.
- The planner reads the extrusion line's coming week: a released run of 1,000 kg at 180 kg an hour after 90 minutes'
  setup, with no dates on it, is 423 minutes queued beside the window and nothing inside it.
- Maintenance keeps the machines and reads none of it.
"""

import datetime
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .tests_orders import TODAY, RunTestCase


class RunAnalysisInTheBrowserTests(BrowserMixin, RunTestCase, StaticLiveServerTestCase):
    def panel(self, page, title):
        return page.locator("section.related").filter(has=page.get_by_role("heading", name=title, exact=True))

    def cells(self, row):
        return [text.strip() for text in row.locator("td").all_inner_texts()]

    def test_the_engineer_reads_a_batch_of_the_recipe(self):
        page = self.sign_in(self.person("Process Engineer"), f"/app/making/boms/{self.bom.pk}")
        levels = self.panel(page, "Every level of a batch")
        expect(levels.locator("tbody tr").filter(has_text="PP-RAFFIA")).to_contain_text("77.3196 kg")
        expect(levels.locator("tbody tr").filter(has_text="(comes off it)")).to_contain_text("2.4742 kg")
        shelves = self.panel(page, "What a batch must find on the shelves")
        virgin = shelves.locator("tbody tr").filter(has_text="PP-RAFFIA")
        expect(virgin).to_have_count(1)
        self.assertEqual(self.cells(virgin), ["PP-RAFFIA", "PP homopolymer", "77.3196 kg", "2,000", "0"])
        balance = self.panel(page, "Needed against recovered")
        regrind = balance.locator("tbody tr").filter(has_text="REGRIND")
        expect(regrind).to_have_count(1)
        self.assertEqual(self.cells(regrind), ["REGRIND", "Reprocessed waste", "15.4639", "2.4742", "12.9897"])
        self.assertEqual(self.problems, [])

    def test_the_supervisor_reads_the_run_against_its_recipe(self):
        order = self.order("100")
        order.release(TODAY)
        self.issue(order, [
            (component.item, component.quantity_required + (Decimal("5") if component.item == self.virgin else 0))
            for component in order.components.all()
        ]).post()
        self.produce(order, "100", byproducts=[(self.regrind, "2")]).post()

        page = self.sign_in(self.person("Production Supervisor"), f"/app/production/work-orders/{order.pk}")
        drawn = self.panel(page, "Material against the recipe")
        virgin = drawn.locator("tbody tr").filter(has_text="PP-RAFFIA")
        expect(virgin).to_have_count(1)
        self.assertEqual(self.cells(virgin), ["PP-RAFFIA", "PP homopolymer", "77.3196", "82.3196", "+5"])
        filler = drawn.locator("tbody tr").filter(has_text="CACO3")
        self.assertEqual(self.cells(filler)[2:], ["8.2474", "8.2474", "0"])
        waste = self.panel(page, "Waste against the recipe")
        regrind = waste.locator("tbody tr").filter(has_text="REGRIND")
        expect(regrind).to_have_count(1)
        self.assertEqual(self.cells(regrind)[1:], ["2.4742", "2", "-0.4742"])
        self.assertEqual(self.problems, [])

    def a_customer_line(self):
        from apps.core.models import Party, PartyRole, PartyRoleAssignment
        from apps.sales.models import SalesOrder, SalesOrderLine

        customer = Party.objects.create(code="CEM", name="Deccan Cement")
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        sale = SalesOrder.objects.create(customer=customer, order_date=datetime.date(2026, 9, 1), currency=self.usd)
        return SalesOrderLine.objects.create(order=sale, item=self.tape, uom=self.kg, quantity=Decimal("4000"),
                                             unit_price=Decimal("120"))

    def test_the_planner_reads_the_orders_nobody_is_making(self):
        line = self.a_customer_line()
        page = self.sign_in(self.person("Production Planner"), "/app/production/uncovered")
        row = page.locator("tbody tr").filter(has_text="TAPE-1000")
        expect(row).to_have_count(1)
        self.assertEqual(self.cells(row)[1:], ["TAPE-1000", "PP tape, 1000 denier", "4,000", "0", "4,000"])
        run = self.order("1000")
        run.sales_order_line = line
        run.save()
        page.reload()
        expect(page.locator("tbody tr").filter(has_text="TAPE-1000")).to_contain_text("3,000")
        self.assertEqual(self.cells(page.locator("tbody tr").filter(has_text="TAPE-1000"))[3:],
                         ["4,000", "1,000", "3,000"])
        self.assertEqual(self.problems, [])

    def test_maintenance_reads_none_of_the_runs(self):
        self.a_customer_line()
        fitter = self.person("Maintenance")
        # Typed into the address bar: not offered, and refused.
        page = self.sign_in(fitter, "/app/production/uncovered")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.get_by_text("TAPE-1000")).to_have_count(0)
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(fitter)
        self.assertEqual(client.get("/api/manufacturing/work-orders/uncovered/").status_code, 403)

    def test_the_planner_reads_the_lines_coming_week(self):
        from .routing import Routing, RoutingOperation

        self.loom.capacity_per_hour, self.loom.capacity_uom = Decimal("180"), self.kg
        self.loom.save()
        plan = Routing.objects.create(code="R-EXT", name="Extrude")
        RoutingOperation.objects.create(routing=plan, sequence=10, name="Extrude", work_centre=self.loom,
                                        setup_minutes=Decimal("90"), units_per_hour=Decimal("180"), rate_uom=self.kg)
        self.bom.routing = plan
        self.bom.save()
        run = self.order("1000")
        run.release(TODAY)
        page = self.sign_in(self.person("Production Planner"), f"/app/making/work-centres/{self.loom.pk}")
        # The report's row, not the skeleton drawn while it is asked for. A run with no dates is named nowhere.
        week = self.panel(page, "The coming week's load").locator("tbody tr:not(.skeleton)")
        expect(week).to_have_count(1)
        shown = self.cells(week)
        # Asked inside the window, then (after what it works, spare and loaded) queued with no date: 90 + 1,000/180 h.
        self.assertEqual((shown[0], shown[4]), ("0", "423"))
        self.assertEqual(self.problems, [])

