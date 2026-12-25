"""
O735: a general store issue against a department, cost centre, machine and receiver, filled from an approved
indent, the shortfall passed to a purchase requisition, and its return at what the issue booked.

Numbers: /home/user/work/calc_w1-inv/o735_issue.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.analytic import CostCentre
from apps.accounting.models import Account, AccountType, JournalLine
from apps.core.models import Company, Currency, Party, PartyRole, PartyRoleAssignment, UnitOfMeasure
from apps.hr.models import Department, Employee

from .models import (Indent, IndentLine, IndentStatus, Item, MovementType, StockMovement, StoreIssue,
                     StoreIssueLine, StoreReturn, StoreReturnLine, Warehouse)

D = Decimal
TODAY = timezone.localdate()


class StoreIssueTestCase(TestCase):
    def setUp(self):
        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)
        acc = lambda code, name, kind: Account.objects.create(code=code, name=name, account_type=kind)  # noqa: E731
        self.inventory = acc("1200", "Stores and spares", AccountType.ASSET)
        self.lubricants = acc("6310", "Lubricants consumed", AccountType.EXPENSE)
        self.payables = acc("2000", "Payables", AccountType.LIABILITY)
        Company.objects.create(name="Plant", base_currency=inr, default_inventory_account=self.inventory,
                               default_cogs_account=acc("5000", "Cost of sales", AccountType.EXPENSE))
        self.litre = UnitOfMeasure.objects.create(code="L", name="Litre")
        self.oil = Item.objects.create(sku="OIL-68", name="Loom oil 68", uom=self.litre)
        self.store = Warehouse.objects.create(code="ST", name="General store")
        self.loom_shed = CostCentre.objects.create(code="LOOM", name="Loom shed")
        self.maint = Department.objects.create(code="MAINT", name="Maintenance", centre=self.loom_shed)
        person = Party.objects.create(code="E-1", name="Ganesh")
        PartyRoleAssignment.objects.create(party=person, role=PartyRole.EMPLOYEE)
        self.ganesh = Employee.objects.create(party=person, employee_number="E-1", hire_date=datetime.date(2025, 1, 1),
                                              department=self.maint)
        self.boss = User.objects.create_superuser("boss")

    def receive(self, quantity, cost, value=None):
        StockMovement.objects.create(item=self.oil, warehouse=self.store, movement_type=MovementType.RECEIPT,
                                     uom=self.litre, quantity=D(quantity), unit_cost=D(cost),
                                     value=D(value) if value else D(quantity) * D(cost), occurred_at=timezone.now())

    def balance(self, account, centre=None):
        lines = JournalLine.objects.filter(account=account, entry__posted=True)
        if centre is not None:
            lines = lines.filter(cost_centre=centre)
        return sum((line.debit - line.credit for line in lines), D("0"))

    def shelf(self):
        held, worth = self.oil._replay_valuation(self.store)
        return held, worth

    def issue(self, quantity, post=True, **fields):
        issue = StoreIssue.objects.create(issue_date=TODAY, warehouse=self.store, department=self.maint,
                                          expense_account=self.lubricants, receiver=self.ganesh,
                                          machine="LOOM-03", **fields)
        StoreIssueLine.objects.create(issue=issue, item=self.oil, quantity=D(quantity),
                                      indent_line=fields.get("indent") and fields["indent"].lines.get())
        if post:
            issue.post(by=self.boss)
        return issue

    def give_back(self, issue, quantity, on=None):
        back = StoreReturn.objects.create(issue=issue, return_date=on)
        StoreReturnLine.objects.create(store_return=back, issue_line=issue.lines.get(), quantity=D(quantity))
        back.post()
        return back

    def indent(self, quantity, approve=True):
        indent = Indent.objects.create(indent_date=TODAY, department=self.maint, warehouse=self.store,
                                       expense_account=self.lubricants, requested_by=self.ganesh,
                                       machine="LOOM-03")
        IndentLine.objects.create(indent=indent, item=self.oil, quantity=D(quantity))
        if approve:
            indent.approve(by=self.boss)
        return indent


class AnIssueChargesTheCostCentreAtWhatTheShelfHolds(StoreIssueTestCase):
    def test_issue_and_returns_at_the_issues_cost(self):
        self.receive("10", "101")
        self.receive("20", "102.50")
        issue = self.issue("7")
        line = issue.lines.get()
        self.assertEqual(line.posted_value, D("714.00"))
        self.assertEqual(self.balance(self.lubricants, self.loom_shed), D("714.00"))
        self.assertEqual(self.balance(self.inventory), D("-714.00"))
        self.assertEqual(self.shelf(), (D("23"), D("2346.00")))
        self.assertEqual(issue.cost_centre, self.loom_shed)  # the department's, kept on the issue

        self.receive("10", "150")  # the average moves to 116.54545455
        self.give_back(issue, "3")
        self.assertEqual(self.shelf(), (D("36"), D("4152.00")))
        self.assertEqual(self.balance(self.lubricants, self.loom_shed), D("408.00"))
        self.give_back(issue, "4")
        self.assertEqual(self.shelf(), (D("40"), D("4560.00")))
        self.assertEqual(self.balance(self.lubricants), D("0.00"))
        # The shelf and the books agree: 1,010 + 2,050 + 1,500 received, nothing consumed.
        self.assertEqual(self.balance(self.inventory), D("0.00"))

    def test_returns_one_at_a_time_foot_to_the_issue(self):
        self.receive("3", "3.33333333", value="10.00")
        issue = self.issue("3")
        self.assertEqual(issue.lines.get().posted_value, D("10.00"))
        values = [self.give_back(issue, "1").lines.get().posted_value for _ in range(3)]
        self.assertEqual(values, [D("3.33"), D("3.33"), D("3.34")])
        self.assertEqual(self.balance(self.lubricants), D("0.00"))
        # All of it back, the refusal says so (the 24 December drive, inv8), not "no more than 0 can".
        with self.assertRaisesMessage(ValidationError, f"{issue.number} issued 3 L of OIL-68 - Loom oil 68 and all of "
                                                       "it has come back; nothing is left to return."):
            self.give_back(issue, "1")

    def test_refusals(self):
        self.receive("10", "100")
        with self.assertRaisesMessage(ValidationError, "not an expense account"):
            StoreIssue.objects.create(issue_date=TODAY, warehouse=self.store, department=self.maint,
                                      expense_account=self.payables, receiver=self.ganesh)
        empty = StoreIssue.objects.create(issue_date=TODAY, warehouse=self.store, department=self.maint,
                                          expense_account=self.lubricants, receiver=self.ganesh)
        with self.assertRaisesMessage(ValidationError, "no lines"):
            empty.post(by=self.boss)
        with self.assertRaisesMessage(ValidationError, "Only 10"):
            self.issue("11")
        issue = self.issue("4")
        with self.assertRaisesMessage(ValidationError, "issued 4 L of OIL-68 - Loom oil 68 and 0 has come back: no "
                                                       "more than 4 can be returned."):
            self.give_back(issue, "5")
        with self.assertRaisesMessage(ValidationError, "is not dated"):
            self.give_back(issue, "1", on=TODAY - datetime.timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, "not deleted"):
            issue.delete()
        with self.assertRaisesMessage(ValidationError, "do not change"):
            StoreIssueLine.objects.create(issue=issue, item=self.oil, quantity=D("1"))
        draft = self.issue("1", post=False)
        back = StoreReturn.objects.create(issue=draft)
        StoreReturnLine.objects.create(store_return=back, issue_line=draft.lines.get(), quantity=D("1"))
        with self.assertRaisesMessage(ValidationError, "is not posted"):
            back.post()
        self.assertEqual(self.shelf()[0], D("6"))


class AnIndentIsFilledFromStockAndTheRestPassedToPurchase(StoreIssueTestCase):
    def test_fill_in_part_and_pass_the_rest(self):
        from apps.purchasing.models import passed_to_purchase, requisition_from_indent

        self.receive("7", "100")
        indent = self.indent("10")
        issue = StoreIssue.from_indent(indent, self.ganesh)
        self.assertEqual([line.quantity for line in issue.lines.all()], [D("7")])
        self.assertEqual(issue.machine, "LOOM-03")
        issue.post()
        line = indent.lines.get()
        self.assertEqual((line.issued(), line.outstanding()), (D("7"), D("3")))
        requisition = requisition_from_indent(indent)
        self.assertEqual([r.quantity for r in requisition.lines.all()], [D("3")])
        self.assertEqual(passed_to_purchase(line), D("3"))
        with self.assertRaisesMessage(ValidationError, "Nothing on"):
            requisition_from_indent(indent)  # passed once, not twice
        # The requisition's reverse frees the shortfall to be passed again.
        requisition.status = "cancelled"
        requisition.save(update_fields=["status"])
        self.assertEqual(passed_to_purchase(line), D("0"))
        # What comes back is wanted again: the indent reads it outstanding.
        self.give_back(issue, "2")
        self.assertEqual((line.issued(), line.outstanding()), (D("5"), D("5")))

    def test_no_more_than_was_approved_and_only_once_approved(self):
        self.receive("20", "100")
        draft = self.indent("10", approve=False)
        with self.assertRaisesMessage(ValidationError, "approved"):
            StoreIssue.from_indent(draft, self.ganesh)
        with self.assertRaisesMessage(ValidationError, "is draft"):
            self.issue("1", indent=draft)
        indent = Indent.objects.get(pk=draft.pk)
        indent.approve(by=self.boss)
        # Approved, its lines are what was approved (the approve-then-add-a-line hole).
        with self.assertRaisesMessage(ValidationError, "only while it is a draft"):
            IndentLine.objects.create(indent=indent, item=self.oil, quantity=D("5"))
        self.issue("7", indent=indent)
        with self.assertRaisesMessage(ValidationError, "3 L of OIL-68 - Loom oil 68 still to issue; 4 is more"):
            self.issue("4", indent=indent)
        with self.assertRaisesMessage(ValidationError, "close it instead"):
            Indent.objects.get(pk=indent.pk).withdraw()
        indent = Indent.objects.get(pk=indent.pk)
        indent.close()
        with self.assertRaisesMessage(ValidationError, "is closed"):
            self.issue("1", indent=indent)
        indent.reopen()
        self.issue("3", indent=indent)
        self.assertEqual(indent.lines.get().outstanding(), D("0"))

    def test_approval_takes_the_right(self):
        indent = self.indent("1", approve=False)
        clerk = User.objects.create_user("clerk")
        with self.assertRaisesMessage(ValidationError, "right to approve"):
            indent.approve(by=clerk)
        self.assertEqual(Indent.objects.get(pk=indent.pk).status, IndentStatus.DRAFT)


class TheFlowThroughTheApiAsThePeopleWhoDoIt(StoreIssueTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def login(self, name, role):
        user = User.objects.create_user(name)
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_raise_approve_fill_post_pass_and_return(self):
        self.receive("7", "100")
        foreman, head = self.login("foreman", "Maintenance"), self.login("head", "Line Manager")
        store, manager = self.login("store", "Warehouse Staff"), self.login("manager", "Stores Manager")
        made = foreman.post("/api/inventory/indents/", {
            "indent_date": str(TODAY), "department": self.maint.pk, "warehouse": self.store.pk,
            "expense_account": self.lubricants.pk, "requested_by": self.ganesh.pk, "machine": "LOOM-03"},
            format="json")
        self.assertEqual(made.status_code, 201, made.content)
        indent = made.json()
        self.assertEqual(indent["cost_centre"], self.loom_shed.pk)
        line = foreman.post("/api/inventory/indent-lines/", {"indent": indent["id"], "item": self.oil.pk,
                                                             "quantity": "10"}, format="json")
        self.assertEqual(line.status_code, 201, line.content)
        url = f"/api/inventory/indents/{indent['id']}/"
        self.assertEqual(foreman.post(url + "approve/").status_code, 403)
        self.assertEqual(store.post(url + "approve/").status_code, 403)
        approved = head.post(url + "approve/")
        self.assertEqual(approved.json()["status"], "approved", approved.content)

        filled = store.post(url + "fill/", {"receiver": self.ganesh.pk}, format="json")
        self.assertEqual(filled.status_code, 200, filled.content)
        self.assertEqual([line["quantity"] for line in filled.json()["lines"]], ["7.0000"])
        posted = store.post(f"/api/inventory/store-issues/{filled.json()['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        # The store reads quantities; what they were worth is for whoever reads stock value (O331).
        self.assertNotIn("posted_value", posted.json()["lines"][0])
        read = manager.get(f"/api/inventory/store-issues/{filled.json()['id']}/").json()
        self.assertEqual((read["lines"][0]["posted_value"], read["total_value"]), ("700.00", "700.00"))
        self.assertEqual(self.balance(self.lubricants, self.loom_shed), D("700.00"))

        self.assertEqual(store.post("/api/purchasing/requisitions/from-indent/", {"indent": indent["id"]},
                                    format="json").status_code, 403)
        passed = manager.post("/api/purchasing/requisitions/from-indent/", {"indent": indent["id"]}, format="json")
        self.assertEqual(passed.status_code, 200, passed.content)
        self.assertEqual([line["quantity"] for line in passed.json()["lines"]], ["3.0000"])

        back = store.post("/api/inventory/store-returns/", {"issue": filled.json()["id"]}, format="json")
        self.assertEqual(back.status_code, 201, back.content)
        issue_line = read["lines"][0]["id"]
        self.assertEqual(store.post("/api/inventory/store-return-lines/", {
            "store_return": back.json()["id"], "issue_line": issue_line, "quantity": "2"},
            format="json").status_code, 201)
        returned = store.post(f"/api/inventory/store-returns/{back.json()['id']}/post/")
        self.assertEqual(returned.status_code, 200, returned.content)
        self.assertEqual(self.balance(self.lubricants, self.loom_shed), D("500.00"))
        again = foreman.get(url).json()["lines"][0]
        self.assertEqual((again["issued"], again["outstanding"]), ("5.0000", "5.0000"))
        # The floor raises indents; it does not take stock off the shelf.
        self.assertEqual(foreman.post(f"/api/inventory/store-issues/{filled.json()['id']}/post/").status_code, 403)


class AnIssueWithNoIndentIsHeldAsAWriteOffIs(TheFlowThroughTheApiAsThePeopleWhoDoIt):
    """
    The review of O735: an issue with no indent took stock off the books to any expense account, stock shrinkage
    included, for Warehouse Staff who hold no right to write stock off, with no approval at any value. Now it posts
    for somebody who may write stock off, and above the company's limit after the Controller approves it (g105).
    Numbers in /home/user/work/calc_w1-inv-fix/review_findings.py: 4 at 250 = 1,000.00 against a limit of 100.
    """

    test_raise_approve_fill_post_pass_and_return = None

    def setUp(self):
        super().setUp()
        self.shrinkage = Account.objects.create(code="6200", name="Stock shrinkage", account_type=AccountType.EXPENSE)
        self.receive("10", "250")

    def draft(self, client, quantity="4"):
        made = client.post("/api/inventory/store-issues/", {
            "issue_date": str(TODAY), "warehouse": self.store.pk, "department": self.maint.pk,
            "expense_account": self.shrinkage.pk, "receiver": self.ganesh.pk}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        line = client.post("/api/inventory/store-issue-lines/", {"issue": made.json()["id"], "item": self.oil.pk,
                                                                 "quantity": quantity}, format="json")
        self.assertEqual(line.status_code, 201, line.content)
        return f"/api/inventory/store-issues/{made.json()['id']}/"

    def test_warehouse_staff_do_not_post_an_issue_with_no_indent(self):
        store = self.login("store", "Warehouse Staff")
        url = self.draft(store)
        refused = store.post(url + "post/")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("approved indent", str(refused.json()))
        self.assertEqual((self.shelf()[0], self.balance(self.shrinkage)), (D("10"), D("0")))

    def test_above_the_limit_the_controller_approves_first(self):
        Company.objects.update(stock_adjustment_approval_above=D("100"))
        manager, controller = self.login("manager", "Stores Manager"), self.login("controller", "Controller")
        url = self.draft(manager)
        self.assertEqual(manager.get(url).json()["approval"]["status"], "pending")
        refused = manager.post(url + "post/")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("needs approval", str(refused.json()))
        self.assertEqual(manager.post(url + "approve/").status_code, 403, "not the one who wrote it")
        self.assertEqual(self.login("store", "Warehouse Staff").post(url + "approve/").status_code, 403)
        approved = controller.post(url + "approve/")
        self.assertEqual(approved.status_code, 200, approved.content)
        # A line added after the approval takes it away (the reverse of approving: what was read changed).
        added = manager.post("/api/inventory/store-issue-lines/", {"issue": approved.json()["id"],
                                                                   "item": self.oil.pk, "quantity": "1"},
                             format="json")
        self.assertEqual(added.status_code, 201, added.content)
        self.assertEqual(manager.get(url).json()["approval"]["status"], "pending")
        self.assertEqual(manager.post(url + "post/").status_code, 400)
        self.assertEqual(controller.post(url + "approve/").status_code, 200)
        posted = manager.post(url + "post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual((self.shelf()[0], self.balance(self.shrinkage)), (D("5"), D("1250.00")))

    def test_within_the_limit_the_store_head_posts_alone(self):
        Company.objects.update(stock_adjustment_approval_above=D("2000"))
        manager = self.login("manager", "Stores Manager")
        url = self.draft(manager)
        self.assertEqual(manager.post(url + "post/").status_code, 200)
        self.assertEqual(self.balance(self.shrinkage), D("1000.00"))


class AnIssueFillingAnIndentIsHeldToWhatItApproved(TheFlowThroughTheApiAsThePeopleWhoDoIt):
    """
    The 24 December drive (inv0): Warehouse Staff filled an approved indent for one heater band charged to 5400
    under EXT, recharged the draft to 5300 under PRINT and added 2 kg of thread the indent never asked for, and it
    posted 2,370.00 with no approval: an indent's approval covered whatever the issue filling it said. Now the
    issue takes the indent's store, department, cost centre and expense account, and only lines the indent asked
    for. Numbers: /home/user/work/calc_w1f-inv/inv0_inv1.py.
    """

    test_raise_approve_fill_post_pass_and_return = None

    def setUp(self):
        super().setUp()
        self.receive("10", "100")
        self.power = Account.objects.create(code="5300", name="Power and fuel", account_type=AccountType.EXPENSE)
        self.printing = CostCentre.objects.create(code="PRINT", name="Printing")
        self.thread = Item.objects.create(sku="THREAD-PE", name="PE thread", uom=self.litre)
        StockMovement.objects.create(item=self.thread, warehouse=self.store, movement_type=MovementType.RECEIPT,
                                     uom=self.litre, quantity=D("5"), unit_cost=D("260"), value=D("1300"),
                                     occurred_at=timezone.now())
        self.store_staff = self.login("store", "Warehouse Staff")
        self.indent_for = self.indent("10")

    def fill(self):
        filled = self.store_staff.post(f"/api/inventory/indents/{self.indent_for.pk}/fill/",
                                       {"receiver": self.ganesh.pk}, format="json")
        self.assertEqual(filled.status_code, 200, filled.content)
        return filled.json()

    def test_a_draft_reads_what_posting_it_would_take(self):
        """The 24 December drive (inv14): a draft filled from an indent read Value 0.00; 10 L at 100 is 1,000.00."""
        issue = self.fill()
        manager = self.login("manager", "Stores Manager")
        self.assertEqual(manager.get(f"/api/inventory/store-issues/{issue['id']}/").json()["total_value"], "1000.00")

    def test_a_draft_is_priced_on_its_own_page_for_whoever_reads_money(self):
        """
        The round 2 review of inv14: the list priced every line of every draft (worth_now, a shelf replay a line),
        for store staff too, whose rows HidesStockMoney then emptied: 55 queries for ten one-line drafts against
        15. A draft is priced on its own page, for whoever reads stock value, and nowhere else.
        """
        from unittest import mock

        issue = self.fill()
        self.indent_for = self.indent("2")
        self.fill()
        manager = self.login("manager", "Stores Manager")
        with mock.patch.object(StoreIssue, "worth_now", autospec=True, side_effect=StoreIssue.worth_now) as priced:
            for reader in (manager, self.store_staff):
                listed = reader.get("/api/inventory/store-issues/").json()
                rows = listed["results"] if isinstance(listed, dict) else listed
                self.assertEqual(len(rows), 2)
            self.assertEqual(priced.call_count, 0)
            self.assertEqual([row.get("total_value") for row in rows], [None, None])
            self.assertNotIn("total_value", self.store_staff.get(f"/api/inventory/store-issues/{issue['id']}/").json())
            self.assertEqual(priced.call_count, 0)
            read = manager.get(f"/api/inventory/store-issues/{issue['id']}/").json()
            self.assertEqual((read["total_value"], priced.call_count), ("1000.00", 1))

    def test_a_line_is_added_by_the_indent_line_it_fills(self):
        """
        The round 2 review of inv0: an indent asking OIL-68 for two looms on two lines refused a line naming only the
        item ("say which this fills"), and the screen's adder could not say. A line is added by the indent line it
        fills, which says the item; one naming a line of another indent, or another item, is refused as it is added.
        Numbers: /home/user/work/calc_w1g-inv/inv0_two_lines.py.
        """
        indent = Indent.objects.create(indent_date=TODAY, department=self.maint, warehouse=self.store,
                                       expense_account=self.lubricants, requested_by=self.ganesh, machine="LOOM-03")
        loom3 = IndentLine.objects.create(indent=indent, item=self.oil, quantity=D("2"), notes="LOOM-03")
        loom5 = IndentLine.objects.create(indent=indent, item=self.oil, quantity=D("3"), notes="LOOM-05")
        indent.approve(by=self.boss)
        self.indent_for = indent
        issue = self.fill()
        self.assertEqual([(line["indent_line"], line["quantity"]) for line in issue["lines"]],
                         [(loom3.pk, "2.0000"), (loom5.pk, "3.0000")])
        second = issue["lines"][1]["id"]
        self.assertEqual(self.store_staff.delete(f"/api/inventory/store-issue-lines/{second}/").status_code, 204)
        url = "/api/inventory/store-issue-lines/"
        by_item = self.store_staff.post(url, {"issue": issue["id"], "item": self.oil.pk, "quantity": "3"},
                                        format="json")
        self.assertEqual((by_item.status_code, list(by_item.json())), (400, ["indent_line"]))
        elsewhere = self.store_staff.post(url, {"issue": issue["id"], "indent_line": self.indent("1").lines.get().pk,
                                                "quantity": "1"}, format="json")
        self.assertEqual((elsewhere.status_code, list(elsewhere.json())), (400, ["indent_line"]))
        added = self.store_staff.post(url, {"issue": issue["id"], "indent_line": loom5.pk, "quantity": "3",
                                            "lot": None, "bin": None, "notes": ""}, format="json")
        self.assertEqual(added.status_code, 201, added.content)
        self.assertEqual((added.json()["item"], added.json()["indent_line"]), (self.oil.pk, loom5.pk))
        posted = self.store_staff.post(f"/api/inventory/store-issues/{issue['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual((self.oil.on_hand_at(self.store), self.balance(self.lubricants)), (D("5"), D("500.00")))

    def test_its_charge_does_not_change(self):
        issue = self.fill()
        url = f"/api/inventory/store-issues/{issue['id']}/"
        for field, value in (("expense_account", self.power.pk), ("cost_centre", self.printing.pk)):
            changed = self.store_staff.patch(url, {field: value}, format="json")
            self.assertEqual(changed.status_code, 400, changed.content)
            self.assertIn(field, changed.json())
        self.assertEqual((StoreIssue.objects.get(pk=issue["id"]).expense_account, self.balance(self.power)),
                         (self.lubricants, D("0")))

    def test_an_indent_with_no_centre_is_filled_with_none(self):
        """Approved with no cost centre, its department given one since: the fill takes the indent's, none."""
        Department.objects.filter(pk=self.maint.pk).update(centre=None)
        bare = Indent.objects.create(indent_date=TODAY, department=Department.objects.get(pk=self.maint.pk),
                                     warehouse=self.store, expense_account=self.lubricants)
        IndentLine.objects.create(indent=bare, item=self.oil, quantity=D("1"))
        bare.approve(by=self.boss)
        Department.objects.filter(pk=self.maint.pk).update(centre=self.loom_shed)
        issue = StoreIssue.from_indent(Indent.objects.get(pk=bare.pk), self.ganesh)
        self.assertIsNone(issue.cost_centre_id)

    def test_a_line_the_indent_did_not_ask_for_is_refused(self):
        issue = self.fill()
        added = self.store_staff.post("/api/inventory/store-issue-lines/", {
            "issue": issue["id"], "item": self.thread.pk, "quantity": "2"}, format="json")
        self.assertEqual(added.status_code, 400, added.content)
        self.assertIn("did not ask for THREAD-PE", str(added.json()))
        # A line the indent did ask for answers to its line, held to what is still to issue.
        StoreIssueLine.objects.filter(issue_id=issue["id"]).delete()
        again = self.store_staff.post("/api/inventory/store-issue-lines/", {
            "issue": issue["id"], "item": self.oil.pk, "quantity": "4"}, format="json")
        self.assertEqual(again.status_code, 201, again.content)
        self.assertEqual(again.json()["indent_line"], self.indent_for.lines.get().pk)
        posted = self.store_staff.post(f"/api/inventory/store-issues/{issue['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual((self.balance(self.lubricants, self.loom_shed), self.balance(self.power)),
                         (D("400.00"), D("0")))

    def test_an_indent_changed_since_holds_the_draft_to_what_it_now_approves(self):
        issue = StoreIssue.objects.get(pk=self.fill()["id"])
        indent = Indent.objects.get(pk=self.indent_for.pk)
        indent.withdraw()
        indent = Indent.objects.get(pk=indent.pk)
        indent.expense_account = self.power
        indent.save()
        indent.approve(by=self.boss)
        with self.assertRaisesMessage(ValidationError, "Power and fuel as its expense account"):
            StoreIssue.objects.get(pk=issue.pk).post(by=self.boss)
        self.assertEqual((self.shelf()[0], self.balance(self.lubricants)), (D("10"), D("0")))
        # A line slipped in below the screen, with no indent line, is refused when it posts.
        StoreIssue.objects.filter(pk=issue.pk).update(expense_account=self.power)
        StoreIssueLine.objects.bulk_create([StoreIssueLine(issue=issue, item=self.thread, uom=self.litre,
                                                           quantity=D("2"))])
        with self.assertRaisesMessage(ValidationError, "did not ask for the line of THREAD-PE"):
            StoreIssue.objects.get(pk=issue.pk).post(by=self.boss)


class NobodyApprovesTheirOwnIndent(TheFlowThroughTheApiAsThePeopleWhoDoIt):
    """
    O754, the 24 December drive (inv1): suresh, a Line Manager, raised an indent and approved it himself, and its
    issue then posted with no approval at all. Now the indent asks core's one rule (check_not_raised_by), counting
    the person it asks for, as purchasing's requisition does.
    """

    test_raise_approve_fill_post_pass_and_return = None

    def raise_one(self, client):
        made = client.post("/api/inventory/indents/", {
            "indent_date": str(TODAY), "department": self.maint.pk, "warehouse": self.store.pk,
            "expense_account": self.lubricants.pk, "machine": "LOOM-03"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        line = client.post("/api/inventory/indent-lines/", {"indent": made.json()["id"], "item": self.oil.pk,
                                                            "quantity": "1"}, format="json")
        self.assertEqual(line.status_code, 201, line.content)
        return f"/api/inventory/indents/{made.json()['id']}/"

    def test_the_raiser_does_not_approve_it(self):
        suresh, other = self.login("suresh", "Line Manager"), self.login("other", "Line Manager")
        url = self.raise_one(suresh)
        refused = suresh.post(url + "approve/")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("suresh raised or changed", str(refused.json()))
        self.assertEqual(suresh.get(url).json()["status"], "draft")
        approved = other.post(url + "approve/")
        self.assertEqual(approved.json()["status"], "approved", approved.content)

    def test_nor_the_person_it_asks_for(self):
        foreman, head = self.login("foreman", "Maintenance"), self.login("head", "Line Manager")
        self.ganesh.user = User.objects.get(username="head")
        self.ganesh.save()
        url = self.raise_one(foreman)
        self.assertEqual(foreman.patch(url, {"requested_by": self.ganesh.pk}, format="json").status_code, 200)
        refused = head.post(url + "approve/")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("head raised or changed", str(refused.json()))
