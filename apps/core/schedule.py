"""
The jobs the server runs by itself at the plant's time, and the record of each run (the panel's architect, item 9:
lines in the host's crontab get lost with the machine or the person who wrote them, and nobody sees one that
stopped).

One scheduler runs them: docker-compose.yml's `scheduler`, `manage.py run_schedule`. Each run is kept as a
ScheduledRun: the job, the day it was due, when it started and ended, whether it finished, and the end of what it
printed. A day's run is made once: a second scheduler, or one started again, finds the day's row and leaves it.

A job whose time passed while the scheduler was down runs when it is back, the same day: the morning mail at nine is
late, not lost. A day missed whole is not made up the next (yesterday's morning mail is no use today), and the Health
screen names it, as it names a run that failed or never finished (apps/web/health.py, scheduled()).
"""

import datetime
import io
import traceback
from dataclasses import dataclass

from django.core.management import call_command
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from .models import to_date

# A run still unfinished this long after it started died with the scheduler: the Health screen says so.
UNFINISHED_AFTER = datetime.timedelta(hours=2)
# How long after its time a job may run before the Health screen asks why it has not.
GRACE = datetime.timedelta(minutes=30)
SAID_KEPT = 4000


@dataclass(frozen=True)
class Job:
    command: str
    at: datetime.time
    does: str
    # A job run once a month, on this day of it (from 1 to 28); 0 runs every day. As a daily job, it runs late the same
    # day when the scheduler was down at its time, and a day missed whole is not made up: the Health screen names it.
    monthly_on: int = 0


JOBS = (
    Job("plan_nightly", datetime.time(1, 30),
        "runs the material plan for each warehouse; its orders are proposed for the planner to firm, never firmed"),
    # Once the plan has run (O873). The reorder counts as on order only confirmed purchases, not the plan's proposals.
    Job("reorder_nightly", datetime.time(2, 0),
        "drafts a purchase requisition for each item fallen to its reorder point, net of what is on order and asked "
        "for; proposed for somebody to submit, never ordered"),
    Job("prune_api_key_uses", datetime.time(3, 15), "keeps 18 months of what each API key did"),
    Job("prune_notifications", datetime.time(3, 20), "keeps read notifications 90 days after they were read"),
    Job("generate_recurring", datetime.time(5, 50),
        "issues the recurring invoices and journal entries that fall due, takes back the accruals whose day "
        "has come and releases the prepaid and deferred months that have ended, before the morning mail counts them"),
    Job("morning_checks", datetime.time(6, 0), "mails each person what waits for them, and the figures"),
    Job("send_payment_reminders", datetime.time(10, 15),
        "mails the payment reminders now due, where mail is set up; the morning checks say so where it is not"),
    Job("send_customer_statements", datetime.time(10, 30),
        "mails each customer who owes their statement on the 1st, where mail is set up", monthly_on=1),
)


class ScheduledRun(models.Model):
    """One day's run of one job: made before it starts, finished as it ends."""

    # Not a business record: the company's numbering row is not taken for it (O257, apps.core.apps).
    numbering_exempt = "kept by the scheduler as it runs a job"
    not_edit_logged = "itself the log of the scheduler's runs"

    job = models.CharField(max_length=64, editable=False)
    due_on = models.DateField(editable=False, help_text="The plant's day the run was for.")
    started_at = models.DateTimeField(editable=False)
    finished_at = models.DateTimeField(null=True, blank=True, editable=False)
    succeeded = models.BooleanField(null=True, editable=False,
                                    help_text="Empty while it runs, or for a run that died with the scheduler.")
    said = models.TextField(blank=True, editable=False, help_text="The end of what it printed, or why it failed.")

    class Meta:
        app_label = "core"
        ordering = ["-started_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["job", "due_on"], name="one_run_of_a_job_a_day")]

    def __str__(self):
        return f"{self.job} for {self.due_on}"


def due(job, now):
    """Whether `job`'s time has come on the plant's day `now` falls in: a monthly job's only on its day of the month."""
    if job.monthly_on and to_date(now).day != job.monthly_on:
        return False
    return timezone.localtime(now).time() >= job.at


def run_due(now=None, call=call_command):
    """
    Run each job whose time has come today and that has no run for today, in the order of JOBS; the runs made.
    `call` runs a command as call_command does (a test gives its own).
    """
    now = now or timezone.now()
    today = to_date(now)
    made = []
    for job in JOBS:
        if not due(job, now):
            continue
        try:
            with transaction.atomic():
                run = ScheduledRun.objects.create(job=job.command, due_on=today, started_at=timezone.now())
        except IntegrityError:
            continue  # today's run is made, or being made by another scheduler
        said = io.StringIO()
        try:
            call(job.command, stdout=said, stderr=said)
            run.succeeded = True
        except (Exception, SystemExit) as error:  # noqa: BLE001 - whatever stopped it is what the record says
            run.succeeded = False
            said.write("\n" + "".join(traceback.format_exception(error)))
        run.finished_at = timezone.now()
        run.said = said.getvalue()[-SAID_KEPT:]
        run.save(update_fields=["succeeded", "finished_at", "said"])
        made.append(run)
    return made


def last_due_on(job, now):
    """The last plant's day `job` should have run by: today once its time and the grace have passed, else yesterday."""
    local = timezone.localtime(now)
    today = to_date(now)
    if job.monthly_on:
        day = today.replace(day=job.monthly_on)
        when = timezone.make_aware(datetime.datetime.combine(day, job.at), timezone.get_current_timezone())
        if day <= today and local >= when + GRACE:
            return day
        before = day.replace(day=1) - datetime.timedelta(days=1)
        return before.replace(day=job.monthly_on)
    when = timezone.make_aware(datetime.datetime.combine(today, job.at), timezone.get_current_timezone())
    return today if local >= when + GRACE else today - datetime.timedelta(days=1)


def standing(now=None):
    """
    Each job, its time, and how its last due day went: [{"job", "at", "does", "due_on", "run": {...} or None,
    "problem": None or words}]. "Did not run" is the scheduler's fault and a server problem; "failed" is the job's,
    and says why in its run.
    """
    now = now or timezone.now()
    rows = []
    for job in JOBS:
        due_on = last_due_on(job, now)
        run = ScheduledRun.objects.filter(job=job.command, due_on=due_on).first()
        if run is None:
            problem = f"{job.command} did not run on {due_on:%d %b}"
        elif run.succeeded is None:
            problem = (f"{job.command} started at {timezone.localtime(run.started_at):%H:%M} on {due_on:%d %b} and "
                       "never finished" if now - run.started_at > UNFINISHED_AFTER else None)
        elif run.succeeded is False:
            problem = f"{job.command} failed on {due_on:%d %b}"
        else:
            problem = None
        rows.append({
            "job": job.command, "at": job.at.strftime("%H:%M"), "does": job.does, "due_on": due_on,
            "run": None if run is None else {
                "started_at": run.started_at, "finished_at": run.finished_at, "succeeded": run.succeeded,
                "said": run.said[-500:],
            },
            "problem": problem,
        })
    return rows
