"""
O724 in the browser: a cylinder rated for 800 bags printed 1,000 and is
worn out. The process engineer records it back from the engraver on 2 June;
its life counts from then (0 used, 800 left, 1,000 in all) and its first
engraving keeps the 1,000. Entered by mistake, the re-engraving is voided
from its own record and the cylinder reads worn again (1,000 used, -200
left). The floor supervisor reads the cylinder and can do neither.
"""

import datetime
import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .tests_orders import TODAY
from .tests_tooling import ToolingTestCase
from .tooling import ToolRenewal, ToolStatus


class ReEngravingInTheBrowserTests(BrowserMixin, ToolingTestCase, StaticLiveServerTestCase):
    def worn_cylinder(self):
        tool = self.cylinder(limit="800")
        order = self.bag_order("1000")
        order.tools.add(tool)
        order.release(TODAY)
        self.full_issue(order)
        self.produce(order, "1000", uom=self.pcs).post()
        tool.status = ToolStatus.WORN
        tool.save()
        return tool

    def panel(self, page, title):
        return page.locator("section.related").filter(has=page.get_by_role("heading", name=title, exact=True))

    def figures(self, page, used, left, ever):
        expect(page.get_by_label("Used", exact=True)).to_have_text(used)
        expect(page.get_by_label("Left", exact=True)).to_have_text(left)
        expect(page.get_by_label("Used in all", exact=True)).to_have_text(ever)

    def test_the_engineer_records_a_re_engraving_and_voids_it(self):
        tool = self.worn_cylinder()
        page = self.sign_in(self.person("Process Engineer"), f"/app/making/tools/{tool.pk}")
        expect(page.locator(".pill, .state", has_text="Worn out").first).to_be_visible()
        self.figures(page, "1,000", "-200", "1,000")

        page.get_by_role("button", name="Re-engraved").click()
        form = page.get_by_role("form", name="Re-engraved")
        form.get_by_label("Back from the engraver on").fill("2026-06-02")
        form.get_by_label("Engraver's challan").fill("ENG-113")
        form.get_by_role("button", name="Re-engraved").click()
        self.toast(page, "Re-engraving recorded")
        expect(page.get_by_label("Life counted from")).to_have_text("02 Jun 2026")
        self.figures(page, "0", "800", "1,000")
        engravings = self.panel(page, "Engravings")
        expect(engravings.locator("tbody tr")).to_have_count(2)
        expect(engravings.locator("tbody tr").first).to_contain_text("1,000")
        renewal = ToolRenewal.objects.get()
        self.assertEqual((renewal.renewed_on.isoformat(), renewal.reference, renewal.status_before),
                         ("2026-06-02", "ENG-113", "worn"))
        tool.refresh_from_db()
        self.assertEqual(tool.status, "available")

        self.panel(page, "Re-engravings").get_by_role(
            "link", name=re.compile("02 Jun 2026")).click()
        page.wait_for_url(re.compile(rf"/making/re-engravings/{renewal.pk}$"))
        expect(page.get_by_role("heading", name="CYL-1 re-engraved 2026-06-02")).to_be_visible()
        page.get_by_role("button", name="Void", exact=True).click()
        form = page.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("entered against the wrong cylinder")
        form.get_by_role("button", name="Void").click()
        self.toast(page, "Voided")
        expect(page.get_by_label("Why voided")).to_have_text("entered against the wrong cylinder")
        renewal.refresh_from_db()
        self.assertIsNotNone(renewal.voided_at)

        page.goto(f"{self.live_server_url}/app/making/tools/{tool.pk}")
        expect(page.get_by_label("Life counted from")).to_have_text("Its first engraving")
        self.figures(page, "1,000", "-200", "1,000")
        tool.refresh_from_db()
        self.assertEqual(tool.status, "worn")
        self.assertEqual(self.problems, [])

    def test_the_floor_reads_the_cylinder_and_records_nothing(self):
        tool = self.worn_cylinder()
        page = self.sign_in(self.person("Production Supervisor"), f"/app/making/tools/{tool.pk}")
        self.figures(page, "1,000", "-200", "1,000")
        expect(self.panel(page, "Engravings").locator("tbody tr")).to_have_count(1)
        expect(page.get_by_role("button", name="Re-engraved")).to_have_count(0)
        page.goto(f"{self.live_server_url}/app/making/re-engravings")
        expect(page.get_by_role("heading", name="Re-engravings")).to_be_visible()
        expect(self.links(page, "New")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_the_engineer_reads_what_is_wearing_out_and_a_re_engraving_takes_it_off(self):
        """Rated 800, 1,000 printed: 125% used and 200 over; re-engraved, its life is new and it leaves the list."""
        tool = self.worn_cylinder()
        page = self.sign_in(self.person("Process Engineer"), "/app/making/wearing-out")
        row = page.locator("tbody tr").filter(has_text="CYL-1")
        expect(row).to_have_count(1)
        self.assertEqual([text.strip() for text in row.locator("td").all_inner_texts()],
                         ["CYL-1", tool.name, "Its first engraving", "125%", "-200"])
        # Back the next day: what it printed on the 1st stays on the old engraving.
        ToolRenewal.objects.create(tool=tool, renewed_on=TODAY + datetime.timedelta(days=1))
        page.reload()
        expect(page.get_by_text("No tool is past that share of its life.")).to_be_visible()
        self.assertEqual(self.problems, [])

