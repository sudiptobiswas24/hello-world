"""
The annual accounts (L30): the balance sheet and the statement of profit and loss in the form of Schedule III,
Division I, of the Companies Act, 2013; the cash-flow statement by the indirect method of AS 3; and the day book.

Every figure is derived from posted journal lines, as reports.py derives the plain statements: nothing here is
stored, so a correction posted tomorrow is in tomorrow's statements.

Each account is reported under one Schedule III heading. The heading is the account's own
(`Account.schedule_heading`), else the nearest parent's, else one worked out from what the account is used for
(the company's receivable, payable, inventory and revenue accounts, a bank or cash account, and what other
modules register: an asset category's accounts are property, plant and equipment). An account reported under a
worked-out heading is listed in `inferred`, so the accountant sees what to classify before the accounts are
signed.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.utils import timezone

from apps.core.models import Company, to_date

from .models import Account, AccountType, BooksOpening, JournalEntry, JournalLine, PartyTaxProfile

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

# Which side a heading sits on. A heading may be given only to an account of a type on its side.
ASSETS, EQUITY_AND_LIABILITIES, INCOME, EXPENSES = "assets", "equity_and_liabilities", "income", "expenses"
SIDE_OF_TYPE = {
    AccountType.ASSET: {ASSETS},
    AccountType.LIABILITY: {EQUITY_AND_LIABILITIES},
    AccountType.EQUITY: {EQUITY_AND_LIABILITIES},
    AccountType.INCOME: {INCOME},
    # Exceptional and extraordinary items and tax are expenses' side: an income account there reads negative.
    AccountType.EXPENSE: {EXPENSES},
}

# (key, label, side, group). The order is Schedule III's.
HEADINGS = [
    # Equity and liabilities
    ("share_capital", "Share capital", EQUITY_AND_LIABILITIES, "shareholders_funds"),
    ("reserves_and_surplus", "Reserves and surplus", EQUITY_AND_LIABILITIES, "shareholders_funds"),
    ("share_warrants", "Money received against share warrants", EQUITY_AND_LIABILITIES, "shareholders_funds"),
    ("share_application_money", "Share application money pending allotment", EQUITY_AND_LIABILITIES,
     "share_application"),
    ("long_term_borrowings", "Long-term borrowings", EQUITY_AND_LIABILITIES, "non_current_liabilities"),
    ("deferred_tax_liabilities", "Deferred tax liabilities (net)", EQUITY_AND_LIABILITIES, "non_current_liabilities"),
    ("other_long_term_liabilities", "Other long-term liabilities", EQUITY_AND_LIABILITIES, "non_current_liabilities"),
    ("long_term_provisions", "Long-term provisions", EQUITY_AND_LIABILITIES, "non_current_liabilities"),
    ("short_term_borrowings", "Short-term borrowings", EQUITY_AND_LIABILITIES, "current_liabilities"),
    ("trade_payables_msme", "Trade payables: micro and small enterprises", EQUITY_AND_LIABILITIES,
     "current_liabilities"),
    ("trade_payables_others", "Trade payables: others", EQUITY_AND_LIABILITIES, "current_liabilities"),
    ("other_current_liabilities", "Other current liabilities", EQUITY_AND_LIABILITIES, "current_liabilities"),
    ("short_term_provisions", "Short-term provisions", EQUITY_AND_LIABILITIES, "current_liabilities"),
    # Assets
    ("property_plant_equipment", "Property, plant and equipment", ASSETS, "non_current_assets"),
    ("intangible_assets", "Intangible assets", ASSETS, "non_current_assets"),
    ("capital_work_in_progress", "Capital work-in-progress", ASSETS, "non_current_assets"),
    ("intangible_assets_under_development", "Intangible assets under development", ASSETS, "non_current_assets"),
    ("non_current_investments", "Non-current investments", ASSETS, "non_current_assets"),
    ("deferred_tax_assets", "Deferred tax assets (net)", ASSETS, "non_current_assets"),
    ("long_term_loans_and_advances", "Long-term loans and advances", ASSETS, "non_current_assets"),
    ("other_non_current_assets", "Other non-current assets", ASSETS, "non_current_assets"),
    ("current_investments", "Current investments", ASSETS, "current_assets"),
    ("inventories", "Inventories", ASSETS, "current_assets"),
    ("trade_receivables", "Trade receivables", ASSETS, "current_assets"),
    ("cash_and_cash_equivalents", "Cash and cash equivalents", ASSETS, "current_assets"),
    ("short_term_loans_and_advances", "Short-term loans and advances", ASSETS, "current_assets"),
    ("other_current_assets", "Other current assets", ASSETS, "current_assets"),
    # Statement of profit and loss
    ("revenue_from_operations", "Revenue from operations", INCOME, "revenue"),
    ("other_income", "Other income", INCOME, "revenue"),
    ("cost_of_materials_consumed", "Cost of materials consumed", EXPENSES, "expenses"),
    ("purchases_of_stock_in_trade", "Purchases of stock-in-trade", EXPENSES, "expenses"),
    ("changes_in_inventories", "Changes in inventories of finished goods, work-in-progress and stock-in-trade",
     EXPENSES, "expenses"),
    ("employee_benefits_expense", "Employee benefits expense", EXPENSES, "expenses"),
    ("finance_costs", "Finance costs", EXPENSES, "expenses"),
    ("depreciation_and_amortisation", "Depreciation and amortisation expense", EXPENSES, "expenses"),
    ("other_expenses", "Other expenses", EXPENSES, "expenses"),
    ("exceptional_items", "Exceptional items", EXPENSES, "exceptional"),
    ("extraordinary_items", "Extraordinary items", EXPENSES, "extraordinary"),
    ("current_tax", "Current tax", EXPENSES, "tax"),
    ("deferred_tax", "Deferred tax", EXPENSES, "tax"),
]
HEADING_CHOICES = [(key, label) for key, label, _side, _group in HEADINGS]
LABEL = dict(HEADING_CHOICES)
SIDE = {key: side for key, _label, side, _group in HEADINGS}
GROUP = {key: group for key, _label, _side, group in HEADINGS}

GROUP_LABELS = {
    "shareholders_funds": "Shareholders' funds",
    "share_application": "Share application money pending allotment",
    "non_current_liabilities": "Non-current liabilities",
    "current_liabilities": "Current liabilities",
    "non_current_assets": "Non-current assets",
    "current_assets": "Current assets",
}
BALANCE_SHEET_GROUPS = {
    EQUITY_AND_LIABILITIES: ["shareholders_funds", "share_application", "non_current_liabilities",
                             "current_liabilities"],
    ASSETS: ["non_current_assets", "current_assets"],
}

# Where a heading's change in the year goes in the cash-flow statement.
FIXED_ASSETS = {"property_plant_equipment", "intangible_assets", "capital_work_in_progress",
                "intangible_assets_under_development"}
INVESTING = {"non_current_investments", "current_investments", "long_term_loans_and_advances"}
FINANCING = {"share_capital", "reserves_and_surplus", "share_warrants", "share_application_money",
             "long_term_borrowings", "short_term_borrowings"}
CASH = "cash_and_cash_equivalents"
# Every other balance-sheet heading is working capital: operating.

# Other modules say what an account is used for, without accounting importing them (assets registers its
# categories' accounts at ready()). Each is a callable returning {account_id: heading}.
HEADING_HINTS = []


def register_heading_hint(hint):
    if hint not in HEADING_HINTS:
        HEADING_HINTS.append(hint)


def refuse_a_heading_on_the_wrong_side(account_type, heading):
    """Asked by Account.save(): a receivable under Revenue from operations adds an asset to income."""
    if not heading:
        return
    if heading not in SIDE:
        raise ValidationError({"schedule_heading": [f"{heading!r} is not a Schedule III heading."]})
    if SIDE[heading] not in SIDE_OF_TYPE.get(account_type, set()):
        raise ValidationError({"schedule_heading": [
            f"{LABEL[heading]} is not a heading for an {account_type} account."]})


def _defaults_by_use():
    """What the company's own settings say an account is, for an account nobody classified."""
    company = Company.objects.order_by("pk").first()
    hints = {}
    for hint in HEADING_HINTS:
        hints.update(hint())
    if company is not None:
        for field, heading in (
            ("default_receivable_account_id", "trade_receivables"),
            ("default_payable_account_id", "trade_payables_others"),
            ("default_inventory_account_id", "inventories"),
            ("default_revenue_account_id", "revenue_from_operations"),
            ("default_cogs_account_id", "cost_of_materials_consumed"),
            ("default_purchase_expense_account_id", "cost_of_materials_consumed"),
            ("vendor_prepayment_account_id", "short_term_loans_and_advances"),
        ):
            account_id = getattr(company, field, None)
            if account_id:
                hints.setdefault(account_id, heading)
    return hints


BY_TYPE = {
    AccountType.ASSET: "other_current_assets",
    AccountType.LIABILITY: "other_current_liabilities",
    AccountType.EQUITY: "reserves_and_surplus",
    AccountType.INCOME: "other_income",
    AccountType.EXPENSE: "other_expenses",
}


class Classification:
    """Every account's heading, worked out once per report."""

    def __init__(self):
        self.accounts = {account.pk: account for account in Account.objects.all()}
        self.hints = _defaults_by_use()
        self.heading, self.inferred = {}, set()
        for account in self.accounts.values():
            self.heading[account.pk] = self._classify(account)

    def _classify(self, account):
        seen, node = set(), account
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            if node.schedule_heading:
                return node.schedule_heading
            node = self.accounts.get(node.parent_id)
        self.inferred.add(account.pk)
        if account.holds_money:
            # A liability may hold money too (Account._check_money: a card, a cash credit): drawn on, it is an
            # overdraft, which balance_sheet moves to short-term borrowings and the cash flow nets from cash.
            return CASH
        hint = self.hints.get(account.pk)
        if hint and SIDE[hint] in SIDE_OF_TYPE.get(account.account_type, set()):
            return hint
        return BY_TYPE[account.account_type]

    def is_cash(self, account_id):
        account = self.accounts[account_id]
        return account.holds_money or self.heading[account_id] == CASH

    def inferred_rows(self, used):
        return [{"account_id": pk, "code": self.accounts[pk].code, "name": self.accounts[pk].name,
                 "heading": self.heading[pk], "heading_label": LABEL[self.heading[pk]]}
                for pk in sorted(self.inferred & set(used), key=lambda pk: self.accounts[pk].code)]


# Udyam categories Schedule III Division I (as amended on 24 March 2021) splits trade payables by: dues of micro
# and small enterprises, apart from dues of others. A medium enterprise is among the others.
MICRO_AND_SMALL = ("micro", "small")


def _micro_and_small_dues(classified, end, entries=None):
    """
    {account: debit-positive balance at `end`} of what micro and small vendors are owed on each account reported
    as trade payables (others).

    Every vendor posts to the one payable control account, which is classified as others, so the heading for
    micro and small dues could never be reached and a micro vendor's 50,000 read among the others. Each line on a
    payable carries its vendor, and the vendor's Udyam category is its tax profile's: read as it stands, as
    purchasing's MSME report reads it for a payment still owed.
    """
    accounts = [pk for pk, heading in classified.heading.items() if heading == "trade_payables_others"]
    vendors = PartyTaxProfile.objects.filter(msme_category__in=MICRO_AND_SMALL).values("party")
    lines = JournalLine.objects.filter(entry__posted=True, account__in=accounts, party__in=vendors)
    if end:
        lines = lines.filter(entry__date__lte=end)
    if entries is not None:
        lines = lines.filter(entry__in=entries)
    return {row["account"]: money((row["debit"] or ZERO) - (row["credit"] or ZERO))
            for row in lines.values("account").annotate(debit=Sum("debit"), credit=Sum("credit"))}


def _split_by_vendor(heading, account_id, balance, dues):
    """[(heading, balance)]: a trade payable split into micro and small enterprises' dues and the others'."""
    owed = dues.get(account_id, ZERO) if heading == "trade_payables_others" else ZERO
    return [("trade_payables_msme", owed), (heading, balance - owed)] if owed else [(heading, balance)]


def _balances(start=None, end=None, entries=None):
    """Debits less credits per account over a window of posted lines (either end open), or over `entries` alone."""
    lines = JournalLine.objects.filter(entry__posted=True)
    if entries is not None:
        lines = lines.filter(entry__in=entries)
    if start:
        lines = lines.filter(entry__date__gte=start)
    if end:
        lines = lines.filter(entry__date__lte=end)
    return {row["account"]: money((row["debit"] or ZERO) - (row["credit"] or ZERO))
            for row in lines.values("account").annotate(debit=Sum("debit"), credit=Sum("credit"))}


def money(value):
    """A sum at the two places its column keeps: SQLite returns 100 where PostgreSQL returns 100.00."""
    return Decimal(value).quantize(CENT)


def year_start_for(day):
    """The first day of the financial year `day` falls in (April, unless the company says otherwise)."""
    company = Company.objects.order_by("pk").first()
    month = (company.fiscal_year_start_month if company and company.fiscal_year_start_month else 4)
    year = day.year if day.month >= month else day.year - 1
    return datetime.date(year, month, 1)


def _year_before(day):
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)


def _account_row(account, figures):
    return {"account_id": account.pk, "code": account.code, "name": account.name, **figures}


def _columns(keys, values):
    return dict(zip(keys, values))


COLUMNS = ("current", "previous")


def balance_sheet(as_of=None, previous=None):
    """
    The balance sheet at `as_of` beside the one at `previous` (the end of the year before, unless given).

    Assets read debit-positive, equity and liabilities credit-positive. A bank or cash account overdrawn is a
    short-term borrowing, not a negative asset. Accumulated profit is derived, as reports.balance_sheet derives
    it, and stands in Reserves and surplus as the surplus in the statement of profit and loss.
    """
    as_of = to_date(as_of) or timezone.localdate()
    year_start = year_start_for(as_of)
    previous = to_date(previous) or (year_start - datetime.timedelta(days=1))
    if previous >= as_of:
        raise ValidationError(f"The comparative date {previous} is not before {as_of}.")
    classified = Classification()
    dates = (as_of, previous)
    balances = [_balances(end=day) for day in dates]
    dues = [_micro_and_small_dues(classified, day) for day in dates]

    per_heading = defaultdict(lambda: defaultdict(lambda: [ZERO, ZERO]))
    used = set()
    for column, figures in enumerate(balances):
        for account_id, balance in figures.items():
            heading = classified.heading[account_id]
            side = SIDE[heading]
            if side not in (ASSETS, EQUITY_AND_LIABILITIES):
                continue
            if classified.is_cash(account_id) and balance < 0:
                heading = "short_term_borrowings"  # an overdraft, repayable on demand
            elif classified.is_cash(account_id) and SIDE[heading] != ASSETS:
                heading = CASH  # a card or cash credit paid beyond what is owed on it is money in hand
            for heading, part in _split_by_vendor(heading, account_id, balance, dues[column]):
                if not part:
                    continue
                used.add(account_id)
                presented = part if SIDE[heading] == ASSETS else -part
                per_heading[heading][account_id][column] += presented

    profit = [_profit(None, day) for day in dates]
    surplus = "Surplus in the statement of profit and loss"

    sides = {}
    for side, groups in BALANCE_SHEET_GROUPS.items():
        side_total = [ZERO, ZERO]
        group_rows = []
        for group in groups:
            group_total = [ZERO, ZERO]
            heading_rows = []
            for key, label, heading_side, heading_group in HEADINGS:
                if heading_group != group:
                    continue
                accounts = per_heading.get(key, {})
                rows = [_account_row(classified.accounts[pk], _columns(COLUMNS, figures))
                        for pk, figures in sorted(accounts.items(), key=lambda item: classified.accounts[item[0]].code)]
                total = [sum((figures[i] for figures in accounts.values()), ZERO) for i in range(2)]
                if key == "reserves_and_surplus":
                    rows.append({"account_id": None, "code": "", "name": surplus, **_columns(COLUMNS, profit)})
                    total = [total[i] + profit[i] for i in range(2)]
                if not rows:
                    continue
                heading_rows.append({"key": key, "label": label, **_columns(COLUMNS, total), "accounts": rows})
                group_total = [group_total[i] + total[i] for i in range(2)]
            if heading_rows:
                group_rows.append({"key": group, "label": GROUP_LABELS[group], **_columns(COLUMNS, group_total),
                                   "headings": heading_rows})
                side_total = [side_total[i] + group_total[i] for i in range(2)]
        sides[side] = {"groups": group_rows, **_columns(COLUMNS, side_total)}

    balanced = all(sides[ASSETS][column] == sides[EQUITY_AND_LIABILITIES][column] for column in COLUMNS)
    return {
        "as_of": as_of, "previous_as_of": previous, "year_start": year_start,
        "equity_and_liabilities": sides[EQUITY_AND_LIABILITIES], "assets": sides[ASSETS],
        "balanced": balanced,
        "inferred": classified.inferred_rows(used),
    }


def _profit(start, end, entries=None):
    """Income less expenses over a window: every income and expense account, classified or not."""
    lines = JournalLine.objects.filter(
        entry__posted=True, account__account_type__in=[AccountType.INCOME, AccountType.EXPENSE])
    if entries is not None:
        lines = lines.filter(entry__in=entries)
    if start:
        lines = lines.filter(entry__date__gte=start)
    if end:
        lines = lines.filter(entry__date__lte=end)
    totals = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return money((totals["credit"] or ZERO) - (totals["debit"] or ZERO))


def _year(start, end):
    end = to_date(end) or timezone.localdate()
    start = to_date(start) or year_start_for(end)
    if start > end:
        raise ValidationError(f"The year starts on {start:%d-%m-%Y}, after it ends on {end:%d-%m-%Y}.")
    return start, end


def _previous_year(start, end):
    return _year_before(start), _year_before(end)


def _profit_and_loss_figures(start, end, classified):
    """Per heading and account: income credit-positive, everything on the expenses side debit-positive."""
    movement = _balances(start=start, end=end)
    headings = defaultdict(dict)
    for account_id, balance in movement.items():
        heading = classified.heading[account_id]
        if SIDE[heading] not in (INCOME, EXPENSES) or not balance:
            continue
        headings[heading][account_id] = -balance if SIDE[heading] == INCOME else balance
    return headings


def profit_and_loss(start=None, end=None):
    """The statement of profit and loss for a year (the financial year `end` falls in) beside the year before."""
    start, end = _year(start, end)
    previous = _previous_year(start, end)
    classified = Classification()
    figures = [_profit_and_loss_figures(start, end, classified),
               _profit_and_loss_figures(*previous, classified)]

    def heading_row(key):
        ids = set(figures[0].get(key, {})) | set(figures[1].get(key, {}))
        accounts = [_account_row(classified.accounts[pk], _columns(COLUMNS, [
            figures[i].get(key, {}).get(pk, ZERO) for i in range(2)]))
            for pk in sorted(ids, key=lambda pk: classified.accounts[pk].code)]
        total = [sum(figures[i].get(key, {}).values(), ZERO) for i in range(2)]
        return {"key": key, "label": LABEL[key], **_columns(COLUMNS, total), "accounts": accounts}, total

    def total_of(keys):
        rows, total = [], [ZERO, ZERO]
        for key in keys:
            row, figure = heading_row(key)
            if row["accounts"]:
                rows.append(row)
            total = [total[i] + figure[i] for i in range(2)]
        return rows, total

    revenue, revenue_total = total_of(["revenue_from_operations"])
    other, other_total = total_of(["other_income"])
    income = [revenue_total[i] + other_total[i] for i in range(2)]
    expense_keys = [key for key, _l, _s, group in HEADINGS if group == "expenses"]
    expenses, expense_total = total_of(expense_keys)
    before_exceptional = [income[i] - expense_total[i] for i in range(2)]
    exceptional, exceptional_total = total_of(["exceptional_items"])
    before_extraordinary = [before_exceptional[i] - exceptional_total[i] for i in range(2)]
    extraordinary, extraordinary_total = total_of(["extraordinary_items"])
    before_tax = [before_extraordinary[i] - extraordinary_total[i] for i in range(2)]
    tax, tax_total = total_of(["current_tax", "deferred_tax"])
    profit = [before_tax[i] - tax_total[i] for i in range(2)]

    steps = []
    for key, label, total, headings in (
        ("revenue_from_operations", "I. Revenue from operations", revenue_total, revenue),
        ("other_income", "II. Other income", other_total, other),
        ("total_income", "III. Total income (I + II)", income, []),
        ("expenses", "IV. Expenses", expense_total, expenses),
        ("profit_before_exceptional",
         "V. Profit before exceptional and extraordinary items and tax (III - IV)", before_exceptional, []),
        ("exceptional_items", "VI. Exceptional items", exceptional_total, exceptional),
        ("profit_before_extraordinary", "VII. Profit before extraordinary items and tax (V - VI)",
         before_extraordinary, []),
        ("extraordinary_items", "VIII. Extraordinary items", extraordinary_total, extraordinary),
        ("profit_before_tax", "IX. Profit before tax (VII - VIII)", before_tax, []),
        ("tax_expense", "X. Tax expense", tax_total, tax),
        ("profit_for_the_period", "XI. Profit (loss) for the period (IX - X)", profit, []),
    ):
        steps.append({"key": key, "label": label, **_columns(COLUMNS, total), "headings": headings})

    used = set(figures[0]) | set(figures[1])
    used_accounts = {pk for heading in used for i in range(2) for pk in figures[i].get(heading, {})}
    # The derived profit is the check: every income and expense account is in a step, once.
    ties = all(profit[i] == _profit(*window) for i, window in enumerate(((start, end), previous)))
    return {
        "start": start, "end": end, "previous_start": previous[0], "previous_end": previous[1],
        "steps": steps, "profit": _columns(COLUMNS, profit), "ties": ties,
        "inferred": classified.inferred_rows(used_accounts),
    }


TAX_HEADINGS = ("current_tax", "deferred_tax")


def _accounts_settling(expense_headings, classified, end, leaving=frozenset()):
    """
    The working-capital accounts that hold what the expenses under `expense_headings` owe until it is paid: the
    provision for tax, deferred tax, advance tax set off against the provision; interest accrued.

    AS 3 (paras 30-31, 34) shows the cash paid for interest and for income taxes, not the expense: the part unpaid
    at the year end sits on these accounts, and was read as working capital, so 'Income taxes paid' read the
    35,000 provided and not the 20,000 paid. Read from the ledger, as everything here is: every account that
    shares a posted entry with such an expense, or with an account found so, whose every posted entry is made of
    nothing but these accounts, the expense, and cash. An account that also takes anything else (a trade payable
    a vendor's interest is booked to, a TDS account salaries are deducted to) is left as working capital, and an
    account under a borrowing or a fixed-asset heading is never one: it stays in its own section.
    """
    expense = {pk for pk, heading in classified.heading.items() if heading in expense_headings}
    if not expense:
        return set()
    candidates = {pk for pk, heading in classified.heading.items()
                  if SIDE[heading] in (ASSETS, EQUITY_AND_LIABILITIES) and heading != CASH
                  and heading not in FIXED_ASSETS | INVESTING | FINANCING and not classified.is_cash(pk)
                  and pk not in leaving}
    posted = JournalLine.objects.filter(entry__posted=True, entry__date__lte=end)
    entries = defaultdict(set)
    found, asked = set(), set(expense)
    while asked:
        for entry_id, account_id in posted.filter(entry__in=posted.filter(account__in=asked).values("entry")) \
                .values_list("entry_id", "account_id"):
            entries[entry_id].add(account_id)
        reached = {pk for accounts in entries.values() for pk in accounts} & candidates
        asked, found = reached - found, found | reached
    allowed = lambda pk: pk in expense or classified.is_cash(pk)  # noqa: E731
    while True:
        outside = {pk for accounts in entries.values() if accounts & found
                   for pk in accounts if pk in found and any(not allowed(other) and other not in found
                                                             for other in accounts)}
        if not outside:
            return found
        found -= outside


def _disposals(start, end, classified):
    """
    (loss, proceeds): what the year's disposals of fixed assets took to profit, debit-positive (a gain reads
    negative), and the cash they brought in.

    A disposal is an entry dated in the year that takes a fixed asset off (its fixed-asset lines net to a credit)
    with a gain or loss, and that otherwise moves only cash; or the reversal of one (a reinstatement). AS 3 para
    15(b) shows the receipts under investing and para 12 takes the gain out of operating: left alone, the gain
    stayed in operating profit and the sale read at its book value, 6,000 and 10,000 where 0 and 16,000 were
    received. A sale on credit is not one: its proceeds reach the bank later, through a receivable, which is where
    the statement shows them; and a capitalisation, whose fixed-asset lines net to a debit, is a purchase.
    """
    lines = JournalLine.objects.filter(entry__posted=True, entry__date__gte=start, entry__date__lte=end)
    touched = lines.filter(account__in=[pk for pk, heading in classified.heading.items() if heading in FIXED_ASSETS])
    by_entry = defaultdict(list)
    for entry_id, account_id, debit, credit in lines.filter(entry__in=touched.values("entry")).values_list(
            "entry_id", "account_id", "debit", "credit"):
        by_entry[entry_id].append((account_id, debit - credit))
    reverses = dict(JournalEntry.objects.filter(pk__in=list(by_entry)).values_list("pk", "reverses_id"))
    # A reinstatement this year of a sale made in an earlier one: the sale is read whatever its date.
    earlier = {pk for pk in reverses.values() if pk is not None and pk not in by_entry}
    for entry_id, account_id, debit, credit in JournalLine.objects.filter(entry__in=earlier).values_list(
            "entry_id", "account_id", "debit", "credit"):
        by_entry.setdefault(entry_id, []).append((account_id, debit - credit))

    def sorted_lines(entry_id):
        fixed = profit = cash = ZERO
        for account_id, amount in by_entry.get(entry_id, []):
            heading = classified.heading[account_id]
            if heading in FIXED_ASSETS:
                fixed += amount
            elif classified.is_cash(account_id):
                cash += amount
            elif SIDE[heading] in (INCOME, EXPENSES) and heading != "depreciation_and_amortisation":
                profit += amount
            else:
                return None  # a receivable, a payable, a depreciation charge: not a disposal for cash
        return fixed, profit, cash

    loss = proceeds = ZERO
    for entry_id in [pk for pk in by_entry if pk not in earlier]:
        figures = sorted_lines(entry_id)
        if figures is None or not figures[1]:
            continue
        original = sorted_lines(reverses.get(entry_id)) if reverses.get(entry_id) in by_entry else None
        if figures[0] < 0 or (original is not None and original[0] < 0 and original[1]):
            loss += figures[1]
            proceeds += figures[2]
    return loss, proceeds


def _books_opening_entries(start, end):
    """
    The posted entries dated in the window that stand against the books' opening account: the opening balances
    brought in at go-live (the import, an asset typed in, the opening stock-take), their reversals, and any
    correction of them made later. None if the books have no opening set.

    They are the position the books started from, not money that moved: an opening bank balance, a machine typed
    in at its written-down value or the opening stock did not come in or go out in the year (O747).
    """
    books = BooksOpening.get()
    if books is None:
        return None
    return (JournalEntry.objects.filter(posted=True, date__gte=start, date__lte=end,
                                        lines__account=books.opening_account_id).values("pk").distinct())


def _with(first, second, sign=1):
    """Two {account: balance} added (or the second taken from the first)."""
    return {pk: first.get(pk, ZERO) + sign * second.get(pk, ZERO) for pk in set(first) | set(second)}


def _cash_flow_year(start, end, classified):
    """
    One column of the cash-flow statement, as {line key: figure}, with the cash at each end.

    The year opens on the balances the day before it, and on the books' opening where the books opened inside it.
    Read from the day before alone, a first year took every opening balance as a movement: the opening bank
    balance and stock, the machines typed in, the open bills, each against 3900 Opening balances, read as cash
    spent in every section and the 3900 credit as 4,54,22,383.33 raised in financing (O747).
    """
    opened = _books_opening_entries(start, end)
    before = start - datetime.timedelta(days=1)
    opening = _balances(end=before)
    closing = _balances(end=end)
    movement = _balances(start=start, end=end)
    if opened is not None:
        brought_in = _balances(entries=opened)
        opening, movement = _with(opening, brought_in), _with(movement, brought_in, -1)

    def pl_total(*headings):
        return sum((balance for pk, balance in movement.items() if classified.heading[pk] in headings), ZERO)

    profit = _profit(start, end) - (_profit(None, None, entries=opened) if opened is not None else ZERO)
    tax = pl_total("current_tax", "deferred_tax")
    depreciation = pl_total("depreciation_and_amortisation")
    finance = pl_total("finance_costs")

    taxes = _accounts_settling(TAX_HEADINGS, classified, end)
    interest = _accounts_settling(("finance_costs",), classified, end, leaving=taxes)
    dues_opening = _micro_and_small_dues(classified, before)
    if opened is not None:
        dues_opening = _with(dues_opening, _micro_and_small_dues(classified, None, entries=opened))
    dues_closing = _micro_and_small_dues(classified, end)
    change = defaultdict(lambda: ZERO)  # debit-positive change per balance-sheet heading, cash left out
    owed = defaultdict(lambda: ZERO)  # the same, of what tax and interest owe until paid
    cash_open = cash_close = ZERO
    for pk in set(opening) | set(closing):
        heading = classified.heading[pk]
        if SIDE[heading] not in (ASSETS, EQUITY_AND_LIABILITIES):
            continue
        if classified.is_cash(pk):
            cash_open += opening.get(pk, ZERO)
            cash_close += closing.get(pk, ZERO)
            continue
        moved = closing.get(pk, ZERO) - opening.get(pk, ZERO)
        if pk in taxes or pk in interest:
            owed["tax" if pk in taxes else "interest"] += moved
            continue
        dues_moved = dues_closing.get(pk, ZERO) - dues_opening.get(pk, ZERO)
        for part_heading, part in _split_by_vendor(heading, pk, moved, {pk: dues_moved}):
            change[part_heading] += part

    disposal_loss, disposal_proceeds = _disposals(start, end, classified)
    lines = {
        "profit_before_tax": profit + tax,
        "depreciation_and_amortisation": depreciation,
        "fixed_asset_disposals": disposal_loss,
        "finance_costs": finance,
    }
    for key, _label, side, _group in HEADINGS:
        if side in (ASSETS, EQUITY_AND_LIABILITIES) and key != CASH and key not in FIXED_ASSETS | INVESTING | FINANCING:
            lines[f"working_capital:{key}"] = -change[key]
    lines["income_taxes_paid"] = -(tax + owed["tax"])
    lines["fixed_assets"] = -(sum((change[key] for key in FIXED_ASSETS), ZERO) + depreciation + disposal_loss) \
        - disposal_proceeds
    lines["fixed_asset_proceeds"] = disposal_proceeds
    for key in sorted(INVESTING, key=[h[0] for h in HEADINGS].index):
        lines[f"investing:{key}"] = -change[key]
    for key in sorted(FINANCING, key=[h[0] for h in HEADINGS].index):
        lines[f"financing:{key}"] = -change[key]
    lines["interest_paid"] = -(finance + owed["interest"])
    return lines, cash_open, cash_close


CASH_FLOW_SECTIONS = [
    ("operating", "A. Cash flow from operating activities"),
    ("investing", "B. Cash flow from investing activities"),
    ("financing", "C. Cash flow from financing activities"),
]


def _cash_flow_label(key):
    if key == "profit_before_tax":
        return "Net profit before tax"
    if key == "depreciation_and_amortisation":
        return "Adjustment: depreciation and amortisation"
    if key == "finance_costs":
        return "Adjustment: finance costs"
    if key == "income_taxes_paid":
        return "Income taxes paid"
    if key == "fixed_asset_disposals":
        return "Adjustment: (profit) / loss on disposal of fixed assets"
    if key == "fixed_assets":
        return "Purchase of property, plant and equipment and intangibles, net of disposals on credit"
    if key == "fixed_asset_proceeds":
        return "Proceeds from disposal of property, plant and equipment and intangibles"
    if key == "interest_paid":
        return "Interest paid"
    kind, heading = key.split(":")
    if kind == "working_capital":
        return f"(Increase) / decrease in {LABEL[heading].lower()}" if SIDE[heading] == ASSETS else \
            f"Increase / (decrease) in {LABEL[heading].lower()}"
    if kind == "investing":
        return f"(Increase) / decrease in {LABEL[heading].lower()}"
    return f"Increase / (decrease) in {LABEL[heading].lower()}"


def _section_of(key):
    if key.startswith("investing:") or key in ("fixed_assets", "fixed_asset_proceeds"):
        return "investing"
    if key.startswith("financing:") or key == "interest_paid":
        return "financing"
    return "operating"


def cash_flow(start=None, end=None):
    """
    The cash-flow statement for a year by the indirect method (AS 3), beside the year before.

    Every income and expense account is in the profit it starts from and every balance-sheet account but cash
    is in one line, so the three sections add up to the change in cash and bank by double entry. `ties` asks
    it all the same, against cash and bank read directly: a line left out or counted twice shows there.
    Cash and cash equivalents are the bank and cash accounts net of overdrafts repayable on demand.
    """
    start, end = _year(start, end)
    previous = _previous_year(start, end)
    classified = Classification()
    years = [_cash_flow_year(start, end, classified), _cash_flow_year(*previous, classified)]

    sections = []
    net = [ZERO, ZERO]
    for section, label in CASH_FLOW_SECTIONS:
        rows, total = [], [ZERO, ZERO]
        for key in years[0][0]:
            if _section_of(key) != section:
                continue
            figures = [years[i][0][key] for i in range(2)]
            always = key in ("profit_before_tax",)
            if any(figures) or always:
                rows.append({"key": key, "label": _cash_flow_label(key), **_columns(COLUMNS, figures)})
            total = [total[i] + figures[i] for i in range(2)]
        sections.append({"key": section, "label": label, "lines": rows, **_columns(COLUMNS, total)})
        net = [net[i] + total[i] for i in range(2)]

    opening = [years[i][1] for i in range(2)]
    closing = [years[i][2] for i in range(2)]
    ties = all(opening[i] + net[i] == closing[i] for i in range(2))
    return {
        "start": start, "end": end, "previous_start": previous[0], "previous_end": previous[1],
        "sections": sections,
        "net_change": _columns(COLUMNS, net),
        "opening_cash": _columns(COLUMNS, opening),
        "closing_cash": _columns(COLUMNS, closing),
        "ties": ties,
    }


def day_book(start=None, end=None):
    """Every posted entry dated in the window, in date order, its lines with it."""
    start, end = to_date(start), to_date(end)
    if start and end and start > end:
        raise ValidationError(f"The day book starts on {start:%d-%m-%Y}, after it ends on {end:%d-%m-%Y}.")
    entries = JournalEntry.objects.filter(posted=True)
    if start:
        entries = entries.filter(date__gte=start)
    if end:
        entries = entries.filter(date__lte=end)
    return entries.order_by("date", "id")


def day_book_rows(entries):
    """The entries as the day book prints them: one row per line, the entry's date and reference on its first."""
    from django.db.models import Prefetch

    entries = entries.prefetch_related(Prefetch(
        "lines", queryset=JournalLine.objects.select_related("account", "party").order_by("id")))
    return [{
        "id": entry.pk, "date": entry.date, "reference": entry.reference, "memo": entry.memo,
        "lines": [{
            "account_id": line.account_id, "code": line.account.code, "name": line.account.name,
            "party": line.party.name if line.party_id else "", "description": line.description,
            "debit": line.debit, "credit": line.credit,
        } for line in entry.lines.all()],
    } for entry in entries]
