"""
O15: every step that reverses or posts an entry on a day it is given asks correction_date(), outside hr and
assets as well. What stays on DATED_ELSEWHERE corrects nothing (a schedule's run) or is dated by a caller that
asks the rule (the exchange difference a returned payment releases).
"""
from django.test import SimpleTestCase


class EveryCorrectionAsksTheRuleTests(SimpleTestCase):
    def test_no_step_is_dated_without_the_rule_and_only_one_is_excepted(self):
        from apps.core.management.commands.audit_invariants import OUR_APPS, Command, app_sources

        self.assertEqual(Command().corrections_dated_without_the_rule(list(OUR_APPS), app_sources()), [])
        self.assertEqual(sorted(Command.DATED_ELSEWHERE), [
            "accounting.RealisedOnItsOwnDay.release_exchange_difference",
            "gst.SelfInvoice.issue",
        ])


class ACorrectionPostedThroughAHelperIsSeenTests(SimpleTestCase):
    """
    O580: corrections_dated_without_the_rule read a step alone, so a step that posted through a shared helper
    (Invoice.withdraw_unearned_discount through settlement.withdraw_discount) was never seen, and the
    withdrawal stood dated before the discount it took back (O256). It follows the helper now.
    """

    HELPER = ("def give_back(document, amount, on_date):\n"
              "    entry = JournalEntry.objects.create(date=on_date, memo='back')\n"
              "    entry.post()\n"
              "    return entry\n")
    DATED_HELPER = ("def give_back(document, amount, on_date):\n"
                    "    on_date = correction_date(on_date, document.taken_on, 'not on', 'taken')\n"
                    "    entry = JournalEntry.objects.create(date=on_date, memo='back')\n"
                    "    entry.post()\n"
                    "    return entry\n")
    STEP = ("from .settlement import give_back\n\n"
            "class Invoice:\n"
            "    def withdraw(self, on_date=None):\n"
            "        return give_back(self, self.discount, on_date or today())\n")

    def findings(self, helper, step=STEP):
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        sources = {"accounting": {Path("apps/accounting/settlement.py"): helper},
                   "sales": {Path("apps/sales/models.py"): step}}
        # The real tree's exemptions read stale against two planted files; only the step is asked about here.
        return [detail.split(" ")[0] for shape, detail in Command().corrections_dated_without_the_rule(
            ["accounting", "sales"], sources) if shape == "correction dated anywhere"]

    def test_a_step_posting_through_an_undated_helper_is_reported(self):
        self.assertEqual(self.findings(self.HELPER), ["sales.Invoice.withdraw"])

    def test_one_through_a_helper_that_asks_the_rule_is_not(self):
        self.assertEqual(self.findings(self.DATED_HELPER), [])

    def test_nor_one_asking_it_through_another_function(self):
        asks = ("def due_on(document, on_date):\n"
                "    return correction_date(on_date, document.taken_on, 'not on', 'taken')\n\n")
        step = self.STEP.replace("on_date or today())", "due_on(self, on_date))")
        self.assertEqual(self.findings(asks + self.HELPER, step), [])

    def test_the_fixed_withdraw_discount_is_no_helper_and_its_callers_are_not_reported(self):
        from apps.core.management.commands.audit_invariants import OUR_APPS, Command, app_sources

        sources = app_sources()
        self.assertNotIn("withdraw_discount", Command()._posting_helpers(sources))
        self.assertIn("withdraw_discount", Command()._rule_askers(sources))
        found = " ".join(detail for _shape, detail in Command().corrections_dated_without_the_rule(
            list(OUR_APPS), sources))
        self.assertNotIn("withdraw_unearned_discount", found)


class TheAuditSeesTheUtcDayOfAnyMomentTests(SimpleTestCase):
    """O246: greenwich_dates reports .date() of an aware moment handed in, not only now().date()."""

    def findings(self, text):
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        return [detail.split(" ")[0] for _shape, detail in Command().greenwich_dates(
            ["gst"], {"gst": {Path("apps/gst/example.py"): text}})]

    def test_an_acknowledgement_s_date_is_reported_and_the_plants_day_of_it_is_not(self):
        handed_in = ("def acknowledged(answer):\n"
                     "    moment = parse_datetime(answer['AckDt'])\n"
                     "    return moment.date()\n")
        self.assertEqual(self.findings(handed_in), ["gst/example.py:3"])
        self.assertEqual(self.findings("def day():\n    return timezone.now().date()\n"), ["gst/example.py:2"])
        for passes in ("def acknowledged(moment):\n    return timezone.localtime(moment).date()\n",
                       "def parsed(text):\n    return datetime.datetime.strptime(text, '%d/%m/%Y').date()\n",
                       "def day(moment):\n    if timezone.is_aware(moment):\n        moment = timezone.localtime(moment)\n"
                       "    return moment.date()\n",
                       "def said():\n    '''Never posted_at.date(): the UTC day.'''\n    return 1\n"):
            self.assertEqual(self.findings(passes), [], passes)

    def test_the_code_as_it_stands_takes_no_utc_day(self):
        from apps.core.management.commands.audit_invariants import OUR_APPS, Command, app_sources

        self.assertEqual(Command().greenwich_dates(list(OUR_APPS), app_sources()), [])


class TheAuditFollowsTheShelfAndTheRateTests(SimpleTestCase):
    """O40: per_unit_withdrawal_rates asks average_cost_at and inventory/models.py; shelf_read_before_lock
    follows calls within a module."""

    @staticmethod
    def sources(label, name, text):
        from pathlib import Path

        return {label: {Path(f"apps/{label}/{name}"): text}}

    def test_a_withdrawal_at_the_average_is_reported_in_inventory_models_too(self):
        from apps.core.management.commands.audit_invariants import Command

        text = ("class Item:\n    def write_down(self, warehouse, quantity):\n"
                "        return quantity * self.average_cost_at(warehouse)\n")
        found = Command().per_unit_withdrawal_rates(["inventory"], self.sources("inventory", "models.py", text))
        self.assertEqual([detail.split(" ")[0] for _shape, detail in found], ["inventory/models.py:3"])
        handed_on = text.replace("write_down", "average_cost")
        self.assertEqual(Command().per_unit_withdrawal_rates(
            ["inventory"], self.sources("inventory", "models.py", handed_on)), [])

    def test_a_read_then_a_helper_that_locks_is_reported(self):
        from apps.core.management.commands.audit_invariants import Command

        text = ("def hold(item):\n    lock_position(item)\n\n"
                "class Delivery:\n    def post(self, item):\n        if item.on_hand_at(1) < 10:\n"
                "            raise ValueError\n        hold(item)\n")
        found = Command().shelf_read_before_lock(["sales"], self.sources("sales", "deliveries.py", text))
        self.assertEqual([detail.split(" ")[0] for _shape, detail in found], ["sales/deliveries.py:Delivery.post"])
        locked_first = text.replace("        if item.on_hand_at(1) < 10:\n            raise ValueError\n        hold(item)\n",
                                    "        hold(item)\n        if item.on_hand_at(1) < 10:\n            raise ValueError\n")
        self.assertEqual(Command().shelf_read_before_lock(["sales"], self.sources("sales", "deliveries.py", locked_first)),
                         [])

    def test_the_tree_as_it_stands_names_every_rate_and_read_it_keeps(self):
        from apps.core.management.commands.audit_invariants import OUR_APPS, Command, app_sources

        sources = app_sources()
        self.assertEqual(Command().per_unit_withdrawal_rates(list(OUR_APPS), sources)
                         + Command().shelf_read_before_lock(list(OUR_APPS), sources), [])


class TheAuditFollowsACallIntoAnotherModuleTests(SimpleTestCase):
    """O259: shelf_read_before_lock and per_unit_withdrawal_rates follow a call into another module where the
    text says which function it means; an object's method it cannot tell is not guessed at."""

    HOLDING = ("def hold(item):\n    lock_positions([(item, 1)])\n\n"
               "class Shelf:\n    @staticmethod\n    def hold(item):\n        lock_position(item, 1)\n\n"
               "class Issue:\n    def post(self):\n        lock_positions([])\n")
    RATES = "def shelf_rate(item, warehouse):\n    return item.average_cost_at(warehouse)\n"

    @staticmethod
    def sources(other, text):
        from pathlib import Path

        inventory = {Path("apps/inventory/__init__.py"): "", Path("apps/inventory/holding.py"): other}
        return {"inventory": inventory, "sales": {Path("apps/sales/__init__.py"): "",
                                                  Path("apps/sales/deliveries.py"): text}}

    def shelf(self, text):
        from apps.core.management.commands.audit_invariants import Command

        return [detail.split(" ")[0] for _shape, detail in Command().shelf_read_before_lock(
            ["inventory", "sales"], self.sources(self.HOLDING, text))]

    def rates(self, text):
        from apps.core.management.commands.audit_invariants import Command

        return [detail.split(" ")[0] for _shape, detail in Command().per_unit_withdrawal_rates(
            ["inventory", "sales"], self.sources(self.RATES, text))]

    def test_a_read_then_a_lock_in_another_module_is_reported_however_the_lock_is_named(self):
        read = "        if item.on_hand_at(1) < 10:\n            raise ValueError\n"
        for imported, held in (
                ("from apps.inventory.holding import hold", "hold(item)"),
                ("from apps.inventory.holding import hold as keep", "keep(item)"),
                ("from apps.inventory import holding", "holding.hold(item)"),
                ("import apps.inventory.holding as holding", "holding.hold(item)"),
                ("from apps.inventory.holding import Shelf", "Shelf.hold(item)"),
                ("from apps.inventory.holding import Issue",
                 "issue = Issue.objects.create(item=item)\n        issue.post()"),
                ("from apps.inventory.holding import Issue", "issue = Issue()\n        issue.post()")):
            text = f"class Delivery:\n    def post(self, item):\n        {imported}\n{read}        {held}\n"
            self.assertEqual(self.shelf(text), ["sales/deliveries.py:Delivery.post"], text)
            locked_first = f"class Delivery:\n    def post(self, item):\n        {imported}\n        {held}\n{read}"
            self.assertEqual(self.shelf(locked_first), [], locked_first)

    def test_a_call_it_cannot_tell_is_not_guessed_at(self):
        for held in ("thing.hold(item)",  # an object handed in: which hold is not told
                     "issue = Issue()\n        issue = other\n        issue.post()",  # bound twice
                     "self.hold(item)"):
            text = ("from apps.inventory.holding import Issue\n\nclass Delivery:\n    def post(self, item, thing, other):\n"
                    f"        if item.on_hand_at(1) < 10:\n            raise ValueError\n        {held}\n")
            self.assertEqual(self.shelf(text), [], held)

    def test_a_helper_of_another_module_that_hands_a_rate_on_is_reported_where_it_is_multiplied_up(self):
        for imported, asked in (("from apps.inventory.holding import shelf_rate", "shelf_rate(item, 1)"),
                                ("from apps.inventory import holding", "holding.shelf_rate(item, 1)")):
            text = f"{imported}\n\ndef write_off(item, quantity):\n    return quantity * {asked}\n"
            self.assertEqual(self.rates(text), ["inventory/holding.py:2", "sales/deliveries.py:4"], text)
        # Asked of an object, the name alone does not say it is the helper in inventory.
        self.assertEqual(self.rates("def write_off(item, q, x):\n    return q * x.shelf_rate(item, 1)\n"),
                         ["inventory/holding.py:2"])
        # A helper that asks a rate and does not return it hands nothing on.
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        kept = "def note(item):\n    item.seen = item.average_cost_at(1)\n    return item\n"
        found = Command().per_unit_withdrawal_rates(["inventory", "sales"], {
            "inventory": {Path("apps/inventory/holding.py"): kept},
            "sales": {Path("apps/sales/deliveries.py"): "from apps.inventory.holding import note\n\n"
                                                       "def f(item):\n    return note(item)\n"}})
        self.assertEqual([detail.split(" ")[0] for _shape, detail in found], ["inventory/holding.py:2"])


    def test_a_roll_issued_at_a_figure_read_before_its_shelf_is_held_is_reported(self):
        """O525: _issue_roll read the roll's on hand, and issue.post() held the shelf only after."""
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command, app_sources

        labels = ["core", "inventory", "manufacturing"]
        sources = {label: dict(texts) for label, texts in app_sources().items() if label in labels}
        path = Path("apps/manufacturing/process_rolls.py")
        held = "    lock_rows(run)\n    lock_positions([(lot.item, warehouse)])\n    on_hand = lot.on_hand_at(warehouse)\n"
        self.assertEqual(sources["manufacturing"][path].count(held), 1)
        self.assertEqual(Command().shelf_read_before_lock(labels, sources), [])
        sources["manufacturing"][path] = sources["manufacturing"][path].replace(
            held, "    on_hand = lot.on_hand_at(warehouse)\n")
        self.assertEqual([detail.split(" ")[0] for _shape, detail in Command().shelf_read_before_lock(labels, sources)],
                         ["manufacturing/process_rolls.py:_issue_roll"])


class TheAuditSeesAReleasedRunAskedUnheldTests(SimpleTestCase):
    """O46: unlocked_open_runs reports a run's status compared to RELEASED, not only is_open()."""

    def findings(self, text):
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        return [detail.split(" ")[0] for _shape, detail in Command().unlocked_open_runs(
            ["manufacturing"], {"manufacturing": {Path("apps/manufacturing/example.py"): text}})]

    def test_a_clock_that_reads_released_unheld_is_reported_and_one_holding_it_is_not(self):
        unheld = ("class Clock:\n    def void(self):\n"
                  "        if self.work_order.status != WorkOrderStatus.RELEASED:\n            raise ValueError\n")
        self.assertEqual(self.findings(unheld), ["manufacturing/example.py:3"])
        held = unheld.replace("        if self.work_order", "        lock_rows(self.work_order)\n        if self.work_order")
        self.assertEqual(self.findings(held), [])

    def test_the_tree_as_it_stands_names_every_run_it_asks_unheld(self):
        from apps.core.management.commands.audit_invariants import OUR_APPS, Command, app_sources

        self.assertEqual(Command().unlocked_open_runs(list(OUR_APPS), app_sources()), [])


class TheAuditReadsCodeNotWordsTests(SimpleTestCase):
    """O212: reported_without_the_period follows the names a function's code uses, not its docstring's words."""

    def findings(self, body):
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        sources = {"gst": {Path("apps/gst/example.py"): "from apps.manufacturing.example import tally\n"},
                   "manufacturing": {Path("apps/manufacturing/example.py"): body}}
        return [detail for _shape, detail in Command().reported_without_the_period(["gst", "manufacturing"], sources)]

    def test_a_word_in_a_docstring_reaches_no_model_and_the_same_name_in_code_does(self):
        said = 'def tally(roll):\n    """How much was made."""\n    return 1\n'
        used = "def tally(roll):\n    return roll.made\n"
        self.assertEqual(self.findings(said), [])
        self.assertTrue(any("ProcessRoll" in detail for detail in self.findings(used)), self.findings(used))


class TheAuditSeesARunUnderAnyNameTests(SimpleTestCase):
    """O46 review F3: a run's status against WorkOrderStatus.RELEASED is asked of any receiver; a lot's release
    status and a run's own serialised method are not."""

    def findings(self, text):
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        return [detail.split(" ")[0] for _shape, detail in Command().unlocked_open_runs(
            ["manufacturing"], {"manufacturing": {Path("apps/manufacturing/example.py"): text}})]

    def test_wo_is_reported_and_a_lots_release_or_a_serialised_close_is_not(self):
        self.assertEqual(self.findings("def f(wo):\n    return wo.status == WorkOrderStatus.RELEASED\n"),
                         ["manufacturing/example.py:2"])
        for near_miss in ("def f(lot):\n    return lot.status == ReleaseStatus.RELEASED\n",
                          "class WorkOrder:\n    @serialised('status')\n    def close(self):\n"
                          "        return self.status != WorkOrderStatus.RELEASED\n",
                          "def f(wo):\n    lock_rows(wo)\n    return wo.status == WorkOrderStatus.RELEASED\n"):
            self.assertEqual(self.findings(near_miss), [], near_miss)


class AnAwarenessQuestionExcusesOnlyItsOwnMomentTests(SimpleTestCase):
    """O246 review F4: is_aware(a) excuses a.date() and what is worked from a, never b.date()."""

    def findings(self, text):
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        return [detail.split(" ")[0] for _shape, detail in Command().greenwich_dates(
            ["gst"], {"gst": {Path("apps/gst/example.py"): text}})]

    def test_the_other_moment_is_reported_and_the_one_asked_is_not(self):
        text = ("def f(a, b):\n    if timezone.is_aware(a):\n        a = timezone.localtime(a)\n"
                "    return a.date(), b.date()\n")
        self.assertEqual(self.findings(text), ["gst/example.py:4"])
        worked_from = ("def f(moment):\n    if timezone.is_aware(moment):\n        moment = timezone.localtime(moment)\n"
                       "    return (moment - datetime.timedelta(days=1)).date()\n")
        self.assertEqual(self.findings(worked_from), [])


class EveryFreshTakeBackIsMarkedTests(SimpleTestCase):
    """
    O363: a fresh entry sent where an earlier entry booked its other side (booked_beside) runs under takes_back,
    on itself or on every caller, or a switched-off account refuses it while the whole correction, reversed,
    goes through. Invoice.recover_write_off was the one found: what a credit note left was refused.
    """

    POSTS = ("    entry = JournalEntry.objects.create(date=day)\n"
             "    JournalLine.objects.create(entry=entry, account=booked_beside(earlier, control))\n"
             "    entry.post()\n")

    def findings(self, text):
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        return [detail.split(" ")[0] for _shape, detail in Command().take_backs_unmarked(
            ["sales"], {"sales": {Path("apps/sales/example.py"): text}})]

    def test_an_unmarked_take_back_is_reported_and_a_marked_one_or_one_called_only_marked_is_not(self):
        self.assertEqual(self.findings("class Invoice:\n    def recover(self, earlier, control, day):\n"
                                       + "    " + self.POSTS.replace("\n    ", "\n        ")),
                         ["sales.Invoice.recover"])
        self.assertEqual(self.findings("def give_back(earlier, control, day):\n" + self.POSTS
                                       + "def caller():\n    give_back(1, 2, 3)\n"), ["sales.give_back"])
        for passes in ("@takes_back\ndef give_back(earlier, control, day):\n" + self.POSTS,
                       "def give_back(earlier, control, day):\n" + self.POSTS
                       + "@takes_back\ndef caller():\n    give_back(1, 2, 3)\n",
                       "def records(day):\n    entry = JournalEntry.objects.create(date=day)\n    entry.post()\n"):
            self.assertEqual(self.findings(passes), [], passes)

    def test_the_code_as_it_stands_marks_every_one(self):
        from apps.core.management.commands.audit_invariants import OUR_APPS, Command, app_sources

        self.assertEqual(Command().take_backs_unmarked(list(OUR_APPS), app_sources()), [])


class EveryCorrectionLinkNamesTheStepThatDatesItTests(SimpleTestCase):
    """
    A record dated by a field of its own and naming what it corrects by a link (O647, O655, O656, O658):
    correction_links_undated asks that each such link names the step that dates it, and that the step asks
    correction_date().
    """

    def test_every_link_in_the_tree_is_dated_or_says_why_not(self):
        from apps.core.management.commands.audit_invariants import OUR_APPS, Command, app_sources

        self.assertEqual(Command().correction_links_undated(list(OUR_APPS), app_sources()), [])
        self.assertEqual(sorted(key for key, step in Command.CORRECTION_LINKS.items()
                                if step.startswith("not dated here")), [
            "accounting.BankCutOffItem.cancelled_by",
            "accounting.BankStatementLine.returned_payment",
            "inventory.StockTransferStep.reversed_step",
            "inventory.Weighing.replaces",
        ])

    def findings(self, step_code, key="hr.SalaryTransfer.returned_by"):
        from pathlib import Path

        from apps.core.management.commands.audit_invariants import Command

        sources = {"hr": {Path("apps/hr/bank_file.py"): "class SalaryTransfer:\n" + step_code}}
        return [detail for shape, detail in Command().correction_links_undated(["hr"], sources, links={key: None})
                if shape == "correction link undated"]

    def test_the_returned_transfer_as_it_was_is_reported(self):
        before = ("    def return_transfer(self, receipt):\n"
                  "        if receipt.amount != self.amount:\n"
                  "            raise ValidationError('The receipt is another amount.')\n"
                  "        self.returned_by = receipt\n")
        self.assertEqual(len(self.findings(before)), 1)
        self.assertIn("never asks correction_date()", self.findings(before)[0])

    def test_as_it_is_it_is_not(self):
        after = ("    def return_transfer(self, receipt):\n"
                 "        correction_date(receipt.payment_date, self.file.payment.payment_date, 'not on', 'paid')\n"
                 "        self.returned_by = receipt\n")
        self.assertEqual(self.findings(after), [])

    def test_a_link_nobody_has_named_is_reported(self):
        found = self.findings("    def post(self):\n        pass\n", key="hr.SalaryTransfer.reverses")
        self.assertEqual(len(found), 1)
        self.assertIn("no step that dates the record against it is named", found[0])
