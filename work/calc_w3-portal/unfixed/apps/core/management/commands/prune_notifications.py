"""
manage.py prune_notifications: the read notifications read more than KEPT_READ_DAYS (90) days ago, removed (O858).
Each morning's check that a person read left its row, and the next morning's was new: about one row a check a person
a day, kept for good. Unread ones stay however old: a person has not seen them yet. Run by the scheduler each night
(apps/core/schedule.py).
"""

from django.core.management.base import BaseCommand

from apps.core.notifications import KEPT_READ_DAYS, prune


class Command(BaseCommand):
    help = f"Remove notifications read more than {KEPT_READ_DAYS} days ago."

    def handle(self, *args, **options):
        gone = prune()
        self.stdout.write(f"{gone} notification(s) read more than {KEPT_READ_DAYS} days ago removed.")
