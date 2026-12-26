"""
L27: a recipe proposed from what a closed run used (calc_w2-mfg/l27_bom_from_run.py). Tape 1000 den per 100 kg,
each line 3% waste. The run drew 800 kg virgin (20 back), 150 regrind, 90 filler and 20 colour, and made 1,000 kg:
the proposal's nets are 75.66, 14.55, 8.73 and 1.94, so each line's gross for 100 kg is what the run used for 100 kg.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .bom_from_run import propose_from_run
from .changes import BomChangeOrder
from .orders import IssueDirection
from .tests_orders import TODAY, RunTestCase

FROM = datetime.date(2026, 6, 15)


class ProposedFromARunTestCase(RunTestCase):
    def setUp(self):
        super().setUp()
        for item, quantity, cost in ((self.virgin, "1000", "100"), (self.regrind, "200", "60"),
                                     (self.filler, "100", "30"), (self.colour, "30", "200")):
            self.stock(item, quantity, cost, lot=self.opening_lots.get(item))

    def used_and_made(self, made="1000"):
        order = self.order("1000")
        order.release(TODAY)
        issue = self.issue(order, [(self.virgin, "800"), (self.regrind, "150"), (self.filler, "90"),
                                   (self.colour, "20")])
        issue.post()
        back = self.issue(order, [(self.virgin, "20", issue.lines.get(item=self.virgin))],
                          direction=IssueDirection.RETURN)
        back.post()
        if made:
            self.produce(order, made).post()
        return order


class WhatAProposalRefusesTests(ProposedFromARunTestCase):
    def test_a_run_still_open_one_that_made_nothing_and_a_change_already_open(self):
        open_run = self.used_and_made()
        with self.assertRaisesMessage(ValidationError, "is released; a recipe is proposed from a closed run"):
            propose_from_run(open_run, FROM)
        nothing = self.order("500")
        nothing.release(TODAY)
        nothing.close(TODAY)
        with self.assertRaisesMessage(ValidationError, "made nothing; there is nothing to propose a recipe from."):
            propose_from_run(nothing, FROM)
        open_run.close(TODAY)
        with self.assertRaisesMessage(ValidationError, "Say the first day output is made to the new version."):
            propose_from_run(open_run, None)
        propose_from_run(open_run, FROM)
        with self.assertRaisesMessage(ValidationError, "already has a change order open"):
            propose_from_run(open_run, FROM)
        self.assertEqual(BomChangeOrder.objects.count(), 1)


class ARecipeFromWhatTheRunUsedTests(ProposedFromARunTestCase):
    def test_each_lines_gross_for_a_batch_is_what_the_run_used_for_one(self):
        run = self.used_and_made()
        run.close(TODAY)
        order = propose_from_run(run, FROM, "Virgin running heavy on line 2")
        self.assertEqual((order.supersedes, order.effective_from, order.status), (self.bom, FROM, "draft"))
        self.assertEqual(order.reason, "Virgin running heavy on line 2")
        self.assertEqual({line.item.sku: (line.quantity, line.waste_percent) for line in order.draft.components.all()},
                         {self.virgin.sku: (Decimal("75.660000"), Decimal("3.000")),
                          self.regrind.sku: (Decimal("14.550000"), Decimal("3.000")),
                          self.filler.sku: (Decimal("8.730000"), Decimal("3.000")),
                          self.colour.sku: (Decimal("1.940000"), Decimal("3.000"))})
        # The version in use is untouched until the engineer applies it; rejected, nothing has changed.
        self.assertEqual(self.bom.components.get(item=self.virgin).quantity, Decimal("75.000000"))
        order.reject(note="Line 2's scale was out; re-weigh first")
        self.assertEqual(self.bom.components.get(item=self.virgin).quantity, Decimal("75.000000"))
        self.assertEqual(propose_from_run(run, FROM).status, "draft")

    def test_a_run_exactly_to_plan_on_a_reject_allowance_proposes_its_recipe_back(self):
        # Review of L27 (calc_w2-mfg/review/l27_reject.py): a recipe's lines are per batch of what comes off the
        # machine, good and rejected, as release scales them on bom.start_for(). A 3% reject allowance starts
        # 1,030.9278 kg for 1,000; the run draws exactly that, makes 1,000 good and scraps 30.9278. Divided by the
        # good alone, every line read 1/0.97 heavier (77.319592 virgin) for a run that matched its recipe. The draw
        # is the requirement at the issue line's four places (797.1092 virgin), hence the last place off 75.
        self.bom.expected_reject_percent = Decimal("3")
        self.bom.save()
        order = self.order("1000")
        order.release(TODAY)
        self.full_issue(order).post()
        self.produce(order, "1000", scrapped="30.9278").post()
        order.close(TODAY)
        change = propose_from_run(order, FROM)
        self.assertEqual({line.item.sku: line.quantity for line in change.draft.components.all()},
                         {self.virgin.sku: Decimal("75.000007"), self.regrind.sku: Decimal("14.999998"),
                          self.filler.sku: Decimal("8.000003"), self.colour.sku: Decimal("1.999996")})
        self.assertEqual(change.draft.expected_reject_percent, Decimal("3"))

    def test_a_line_the_run_drew_none_of_is_left_and_named(self):
        order = self.order("1000")
        order.release(TODAY)
        issue = self.issue(order, [(self.virgin, "800"), (self.regrind, "150"), (self.filler, "90")])
        issue.post()
        self.produce(order, "1000").post()
        order.close(TODAY)
        change = propose_from_run(order, FROM)
        self.assertEqual(change.draft.components.get(item=self.colour).quantity, Decimal("2.000000"))
        self.assertIn(f"drew none of {self.colour.sku}; those lines are left as they were.", change.reason)


class OverTheApiTests(ProposedFromARunTestCase):
    def as_(self, role):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_engineer_proposes_the_supervisor_may_not(self):
        run = self.used_and_made()
        run.close(TODAY)
        url = f"/api/manufacturing/work-orders/{run.pk}/propose-bom/"
        self.assertEqual(self.as_("Production Supervisor").post(url, {"effective_from": "2026-06-15"},
                                                                format="json").status_code, 403)
        engineer = self.as_("Process Engineer")
        self.assertEqual(engineer.post(url, {"effective_from": "soon"}, format="json").status_code, 400)
        made = engineer.post(url, {"effective_from": "2026-06-15", "reason": "From WO actuals"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        change = BomChangeOrder.objects.get(pk=made.data["change_order"])
        self.assertEqual((change.reason, change.draft_id, change.created_by.username),
                         ("From WO actuals", made.data["draft"], "Process_Engineer"))
