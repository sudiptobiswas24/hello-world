"""
The stores' dead ends of the 24 December drive, driven as the people who meet them.

inv2: no screen could mark a warehouse out for repair, so on a fresh plant no returnable pass carrying stock could
be approved. inv16: the pass's "Leaves from" offered quarantine and the repairer's shelf, which approval refuses.
inv7: a draft transfer offered Cancel, which the server always refuses there (delete it instead).
"""

import datetime
import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.inventory.gate import GatePass, GatePassLine, PassStatus
from apps.inventory.issues import Indent, IndentLine, StoreIssue
from apps.inventory.models import Item, StockTransfer, StockTransferLine, Warehouse
from apps.inventory.tests_gate import GateTestCase
from apps.inventory.tests_store_issues import TODAY, StoreIssueTestCase

from .tests_browser import BrowserMixin


class TheStoresDeadEndsInTheBrowserTests(BrowserMixin, GateTestCase, StaticLiveServerTestCase):
    def test_stores_opens_an_out_for_repair_warehouse_and_the_pass_is_approved(self):
        # A fresh plant: no out-for-repair warehouse is open.
        Warehouse.objects.filter(pk=self.repair.pk).update(is_active=False)
        made = GatePass.objects.create(kind="returnable", party_name="Shree Rewinding Works",
                                       expected_return_date=timezone.localdate() + datetime.timedelta(days=7))
        GatePassLine.objects.create(gate_pass=made, item=self.polymer, quantity=Decimal("3"))
        the_guard = self.person("Security Guard")
        writer = self.sign_in(the_guard, f"/app/stores/gate-passes/{made.pk}")
        leaves = writer.get_by_label("Leaves from")
        # Only a shelf goods are sent out from (inv16): the store is offered, the quarantine bay is not.
        expect(leaves.locator(f'option[value="{self.store.pk}"]')).to_have_count(1)
        expect(leaves.locator(f'option[value="{self.qc.pk}"]')).to_have_count(0)
        leaves.select_option(str(self.store.pk))
        writer.get_by_role("button", name="Save", exact=True).click()
        expect(writer.get_by_role("button", name="Save", exact=True)).to_have_count(0)

        manager = self.sign_in(self.person("Stores Manager"), f"/app/stores/gate-passes/{made.pk}", page=self.new_page())
        manager.get_by_role("button", name="Approve").click()
        self.toast(manager, "Open a warehouse marked out for repair")
        manager.goto(f"{self.live_server_url}/app/stores/warehouses/new")
        manager.get_by_label("Code").fill("RPR")
        manager.get_by_label("Name", exact=True).fill("At repairers")
        manager.get_by_label("Out for repair").check()
        manager.get_by_role("button", name="Create").click()
        expect(manager.locator("main h1", has_text="RPR · At repairers")).to_be_visible()
        away = Warehouse.objects.get(code="RPR")
        self.assertTrue(away.is_out_for_repair)
        manager.goto(f"{self.live_server_url}/app/stores/gate-passes/{made.pk}")
        manager.get_by_role("button", name="Approve").click()
        self.toast(manager, "Approved")
        made.refresh_from_db()
        self.assertEqual((made.status, made.repair_warehouse_id), (PassStatus.APPROVED, away.pk))
        # The one refusal asked for above, and nothing else.
        self.assertEqual(self.problems, ["Failed to load resource: the server responded with a status of 400 (Bad Request)"])

    def test_a_draft_transfer_offers_delete_not_cancel(self):
        draft = StockTransfer.objects.create(transfer_date=timezone.localdate(), from_warehouse=self.store,
                                             to_warehouse=Warehouse.objects.create(code="FG", name="Godown"))
        StockTransferLine.objects.create(transfer=draft, item=self.polymer, uom=self.kg, quantity=Decimal("1"))
        page = self.sign_in(self.person("Stores Manager"), f"/app/stores/transfers/{draft.pk}")
        # Present first, then absent: an absence counted before the record is drawn proves nothing.
        expect(page.get_by_role("button", name="Delete")).to_be_visible()
        expect(page.get_by_role("button", name="Cancel", exact=True)).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_the_movement_summary_finds_its_item_by_typing(self):
        """
        Round 2 review of inv10: the Item parameter was a select fed one page of 500 items, so on a plant with more
        stocked items the summary could never be narrowed to any item past them. It is searched as typed now.
        """
        bearing = Item.objects.create(sku="BRG-6205", name="Bearing 6205", uom=self.kg)
        self.stock(bearing, "3")
        page = self.sign_in(self.person("Stores Manager"), "/app/stores/movement-summary")
        # Every receipt in kg on one row: the fixture's 100 of raffia and the bearing's 3, two movements.
        expect(page.get_by_role("cell", name="103", exact=True)).to_be_visible()
        page.get_by_role("combobox", name="Item").fill("BRG")
        page.get_by_role("option", name=re.compile("^BRG-6205 · Bearing 6205")).click()
        # Narrowed to the bearing's own receipt: 3 in, one movement.
        expect(page.get_by_role("cell", name="3", exact=True)).to_be_visible()
        expect(page.get_by_role("cell", name="103", exact=True)).to_have_count(0)
        expect(page.get_by_role("cell", name="1", exact=True)).to_be_visible()
        self.assertIn(f"item={bearing.pk}", page.url)
        self.assertEqual(self.problems, [])

    def test_a_received_transfer_is_cancelled_from_its_screen(self):
        """
        Round 2: StockTransfer.cancel unwinds a received transfer (every hop sent back while the shelf it reached
        still holds the goods), and the screen offered Cancel only in transit, so a direct transfer to the wrong
        store had no way back from the screen. Cancelled there now, as the Stores Manager.
        """
        godown = Warehouse.objects.create(code="FG", name="Godown")
        moved = StockTransfer.objects.create(transfer_date=timezone.localdate(), from_warehouse=self.store,
                                             to_warehouse=godown)
        StockTransferLine.objects.create(transfer=moved, item=self.polymer, uom=self.kg, quantity=Decimal("30"))
        moved.post()
        self.assertEqual((self.polymer.on_hand_at(self.store), self.polymer.on_hand_at(godown)),
                         (Decimal("70"), Decimal("30")))
        page = self.sign_in(self.person("Stores Manager"), f"/app/stores/transfers/{moved.pk}")
        page.get_by_role("button", name="Cancel", exact=True).click()
        form = page.get_by_role("form", name="Cancel")
        form.get_by_label("Why").fill("sent to the wrong godown")
        form.get_by_role("button", name="Cancel").click()
        expect(page.get_by_role("button", name="Cancel", exact=True)).to_have_count(0)
        moved.refresh_from_db()
        self.assertEqual((moved.status, self.polymer.on_hand_at(self.store), self.polymer.on_hand_at(godown)),
                         ("cancelled", Decimal("100"), Decimal("0")))
        self.assertEqual(self.problems, [])


class AnIssueFillingAnIndentInTheBrowserTests(BrowserMixin, StoreIssueTestCase, StaticLiveServerTestCase):
    """
    inv0, as the store's staff meet it: an issue filling an indent takes the indent's store, department, cost
    centre and expense account, and the server refuses any other, so the screen shows them and offers no change.
    An indent asking for one item on two lines (two looms) refused a line naming only the item, and the line adder
    could not say which: it adds by the indent's line now. Numbers: /home/user/work/calc_w1g-inv/inv0_two_lines.py.
    """

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def test_the_store_takes_a_line_off_and_adds_it_back_by_the_line_it_fills(self):
        self.receive("10", "100")
        indent = Indent.objects.create(indent_date=TODAY, department=self.maint, warehouse=self.store,
                                       expense_account=self.lubricants, requested_by=self.ganesh, machine="LOOM-03")
        IndentLine.objects.create(indent=indent, item=self.oil, quantity=Decimal("2"), notes="LOOM-03")
        loom5 = IndentLine.objects.create(indent=indent, item=self.oil, quantity=Decimal("3"), notes="LOOM-05")
        indent.approve(by=self.boss)
        issue = StoreIssue.from_indent(indent, receiver=self.ganesh)
        page = self.sign_in(self.person("Warehouse Staff"), f"/app/stores/issues/{issue.pk}")
        # Present first, then absent: the memo is still the store's to write; the four the indent fixed are shown.
        expect(page.get_by_label("Memo")).to_be_editable()
        for fixed in ("Store", "Department", "Cost centre", "Charged to"):
            expect(page.get_by_role("combobox", name=fixed, exact=True)).to_have_count(0)
        expect(page.locator("main")).to_contain_text("Lubricants consumed")
        page.get_by_role("row", name=re.compile("OIL-68 .* 3")).get_by_role("button", name="Remove the line").click()
        expect(page.get_by_role("row", name=re.compile("OIL-68"))).to_have_count(1)
        page.get_by_role("button", name="Add a line").click()
        form = page.get_by_role("form", name="Add a line")
        form.get_by_label("Fills").select_option(str(loom5.pk))
        form.get_by_label("Quantity").fill("3")
        form.get_by_role("button", name="Add a line").click()
        expect(page.get_by_role("row", name=re.compile("OIL-68"))).to_have_count(2)
        self.assertEqual(sorted(issue.lines.values_list("indent_line_id", "quantity")),
                         sorted([(indent.lines.get(notes="LOOM-03").pk, Decimal("2")), (loom5.pk, Decimal("3"))]))
        page.get_by_role("button", name="Post", exact=True).click()
        self.toast(page, "Posted")
        issue.refresh_from_db()
        self.assertEqual((issue.posted, self.oil.on_hand_at(self.store), self.balance(self.lubricants)),
                         (True, Decimal("5"), Decimal("500.00")))
        self.assertEqual(self.problems, [])
