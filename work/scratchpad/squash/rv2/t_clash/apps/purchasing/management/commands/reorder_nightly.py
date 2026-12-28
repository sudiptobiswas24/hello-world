"""
The night's reorder: a draft purchase requisition for every item that has fallen to its reorder point, net of what is
already on order and already asked for (apps.purchasing.models.raise_nightly_reorder), from the employee each rule
names as asking: proposed for somebody to submit and approve, never ordered here. Meant to be run each night by the
scheduler, in the pattern of plan_nightly, but apps/core/schedule.py does not list it yet (its Job line is core's to
add, left in the w2-pur review report): until it does, nothing runs it but a hand run, and a failing night shows on
the Health screen only once it is scheduled.

Never twice for one need (audit shape 5): what last night's run drafted is asked for tonight, so the same night run
again, or a hand raise after it, finds nothing short. A requisition rejected or cancelled asks for nothing, and the
need comes back the next night; to stop it, change or switch off the rule.

A rule short with nobody named to ask for it is not silently passed over (audit shape 7): what could be drafted is,
and then the run fails naming each such rule, so the Health screen shows it the next morning.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.core.api import plain


class Command(BaseCommand):
    help = "Draft a purchase requisition for what has fallen to its reorder point; never twice for one need."

    def add_arguments(self, parser):
        parser.add_argument("--on", dest="on_date", help="Treat this as today (YYYY-MM-DD).")

    def handle(self, *args, **options):
        from apps.purchasing.models import raise_nightly_reorder

        night = raise_nightly_reorder(on_date=options.get("on_date"))
        for requisition in night["raised"]:
            lines = list(requisition.lines.select_related("item", "warehouse"))
            self.stdout.write(f"{requisition} drafted: " + "; ".join(
                f"{line.item.sku} {plain(line.quantity)} at {line.warehouse.code if line.warehouse_id else '-'}"
                for line in lines) + ".")
        if not night["raised"] and not night["unasked"]:
            self.stdout.write("Nothing has fallen to its reorder point, net of what is on order or asked for.")
        else:
            self.stdout.write(f"{len(night['raised'])} requisition(s) drafted.")
        if night["unasked"]:
            raise CommandError(" ".join(
                f"{row['item'].sku} at {row['warehouse'].code} is short by {plain(row['quantity'])} and its reorder "
                "rule names nobody to ask for it: name who on the rule." for row in night["unasked"]))
