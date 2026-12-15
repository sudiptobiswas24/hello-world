"""
manage.py run_schedule: the plant's timed jobs at their times (apps/core/schedule.py), for as long as it runs; the
compose file's `scheduler` runs it. `--once` runs what is due now and stops.

It waits for the schema to be current before it runs anything: started with the web process, it would otherwise run
a job against tables the web's migrate has not yet changed.
"""

import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.core.schedule import JOBS, run_due

LOOK_EVERY = 30  # seconds


def schema_current():
    executor = MigrationExecutor(connection)
    return not executor.migration_plan(executor.loader.graph.leaf_nodes())


class Command(BaseCommand):
    help = "Run the plant's timed jobs at their times, and keep a record of each run."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run what is due now, then stop.")

    def handle(self, *args, **options):
        if options["once"]:
            if not schema_current():
                self.stderr.write("The schema is not current: nothing run. Start the web process first.")
                raise SystemExit(1)
            self.report(run_due())
            return
        self.stdout.write("Running " + "; ".join(f"{job.command} at {job.at:%H:%M}" for job in JOBS)
                          + f", the plant's time ({timezone.get_current_timezone_name()}).")
        waiting_said = False
        while True:
            close_old_connections()
            if schema_current():
                waiting_said = False
                self.report(run_due())
            elif not waiting_said:
                self.stdout.write("Waiting for the web process to bring the schema up to the code.")
                waiting_said = True
            time.sleep(LOOK_EVERY)

    def report(self, runs):
        for run in runs:
            self.stdout.write(f"{timezone.localtime(run.finished_at):%Y-%m-%d %H:%M} {run.job}: "
                              f"{'done' if run.succeeded else 'FAILED'}")
            if not run.succeeded:
                self.stdout.write(run.said)
            self.stdout.flush()
