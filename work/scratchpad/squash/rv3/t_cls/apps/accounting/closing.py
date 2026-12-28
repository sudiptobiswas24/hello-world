"""
What a period's close asks of the books themselves (registered as close checks in apps.py).

**A reconciled bank is reconciled through the period.** An account whose statements are reconciled
(`Account.reconciled_from` set) and that moved in the period has closed statements covering every day of it from the
day it is reconciled from, and none of its statements in the period left open. Closed with a month unreconciled, the
books would be signed off on a cash figure no outside source agreed.

**The year end has its foreign balances restated.** A period holding the financial year's last day, with anything in
a foreign currency open on that day (Restatement.preview), has a restatement standing at that day (AS 11 para 11(a);
accounting/restatement.py). Monthly periods inside the year are not asked: the balance-sheet date is.

TDS deducted and not deposited is asked by purchasing, which keeps the deductions (purchasing/tds.py,
tds_deposited): accounting may not read them.
"""

import datetime

from apps.core.models import Company


def bank_reconciled(period):
    from .models import Account, BankStatement, JournalLine

    owed = []
    banks = Account.objects.filter(reconciled_from__isnull=False, reconciled_from__lte=period.end_date,
                                   holds_money=True).order_by("code")
    for bank in banks:
        start = max(period.start_date, bank.reconciled_from)
        moved = JournalLine.objects.filter(account=bank, entry__posted=True, entry__date__gte=start,
                                           entry__date__lte=period.end_date).exists()
        if not moved:
            continue
        statements = list(BankStatement.objects.filter(
            bank_account=bank, start_date__lte=period.end_date, end_date__gte=start).order_by("start_date", "pk"))
        still_open = [statement for statement in statements if not statement.closed]
        if still_open:
            owed.append(f"{bank}'s statement {still_open[0].start_date:%d %b} to {still_open[0].end_date:%d %b %Y} "
                        "is not closed: reconcile it and close it.")
            continue
        cursor = start
        for statement in statements:
            if statement.start_date > cursor:
                break
            cursor = max(cursor, statement.end_date + datetime.timedelta(days=1))
        if cursor <= period.end_date:
            owed.append(f"{bank} is not reconciled from {cursor:%d %b %Y}: no closed statement covers it. "
                        "Import or key the statement, match it and close it.")
    return owed


def restatement_made(period):
    from .restatement import Restatement

    year_end = Company.get().fiscal_year_bounds(period.start_date)[1]
    if not period.start_date <= year_end <= period.end_date:
        return []
    if Restatement.objects.filter(as_of=year_end, voided_on__isnull=True).exists():
        return []
    open_items = Restatement.preview(year_end)
    if not open_items:
        return []
    return [f"{len(open_items)} foreign-currency item(s) are open at the year end, {year_end:%d %b %Y}, and no "
            "restatement stands at that day: restate them at the closing rate first."]
