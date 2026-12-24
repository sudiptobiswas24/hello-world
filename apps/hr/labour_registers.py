"""
The month's statutory registers kept from attendance and payroll (L35): the muster roll, the register of wages and
the register of overtime, as the Code on Wages (Central) Rules 2020 and the OSH Code's rules ask them (and the
Factories Act's Forms 12, 10 and the Minimum Wages Rules' Form II before them). Read off what was recorded and
posted, never stored: a day corrected or a run voided reads as it now stands.

Also the hours the law allows (check_hours): a day's hours, overtime included, a week's, and a quarter's overtime,
each at most the dated figure confirmed for the person's state (statutory.FigureKind.OVERTIME_*); a figure not yet
confirmed is not held to.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.core.models import month_end, to_date

# What a day reads as on the muster roll.
PRESENT, HALF, ABSENT, LEAVE, OFF, HOLIDAY_WORKED, UNMARKED = "P", "H", "A", "L", "WO", "W", ""


def _limits(employee, day):
    """{kind: (hours, term)} of the confirmed limits standing on `day` for the person's state."""
    from .statutory import FigureKind, figure_standing

    found = {}
    for kind in (FigureKind.OVERTIME_DAY_HOURS, FigureKind.OVERTIME_WEEK_HOURS, FigureKind.OVERTIME_QUARTER_HOURS):
        row = figure_standing(kind, day, employee.work_state)
        if row is not None and row.confirmed_on is not None:
            found[kind] = row.value
    return found


def _hours(day, status, overtime, hours_a_day):
    from .attendance import AttendanceStatus

    worked = {AttendanceStatus.PRESENT: hours_a_day, AttendanceStatus.HALF_DAY: hours_a_day / 2}.get(status, Decimal("0"))
    return worked + (overtime or Decimal("0"))


def quarter_of(day):
    first = day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)
    last = month_end(first.replace(month=first.month + 2))
    return first, last


def check_hours(attendance):
    """
    Refuse a day that takes the person past a confirmed limit: hours in the day (its own and its overtime), hours
    in its week (Monday to Sunday), overtime in its quarter. Read under the person's lock, which AttendanceDay.save
    holds first.
    """
    from .attendance import AttendanceDay
    from .statutory import FigureKind

    employee, on = attendance.employee, attendance.on
    limits = _limits(employee, on)
    if not limits:
        return
    hours_a_day = employee.hours_a_day or Decimal("0")
    mine = _hours(on, attendance.status, attendance.overtime_hours, hours_a_day)
    day_most = limits.get(FigureKind.OVERTIME_DAY_HOURS)
    if day_most is not None and mine > day_most:
        raise ValidationError({"overtime_hours": (
            f"{employee} would work {mine.normalize():f} hours on {on}, overtime included; the law allows "
            f"{day_most.normalize():f} a day.")})
    others = AttendanceDay.objects.filter(employee=employee).exclude(on=on)
    week_most = limits.get(FigureKind.OVERTIME_WEEK_HOURS)
    if week_most is not None:
        monday = on - datetime.timedelta(days=on.isoweekday() - 1)
        week = mine + sum((_hours(row.on, row.status, row.overtime_hours, hours_a_day) for row in
                           others.filter(on__range=(monday, monday + datetime.timedelta(days=6)))), Decimal("0"))
        if week > week_most:
            raise ValidationError({"overtime_hours": (
                f"{employee} would work {week.normalize():f} hours in the week of {monday}, overtime included; the "
                f"law allows {week_most.normalize():f}.")})
    quarter_most = limits.get(FigureKind.OVERTIME_QUARTER_HOURS)
    if quarter_most is not None and attendance.overtime_hours:
        first, last = quarter_of(on)
        overtime = attendance.overtime_hours + sum(
            (row.overtime_hours for row in others.filter(on__range=(first, last))), Decimal("0"))
        if overtime > quarter_most:
            raise ValidationError({"overtime_hours": (
                f"{employee} would work {overtime.normalize():f} hours of overtime in the quarter from {first}; the "
                f"law allows {quarter_most.normalize():f}.")})


def _month(month):
    first = to_date(month).replace(day=1)
    return first, month_end(first)


def _people(first, last):
    from django.db.models import Q

    from .models import Employee

    return list(Employee.objects.filter(hire_date__lte=last).filter(
        Q(termination_date__isnull=True) | Q(termination_date__gte=first)).select_related("party").order_by(
        "employee_number"))


def muster_roll(month):
    """Each person employed in the month, a mark a day (P, H, A, L leave, WO off, W off worked) and the counts."""
    from .attendance import AttendanceDay, AttendanceStatus, works_on
    from .calendars import holidays_between
    from .models import LeaveRequest, LeaveStatus

    first, last = _month(month)
    days = [first + datetime.timedelta(days=n) for n in range((last - first).days + 1)]
    marks = {(row.employee_id, row.on): row for row in AttendanceDay.objects.filter(on__range=(first, last))}
    leave = defaultdict(set)
    for request in LeaveRequest.objects.filter(status=LeaveStatus.APPROVED, start_date__lte=last, end_date__gte=first):
        for day in days:
            if request.start_date <= day <= request.end_date:
                leave[request.employee_id].add(day)
    rows = []
    for person in _people(first, last):
        holidays = holidays_between(first, last, person.holiday_region or "")
        line, counts = [], defaultdict(Decimal)
        for day in days:
            if not person.is_employed_on(day):
                line.append("")
                continue
            row, off = marks.get((person.pk, day)), not works_on(person, day, holidays)
            if row is not None and row.status != AttendanceStatus.ABSENT and off:
                mark = HOLIDAY_WORKED
            elif row is not None:
                mark = {AttendanceStatus.PRESENT: PRESENT, AttendanceStatus.HALF_DAY: HALF}.get(row.status, ABSENT)
            elif day in leave[person.pk] and not off:
                mark = LEAVE
            elif off:
                mark = OFF
            else:
                mark = UNMARKED
            line.append(mark)
        for mark in line:
            counts[mark] += 1
        rows.append({"employee": person.employee_number, "name": person.party.name, "marks": line,
                     "present": counts[PRESENT] + counts[HALF] / 2 + counts[HOLIDAY_WORKED],
                     "leave": counts[LEAVE], "absent": counts[ABSENT] + counts[HALF] / 2, "off": counts[OFF],
                     "unmarked": counts[UNMARKED]})
    return {"days": [day.isoformat() for day in days], "rows": rows,
            "totals": _totals(rows, ("present", "leave", "absent", "unmarked"))}


def _totals(rows, keys, by_code=()):
    """
    The register's last row, to set beside the pay run without adding every row by hand (hr11): each of `keys`
    summed, and each of `by_code` (a {code: amount} column) summed code by code.
    """
    totals = {key: sum((row[key] or Decimal("0") for row in rows), Decimal("0")) for key in keys}
    for key in by_code:
        column = defaultdict(Decimal)
        for row in rows:
            for code, amount in row[key].items():
                column[code] += amount
        totals[key] = dict(sorted(column.items()))
    return totals


def wages_register(month):
    """Each posted slip whose run's period ends in the month: days paid, each earning and deduction, net, paid."""
    from .payroll import ComponentKind, Payslip, PayRunStatus

    first, last = _month(month)
    rows = []
    for slip in Payslip.objects.filter(run__status=PayRunStatus.POSTED, run__period_end__range=(first, last)) \
            .select_related("run", "employee__party", "payment").prefetch_related("lines__component") \
            .order_by("employee__employee_number", "run__period_end", "pk"):
        earnings, deductions = defaultdict(Decimal), defaultdict(Decimal)
        for line in slip.lines.all():
            if line.kind == ComponentKind.EARNING:
                earnings[line.component.code] += line.amount
            elif line.kind == ComponentKind.DEDUCTION:
                deductions[line.component.code] += line.amount
        rows.append({
            "employee": slip.employee.employee_number, "name": slip.employee.party.name, "run": slip.run.number,
            "period": f"{slip.run.period_start}..{slip.run.period_end}", "days_paid": slip.kept_paid_days,
            "earnings": dict(sorted(earnings.items())), "gross": slip.gross(),
            "deductions": dict(sorted(deductions.items())), "net": slip.net(),
            "paid_on": slip.payment.payment_date if slip.is_paid() else None})
    return {"rows": rows, "totals": _totals(rows, ("gross", "net"), by_code=("earnings", "deductions"))}


def overtime_register(month):
    """Each day of overtime in the month: hours, the quarter's so far, hours taken as time off; and what runs paid."""
    from .attendance import AttendanceDay
    from .compoff import hours_taken_off
    from .payroll import ComponentBasis, PayRunStatus, PayslipLine

    first, last = _month(month)
    rows = []
    days = AttendanceDay.objects.filter(on__range=(first, last), overtime_hours__gt=0).select_related(
        "employee__party").order_by("employee__employee_number", "on")
    running, off = {}, {}
    for day in days:
        person = day.employee
        if person.pk not in running:
            start, _end = quarter_of(first)
            running[person.pk] = sum((row.overtime_hours for row in AttendanceDay.objects.filter(
                employee=person, on__gte=start, on__lt=first)), Decimal("0"))
            off[person.pk] = hours_taken_off(person, first, last)
        running[person.pk] += day.overtime_hours
        rows.append({"employee": person.employee_number, "name": person.party.name, "on": day.on,
                     "hours": day.overtime_hours, "taken_off": off[person.pk].get(day.on, Decimal("0")),
                     "quarter_to_date": running[person.pk]})
    paid = defaultdict(Decimal)
    for line in PayslipLine.objects.filter(
            payslip__run__status=PayRunStatus.POSTED, payslip__run__period_end__range=(first, last),
            basis__in=(ComponentBasis.OVERTIME_ORDINARY, ComponentBasis.PER_OVERTIME_HOUR)).select_related(
            "payslip__employee"):
        paid[line.payslip.employee.employee_number] += line.amount
    return {"rows": rows, "paid": [{"employee": number, "amount": amount} for number, amount in sorted(paid.items())],
            "totals": {**_totals(rows, ("hours", "taken_off")), "paid": sum(paid.values(), Decimal("0"))}}
