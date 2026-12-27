"""
The statutory calendar (w3-gst part 2): every due date the law sets for the plant in a span of days, each with what
is still unfiled or unpaid for it, read from the records that already say so. Nothing here keeps a state of its own:
a due reads as done the moment the filing or payment it waits for is recorded, and open again if that is voided.

  GSTR-1 and GSTR-3B   the filings recorded (accounting.GstReturnFiled); 3B also its standing set-off
  GSTR-9 and GSTR-9C   the annual returns recorded (gst.annual.AnnualReturnFiled)
  TDS and TCS deposit  each month's deductions and collections, and the live challans that paid them over
  24Q, 26Q, 27Q, 27EQ  the statements recorded as filed (accounting.TdsStatement)
  PF, ESI, PT          payroll's own liabilities by account and month, less its remittances (hr.statutory_liabilities)
  Advance tax          not kept here: said so, with the share of the year's tax due by the day

The days themselves are the dated due-date rows (accounting.dated_rates.DueDateRule), confirmed by the accountant:
an extension by notification is a new row, and moves the calendar without a release.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from apps.accounting.dated_rates import Obligation, add_months, due_rule, period_of

ZERO = Decimal("0")
MONTHLY = ("gstr1", "gstr3b", "tds_deposit", "tcs_deposit", "pf", "esi", "pt")
QUARTERLY = ("24q", "26q", "27q", "27eq", "advance_tax")
YEARLY = ("gstr9", "gstr9c")
SCREENS = {"gstr1": "/accounts/gst", "gstr3b": "/accounts/gst", "gstr9": "/accounts/gstr9",
           "gstr9c": "/accounts/gstr9c", "tds_deposit": "/accounts/tds-challans", "tcs_deposit": "/accounts/tcs-challans",
           "24q": "/accounts/tds-statements", "26q": "/accounts/tds-statements", "27q": "/accounts/tds-statements",
           "27eq": "/accounts/tds-statements", "pf": "/payroll/dues", "esi": "/payroll/dues",
           "pt": "/payroll/dues", "advance_tax": ""}


def _money(value):
    from apps.core.documents import grouped

    return grouped(value)  # lakhs, as every screen shows them (O409)


def _periods(obligation, start, end):
    """Every period of `obligation` whose due date could fall from `start` to `end`: from a year before, to the end."""
    day, seen = add_months(start.replace(day=1), -13), set()
    while day <= end:
        period = period_of(obligation, day)
        if period not in seen:
            seen.add(period)
            yield period
        day = add_months(day, 1)


def _gst_return(name, period_start, as_of):
    from apps.accounting.gst import GstReturnFiled

    period = f"{period_start:%Y-%m}"
    filing = GstReturnFiled.objects.filter(return_name=name, period=period).first()
    if filing is not None:
        return "done", f"Filed on {filing.filed_on:%d %b %Y}" + (f", ARN {filing.arn}" if filing.arn else ""), None
    if name == "gstr3b":
        from .setoff import paid_by

        paid = paid_by(period)
        if paid is not None:
            return "open", f"Not filed; set off on {paid['date']:%d %b %Y}", None
    return "open", "Not filed", None


def _annual(name, period_start, as_of):
    from .annual import AnnualReturnFiled

    filing = AnnualReturnFiled.objects.filter(return_name=name, year_start=period_start).first()
    if filing is not None:
        return "done", f"Filed on {filing.filed_on:%d %b %Y}" + (f", ARN {filing.arn}" if filing.arn else ""), None
    return "open", "Not filed", None


def _tds_deposit(period_start, period_end, as_of, liabilities, accounts):
    """Tax deducted in the month from vendors' bills, and from salaries (payroll's own liability), not paid over."""
    from apps.purchasing.tds import TdsDeduction, broker_bills_waiting
    from apps.sales.brokers import BrokerBill

    last = min(period_end, as_of)
    rows = TdsDeduction.objects.filter(date__gte=period_start, date__lte=last, amount__gt=0,
                                       reversed_on__isnull=True)
    unpaid = rows.filter(Q(challan__isnull=True) | Q(challan__voided_entry__isnull=False))
    vendors = sum((row.amount for row in unpaid), ZERO)
    # The 194H on brokers' bills (O833), paid over by the same challan as the bills' deductions.
    on = {"bill_date__gte": period_start, "bill_date__lte": last, "voided_entry__isnull": True}
    brokers = BrokerBill.objects.filter(tds_amount__gt=0, **on).count()
    brokers_unpaid = list(broker_bills_waiting(**on))
    vendors += sum((bill.tds_amount for bill in brokers_unpaid), ZERO)
    count, unpaid_count = rows.count() + brokers, unpaid.count() + len(brokers_unpaid)
    salary = _payroll("tds", period_start, liabilities, accounts)
    salary_left = salary[2] if salary is not None else ZERO
    said = []
    if count:
        said.append(f"{unpaid_count} of {count} deduction(s) from bills not paid over: {_money(vendors)}"
                    if vendors else f"All {count} deduction(s) from bills paid over")
    if salary is not None:
        said.append(f"from salaries: {salary[1]}")
    if not said:
        return "done", "Nothing deducted", ZERO
    total = vendors + max(salary_left, ZERO)
    return ("open" if total > 0 else "done"), "; ".join(said), total


def _tcs_deposit(period_start, period_end, as_of):
    from apps.sales.tcs import TcsCollection

    rows = TcsCollection.objects.filter(date__gte=period_start, date__lte=min(period_end, as_of)).exclude(amount=0)
    unpaid = rows.filter(Q(challan__isnull=True) | Q(challan__voided_entry__isnull=False))
    total = sum((row.amount for row in unpaid), ZERO)
    if not rows.exists():
        return "done", "Nothing collected", ZERO
    if not total:
        return "done", f"All {rows.count()} collection(s) paid over", ZERO
    return "open", f"Collected and not paid over: {_money(total)} (credit notes may net it)", total


def _statement(obligation, period_start, period_end, as_of):
    """
    A quarter's TDS or TCS statement: filed, or what it would report. A form whose deductions these books do not keep
    (27Q, payments abroad) is "not kept", as its fee is (statement_tax refuses it), and a quarter in which nothing
    was deducted or collected owes no statement, as its deposit row reads "Nothing deducted": both read "open", and
    then "late", every quarter (O894). Asked of the same reader that works the statement's s.234E fee.
    """
    from apps.accounting.dated_rates import STATEMENT_FORMS
    from apps.accounting.tds import STATEMENT_TAX, TdsStatement, statement_words

    form = STATEMENT_FORMS[Obligation(obligation)]
    named = statement_words(form, period_start)  # the quarter's own name: Form 140 from April 2026 (O967)
    filed = TdsStatement.objects.filter(form=form, quarter_start=period_start).first()
    if filed is not None:
        return "done", f"Filed on {filed.filed_on:%d %b %Y}" + (f", receipt {filed.receipt}" if filed.receipt else ""), \
            None
    reader = STATEMENT_TAX.get(form)
    if reader is None:
        return "not_kept", f"What {named} deducts is not kept here", None
    if not reader(period_start, min(period_end, as_of)):
        nothing = "Nothing collected" if obligation == "27eq" else "Nothing deducted"
        if period_end >= as_of:
            return "open", f"The quarter is not over; {nothing[0].lower()}{nothing[1:]} so far", None
        return "done", nothing, None
    return "open", f"{named[0].upper()}{named[1:]} not recorded as filed", None


PAYROLL_KINDS = {"pf": ("pf", "pf_employer", "eps"), "esi": ("esi", "esi_employer"), "pt": ("pt",), "tds": ("tds",)}


def _payroll_accounts():
    """{obligation: {account id}}: the accounts each month's slips owed PF, ESI and PT into, by the statutory kind
    each line was worked out as (kept_statutory, a fact of the slip), and the PF month charges' accounts."""
    from apps.hr.payroll import PayslipLine
    from apps.hr.pf_charges import PfMonthCharge

    accounts = {obligation: set() for obligation in PAYROLL_KINDS}
    for kind, account in (PayslipLine.objects.filter(posted_liability_account__isnull=False)
                          .exclude(kept_statutory="").values_list("kept_statutory", "posted_liability_account")
                          .distinct()):
        for obligation, kinds in PAYROLL_KINDS.items():
            if kind in kinds:
                accounts[obligation].add(account)
    accounts["pf"] |= set(PfMonthCharge.objects.values_list("liability_account", flat=True).distinct())
    return accounts


def _payroll(obligation, period_start, liabilities, accounts):
    """Payroll's own liabilities of the month for `obligation`: owed, remitted, outstanding, by account."""
    rows = [row for row in liabilities if row["period"] == period_start and row["account"].pk in accounts[obligation]]
    if not rows:
        return None
    outstanding = sum((row["outstanding"] for row in rows), ZERO)
    said = "; ".join(f"{row['account'].name} {_money(row['outstanding'])} of {_money(row['deducted'])} outstanding"
                     if row["outstanding"] else f"{row['account'].name} {_money(row['deducted'])} remitted"
                     for row in rows)
    return ("done" if outstanding <= 0 else "open"), said, outstanding


def calendar(start, end, as_of=None):
    """
    Every due from `start` to `end`, in date order: {obligation, label, period_start, period_end, due_on, state
    (done, open, late, not_kept), detail, outstanding, screen}. `as_of` (today) decides what is late.
    """
    if end < start:
        raise ValidationError("The calendar runs from a day to a later one.")
    if (end - start).days > 400:
        raise ValidationError("Ask for at most a year of due dates at a time.")
    as_of = as_of or timezone.localdate()
    from apps.hr.payroll import statutory_liabilities

    liabilities, accounts = statutory_liabilities(as_of), _payroll_accounts()
    rows, unkept = [], set()
    for obligation in (*MONTHLY, *QUARTERLY, *YEARLY):
        label = Obligation(obligation).label
        regions = [""] if obligation != "pt" else _pt_regions()
        for region in regions:
            for period_start, period_end in _periods(obligation, start, end):
                try:
                    rule = due_rule(obligation, period_start, period_end, region)
                except ValidationError as exc:
                    if period_end < start or (obligation, region) in unkept:
                        continue
                    unkept.add((obligation, region))
                    rows.append({"obligation": obligation, "label": label, "region": region,
                                 "period_start": period_start, "period_end": period_end, "due_on": None,
                                 "state": "not_kept", "detail": " ".join(exc.messages), "outstanding": None,
                                 "screen": "/settings/due-dates"})
                    continue
                due = rule.due_for(period_end)
                if not start <= due <= end:
                    continue
                found = _state(obligation, period_start, period_end, as_of, liabilities, accounts, rule)
                if found is None:
                    continue
                state, detail, outstanding = found
                if state == "done" and obligation in MONTHLY and period_end >= as_of:
                    state, detail = "open", f"The month is not over; {detail[0].lower()}{detail[1:]}"
                if state == "open" and due < as_of:
                    state = "late"
                    detail = f"{detail}; {(as_of - due).days} day(s) past its due date"
                rows.append({"obligation": obligation,
                             "label": _named(obligation, period_start) or label + (f" ({region})" if region else ""),
                             "region": region, "period_start": period_start, "period_end": period_end,
                             "due_on": due, "state": state, "detail": detail, "outstanding": outstanding,
                             "screen": SCREENS.get(obligation, ""), "rule": rule.pk})
    return sorted(rows, key=lambda row: (row["due_on"] or datetime.date.max, row["obligation"], row["period_start"]))


def _named(obligation, period_start):
    """A quarterly statement's row named as the law names it for the quarter ("Form 140, tax deducted from
    residents"), never the 1961 Act's form on a later quarter (O967); None for any other obligation."""
    from apps.accounting.dated_rates import STATEMENT_FORMS
    from apps.accounting.tds import statement_label

    form = STATEMENT_FORMS.get(Obligation(obligation))
    return statement_label(form, period_start) if form else None


def _pt_regions():
    from apps.accounting.dated_rates import DueDateRule, due_date_rows

    due_date_rows("pt", "MH")
    return sorted(set(DueDateRule.objects.filter(obligation="pt").values_list("region", flat=True))) or ["MH"]


def _state(obligation, period_start, period_end, as_of, liabilities, accounts, rule):
    if obligation in ("gstr1", "gstr3b"):
        if period_end >= as_of:
            return "open", "The month is not over", None
        return _gst_return(obligation, period_start, as_of)
    if obligation in YEARLY:
        return _annual(obligation, period_start, as_of)
    if obligation == "tds_deposit":
        return _tds_deposit(period_start, period_end, as_of, liabilities, accounts)
    if obligation == "tcs_deposit":
        return _tcs_deposit(period_start, period_end, as_of)
    if obligation in ("24q", "26q", "27q", "27eq"):
        return _statement(obligation, period_start, period_end, as_of)
    if obligation in ("pf", "esi", "pt"):
        if not accounts[obligation]:
            return None  # no pay run has ever owed it: not the plant's obligation, or not paid through payroll
        found = _payroll(obligation, period_start, liabilities, accounts)
        if found is None:
            # Not "nothing owed": payroll has owed it before, so a month without a posted run is a run still to post.
            return "open", ("The month's pay run is not posted yet" if period_end >= as_of
                            else "No pay run is posted for the month"), None
        return found
    if obligation == "advance_tax":
        share = rule.portion_percent
        return "not_kept", (f"Advance tax is not kept here: by this day, {share.normalize():f}% of the year's tax "
                            "(s.211)" if share is not None else "Advance tax is not kept here"), None
    return None


def statement_24q(start, end):
    """
    What the quarter's 24Q deducted from salary, the ceiling of its s.234E fee: each posted slip's income tax and each
    full-and-final settlement's, as the statement's own working list reads them (hr.salary_tax.salary_tds_return).
    """
    from apps.hr.salary_tax import salary_tds_return

    return sum((row["tax"] for row in salary_tds_return(start, end)), ZERO)


def statement_27eq(start, end):
    """What the quarter's 27EQ collected, net of what credit notes gave back (sales.tcs.tcs_return): its fee's ceiling."""
    from apps.sales.tcs import tcs_return

    return sum((row["amount"] for row in tcs_return(start, end)), ZERO)
