"""
The morning's checks, run once a day by cron, and each person told what
is theirs: one mail a login with something waiting, nothing to the rest.
Where no mail server is set up it prints the same lines instead of
failing, so the inbox on the home page is never the only place.

First it sends each quality failure left undecided past the next working
day to the administrator (decision 22; apps.quality.decisions), so their
to-do is in this same morning's mail. Its own command,
escalate_quality_decisions, was scheduled nowhere: no cron line, the
RUNBOOK or a deploy file named it, and nothing was ever escalated. Escalated
once (`Inspection.escalated_on`), so a second run the same day sends nothing.
A dry run escalates nothing.

Each person's checks are also told to them in the application, one
notification a check (apps.web.checks.tell): the bell counts them, and an
unread one from yesterday is brought up to date rather than repeated. A
dry run tells nobody.

Whoever may read the plant's figures (core.view_management, not kept to
their own customers) gets yesterday's at the top: dispatch, production,
cash, collections, overdue, late orders and the month's margin
(apps/web/morning.py), worked out once for all of them.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand

from apps.core.mail import refuse_unless_set_up, sent_or_why
from apps.web.checks import inbox, tell
from apps.web.morning import mail_lines, management_pack, reads_management


class Command(BaseCommand):
    help = "Run the morning checks and mail each person what is theirs to act on today."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Print what would be mailed; send nothing.")

    def handle(self, *args, **options):
        from apps.quality.decisions import escalate_overdue

        if not options["dry_run"]:
            escalated = escalate_overdue()
            self.stdout.write(f"{len(escalated)} quality decision(s) overdue sent to the administrator.")
        mailed, quiet, printed = 0, 0, 0
        counted = {}  # the plant-wide answers, found once and told to everyone they are for
        set_up = True
        if not options["dry_run"]:
            try:
                refuse_unless_set_up()
            except ValidationError as refused:
                # No mail server: said once, and each person's lines printed instead.
                self.stdout.write(" ".join(refused.messages))
                set_up = False
        figures = None  # the plant's, worked out once for whoever may read them
        for user in get_user_model().objects.filter(is_active=True).order_by("username"):
            rows = inbox(user, counted=counted)
            if not options["dry_run"]:
                tell(user, rows)  # the bell in the application, whether or not a mail goes
            lines = [f"{row['label']}: {row['count']}" for row in rows]
            if reads_management(user):
                if figures is None:
                    figures = mail_lines(management_pack())
                lines = [*figures, *([""] if lines else []), *lines]
            if not lines:
                quiet += 1
                continue

            def show():
                nonlocal printed
                self.stdout.write(f"{user.username}:\n  " + "\n  ".join(lines))
                printed += 1

            if options["dry_run"] or not user.email or not set_up:
                show()
                continue
            # One address the mail server refuses is that person's, said and printed; the mail goes on to the
            # rest. It stopped the morning at the first refusal, everyone after it unmailed (O673).
            why = sent_or_why(EmailMessage(subject="Yours to act on today", body="\n".join(lines),
                                           to=[user.email]).send)
            if why:
                self.stdout.write(f"{user.username} not mailed: {why}")
                show()
                continue
            mailed += 1
        self.stdout.write(f"{mailed} mailed, {printed} printed, {quiet} with nothing waiting.")
