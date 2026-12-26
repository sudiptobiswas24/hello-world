"""
The plant's rules (apps/core/rules.py, L10): when something happens to a kind of record and every condition holds,
tell a role (after commit), set a field or plan a follow-up (inside the event's transaction); never from a rule's own
change. Scenarios R1 to R16 in calc_w2-plat/part2/scenarios.py, on the sales side: an invoice is made and posted, a
lead is made and changed.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from rest_framework.test import APIClient

from apps.core import rules
from apps.core.chatter import FollowUp
from apps.core.history import EventKind, RecordEvent
from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.core.notifications import Notification
from apps.core.rules import Rule, RuleRun, conditions_hold
from apps.sales.crm import Lead
from apps.sales.models import Invoice, SalesOrder, SalesOrderLine, SalesRep
from apps.sales.tests_base import SalesTestCase


def kind(model):
    return ContentType.objects.get_for_model(model)


class RulesTestCase(SalesTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        # The class's rules are rolled back with it: nothing is watched now, said without asking the database, so
        # the next test's first save asks nothing more than it did (rules.SEEN_FOR).
        rules.forget_watched(known=set())

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.keeper = User.objects.create_user("keeper")
        self.keeper.groups.add(Group.objects.get(name="Controller"))
        # Whoever sets up a rule reads what it watches and changes what it sets (review F4): the Controller keeps the
        # rules and reads no leads nor changes invoices, so the rules here are set up by one who also does.
        self.setter = User.objects.create_user("setter")
        self.setter.groups.add(*Group.objects.filter(name__in=["Controller", "Sales Manager", "AR Manager"]))
        self.ar_manager = User.objects.create_user("arm")
        self.ar_manager.groups.add(Group.objects.get(name="AR Manager"))
        # Whoever a follow-up is for must be able to open the record (FollowUp.save): the clerk reads every lead.
        self.clerk = User.objects.create_user("clerk")
        self.clerk.groups.add(Group.objects.get(name="Sales Manager"))
        self.rep2 = Party.objects.create(code="E-2", name="Imran")
        PartyRoleAssignment.objects.create(party=self.rep2, role=PartyRole.EMPLOYEE)
        SalesRep.objects.create(party=self.rep2)  # a lead's owner is an active sales rep (crm._check_owner)

    def rule(self, **values):
        values.setdefault("name", "A rule")
        return Rule.objects.create(created_by=self.setter, updated_by=self.setter, **values)

    def runs(self, rule):
        return list(RuleRun.objects.filter(rule=rule).order_by("pk").values_list("done", "words"))


class RefusedRulesTests(RulesTestCase):
    def test_r1_to_r6_a_rule_that_could_not_do_what_it_says_is_refused_beside_its_box(self):
        role = Group.objects.get(name="AR Manager")
        cases = [
            ("R1", dict(model=kind(Invoice), event="created", action="set", set_field="invoice_date",
                        set_value="2026-03-05"), "set_field",
             "A rule sets only what a list sets on many rows at once: sales_rep, reference on an invoice."),
            ("R2", dict(model=kind(Invoice), event="changed", action="notify", notify_role=role), "field",
             "Say which field's change sets the rule off."),
            ("R3", dict(model=kind(Lead), event="posted", action="notify", notify_role=role), "event",
             "A lead is never posted; choose another event."),
            ("R4", dict(model=kind(Invoice), event="posted", action="notify"), "notify_role", "Choose the role to tell."),
            ("R6", dict(model=kind(Invoice), event="posted", action="follow_up", message="Ring them"), "follow_up_to",
             "Say whom the follow-up is for: the record's own person or a login."),
            # A rep that is not there would be refused only at the commit, taking the person's own change with it.
            ("R1b", dict(model=kind(Invoice), event="created", action="set", set_field="sales_rep", set_value="999999"),
             "set_value", "No party has the id 999999."),
        ]
        for case, values, box, words in cases:
            with self.subTest(case), self.assertRaises(ValidationError) as refused:
                self.rule(**values)
            self.assertEqual(refused.exception.message_dict[box], [words])
        with self.assertRaises(ValidationError) as refused:
            self.rule(model=kind(Invoice), event="posted", action="notify", notify_role=role,
                      conditions=[{"field": "colour", "op": "is", "value": "red"}])
        self.assertIn("conditions", refused.exception.message_dict)
        self.assertEqual(Rule.objects.count(), 0)

    def test_r7_r8_a_rule_that_has_run_is_switched_off_not_deleted_or_turned_into_another(self):
        rule = self.rule(model=kind(Invoice), event="created", action="set", set_field="reference", set_value="CHECK")
        self.make_order().create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 2))
        self.assertEqual(len(self.runs(rule)), 1)
        with self.assertRaisesMessage(ValidationError, "has run; switch it off rather than delete it"):
            rule.delete()
        rule.event = "posted"
        with self.assertRaisesMessage(ValidationError, "has run, and its runs are runs of what it was"):
            rule.save()
        rule.refresh_from_db()
        rule.active, rule.name = False, "Checked, no longer"
        rule.save()  # switching it off, renaming it: allowed


class SettingAFieldTests(RulesTestCase):
    def test_r10_set_inside_the_events_transaction_its_line_naming_the_rule(self):
        rule = self.rule(name="Unassigned invoices to Imran", model=kind(Invoice), event="created", action="set",
                         set_field="sales_rep", set_value=str(self.rep2.pk),
                         conditions=[{"field": "sales_rep", "op": "empty"}])
        invoice = self.make_order().create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 2))
        invoice.refresh_from_db()
        self.assertEqual(invoice.sales_rep_id, self.rep2.pk)
        self.assertEqual(self.runs(rule), [(True, "Set sales rep to %d." % self.rep2.pk)])
        line = RecordEvent.objects.get(content_type=kind(Invoice), object_id=invoice.pk, kind=EventKind.UPDATED,
                                       changes__has_key="sales_rep")
        self.assertEqual((line.through, line.who_id), ("rule: Unassigned invoices to Imran", None))

    def test_r10_rolled_back_with_the_event_it_never_happened(self):
        rule = self.rule(model=kind(Invoice), event="created", action="set", set_field="reference", set_value="CHECK")
        order = self.make_order()
        try:
            with transaction.atomic():
                order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 2))
                raise RuntimeError("the clerk's screen fell over")
        except RuntimeError:
            pass
        self.assertEqual((Invoice.objects.filter(sales_order=order).count(), self.runs(rule)), (0, []))

    def test_r12_r13_a_condition_that_fails_or_a_rule_switched_off_does_nothing(self):
        self.rule(model=kind(Invoice), event="created", action="set", set_field="reference", set_value="CHECK",
                  conditions=[{"field": "is_down_payment", "op": "is", "value": "true"}])
        off = self.rule(model=kind(Invoice), event="created", action="set", set_field="reference", set_value="OFF",
                        active=False)
        invoice = self.make_order().create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 2))
        invoice.refresh_from_db()
        self.assertEqual((invoice.reference, RuleRun.objects.count()), ("", 0))
        off.active = True
        off.save()
        second = self.make_order().create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 2))
        second.refresh_from_db()
        self.assertEqual(second.reference, "OFF")

    def test_r14_a_set_the_record_refuses_is_kept_refused_and_the_event_stands(self):
        rule = self.rule(model=kind(Invoice), event="posted", action="set", set_field="reference", set_value="CHECK")
        invoice = self.bill(self.make_order(), on=datetime.date(2026, 3, 2))
        # The invoice in the poster's hands does not carry the refused value either, or its next save would.
        self.assertEqual(invoice.reference, "")
        invoice.refresh_from_db()
        self.assertTrue(invoice.posted)
        self.assertEqual(invoice.reference, "")
        self.assertEqual(self.runs(rule), [
            (False, "Refused: This invoice is posted and immutable. Issue a credit note instead.")])

    def test_r11_two_rules_that_would_chase_each_other_each_run_once(self):
        a = self.rule(name="A", model=kind(Lead), event="changed", field="source", action="set", set_field="owner",
                      set_value=str(self.rep2.pk))
        b = self.rule(name="B", model=kind(Lead), event="changed", field="owner", action="set", set_field="source",
                      set_value="referral")
        lead = Lead.objects.create(company_name="Bharat Cement", source="other")
        lead.source = "exhibition"
        lead.save()
        lead.refresh_from_db()
        # A ran from the person's change; B did not run from A's, so the source stays as the person set it.
        self.assertEqual((lead.owner_id, lead.source), (self.rep2.pk, "exhibition"))
        self.assertEqual((len(self.runs(a)), len(self.runs(b))), (1, 0))


class TellingARoleTests(RulesTestCase):
    def test_r9_told_once_committed_and_never_when_rolled_back(self):
        rule = self.rule(name="Posted invoices", model=kind(Invoice), event="posted", action="notify",
                         notify_role=Group.objects.get(name="AR Manager"), message="An invoice is posted")
        order = self.make_order()
        with self.captureOnCommitCallbacks(execute=True):
            invoice = self.bill(order, on=datetime.date(2026, 3, 2))
        told = Notification.objects.get(user=self.ar_manager)
        self.assertEqual((told.text, told.link), (f"An invoice is posted: {invoice}", f"/open/sales.invoice/{invoice.pk}"))
        self.assertEqual(len(self.runs(rule)), 1)
        other = self.make_order().create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 2))
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    other.post()
                    raise RuntimeError("the bank feed fell over")
            except RuntimeError:
                pass
        self.assertEqual(Notification.objects.filter(user=self.ar_manager).count(), 1)


class PlanningAFollowUpTests(RulesTestCase):
    def test_a_lead_from_an_exhibition_is_followed_up_by_whoever_made_it_in_two_days(self):
        rule = self.rule(name="Exhibition leads", model=kind(Lead), event="created", action="follow_up",
                         conditions=[{"field": "source", "op": "is", "value": "exhibition"}],
                         message="Ring them", follow_up_to="created_by", follow_up_days=2, follow_up_kind="call")
        Lead.objects.create(company_name="Walk-in Traders", source="walk_in", created_by=self.clerk)
        lead = Lead.objects.create(company_name="Bharat Cement", source="exhibition", created_by=self.clerk)
        plan = FollowUp.objects.get()
        from django.utils import timezone

        self.assertEqual((plan.object_id, plan.assigned_to, plan.kind, plan.raised_by_a_rule, plan.due_on),
                         (lead.pk, self.clerk, "call", True, timezone.localdate() + datetime.timedelta(days=2)))
        self.assertEqual(plan.summary, f"Ring them ({lead})")
        self.assertEqual(len(self.runs(rule)), 1)


class ConditionTests(RulesTestCase):
    def test_r15_r16_an_amount_compared_as_the_decimal_it_is(self):
        line = SalesOrderLine(unit_price=Decimal("999999.99"))
        at_least = [{"field": "unit_price", "op": "at_least", "value": "1000000.00"}]
        self.assertFalse(conditions_hold(at_least, line))
        line.unit_price = Decimal("1000000.00")
        self.assertTrue(conditions_hold(at_least, line))


class RulesOnTheScreenTests(RulesTestCase):
    def test_the_controller_sets_one_up_and_others_cannot(self):
        client = APIClient()
        client.force_authenticate(self.keeper)
        kinds = client.get("/api/core/rules/kinds/").data
        invoice_kind = next(row for row in kinds["kinds"] if row["model"] == "sales.invoice")
        self.assertEqual([row[0] for row in invoice_kind["events"]], ["created", "posted", "changed"])
        self.assertEqual([row["key"] for row in invoice_kind["settable"]], ["sales_rep", "reference"])
        made = client.post("/api/core/rules/", {"name": "Posted invoices", "model": invoice_kind["id"],
                                                "event": "posted", "action": "notify",
                                                "notify_role": Group.objects.get(name="AR Manager").pk,
                                                "message": "Posted"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        refused = client.patch(f"/api/core/rules/{made.data['id']}/",
                               {"conditions": [{"field": "colour", "op": "is", "value": "red"}]}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("conditions", refused.data)
        other = APIClient()
        other.force_authenticate(self.ar_manager)
        self.assertEqual(other.post("/api/core/rules/", {"name": "Mine"}, format="json").status_code, 403)


class WhoMaySetUpARuleTests(RulesTestCase):
    """Review F4: a rule does what whoever sets it up may, and tells only a role that may read what it is about."""

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_p5_a_controller_who_reads_no_leads_sets_up_no_rule_on_them(self):
        self.assertFalse(self.keeper.has_perm("sales.view_lead"))
        answer = self.client_for(self.keeper).post("/api/core/rules/", {
            "name": "Every lead to Imran", "model": kind(Lead).pk, "event": "created", "action": "set",
            "set_field": "owner", "set_value": str(self.rep2.pk)}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertEqual(answer.data["model"], ["keeper may not read leads; a rule tells whoever sets it up which of "
                                                "them it ran on, and so what its conditions found in them."])
        self.assertFalse(Rule.objects.exists())
        lead = Lead.objects.create(company_name="Ambuja Cement")
        self.assertIsNone(Lead.objects.get(pk=lead.pk).owner_id)

    def test_a_controller_who_changes_no_invoices_sets_none_of_their_fields(self):
        self.assertTrue(self.keeper.has_perm("sales.view_invoice"))
        self.assertFalse(self.keeper.has_perm("sales.change_invoice"))
        answer = self.client_for(self.keeper).post("/api/core/rules/", {
            "name": "Every invoice to Imran", "model": kind(Invoice).pk, "event": "created", "action": "set",
            "set_field": "sales_rep", "set_value": str(SalesRep.objects.get(party=self.rep2).pk)}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertEqual(answer.data["set_field"], ["keeper may not change invoices; a rule sets only what whoever "
                                                    "sets it up may."])

    def test_a_role_told_of_a_record_reads_its_kind(self):
        guard = Group.objects.get(name="Security Guard")
        self.assertFalse(guard.permissions.filter(codename="view_invoice").exists())
        answer = self.client_for(self.keeper).post("/api/core/rules/", {
            "name": "Posted invoices to the gate", "model": kind(Invoice).pk, "event": "posted", "action": "notify",
            "notify_role": guard.pk, "message": "Posted"}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertEqual(answer.data["notify_role"], ["Security Guard may not read invoices; each of its people would "
                                                      "be told of one and sent to it. Choose a role that may."])

    def test_the_runs_name_only_records_their_reader_may_read(self):
        rule = self.rule(name="Exhibition leads", model=kind(Lead), event="created", action="follow_up",
                         message="Ring them", follow_up_to="created_by", follow_up_days=2, follow_up_kind="call")
        Lead.objects.create(company_name="Ambuja Cement", created_by=self.clerk)
        self.assertEqual(len(self.runs(rule)), 1)
        read = self.client_for(self.keeper).get("/api/core/rule-runs/").data
        self.assertEqual(read.get("results", read) if isinstance(read, dict) else read, [])
        admin = User.objects.create_superuser("root")
        read = self.client_for(admin).get("/api/core/rule-runs/").data
        rows = read.get("results", read) if isinstance(read, dict) else read
        self.assertEqual([row["record"] for row in rows], [str(Lead.objects.get())])


class WhereARuleLinksTests(RulesTestCase):
    def test_p4_a_notification_of_an_order_links_to_the_kind_the_application_opens(self):
        # Review F5: the link was the API's path, /sales/sales-orders/1, which no screen is at. The application's
        # /open/ route finds the screen for the kind: sales.salesorder opens /sales/orders/<id> (registry.test.ts).
        role = Group.objects.get(name="Sales Manager")
        Rule.objects.create(name="New orders", model=kind(SalesOrder), event="created", action="notify",
                            notify_role=role, message="An order", created_by=self.setter, updated_by=self.setter)
        with self.captureOnCommitCallbacks(execute=True):
            order = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 3, 2),
                                              currency=self.usd)
        self.assertEqual(Notification.objects.get(user=self.clerk).link, f"/open/sales.salesorder/{order.pk}")

    def test_a_follow_up_a_rule_plans_links_the_same_way(self):
        self.rule(name="Exhibition leads", model=kind(Lead), event="created", action="follow_up",
                  message="Ring them", follow_up_to="created_by", follow_up_days=2, follow_up_kind="call")
        lead = Lead.objects.create(company_name="Bharat Cement", created_by=self.clerk)
        self.assertEqual(FollowUp.objects.get().link, f"/open/sales.lead/{lead.pk}")


class ItsPeopleAskedAgainTests(RulesTestCase):
    """
    O866: a follow-up's login is asked as the rule is saved; O868: a rule's people are asked again each time it runs;
    O869: a rule is listed only to whoever may read the kind it watches; O864: counted in the list's own query.
    """

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    # Refusals first.
    def test_o866_a_follow_up_for_a_login_who_cannot_open_the_kind_is_refused_when_set_up(self):
        stores = User.objects.create_user("stores")
        stores.groups.add(Group.objects.get(name="Warehouse Staff"))
        self.assertFalse(stores.has_perm("sales.view_lead"))
        answer = self.client_for(self.setter).post("/api/core/rules/", {
            "name": "Every lead to stores", "model": kind(Lead).pk, "event": "created", "action": "follow_up",
            "message": "Ring them", "follow_up_login": stores.pk, "follow_up_kind": "call"}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertEqual(answer.data["follow_up_login"], ["stores may not read leads, so cannot open one to follow it "
                                                          "up. Choose a login that may."])
        gone = User.objects.create_user("gone", is_active=False)
        gone.groups.add(Group.objects.get(name="Sales Manager"))
        with self.assertRaises(ValidationError) as refused:
            self.rule(model=kind(Lead), event="created", action="follow_up", message="Ring them",
                      follow_up_login=gone, follow_up_kind="call")
        self.assertIn("gone no longer signs in", str(refused.exception))
        self.assertFalse(Rule.objects.exists())
        # A login who reads leads is taken, and the follow-up is planned for them.
        made = self.client_for(self.setter).post("/api/core/rules/", {
            "name": "Every lead to the clerk", "model": kind(Lead).pk, "event": "created", "action": "follow_up",
            "message": "Ring them", "follow_up_login": self.clerk.pk, "follow_up_kind": "call"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        Lead.objects.create(company_name="Ambuja Cement")
        self.assertEqual(FollowUp.objects.get().assigned_to, self.clerk)

    def test_o868_a_rule_whose_maker_lost_the_right_to_change_leads_sets_no_more(self):
        maker = User.objects.create_user("maker")
        maker.groups.add(Group.objects.get(name="Sales Manager"))
        self.assertTrue(maker.has_perm("sales.change_lead"))
        rule = Rule.objects.create(name="Every lead to Imran", model=kind(Lead), event="created", action="set",
                                   set_field="owner", set_value=str(self.rep2.pk), created_by=maker, updated_by=maker)
        first = Lead.objects.create(company_name="Ambuja Cement")
        self.assertEqual(Lead.objects.get(pk=first.pk).owner_id, self.rep2.pk)
        from django.contrib.auth.models import Permission

        reader = Group.objects.create(name="Lead reader")
        reader.permissions.add(Permission.objects.get(codename="view_lead", content_type__app_label="sales"))
        maker.groups.clear()
        maker.groups.add(reader)
        maker = User.objects.get(pk=maker.pk)  # its permissions read afresh
        self.assertFalse(maker.has_perm("sales.change_lead"))
        second = Lead.objects.create(company_name="Bharat Cement")
        self.assertIsNone(Lead.objects.get(pk=second.pk).owner_id)
        self.assertEqual(self.runs(rule), [
            (True, f"Set owner to {self.rep2.pk}."),
            (False, "Refused: maker may not change leads; a rule sets only what whoever sets it up may.")])

    def test_o868_a_role_that_lost_the_right_to_read_the_kind_is_told_nothing(self):
        role = Group.objects.create(name="Desk")
        from django.contrib.auth.models import Permission

        role.permissions.add(Permission.objects.get(codename="view_lead", content_type__app_label="sales"))
        desk = User.objects.create_user("desk")
        desk.groups.add(role)
        rule = self.rule(name="Leads to the desk", model=kind(Lead), event="created", action="notify",
                         notify_role=role, message="New lead")
        role.permissions.clear()
        with self.captureOnCommitCallbacks(execute=True):
            Lead.objects.create(company_name="Ambuja Cement")
        self.assertFalse(Notification.objects.filter(user=desk).exists())
        self.assertEqual(self.runs(rule), [(False, "Refused: Desk may not read leads; each of its people would be told "
                                                   "of one and sent to it. Choose a role that may.")])

    def test_o869_a_rule_on_a_kind_its_reader_may_not_read_is_not_listed(self):
        on_leads = self.rule(name="Exhibition leads", model=kind(Lead), event="created", action="follow_up",
                             conditions=[{"field": "source", "op": "is", "value": "exhibition"}],
                             message="Ring them", follow_up_to="created_by", follow_up_kind="call")
        on_invoices = self.rule(name="Posted invoices", model=kind(Invoice), event="posted", action="notify",
                                notify_role=Group.objects.get(name="AR Manager"), message="Posted")
        self.assertFalse(self.keeper.has_perm("sales.view_lead"))
        listed = self.client_for(self.keeper).get("/api/core/rules/").json()
        self.assertEqual([row["name"] for row in listed], ["Posted invoices"])
        self.assertEqual(self.client_for(self.keeper).get(f"/api/core/rules/{on_leads.pk}/").status_code, 404)
        self.assertEqual(self.client_for(self.keeper).get(f"/api/core/rules/{on_invoices.pk}/").status_code, 200)
        listed = self.client_for(self.setter).get("/api/core/rules/").json()
        self.assertEqual([row["name"] for row in listed], ["Exhibition leads", "Posted invoices"])

    def test_o864_the_lists_count_in_their_own_query(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from apps.core.approval_stages import ApprovalStage

        client = self.client_for(User.objects.create_superuser("root"))

        def queries(path):
            with CaptureQueriesContext(connection) as seen:
                self.assertEqual(client.get(path).status_code, 200)
            return len(seen)

        order = kind(SalesOrder)
        ApprovalStage.objects.create(document=order, sequence=1, name="Sales head",
                                     role=Group.objects.get(name="Sales Manager"))
        self.rule(name="Rule 1", model=kind(Invoice), event="posted", action="notify",
                  notify_role=Group.objects.get(name="AR Manager"))
        one_stage, one_rule = queries("/api/core/approval-stages/"), queries("/api/core/rules/")
        for n in (2, 3):
            ApprovalStage.objects.create(document=order, sequence=n, name=f"Stage {n}",
                                         role=Group.objects.get(name="AR Manager"))
            self.rule(name=f"Rule {n}", model=kind(Invoice), event="posted", action="notify",
                      notify_role=Group.objects.get(name="AR Manager"))
        self.assertEqual(queries("/api/core/approval-stages/"), one_stage)
        self.assertEqual(queries("/api/core/rules/"), one_rule)
        rows = client.get("/api/core/approval-stages/").json()
        self.assertEqual([row["approvals"] for row in rows], [0, 0, 0])
        self.assertEqual([row["runs"] for row in client.get("/api/core/rules/").json()], [0, 0, 0])
