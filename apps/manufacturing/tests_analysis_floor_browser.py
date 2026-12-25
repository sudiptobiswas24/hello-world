"""
O736, the run analytics on the floor: the whole centre's effectiveness beside its machines', and a bale traced back to
its machine, operator and weighing. Figures worked in /home/user/work/calc_w2-mfg/c_analysis.py.

- The loom of tests_shifts had 480 minutes on 1 June, ran 400 and stood 80: 83.3% available, 83.3% of its speed, 950
  good of 1,000 made (95.0%), 66.0% in all. The supervisor reads it; a sales rep is offered no such screen.
- A bale of tests_bales holds 500 bags of a batch off converting machine C-1, weighed at 110.2 g a bag against 110.
  The supervisor reads where each batch came from; the process engineer, who keeps no bales, cannot.
- CONV of tests_manning on 1 June, two people a machine on 12-hour shifts: four on days run two machines and two on
  nights one, 2,160 machine minutes; with one of the night pair on leave the night runs none, 1,440. The planner
  reads it; a quality inspector, who reads the work centres, is refused who is crewed.
- A four-colour design of tests_cylinders with two cylinders at the press and two on order: two rows in its set;
  when the third arrives, three. The process engineer reads it; a sales rep cannot open the design.
"""

import datetime
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .bales import pack
from .tests_bag_counts import ConversionTestCase
from .tests_cylinders import CylinderTestCase
from .tests_manning import CrewTestCase
from .tests_orders import TODAY
from .tests_shifts import ShiftTestCase


def cells(row):
    return [text.strip() for text in row.locator("td").all_inner_texts()]


class TheWholeCentreInTheBrowserTests(BrowserMixin, ShiftTestCase, StaticLiveServerTestCase):
    def a_shift(self):
        """tests_shifts' TheThreeRatiosTests.a_shift: 400 minutes run from 23:00, 80 stopped, 950 good and 50 scrap."""
        order = self.routed()
        booking = self.book(order, "400", completed="1000")
        booking.started_at = timezone.make_aware(datetime.datetime(2026, 6, 1, 23))
        booking.save()
        booking.post()
        self.stop("80")
        self.produce(order, "950", scrapped="50").post()

    def test_the_supervisor_reads_the_centre_beside_its_machines(self):
        self.a_shift()
        page = self.sign_in(self.person("Production Supervisor"),
                            f"/app/plant/losses?centre={self.loom.pk}&by=centre&start=2026-06-01&end=2026-06-01")
        row = page.locator("tbody tr").filter(has_text="The whole centre")
        expect(row).to_have_count(1)
        self.assertEqual(cells(row), ["The whole centre", "66.0%", "83.3%", "83.3%", "95.0%", "6.7", "1.3", "0.0"])
        self.assertEqual(self.problems, [])

    def test_a_sales_rep_reads_no_machine(self):
        self.a_shift()
        page = self.sign_in(self.person("Sales Rep"),
                            f"/app/plant/losses?centre={self.loom.pk}&by=centre&start=2026-06-01&end=2026-06-01")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        # The screen is drawn when typed in (the menu does not offer it); what it would read, the server refuses.
        expect(page.get_by_text("You do not have permission to perform this action.")).to_be_visible()
        expect(page.locator("tbody tr:not(.skeleton)")).to_have_count(0)


class ABaleTracedInTheBrowserTests(BrowserMixin, ConversionTestCase, StaticLiveServerTestCase):
    def test_the_supervisor_reads_where_each_batch_came_from(self):
        first, second = self.count().inspection.lot, self.count().inspection.lot
        bale = pack(self.plant, self.operator, [(first, 500), (second, 500)], on_date=TODAY)
        page = self.sign_in(self.person("Production Supervisor"), f"/app/production/bales/{bale.pk}")
        panel = page.locator("section.related").filter(
            has=page.get_by_role("heading", name="Where each batch came from", exact=True))
        row = panel.locator("tbody tr").filter(has_text=first.code)
        expect(row).to_have_count(1)
        shown = cells(row)
        self.assertEqual((shown[0], shown[1], shown[2], shown[5], shown[6]),
                         (first.code, "C-1", "Operator", "110.2", "110"))
        self.assertEqual(self.problems, [])

    def test_the_engineer_keeps_no_bales(self):
        first = self.count().inspection.lot
        bale = pack(self.plant, self.operator, [(first, 500)], on_date=TODAY)
        page = self.sign_in(self.person("Process Engineer"), f"/app/production/bales/{bale.pk}")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.get_by_text("Where each batch came from")).to_have_count(0)


class CrewOnADayInTheBrowserTests(BrowserMixin, CrewTestCase, StaticLiveServerTestCase):
    def test_the_planner_reads_the_crew_and_a_leave_takes_a_machine_off(self):
        path = f"/app/making/crew-on-a-day?centre={self.cutting.pk}&date=2026-06-01"
        page = self.sign_in(self.person("Production Planner"), path)
        night = page.locator("tbody tr").filter(has_text="N")
        expect(page.get_by_role("note")).to_have_text("Machine minutes the crew gives the day: 2,160")
        self.assertEqual(cells(page.locator("tbody tr").filter(has_text="D")), ["D", "4", "2"])
        self.assertEqual(cells(night), ["N", "2", "1"])
        self.away(self.nights[0])
        page.reload()
        expect(page.get_by_role("note")).to_have_text("Machine minutes the crew gives the day: 1,440")
        self.assertEqual(cells(page.locator("tbody tr").filter(has_text="N")), ["N", "1", "0"])
        self.assertEqual(self.problems, [])

    def test_an_inspector_is_refused_who_is_crewed(self):
        page = self.sign_in(self.person("Quality Inspector"),
                            f"/app/making/crew-on-a-day?centre={self.cutting.pk}&date=2026-06-01")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.locator("tbody tr:not(.skeleton)")).to_have_count(0)


class ACylinderSetInTheBrowserTests(BrowserMixin, CylinderTestCase, StaticLiveServerTestCase):
    def test_the_engineer_reads_the_set_and_an_arrival_joins_it(self):
        from .tooling import Tool, ToolStatus

        page = self.sign_in(self.person("Process Engineer"), f"/app/making/designs/{self.design.pk}")
        panel = page.locator("section.related").filter(
            has=page.get_by_role("heading", name="Its cylinder set", exact=True))
        rows = panel.locator("tbody tr").filter(has_text="CYL-")
        expect(rows).to_have_count(2)
        self.assertEqual([cells(row)[0] for row in rows.all()], ["CYL-1", "CYL-2"])
        Tool.objects.filter(pk=self.third.pk).update(status=ToolStatus.AVAILABLE)
        page.reload()
        expect(panel.locator("tbody tr").filter(has_text="CYL-")).to_have_count(3)
        self.assertEqual(self.problems, [])

    def test_a_sales_rep_cannot_open_the_design(self):
        page = self.sign_in(self.person("Sales Rep"), f"/app/making/designs/{self.design.pk}")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.get_by_text("Its cylinder set")).to_have_count(0)

