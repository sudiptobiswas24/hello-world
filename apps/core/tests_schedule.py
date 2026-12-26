"""
The timed jobs (g112, the panel's architect item 9): one scheduler runs each at its time once a day, keeps a record of
the run, and the Health screen and /healthz/ name a job that did not run on its day.
"""

import datetime
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core.schedule import JOBS, ScheduledRun, last_due_on, run_due, standing


def at(day, hour, minute=0):
    """A moment on the plant's clock, whatever the test runs in."""
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)),
                               timezone.get_current_timezone())


DAY = datetime.date(2026, 12, 15)


class Calls:
    """call_command as the scheduler calls it, recording the order and failing the commands it is told to."""

    def __init__(self, failing=()):
        self.made, self.failing = [], dict(failing)

    def __call__(self, name, stdout=None, stderr=None):
        self.made.append(name)
        stdout.write(f"{name} said this\n")
        if name in self.failing:
            raise self.failing[name]


class AJobRunsOnceADayAtItsTimeTests(TestCase):
    def test_each_at_its_time_in_order_and_once(self):
        calls = Calls()
        self.assertEqual(run_due(at(DAY, 1, 29), call=calls), [])
        self.assertEqual([r.job for r in run_due(at(DAY, 1, 59), call=calls)], ["plan_nightly"])
        self.assertEqual([r.job for r in run_due(at(DAY, 3, 14), call=calls)], ["reorder_nightly"])
        self.assertEqual([r.job for r in run_due(at(DAY, 3, 15), call=calls)], ["prune_api_key_uses"])
        self.assertEqual([r.job for r in run_due(at(DAY, 3, 20), call=calls)], ["prune_notifications"])
        self.assertEqual([r.job for r in run_due(at(DAY, 5, 55), call=calls)], ["generate_recurring"])
        self.assertEqual([r.job for r in run_due(at(DAY, 6, 0), call=calls)], ["morning_checks"])
        self.assertEqual(run_due(at(DAY, 6, 1), call=calls), [])  # once a day
        self.assertEqual(calls.made, ["plan_nightly", "reorder_nightly", "prune_api_key_uses", "prune_notifications",
                                      "generate_recurring", "morning_checks"])
        run = ScheduledRun.objects.get(job="morning_checks")
        self.assertEqual((run.due_on, run.succeeded, run.said), (DAY, True, "morning_checks said this\n"))
        self.assertIsNotNone(run.finished_at)

    def test_back_after_its_time_it_runs_them_in_order_the_same_day(self):
        calls = Calls()
        self.assertEqual([r.job for r in run_due(at(DAY, 9, 30), call=calls)],
                         ["plan_nightly", "reorder_nightly", "prune_api_key_uses", "prune_notifications",
                          "generate_recurring", "morning_checks"])
        # The next day starts afresh; the day before is not made up.
        self.assertEqual([r.job for r in run_due(at(DAY + datetime.timedelta(days=1), 4, 0), call=calls)],
                         ["plan_nightly", "reorder_nightly", "prune_api_key_uses", "prune_notifications"])
        self.assertEqual(ScheduledRun.objects.filter(due_on=DAY).count(), 6)

    def test_a_day_already_taken_by_another_scheduler_is_left(self):
        ScheduledRun.objects.create(job="morning_checks", due_on=DAY, started_at=at(DAY, 6, 0))
        calls = Calls()
        self.assertEqual([r.job for r in run_due(at(DAY, 6, 5), call=calls)],
                         ["plan_nightly", "reorder_nightly", "prune_api_key_uses", "prune_notifications",
                          "generate_recurring"])
        self.assertNotIn("morning_checks", calls.made)

    def test_a_job_that_fails_is_kept_as_failed_with_why_and_the_next_still_runs(self):
        for raised in (CommandError("2 schedules could not run"), SystemExit(1), ValueError("broken")):
            with self.subTest(raised=raised):
                ScheduledRun.objects.all().delete()
                calls = Calls(failing={"generate_recurring": raised})
                runs = run_due(at(DAY, 6, 5), call=calls)
                self.assertEqual([(r.job, r.succeeded) for r in runs],
                                 [("plan_nightly", True), ("reorder_nightly", True), ("prune_api_key_uses", True),
                                  ("prune_notifications", True), ("generate_recurring", False),
                                  ("morning_checks", True)])
                failed = ScheduledRun.objects.get(job="generate_recurring")
                self.assertIn("generate_recurring said this", failed.said)
                self.assertIn(type(raised).__name__, failed.said)

    def test_what_it_said_is_kept_to_its_end(self):
        def chatty(name, stdout=None, stderr=None):
            stdout.write("x" * 5000 + "the end")

        run_due(at(DAY, 6, 5), call=chatty)
        said = ScheduledRun.objects.get(job="morning_checks").said
        self.assertEqual(len(said), 4000)
        self.assertTrue(said.endswith("the end"))


class TheNightsJobsTests(TestCase):
    def test_the_reorder_runs_each_night_after_the_plan(self):
        """O873: the nightly requisition for items fallen to their reorder point ran only by hand."""
        from django.core.management import get_commands

        commands = [job.command for job in JOBS]
        self.assertIn("reorder_nightly", commands)
        self.assertLess(commands.index("plan_nightly"), commands.index("reorder_nightly"))
        self.assertEqual(get_commands()["reorder_nightly"], "apps.purchasing")
        self.assertEqual(next(job for job in JOBS if job.command == "reorder_nightly").at, datetime.time(2, 0))

    def test_read_notifications_are_pruned_each_night(self):
        """O858: each morning's read check left its row for good."""
        from django.core.management import get_commands

        self.assertEqual(get_commands()["prune_notifications"], "apps.core")
        self.assertIn("prune_notifications", [job.command for job in JOBS])


class HowEachLastWentTests(TestCase):
    def standing(self, when):
        return {row["job"]: row for row in standing(when)}

    def test_the_last_day_due_is_today_once_the_time_and_half_an_hour_have_passed(self):
        morning = next(job for job in JOBS if job.command == "morning_checks")
        self.assertEqual(last_due_on(morning, at(DAY, 6, 29)), DAY - datetime.timedelta(days=1))
        self.assertEqual(last_due_on(morning, at(DAY, 6, 30)), DAY)

    def test_a_job_with_no_run_on_its_day_did_not_run(self):
        rows = self.standing(at(DAY, 7, 0))
        self.assertEqual(rows["morning_checks"]["problem"], "morning_checks did not run on 15 Dec")
        run_due(at(DAY, 7, 0), call=Calls())
        # The day's jobs ran; the reminders are due at 10:15, so yesterday's, which nothing ran, is said.
        self.assertEqual({row["job"]: row["problem"] for row in standing(at(DAY, 7, 0))}, {
            "plan_nightly": None, "reorder_nightly": None, "prune_api_key_uses": None, "prune_notifications": None,
            "generate_recurring": None, "morning_checks": None,
            "send_payment_reminders": "send_payment_reminders did not run on 14 Dec",
            "send_customer_statements": "send_customer_statements did not run on 01 Dec"})

    def test_a_run_started_and_never_finished_is_said_after_two_hours(self):
        ScheduledRun.objects.create(job="morning_checks", due_on=DAY, started_at=at(DAY, 6, 0))
        self.assertIsNone(self.standing(at(DAY, 8, 0))["morning_checks"]["problem"])
        self.assertEqual(self.standing(at(DAY, 8, 1))["morning_checks"]["problem"],
                         "morning_checks started at 06:00 on 15 Dec and never finished")

    def test_a_failed_run_says_it_failed(self):
        run_due(at(DAY, 7, 0), call=Calls(failing={"morning_checks": CommandError("no")}))
        row = self.standing(at(DAY, 7, 0))["morning_checks"]
        self.assertEqual((row["problem"], row["run"]["succeeded"]), ("morning_checks failed on 15 Dec", False))


class TheServerAsksAfterItTests(TestCase):
    def server(self, when):
        from apps.web.health import server

        # The schema as the plant's server has it: a test database built without migrations reads hundreds behind.
        with mock.patch("apps.core.schedule.timezone.now", return_value=when), \
                mock.patch("apps.web.health._migrations_pending", return_value=0):
            return server()

    @override_settings(SCHEDULER_RUNS=True)
    def test_a_job_that_did_not_run_is_the_servers_problem_and_one_that_failed_is_its_own(self):
        state = self.server(at(DAY, 7, 0))
        self.assertFalse(state["ok"])
        self.assertIn("morning_checks did not run on 15 Dec", state["problems"])
        run_due(at(DAY, 7, 0), call=Calls(failing={"morning_checks": CommandError("no")}))
        state = self.server(at(DAY, 7, 0))
        self.assertNotIn("morning_checks failed on 15 Dec", state["problems"])
        self.assertEqual([job["problem"] for job in state["schedule"]["jobs"]][:6],
                         [None, None, None, None, None, "morning_checks failed on 15 Dec"])

    @override_settings(SCHEDULER_RUNS=False)
    def test_not_asked_where_no_scheduler_runs(self):
        state = self.server(at(DAY, 7, 0))
        self.assertEqual(state["schedule"], {"configured": False, "jobs": []})
        self.assertFalse(any("did not run" in problem for problem in state["problems"]))

    @override_settings(SCHEDULER_RUNS=False)
    def test_go_live_check_fails_a_plant_where_nothing_runs_them(self):
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("go_live_check", stdout=out)
        self.assertIn("FAIL  Timed jobs", out.getvalue())

    @override_settings(SCHEDULER_RUNS=True)
    def test_and_warns_of_one_that_did_not_run(self):
        out = StringIO()
        with mock.patch("apps.core.schedule.timezone.now", return_value=at(DAY, 7, 0)), self.assertRaises(CommandError):
            call_command("go_live_check", stdout=out)
        self.assertIn("WARN  Timed jobs", out.getvalue())
        self.assertIn("morning_checks did not run on 15 Dec", out.getvalue())


class TheCommandTests(TestCase):
    def test_once_runs_what_is_due_and_stops(self):
        out = StringIO()
        with mock.patch("apps.core.management.commands.run_schedule.run_due",
                        side_effect=lambda: run_due(at(DAY, 5, 55), call=Calls())), \
                mock.patch("apps.core.management.commands.run_schedule.schema_current", return_value=True):
            call_command("run_schedule", "--once", stdout=out)
        self.assertEqual(sorted(ScheduledRun.objects.values_list("job", flat=True)),
                         ["generate_recurring", "plan_nightly", "prune_api_key_uses", "prune_notifications",
                          "reorder_nightly"])
        self.assertIn("prune_api_key_uses: done", out.getvalue())

    def test_once_runs_nothing_on_a_schema_behind_the_code(self):
        err = StringIO()
        with mock.patch("apps.core.management.commands.run_schedule.schema_current", return_value=False), \
                self.assertRaises(SystemExit):
            call_command("run_schedule", "--once", stderr=err)
        self.assertFalse(ScheduledRun.objects.exists())
        self.assertIn("not current", err.getvalue())

    def test_the_real_jobs_run_on_an_empty_plant(self):
        # The commands themselves, as the scheduler calls them: each finishes on an installation with nothing in it.
        runs = run_due(at(DAY, 10, 20))
        self.assertEqual([(run.job, run.succeeded) for run in runs],
                         [("plan_nightly", True), ("reorder_nightly", True), ("prune_api_key_uses", True),
                          ("prune_notifications", True), ("generate_recurring", True), ("morning_checks", True),
                          ("send_payment_reminders", True)],
                         [run.said for run in runs])
        first = run_due(at(datetime.date(2027, 1, 1), 10, 40))
        self.assertIn(("send_customer_statements", True), [(run.job, run.succeeded) for run in first],
                      [run.said for run in first])


class AMonthlyJobTests(TestCase):
    """The statements run once a month, on the 1st; missed that day, the Health screen names it."""

    def statements(self):
        return next(job for job in JOBS if job.command == "send_customer_statements")

    def test_on_the_first_at_its_time_and_once_that_month(self):
        first = datetime.date(2027, 1, 1)
        calls = Calls()
        self.assertNotIn("send_customer_statements", [r.job for r in run_due(at(first, 10, 29), call=calls)])
        self.assertIn("send_customer_statements", [r.job for r in run_due(at(first, 10, 30), call=calls)])
        self.assertNotIn("send_customer_statements",
                         [r.job for r in run_due(at(first + datetime.timedelta(days=1), 11, 0), call=calls)])
        self.assertEqual(list(ScheduledRun.objects.filter(job="send_customer_statements")
                              .values_list("due_on", flat=True)), [first])

    def test_not_on_another_day_of_the_month(self):
        self.assertNotIn("send_customer_statements", [r.job for r in run_due(at(DAY, 23, 0), call=Calls())])

    def test_its_last_day_due(self):
        job = self.statements()
        self.assertEqual(last_due_on(job, at(datetime.date(2027, 1, 1), 10, 59)), datetime.date(2026, 12, 1))
        self.assertEqual(last_due_on(job, at(datetime.date(2027, 1, 1), 11, 0)), datetime.date(2027, 1, 1))
        self.assertEqual(last_due_on(job, at(DAY, 9, 0)), datetime.date(2026, 12, 1))


@override_settings(EMAIL_BACKEND="apps.core.mail.NotConfiguredBackend")
class WithoutMailTests(TestCase):
    """The reminders and the statements send nothing without mail, say so, and the morning checks name it."""

    def test_the_runs_say_so_and_raise_nothing(self):
        from apps.sales.models import DunningNotice

        for command, said in (("send_payment_reminders", "Payment reminders not sent. Email is not set up"),
                              ("send_customer_statements", "Customer statements not sent. Email is not set up")):
            out = StringIO()
            call_command(command, stdout=out)
            self.assertIn(said, out.getvalue())
        self.assertFalse(DunningNotice.objects.exists())

    def test_the_morning_checks_name_it_to_whoever_keeps_the_server(self):
        from django.contrib.auth.models import Group, User

        from apps.web.checks import inbox

        call_command("setup_roles", verbosity=0)
        admin = User.objects.create_user("admin")
        admin.groups.add(Group.objects.get(name="Controller"))
        rep = User.objects.create_user("rep")
        rep.groups.add(Group.objects.get(name="Sales Rep"))
        rows = {row["key"]: row["count"] for row in inbox(admin)}
        self.assertEqual(rows.get("mail_not_set_up"), 1)
        self.assertNotIn("mail_not_set_up", {row["key"] for row in inbox(rep)})


class WithMailTests(TestCase):
    def test_the_runs_send_and_say_how_many(self):
        for command, said in (("send_payment_reminders", "0 reminder notice(s) raised and mailed"),
                              ("send_customer_statements", "0 statement(s) mailed")):
            out = StringIO()
            call_command(command, stdout=out)
            self.assertIn(said, out.getvalue())

    def test_the_night_plan_proposes_and_firms_nothing(self):
        from apps.inventory.models import Warehouse
        from apps.manufacturing.orders import WorkOrder
        from apps.planning.models import PlanningRun

        Warehouse.objects.create(code="MAIN", name="Main store")
        Warehouse.objects.create(code="QC", name="Inspection bay", is_quarantine=True)
        out = StringIO()
        call_command("plan_nightly", stdout=out)
        self.assertIn("MAIN: 0 order(s) proposed, none firmed.", out.getvalue())
        self.assertIn("1 warehouse(s) planned.", out.getvalue())
        self.assertEqual(PlanningRun.objects.count(), 1)
        self.assertFalse(WorkOrder.objects.exists())
