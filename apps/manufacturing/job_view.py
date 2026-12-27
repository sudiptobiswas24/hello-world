"""
The WIP and sales-order job view: for each open customer order, what is being made for it.

For each confirmed order with a line still owed, each line's runs (the ones made for it: `WorkOrder.sales_order_line`)
with the stage each has reached, the quantity off each of its steps and when it is expected to finish, beside what
the line ordered, what is on runs, what is made, what has shipped and what nobody has started. All read off the runs,
their steps' bookings and the schedule as they stand: nothing here is kept.

    came off a step      what the step's own record says came off it: for the last step the run's output (rolls
                         weighed, production entries), for an earlier one the floor's step counts (OperationReport,
                         the stations and the "Step counts" screen), for an outside one what came back. Only a step
                         that keeps no record of its own is read off the counts typed on its time bookings. The
                         step's own record is the one the flow is held to (scrap.py: what a step passed on bounds
                         what the next may take), so it is the one that counts (O820); a booking's count is the
                         shift's claim for its hours, read for speed (oee.py). Taken as the larger of the two, 600
                         booked beside 400 counted read 600, which neither record said came off; added, a flow
                         recorded both ways read twice. Read off bookings alone, a run weighing rolls read
                         "Not started" with 0 at every step beside its output.
    stage reached        the last step, in routing order, that anybody counted anything off; "Not started" where
                         none has, "Closed" once the run is closed
    expected completion  the committed schedule's finish of the run's last step; the run's own scheduled end where
                         the dispatcher has not placed its steps; none where neither says.
    late                 a run still open that is expected after the day its line is promised, or whose line's
                         promised day has gone by with the line still owed: a run with no schedule, or a line nothing
                         is making, promised for a day gone, can no longer be on time, schedule or none. A closed
                         run is never late: it made what it made, and shipping it is the dispatch desk's business.

The same lines the planner's morning list reads (`demand.coverage`), so the two never disagree about what is on runs.
"""

from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.core.models import to_date

from .demand import coverage

PLACES = Decimal("0.0001")  # a count as stored (a booking's, a step count's, an entry's): SQLite and PostgreSQL then say the same


def _exact(value):
    return (value or Decimal("0")).quantize(PLACES) + 0


def _expected(run, operations):
    finishes = [to_date(operation.planned_finish) for operation in operations if operation.planned_finish]
    if finishes:
        return max(finishes), "schedule"
    if run.scheduled_end:
        return run.scheduled_end, "run"
    return None, ""


def _came_off(run, operation, last):
    """What came off one step, in the run's unit: its own record, else its bookings' counts (the module's note)."""
    if operation.is_outside:
        return operation.quantity_completed()  # what came back
    if operation.pk == last.pk:
        kept = run.posted_entries().exists()
        own = run.quantity_produced()
    else:
        counts = operation.reports.filter(voided_at__isnull=True)
        kept = counts.exists()
        own = counts.aggregate(total=Sum("quantity_good"))["total"] or Decimal("0")
    return own if kept else operation.quantity_completed()


def run_progress(run):
    """One run's steps with what came off each, the stage it reached and when it is expected to finish."""
    operations = list(run.operations.select_related("work_centre").order_by("sequence", "id"))
    stages = [{
        "sequence": operation.sequence, "name": operation.name,
        "where": "Outside" if operation.is_outside else (operation.work_centre.code if operation.work_centre_id else ""),
        "completed": _exact(_came_off(run, operation, operations[-1])),
        "planned_finish": to_date(operation.planned_finish) if operation.planned_finish else None,
    } for operation in operations]
    if run.status == "closed":
        reached = "Closed"
    elif run.status == "draft":
        reached = "Not released"
    else:
        counted = [stage for stage in stages if stage["completed"] > 0]
        reached = f"{counted[-1]['sequence']} {counted[-1]['name']}" if counted else "Not started"
    expected, source = _expected(run, operations)
    return {
        "run": run.number or f"Draft {run.pk}", "id": run.pk, "status": run.status,
        "item": run.item.sku, "ordered": _exact(run.quantity_ordered), "uom": run.uom.code,
        "made": _exact(run.quantity_produced()), "stage": reached, "stages": stages,
        "expected": expected, "expected_from": source,
    }


def open_jobs(customer=None, sales_order=None, on=None):
    """
    Every confirmed order with a line still owed, each line with its runs' progress, read on `on` (the plant's
    today). A draft order is promised to nobody, a cancelled one to nobody any more, and a line shipped in full or
    closed short owes nothing.
    """
    on = on or timezone.localdate()
    from apps.sales.models import OrderStatus, SalesOrderLine, not_shipped_in_full

    lines = SalesOrderLine.objects.filter(item__isnull=False, order__status=OrderStatus.CONFIRMED).select_related(
        "item", "uom", "order__customer")
    if customer is not None:
        lines = lines.filter(order__customer=customer)
    if sales_order is not None:
        lines = lines.filter(order=sales_order)
    orders = {}
    for line in not_shipped_in_full(lines).order_by("order__order_date", "order_id", "id"):
        if line.quantity_open() <= 0:
            continue
        covered = coverage(line)
        promised = line.promised_date()
        # Still owed (the loop's first test) on a promised day already gone: whatever is or is not on a run for it.
        overdue = bool(promised and promised < on)
        runs = []
        for run in sorted(covered["runs"], key=lambda run: (run.number or "", run.pk)):
            progress = run_progress(run)
            progress["late"] = run.status != "closed" and (
                overdue or bool(progress["expected"] and promised and progress["expected"] > promised))
            runs.append(progress)
        order = line.order
        entry = orders.setdefault(order.pk, {
            "id": order.pk, "number": order.number, "customer": order.customer.name, "order_date": order.order_date,
            "lines": [], "late": False})
        entry["lines"].append({
            "id": line.pk, "item": line.item.sku, "item_name": line.item.name, "uom": line.item.uom.code,
            "promised": promised, "ordered": _exact(covered["ordered"]),
            "on_runs": _exact(covered["on_work_orders"]), "made": _exact(covered["made"]),
            "shipped": _exact(covered["shipped"]), "uncovered": _exact(covered["uncovered"]), "runs": runs,
            "late": overdue,
        })
        entry["late"] = entry["late"] or overdue or any(run["late"] for run in runs)
    return list(orders.values())


def job_rows(customer=None, sales_order=None, on=None):
    """The same, one row a run (and one a line nothing is making), for a list and its Excel copy."""
    rows = []
    for order in open_jobs(customer=customer, sales_order=sales_order, on=on):
        for line in order["lines"]:
            base = {"order": order["number"], "order_id": order["id"], "customer": order["customer"],
                    "item": line["item"], "promised": line["promised"], "line_ordered": line["ordered"],
                    "uncovered": line["uncovered"], "uom": line["uom"]}
            if not line["runs"]:
                rows.append({**base, "run": "", "run_id": None, "status": "", "run_ordered": None, "made": None,
                             "stage": "Nothing on a run", "at_each_stage": "", "steps": [], "expected": None,
                             "late": line["late"]})
            for run in line["runs"]:
                rows.append({**base, "run": run["run"], "run_id": run["id"], "status": run["status"],
                             "run_ordered": run["ordered"], "made": run["made"], "stage": run["stage"],
                             "at_each_stage": " · ".join(
                                 f"{stage['sequence']} {stage['name']} {format(stage['completed'].normalize(), 'f')}"
                                 for stage in run["stages"]),
                             # The same, for a screen to show each figure as it shows every quantity.
                             "steps": [{"sequence": stage["sequence"], "name": stage["name"],
                                        "completed": stage["completed"]} for stage in run["stages"]],
                             "expected": run["expected"], "late": run["late"]})
    return rows
