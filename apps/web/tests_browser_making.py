"""
A recipe in the browser, by the person who keeps them: regrind made a
thousand kilogrammes a batch from virgin polymer with 2% of the input
lost, so 1,000 / 0.98 = 1,020.4082 kg goes in. Each step is read back
from the database.
"""

import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.manufacturing.models import BillOfMaterials
from apps.manufacturing.tests_orders import RunTestCase
from apps.manufacturing.tests_quoting import QuotingTestCase

from .tests_browser import BrowserMixin


class MakingInTheBrowserTests(BrowserMixin, RunTestCase, StaticLiveServerTestCase):
    def test_the_engineer_writes_a_recipe(self):
        page = self.sign_in(self.person("Process Engineer"), "/app/making/boms/new")
        page.get_by_role("combobox", name="Makes").fill("REGRIND")
        page.get_by_role("option", name=re.compile("REGRIND")).click()
        page.get_by_label("A batch makes").fill("1000")
        page.get_by_label("Unit").select_option(label="kg")
        page.get_by_role("button", name="Create").click()
        page.wait_for_url(re.compile(r"/making/boms/\d+$"))
        bom = BillOfMaterials.objects.get(item=self.regrind)

        page.get_by_role("button", name="Add an input").click()
        form = page.get_by_role("form", name="Add an input")
        form.get_by_role("combobox", name="Item").fill("PP-RAFFIA")
        page.get_by_role("option", name=re.compile("PP-RAFFIA")).click()
        form.get_by_label("Per batch").fill("1000")
        form.get_by_label("Unit").select_option(label="kg")
        form.get_by_label("Waste %").fill("2")
        form.get_by_role("button", name="Add an input").click()
        inputs = page.locator("section.related", has_text="Inputs")
        expect(inputs).to_contain_text("PP homopolymer")
        expect(inputs).to_contain_text("1,020.4082")
        component = bom.components.get()
        self.assertEqual((component.item, component.quantity, component.gross_quantity()),
                         (self.virgin, Decimal("1000"), Decimal("1000") / Decimal("0.98")))
        self.assertEqual(self.problems, [])


class ASackPutOnAQuotationInTheBrowserTests(BrowserMixin, QuotingTestCase, StaticLiveServerTestCase):
    """
    O667, on the screen that had it: Put on a quotation named no tax for everyone (`taxes: []`), and every sack put
    on from the cost sheet went out with none. As the AR manager, who costs and quotes; the line is read back from
    the database.
    """

    def test_the_ar_manager_puts_a_costed_sack_on_a_draft_and_it_carries_the_sacks_tax(self):
        from apps.accounting.models import Account, AccountType, Tax
        from apps.core.models import Party, PartyRole, PartyRoleAssignment
        from apps.manufacturing.quoting import cost
        from apps.manufacturing.tests_quoting import DAY
        from apps.sales.models import Quotation

        payable = Account.objects.create(code="2210", name="GST payable", account_type=AccountType.LIABILITY)
        gst = Tax.objects.create(code="GST18", name="GST 18%", rate=Decimal("18"), scope="sales",
                                 collected_account=payable)
        self.bag_item.sales_taxes.set([gst])
        customer = Party.objects.create(code="C1", name="Safe Agri")
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        quotation = Quotation.objects.create(customer=customer, quotation_date=DAY)
        sheet = cost(self.sack, Decimal("50000"), DAY)

        page = self.sign_in(self.person("AR Manager"), f"/app/making/cost-sheets/{sheet.pk}")
        page.get_by_role("button", name="Put on a quotation").click()
        form = page.get_by_role("form", name="Put on a quotation")
        form.get_by_role("combobox", name="Quotation").fill("Safe Agri")
        page.get_by_role("option", name=re.compile("Safe Agri")).first.click()
        form.get_by_role("button", name="Put on a quotation").click()
        self.toast(page, "Put on the quotation")
        line = Quotation.objects.get(pk=quotation.pk).lines.get()
        self.assertEqual((line.unit_price, list(line.taxes.all())), (Decimal("15.37"), [gst]))
        self.assertEqual(self.problems, [])
