"""
The statements as Excel workbooks (L30): the same figures the API answers, laid out as the screen shows them.
"""

from decimal import Decimal

from django.utils import timezone

from apps.core.models import Company, to_date

from .xlsx import Bold, response


def _company():
    company = Company.objects.order_by("pk").first()
    return company.name if company else ""


def _dmy(day):
    return day.strftime("%d-%m-%Y") if day else ""


def trial_balance(report):
    rows = [[Bold(_company())],
            [Bold("Trial balance"), f"{_dmy(report['start']) or 'From the start'} to "
                                    f"{_dmy(report['as_of']) or 'date'}"],
            [],
            [Bold("Code"), Bold("Account"), Bold("Opening"), Bold("Debit"), Bold("Credit"), Bold("Closing")]]
    for row in report["rows"]:
        rows.append([row["account"].code, row["account"].name, row["opening"], row["debit"], row["credit"],
                     row["balance"]])
    rows.append([Bold("Total"), "", None, Bold(report["total_debit"]), Bold(report["total_credit"]), None])
    rows.append(["Balances" if report["balanced"] else "Does not balance"])
    # Dated, as the screen names it: two downloads of a fixed name overwrote each other (drive acct9).
    return response(f"trial-balance-{report['as_of'] or timezone.localdate()}.xlsx", "Trial balance", rows,
                    [10, 40, 16, 16, 16, 16])


def ledger(account, start, end, opening, totals, lines):
    rows = [[Bold(_company())],
            [Bold(f"Ledger: {account.code} {account.name}"),
             f"{_dmy(start) or 'From the start'} to {_dmy(end) or 'date'}"],
            [],
            [Bold("Date"), Bold("Reference"), Bold("Particulars"), Bold("Party"), Bold("Debit"), Bold("Credit"),
             Bold("Balance")],
            ["", "", "Opening balance", "", None, None, opening]]
    balance = opening
    for line in lines:
        balance += line.debit - line.credit
        rows.append([line.entry.date, line.entry.reference, line.description or line.entry.memo,
                     line.party.name if line.party_id else "", line.debit, line.credit, balance])
    rows.append(["", "", Bold("Closing balance"), "", Bold(Decimal(totals["debit"])), Bold(Decimal(totals["credit"])),
                 Bold(opening + Decimal(totals["debit"]) - Decimal(totals["credit"]))])
    return response(f"ledger-{account.code}.xlsx", f"Ledger {account.code}", rows, [12, 16, 40, 24, 16, 16, 16])


def _two_columns(title, current, previous):
    return [[Bold(_company())], [Bold(title)], [],
            [Bold("Particulars"), Bold("Code"), Bold(current), Bold(previous)]]


def balance_sheet(report):
    rows = _two_columns("Balance sheet (Schedule III, Division I)",
                        f"As at {_dmy(report['as_of'])}", f"As at {_dmy(report['previous_as_of'])}")
    for side, label in (("equity_and_liabilities", "I. EQUITY AND LIABILITIES"), ("assets", "II. ASSETS")):
        rows.append([Bold(label)])
        for group in report[side]["groups"]:
            rows.append([Bold(group["label"]), "", Bold(group["current"]), Bold(group["previous"])])
            for heading in group["headings"]:
                rows.append([f"  {heading['label']}", "", heading["current"], heading["previous"]])
                for account in heading["accounts"]:
                    rows.append([f"      {account['name']}", account["code"], account["current"], account["previous"]])
        rows.append([Bold("TOTAL"), "", Bold(report[side]["current"]), Bold(report[side]["previous"])])
        rows.append([])
    if report["inferred"]:
        rows.append([Bold("Accounts reported under a heading worked out, not given:")])
        for account in report["inferred"]:
            rows.append([f"  {account['code']} {account['name']}", "", account["heading_label"]])
    return response(f"balance-sheet-{report['as_of']}.xlsx", "Balance sheet", rows, [60, 10, 18, 18])


def profit_and_loss(report):
    rows = _two_columns("Statement of profit and loss (Schedule III, Division I)",
                        f"{_dmy(report['start'])} to {_dmy(report['end'])}",
                        f"{_dmy(report['previous_start'])} to {_dmy(report['previous_end'])}")
    for step in report["steps"]:
        rows.append([Bold(step["label"]), "", Bold(step["current"]), Bold(step["previous"])])
        for heading in step["headings"]:
            if len(step["headings"]) > 1 or heading["label"] not in step["label"]:
                rows.append([f"  {heading['label']}", "", heading["current"], heading["previous"]])
            for account in heading["accounts"]:
                rows.append([f"      {account['name']}", account["code"], account["current"], account["previous"]])
    if report["inferred"]:
        rows.append([])
        rows.append([Bold("Accounts reported under a heading worked out, not given:")])
        for account in report["inferred"]:
            rows.append([f"  {account['code']} {account['name']}", "", account["heading_label"]])
    return response(f"profit-and-loss-{report['end']}.xlsx", "Profit and loss", rows, [70, 10, 18, 18])


def cash_flow(report):
    rows = _two_columns("Cash-flow statement (indirect method, AS 3)",
                        f"{_dmy(report['start'])} to {_dmy(report['end'])}",
                        f"{_dmy(report['previous_start'])} to {_dmy(report['previous_end'])}")
    for section in report["sections"]:
        rows.append([Bold(section["label"])])
        for line in section["lines"]:
            rows.append([f"  {line['label']}", "", line["current"], line["previous"]])
        rows.append([Bold(f"Net cash from {section['key']} activities"), "", Bold(section["current"]),
                     Bold(section["previous"])])
    for key, label in (("net_change", "Net increase / (decrease) in cash and cash equivalents"),
                       ("opening_cash", "Cash and cash equivalents at the beginning of the year"),
                       ("closing_cash", "Cash and cash equivalents at the end of the year")):
        rows.append([Bold(label), "", Bold(report[key]["current"]), Bold(report[key]["previous"])])
    rows.append(["Ties to cash and bank" if report["ties"] else "Does not tie to cash and bank"])
    return response(f"cash-flow-{report['end']}.xlsx", "Cash flow", rows, [70, 10, 18, 18])


def day_book(start, end, entries, debit, credit):
    start, end = to_date(start), to_date(end)
    rows = [[Bold(_company())], [Bold("Day book"), f"{_dmy(start) or 'From the start'} to {_dmy(end) or 'date'}"], [],
            [Bold("Date"), Bold("Entry"), Bold("Reference"), Bold("Account"), Bold("Particulars"), Bold("Debit"),
             Bold("Credit")]]
    for entry in entries:
        for n, line in enumerate(entry["lines"]):
            rows.append([entry["date"] if n == 0 else "", entry["id"] if n == 0 else "",
                         entry["reference"] if n == 0 else "", f"{line['code']} {line['name']}",
                         line["description"] or (entry["memo"] if n == 0 else ""), line["debit"], line["credit"]])
    rows.append(["", "", "", "", Bold("Total"), Bold(debit), Bold(credit)])
    return response(f"day-book-{start or 'start'}-{end or timezone.localdate()}.xlsx", "Day book", rows,
                    [12, 8, 16, 36, 40, 16, 16])
