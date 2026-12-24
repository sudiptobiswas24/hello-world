"""
The month's customer statements (sales.send_statements), run by the scheduler on the 1st, to every customer who owes.
Only when mail is set up: without it the run says so, and the morning checks name it (apps/web/checks.py).
"""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Mail each customer who owes their statement, where mail is set up."

    def handle(self, *args, **options):
        from apps.core.mail import refuse_unless_set_up
        from apps.sales.models import send_statements

        try:
            refuse_unless_set_up()
        except ValidationError as refused:
            self.stdout.write("Customer statements not sent. " + " ".join(refused.messages))
            return
        sent, skipped = send_statements()
        for customer, why in skipped:
            self.stdout.write(f"{customer} not sent: {why}")
        self.stdout.write(f"{len(sent)} statement(s) mailed, {len(skipped)} customer(s) not sent.")
