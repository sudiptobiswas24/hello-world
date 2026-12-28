"""
The morning's payment reminders (sales.run_dunning), run by the scheduler. Only when mail is set up: without it
nothing is raised (a notice raised and never mailed would read as sent), the run says so, and the morning checks
name it to whoever reads the plant's figures (apps/web/checks.py, mail_not_set_up).
"""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Raise and mail the payment reminders now due, where mail is set up."

    def handle(self, *args, **options):
        from apps.core.mail import refuse_unless_set_up
        from apps.sales.models import run_dunning

        try:
            refuse_unless_set_up()
        except ValidationError as refused:
            self.stdout.write("Payment reminders not sent. " + " ".join(refused.messages))
            return
        raised, refused = run_dunning()
        for invoice, why in refused:
            self.stdout.write(f"{invoice} not chased: {why}")
        self.stdout.write(f"{len(raised)} reminder notice(s) raised and mailed, {len(refused)} invoice(s) not chased.")
