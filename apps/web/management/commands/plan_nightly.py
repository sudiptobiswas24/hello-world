"""
The night's material plan: planning.mrp.plan() for every warehouse stock is picked from, run by the scheduler
(apps/core/schedule.py) so the planner opens the morning on last night's suggestions. Only proposed: a planned
order becomes a work order or a requisition when a planner firms it, never here (run_mrp's --firm is not offered).
One warehouse the planner refuses is said and the rest are planned.
"""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the material plan for every warehouse stock is picked from; propose, never firm."

    def add_arguments(self, parser):
        parser.add_argument("--on", dest="on_date", help="Treat this as today (YYYY-MM-DD).")

    def handle(self, *args, **options):
        from apps.inventory.models import Warehouse
        from apps.planning.mrp import plan

        planned = 0
        for warehouse in Warehouse.objects.filter(is_active=True).order_by("code"):
            if warehouse.nobody_picks_from():
                continue
            try:
                run = plan(warehouse, planned_on=options.get("on_date"))
            except ValidationError as why:
                self.stdout.write(f"{warehouse.code} not planned: {' '.join(why.messages)}")
                continue
            planned += 1
            self.stdout.write(f"{warehouse.code}: {run.orders.count()} order(s) proposed, none firmed.")
        self.stdout.write(f"{planned} warehouse(s) planned.")
