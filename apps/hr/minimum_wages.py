"""
Every wage against the minimum wage (L33): a payslip as its run posts, a contract worker's daily wage as it is
entered or changed. The rate is the confirmed one for the state, scheduled employment, zone and skill on the
day (basic and the variable dearness allowance from its day, so a VDA revision from 1 January or 1 July is read
from that day). Refused with the shortfall named; nothing posts below it.
"""
import calendar
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.accounting.models import round_money
from apps.core.models import to_date

from .statutory import MinimumWage, Skill, refuse_unconfirmed

# A month's rate is a daily one over the 26 working days the notifications divide it by (to confirm with the
# accountant for each state's notification: West Bengal's daily rates are the monthly over 26).
DAYS_A_MONTH = Decimal("26")


def minimum_wage(state, employment, zone, skill, day):
    """The confirmed MinimumWage row standing on `day`, a zone's own before the state's; refused if none."""
    day = to_date(day)
    what = f"the minimum wage for {employment}, {Skill(skill).label.lower()}, in {state}" + (f" {zone}" if zone else "")
    row = MinimumWage.objects.filter(
        state=state, employment=employment, skill=skill, zone__in=(zone or "", ""), effective_from__lte=day,
    ).order_by("-effective_from", "-zone").first()
    if row is None:
        raise ValidationError(f"There is no {what} from {day:%d %b %Y} or before, so the wage cannot be checked "
                              "against it. Enter it under People > Minimum wages.")
    if row.confirmed_on is None:
        refuse_unconfirmed(f"{what[0].upper()}{what[1:]} of {row.monthly.normalize():f}", row.effective_from,
                           "People > Minimum wages")
    return row, what


def _amount(value):
    return format(value.normalize() if value == value.to_integral() else value, "f")


def check_payslip(slip):
    """
    Refuse a slip whose basic and dearness allowance (the components marked as ordinary wages) for the days it
    pays come to less than the minimum wage for those days. Arrears of earlier months paid on it are not this
    month's wage. A person with no scheduled employment, skill or work state set is not under a notification.
    """
    from .arrears import ArrearsMonth
    from .payroll import ComponentKind

    employee = slip.employee
    details = getattr(employee, "pay_details", None)
    employment = getattr(details, "scheduled_employment", "") if details is not None else ""
    skill = getattr(details, "skill", "") if details is not None else ""
    if not (employee.work_state and employment and skill):
        return
    row, what = minimum_wage(employee.work_state, employment, getattr(details, "wage_zone", ""), skill,
                             slip.run.period_end)
    # The month's rate for the run's share of a month (a fortnight's run is held to its half), for the days paid.
    start, end = slip.run.period_start, slip.run.period_end
    month_days = calendar.monthrange(end.year, end.month)[1]
    share = min(Decimal((end - start).days + 1), Decimal(month_days))
    minimum = round_money(row.monthly * share * slip.paid_proportion() / Decimal(month_days))
    earned = [line for line in slip.lines.select_related("component") if line.kind == ComponentKind.EARNING]
    # Basic and DA where the plant marks them (setup_payroll does); a plant that marks none has no other way to say
    # which earnings are wages, and its slip's earnings stand for them.
    lines = [line for line in earned if line.component.is_ordinary_wages] or earned
    wages = sum((line.amount for line in lines), Decimal("0"))
    ordinary = {line.component_id for line in lines}
    wages -= sum((month.arrears for month in ArrearsMonth.objects.filter(
        paid_on=slip, revision__component_id__in=ordinary)), Decimal("0"))
    if wages < minimum:
        raise ValidationError(
            f"{employee} is paid {_amount(wages)} in wages for "
            f"{slip.run.period_start:%d %b} to {slip.run.period_end:%d %b %Y}, below {what} of {_amount(minimum)} "
            f"for the days paid: short by {_amount(minimum - wages)}. Raise their pay from the day the rate applies.")


def contract_wages_below(day):
    """
    Contract workers working on `day` whose daily wage is below the minimum standing that day: what a VDA revision
    from 1 January or 1 July leaves short, to be raised from its day (People > Labour contractors).
    """
    from .contract_labour import ContractWorker

    short = []
    for worker in ContractWorker.objects.filter(joined_on__lte=day).exclude(left_on__lt=day).exclude(skill="") \
            .select_related("contractor__party").order_by("pk"):
        try:
            check_daily_wage(worker, day)
        except ValidationError as refused:
            short.append((worker, " ".join(refused.messages)))
    return short


def check_daily_wage(worker, day):
    """Refuse a contract worker's daily wage below the month's minimum over 26 days on `day`."""
    if not (worker.work_state and worker.scheduled_employment and worker.skill):
        return
    row, what = minimum_wage(worker.work_state, worker.scheduled_employment, worker.wage_zone, worker.skill, day)
    daily = round_money(row.monthly / DAYS_A_MONTH)
    if worker.daily_wage < daily:
        raise ValidationError({"daily_wage": [
            f"{_amount(worker.daily_wage)} a day is below {what} on {to_date(day):%d %b %Y}: "
            f"{_amount(daily)} a day ({_amount(row.monthly)} a month over 26 days), short by "
            f"{_amount(daily - worker.daily_wage)}."]})
