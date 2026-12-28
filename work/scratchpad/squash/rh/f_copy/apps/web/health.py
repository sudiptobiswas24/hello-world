"""
Does the system still agree with itself?

Every figure here is derived, so the books can be asked to prove
themselves: debits equal credits; each posted entry balances; the
receivable and payable control accounts hold exactly what the open
documents say; the stock's value is the inventory accounts' balance; no
shelf is below nothing; nothing was posted into a month after it was
closed; the invoice numbers run without a gap. A disagreement is a
defect, or a hand journal to a control account, and either carries
forward until somebody sees it: the inbox counts them for whoever holds
`core.check_health`, and the Health screen shows which and by how much.

The server's own state is the other half: the database answers, the
schema is current, the disk has room, last night's backup exists.
`/healthz/` says only whether all of that holds, for the container and
whatever watches it; the screen says what.

Nothing here is stored: a probe reads the live figures each time, and
the inbox keeps the last answer for ten minutes so a home page does not
replay the stock ledger on every open.
"""

import datetime
import os
import re
import shutil
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.models import DecimalField, F, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

MONEY = DecimalField(max_digits=18, decimal_places=2)
ZERO = Decimal("0")
SHOW = 10  # rows named on the screen; the count says the rest
KEEP_FOR = 10 * 60  # seconds an answer serves the inbox
BACKUP_STALE_AFTER = datetime.timedelta(hours=26)  # nightly, with a late night's grace
OFFSITE_STALE_AFTER = datetime.timedelta(hours=30)  # an hour and a half after the backup, with a night's grace
DRILL_STALE_AFTER = datetime.timedelta(days=35)  # monthly, with a few days' grace
ARCHIVE_MARGIN = datetime.timedelta(minutes=5)  # past archive_timeout: the checkpointer's wake and one segment's copy
WAL_OFFSITE_STALE_AFTER = datetime.timedelta(minutes=30)  # shipped every five minutes (deploy/offsite.sh)
MEDIA_COPY_STALE_AFTER = datetime.timedelta(minutes=30)  # copied beside the WAL every five minutes (backup.sh media)
DISK_LOW_MB = 1024


@dataclass(frozen=True)
class Probe:
    key: str
    label: str
    run: Callable  # (day) -> finding


def _finding(ok, count=0, detail="", rows=(), href=""):
    """ok is True, False, or None when it could not be proved either way."""
    return {"ok": ok, "count": count, "detail": detail, "rows": list(rows), "href": href}


def _money(value):
    return f"{value:,.2f}"


def _is_base(document):
    """Booked at the base currency's rate of one: its figures are the ledger's."""
    rate = document.exchange_rate
    return rate is None or Decimal(rate) == 1


def _ledger_balance(account):
    """Debits less credits of everything posted to `account`, to date."""
    from apps.accounting.models import JournalLine

    totals = JournalLine.objects.filter(entry__posted=True, account=account).aggregate(
        debit=Coalesce(Sum("debit"), Value(ZERO), output_field=MONEY),
        credit=Coalesce(Sum("credit"), Value(ZERO), output_field=MONEY))
    return totals["debit"] - totals["credit"]


def _standing_payments(account):
    """Posted, unvoided payments booked against `account` with money applied to nothing."""
    from apps.accounting.models import Payment
    from apps.accounting.settlement import unapplied

    rows = unapplied(Payment.objects.filter(posted=True, voided_entry__isnull=True, counterpart_account=account)
                     ).select_related("journal_entry").prefetch_related("journal_entry__reversed_by")
    return [payment for payment in rows if not payment.is_voided()]


def _trial_balance(day):
    from apps.accounting.reports import trial_balance

    report = trial_balance(as_of=day)
    if report["balanced"]:
        return _finding(True, detail="Debits equal credits.", href="/accounts/trial-balance")
    return _finding(False, 1, f"Closing debits {_money(report['closing_debit'])} and credits "
                    f"{_money(report['closing_credit'])} differ: the ledger itself is broken.",
                    href="/accounts/trial-balance")


def _entries_balanced(day):
    from apps.accounting.models import JournalEntry

    unbalanced = (JournalEntry.objects.filter(posted=True)
                  .annotate(debits=Coalesce(Sum("lines__debit"), Value(ZERO), output_field=MONEY),
                            credits=Coalesce(Sum("lines__credit"), Value(ZERO), output_field=MONEY))
                  .exclude(debits=F("credits")).order_by("-date", "-id"))
    rows = [{"label": f"{entry.date} {entry.memo or entry.reference or f'entry {entry.pk}'}: "
                      f"Dr {_money(entry.debits)}, Cr {_money(entry.credits)}",
             "href": f"/accounts/journals/{entry.pk}"} for entry in unbalanced[:SHOW]]
    count = unbalanced.count()
    return _finding(count == 0, count,
                    "Every posted entry balances." if not count else f"{count} posted entries do not balance.",
                    rows, "/accounts/journals")


def _control_account(label, account, ledger, documents, payments, foreign_open, href):
    """One control account against the open documents booked to it."""
    expected = documents + payments
    difference = ledger - expected
    row = {"label": f"{account.code} {account.name}: ledger {_money(ledger)}, documents {_money(expected)}",
           "href": href}
    if difference == 0:
        return True, row
    row["label"] += f", difference {_money(difference)}"
    if foreign_open:
        row["label"] += (f"; {foreign_open} open in other currencies, whose rounding this cannot prove")
        return None, row
    return False, row


def _agreement(what, accounts, href):
    """Combine the per-account answers into one finding."""
    states = [state for state, _ in accounts]
    rows = [row for _, row in accounts]
    disagree = sum(1 for state in states if state is False)
    unproved = sum(1 for state in states if state is None)
    if disagree:
        detail = f"{disagree} control account(s) differ from the {what}."
    elif unproved:
        detail = f"{unproved} control account(s) cannot be proved: documents in other currencies are open on them."
    else:
        detail = f"Every control account holds what the {what} say." if accounts else f"No {what} posted yet."
    return _finding(False if disagree else (None if unproved else True), disagree, detail, rows, href)


def _receivables(day):
    from apps.accounting.models import Account, PaymentDirection
    from apps.core.models import Company
    from apps.sales.models import INVOICE_FIGURES, Invoice, not_paid_in_full

    company = Company.get()
    used = set(Invoice.objects.filter(posted=True).values_list("receivable_account", flat=True))
    if company.default_receivable_account_id:
        used.add(company.default_receivable_account_id)
    open_invoices = list(not_paid_in_full(Invoice.objects.filter(posted=True, receivable_account__in=used))
                         .select_related("credits").prefetch_related(*INVOICE_FIGURES))
    accounts = []
    for account in Account.objects.filter(pk__in=used).order_by("code"):
        documents, foreign_open = ZERO, 0
        for invoice in open_invoices:
            if invoice.receivable_account_id != account.pk:
                continue
            due = invoice.amount_due()
            if not _is_base(invoice):
                foreign_open += 1 if due else 0
                continue
            documents += -due if invoice.is_credit_note() else due
        payments = ZERO
        for payment in _standing_payments(account):
            if not _is_base(payment):
                foreign_open += 1
                continue
            sign = -1 if payment.direction == PaymentDirection.RECEIPT else 1
            payments += sign * payment.unallocated
        accounts.append(_control_account("receivables", account, _ledger_balance(account), documents, payments,
                                         foreign_open, "/sales/aging"))
    return _agreement("invoices", accounts, "/sales/aging")


def _payables(day):
    from apps.accounting.models import Account, PaymentDirection
    from apps.core.models import Company
    from apps.purchasing.models import BILL_FIGURES, Bill, not_paid_in_full

    company = Company.get()
    used = set(Bill.objects.filter(posted=True).values_list("payable_account", flat=True))
    if company.default_payable_account_id:
        used.add(company.default_payable_account_id)
    open_bills = list(not_paid_in_full(Bill.objects.filter(posted=True, payable_account__in=used))
                      .select_related("debits").prefetch_related(*BILL_FIGURES))
    accounts = []
    for account in Account.objects.filter(pk__in=used).order_by("code"):
        documents, foreign_open = ZERO, 0
        for bill in open_bills:
            if bill.payable_account_id != account.pk:
                continue
            due = bill.amount_due()
            if not _is_base(bill):
                foreign_open += 1 if due else 0
                continue
            documents += -due if bill.is_debit_note() else due
        payments = ZERO
        for payment in _standing_payments(account):
            if not _is_base(payment):
                foreign_open += 1
                continue
            sign = -1 if payment.direction == PaymentDirection.DISBURSEMENT else 1
            payments += sign * payment.unallocated
        # A payable is a credit balance: the ledger's sign is turned round.
        accounts.append(_control_account("payables", account, -_ledger_balance(account), documents, payments,
                                         foreign_open, "/purchasing/aging"))
    return _agreement("bills", accounts, "/purchasing/aging")


def _stock(day):
    from apps.inventory.reports import reconcile_to_ledger

    report = reconcile_to_ledger(day)
    off = [row for row in report["rows"] if row["difference"]]
    rows = [{"label": f"{row['account'].code} {row['account'].name}: stock {_money(row['stock_value'])}, "
                      f"ledger {_money(row['ledger_balance'])}, difference {_money(row['difference'])}",
             "href": "/stores/value"} for row in off[:SHOW]]
    # Accounts the rule refuses, set before it: posting through them refuses, so name them before a dispatch does.
    from apps.inventory.valuation import accounts_the_rule_refuses

    refused = accounts_the_rule_refuses()
    rows += [{"label": f"{what}: {refusal}", "href": "/stores/items"} for what, refusal in refused[:SHOW]]
    unvalued = report["unvalued_items"]
    if refused and not off:
        return _finding(False, len(refused), f"{len(refused)} account setting(s) the account rule refuses; posting "
                        "through them is refused until each is changed.", rows, "/stores/items")
    if off:
        detail = (f"{len(off)} inventory account(s) differ from the stock on the shelves, out by "
                  f"{_money(report['out_by'])} account by account.")
    elif unvalued:
        detail = (f"{len(unvalued)} item(s) have no inventory account, so their stock was not counted: "
                  + ", ".join(str(item) for item in unvalued[:SHOW]))
    else:
        detail = "The stock's value is the inventory accounts' balance."
    if refused:
        detail += f" And {len(refused)} account setting(s) the account rule refuses."
    return _finding(False if off else (None if unvalued else True), len(off) + len(refused), detail, rows,
                    "/stores/value")


def _fixed_assets(day):
    from apps.assets.models import register_against_ledger

    off = [row for row in register_against_ledger(day) if row["difference"]]
    rows = [{"label": f"{row['account'].code} {row['account'].name}: register {_money(row['register'])}, "
                      f"ledger {_money(row['ledger'])}, difference {_money(row['difference'])}",
             "href": "/accounts/asset-register"} for row in off[:SHOW]]
    detail = (f"{len(off)} fixed-asset account(s) differ from the register." if off
              else "The fixed-asset register is the asset and depreciation accounts' balance.")
    return _finding(not off, len(off), detail, rows, "/accounts/asset-register")


def _negative_stock(day):
    from apps.inventory.reports import negative_stock

    unexpected = negative_stock(day)["unexpected"]
    rows = [{"label": f"{row['item']} at {row['warehouse']}: {format(row['quantity'].normalize(), 'f')}",
             "href": "/stores/negative"} for row in unexpected[:SHOW]]
    return _finding(not unexpected, len(unexpected),
                    "No shelf holds less than nothing." if not unexpected
                    else f"{len(unexpected)} shelf position(s) hold less than nothing where that is not allowed.",
                    rows, "/stores/negative")


def _vehicles_in_too_long(day):
    """A vehicle still in the gate register past the company's hours: it left with no out-entry, or stands."""
    from apps.core.models import Company
    from apps.inventory.gate import open_too_long

    hours = Company.get().gate_visit_open_hours
    visits = list(open_too_long())
    rows = [{"label": f"{visit.number} {visit.vehicle_number}, in since "
                      f"{timezone.localtime(visit.in_at):%d %b %H:%M}", "href": f"/stores/gate/{visit.pk}"}
            for visit in visits[:SHOW]]
    return _finding(not visits, len(visits),
                    f"No vehicle has been in for more than {hours} hours." if not visits
                    else f"{len(visits)} vehicle(s) in for more than {hours} hours: record the out-entry.",
                    rows, "/stores/gate")


def _left_without_papers(day):
    """Trucks out since the start of yesterday on somebody's word, or whose delivery papers were withdrawn since."""
    from apps.inventory.gate import left_without_papers

    since = timezone.make_aware(datetime.datetime.combine(day - datetime.timedelta(days=1), datetime.time()))
    visits = left_without_papers(since)
    rows = [{"label": f"{visit.number} {visit.vehicle_number}, out {timezone.localtime(visit.out_at):%d %b %H:%M}: "
                      + (f"let out by {visit.released_by.get_username()}: {visit.release_reason}" if visit.release_reason
                         else "; ".join(visit.papers_missing())),
             "href": f"/stores/gate/{visit.pk}"}
            for visit in visits[:SHOW]]
    return _finding(not visits, len(visits),
                    "Every truck out since yesterday carried its delivery, invoice and e-way bill." if not visits
                    else f"{len(visits)} truck(s) out since yesterday without their papers, or with papers since "
                         "withdrawn.", rows, "/stores/gate")


def _passes_not_out(day):
    """An approved gate pass not checked out within the company's gate hours: it went without an out-entry."""
    from apps.core.models import Company
    from apps.inventory.gate import approved_not_out

    hours = Company.get().gate_visit_open_hours
    passes = list(approved_not_out())
    rows = [{"label": f"{each.number} to {each.party_name}, approved "
                      f"{timezone.localtime(each.approved_at):%d %b %H:%M}", "href": f"/stores/gate-passes/{each.pk}"}
            for each in passes[:SHOW]]
    return _finding(not passes, len(passes),
                    f"No approved pass has waited more than {hours} hours to go out." if not passes
                    else f"{len(passes)} approved pass(es) not checked out at the gate after {hours} hours.",
                    rows, "/stores/gate-passes")


def _orders_without_their_rate(day):
    """
    A confirmed sales order with something still to bill and no exchange rate on its own date: its customer's
    credit check cannot be read until it has one, and refuses naming it (O357). Listed here for the accountant.
    """
    from apps.sales.models import OrderStatus, SalesOrder, unweighed_orders, with_what_is_left_to_bill

    orders = unweighed_orders(with_what_is_left_to_bill(SalesOrder.objects.filter(
        status=OrderStatus.CONFIRMED).exclude(currency__is_base=True).exclude(currency=None).order_by("order_date", "pk")))
    rows = [{"label": f"{order.number} for {order.customer}: no {order.currency.code} rate on "
                      f"{order.order_date:%d %b %Y}", "href": f"/sales/orders/{order.pk}"} for order in orders[:SHOW]]
    return _finding(not orders, len(orders),
                    "Every confirmed order has an exchange rate on its own date." if not orders
                    else f"{len(orders)} confirmed order(s) have no exchange rate on their own date: their customers' "
                         "credit checks are refused until each has one.",
                    rows, "/settings/exchange-rates")


def _own_tds_rates_without_a_basis(day):
    """
    A party's TDS rate of its own entered before the basis was asked (O247): it stands every day, as it did, so a
    lower-deduction certificate entered so goes on deducting at its rate after it lapses. Listed until each says
    whether it is the deductee's class or a certificate, with a certificate's dates. And a certificate entered
    before its amount was asked (O598): its rate goes on to its last day whatever is paid, until the amount is given.
    """
    from django.db.models import Q

    from apps.accounting.models import PartyTaxProfile

    no_amount = Q(tds_rate_basis="certificate", tds_rate_limit__isnull=True)
    profiles = list(PartyTaxProfile.objects.filter(tds_rate_percent__isnull=False)
                    .filter(Q(tds_rate_basis="") | no_amount)
                    .select_related("party", "tds_section").order_by("party__name", "pk"))

    def label(profile):
        said = (f"{profile.party}: {profile.tds_rate_percent.normalize():f}% under "
                f"{profile.tds_section.code if profile.tds_section else 'no section'}, resting on "
                f"{profile.tds_rate_reference or 'nothing said'}")
        return said if profile.tds_rate_basis == "" else f"{said}, with no amount"

    rows = [{"label": label(profile), "href": f"/settings/gst-registrations/{profile.pk}"}
            for profile in profiles[:SHOW]]
    return _finding(not profiles, len(profiles),
                    "Every TDS rate of a party's own says what it rests on." if not profiles
                    else f"{len(profiles)} party TDS rate(s) of their own say nothing of what they rest on, or are "
                         "a certificate with no amount: one resting on nothing is deducted at every day, a lapsed "
                         "certificate's included, and one with no amount to its last day whatever is paid, until "
                         "each says.",
                    rows, "/settings/gst-registrations")


def _closed_periods(day):
    from apps.accounting.models import AccountingPeriod, JournalEntry

    rows, count = [], 0
    for period in AccountingPeriod.objects.filter(closed=True, closed_at__isnull=False).order_by("start_date"):
        late = JournalEntry.objects.filter(posted=True, date__range=(period.start_date, period.end_date),
                                           posted_at__gt=period.closed_at).order_by("date", "id")
        found = late.count()
        count += found
        rows += [{"label": f"{entry.date} {entry.memo or entry.reference or f'entry {entry.pk}'}, "
                           f"posted {timezone.localtime(entry.posted_at):%Y-%m-%d %H:%M} into {period.name}, "
                           f"closed {timezone.localtime(period.closed_at):%Y-%m-%d %H:%M}",
                  "href": f"/accounts/journals/{entry.pk}"} for entry in late[:SHOW - len(rows)]]
    return _finding(count == 0, count,
                    "Nothing was posted into a closed month after it closed." if not count
                    else f"{count} entries were posted into a closed month after it closed.",
                    rows, "/accounts/periods")


def _invoice_numbers(day):
    """
    A tax invoice's numbers must run without a gap (a post that failed
    after taking a number, a row deleted from the database). GSTR-1 asks
    for every number not issued; this says which.
    """
    from apps.core.models import DocumentSequence
    from apps.sales.models import Invoice

    missing = []
    numbers = list(Invoice.objects.exclude(number="").values_list("number", flat=True))
    for code in ("sales.invoice", "sales.credit_note"):
        sequence = DocumentSequence.objects.filter(code=code).first()
        if sequence is None:
            continue
        pattern = re.compile(rf"^{re.escape(sequence.prefix)}(?:(\d+)-)?(\d+){re.escape(sequence.suffix)}$")
        used = defaultdict(set)
        for number in numbers:
            match = pattern.match(number)
            if match:
                used[int(match.group(1)) if match.group(1) else None].add(int(match.group(2)))
        if sequence.reset_yearly:
            counters = [(counter.year, counter.next_number) for counter in sequence.years.all()]
        else:
            counters = [(None, sequence.next_number)]
            used = {None: set().union(*used.values())} if used else {}
        for year, next_number in counters:
            taken = used.get(year) or set()
            if not taken:
                continue  # nothing issued yet: nothing to run without a gap
            missing += [(sequence, year, number) for number in range(min(taken), next_number) if number not in taken]
    rows = [{"label": sequence._format(number, year or day.year), "href": "/sales/invoices"}
            for sequence, year, number in missing[:SHOW]]
    return _finding(not missing, len(missing),
                    "Invoice and credit note numbers run without a gap." if not missing
                    else f"{len(missing)} number(s) were taken and never issued.", rows, "/sales/invoices")


def _self_invoices(day):
    """Every reverse-charge supply from a supplier not registered when billed, with no self-invoice yet."""
    from apps.gst.reverse_charge import awaiting_self_invoice

    found = awaiting_self_invoice(day)
    rows = [{"label": f"{bill.number} from {bill.vendor}, received {received:%d %b %Y}: due by {last:%d %b %Y}"
                      + (" (overdue)" if last < day else ""),
             "href": f"/purchasing/bills/{bill.pk}"} for bill, received, last in found[:SHOW]]
    return _finding(not found, len(found),
                    "Every reverse-charge supply from an unregistered supplier has its self-invoice." if not found
                    else f"{len(found)} reverse-charge supply(ies) from an unregistered supplier have no "
                         "self-invoice.", rows, "/accounts/gst")


def _payment_vouchers(day):
    """Every payment to the supplier of a reverse-charge supply has its voucher (s.31(3)(g))."""
    from apps.gst.reverse_charge import awaiting_payment_voucher

    found = awaiting_payment_voucher()
    rows = [{"label": f"Payment {allocation.payment.number} of {_money(allocation.amount)} for {allocation.bill.number}",
             "href": f"/purchasing/payments/{allocation.payment_id}"} for allocation in found[:SHOW]]
    return _finding(not found, len(found),
                    "Every payment for a reverse-charge supply has its payment voucher." if not found
                    else f"{len(found)} payment(s) for a reverse-charge supply have no payment voucher.",
                    rows, "/accounts/gst")


def _gst_cash_ledger(day):
    """The electronic cash ledger by head foots to the account that stands for it."""
    from apps.gst.reverse_charge import cash_ledger, cash_ledger_accounts

    off = [ledger for ledger in map(cash_ledger, cash_ledger_accounts()) if ledger["difference"]]
    rows = [{"label": f"{ledger['account'].code} {ledger['account'].name}: challans {_money(ledger['balance'])}, "
                      f"ledger {_money(ledger['ledger'])}", "href": "/accounts/gst"} for ledger in off[:SHOW]]
    return _finding(not off, len(off),
                    "The GST cash ledger is what its challans deposited and set off." if not off
                    else f"{len(off)} GST cash ledger account(s) hold what no challan put there.",
                    rows, "/accounts/gst")


def _books_change_log(day):
    """
    The database's own log (apps/core/ledger_log.py, PostgreSQL): every product table still has its
    trigger, and no change in the last month was made with nobody named (psql, a script on its own connection).
    """
    from django.db import connection

    from apps.core.ledger_log import UNATTRIBUTED, LedgerChange, present, tables_without_their_trigger

    if not present(connection):
        return _finding(None, 0, "This database keeps no log of its own (PostgreSQL only); the edit log is the "
                                 "application's alone.")
    since = timezone.now() - datetime.timedelta(days=30)
    unlogged = tables_without_their_trigger(connection)
    nobody = LedgerChange.objects.filter(through=UNATTRIBUTED, at__gte=since).order_by("-id")
    count = nobody.count()
    problems = []
    if unlogged:
        problems.append(f"{len(unlogged)} tables are not logged by the database: {', '.join(unlogged)}.")
    if count:
        problems.append(f"{count} change{'s' if count != 1 else ''} to the books in the last 30 days named nobody: "
                        f"made around the application.")
    rows = [{"label": f"{timezone.localtime(change.at):%Y-%m-%d %H:%M} {change.operation} {change.table_name} "
                      f"{change.row_id} by database user {change.db_user}", "href": ""} for change in nobody[:SHOW]]
    return _finding(not problems, len(unlogged) + count,
                    " ".join(problems) or "Every table is logged and every change names who made it.", rows)


PROBES = [
    Probe("trial_balance", "Trial balance", _trial_balance),
    Probe("entries_balanced", "Every posted entry balances", _entries_balanced),
    Probe("receivables", "Receivables agree with the invoices", _receivables),
    Probe("payables", "Payables agree with the bills", _payables),
    Probe("stock", "Stock agrees with the ledger", _stock),
    Probe("negative_stock", "No shelf below nothing", _negative_stock),
    Probe("fixed_assets", "Fixed assets agree with the ledger", _fixed_assets),
    Probe("vehicles_in", "No vehicle left without an out-entry", _vehicles_in_too_long),
    Probe("passes_not_out", "No approved pass went without its check-out", _passes_not_out),
    Probe("left_without_papers", "No truck left without its papers", _left_without_papers),
    Probe("orders_rate", "Confirmed orders have their exchange rate", _orders_without_their_rate),
    Probe("tds_own_rates", "Parties' own TDS rates say what they rest on", _own_tds_rates_without_a_basis),
    Probe("closed_periods", "Closed months stayed closed", _closed_periods),
    Probe("invoice_numbers", "Invoice numbers run without a gap", _invoice_numbers),
    Probe("self_invoices", "Reverse-charge supplies have their self-invoices", _self_invoices),
    Probe("payment_vouchers", "Reverse-charge payments have their vouchers", _payment_vouchers),
    Probe("gst_cash_ledger", "The GST cash ledger agrees with its challans", _gst_cash_ledger),
    Probe("books_change_log", "The books' change log is whole", _books_change_log),
]


def integrity(day=None, fresh=False):
    """
    {checked_at, findings: [{key, label, ok, count, detail, rows, href}]}
    for the plant's day, each probe answering for itself; one that fails
    to run is a finding too, never a blank. The answer serves for ten
    minutes unless `fresh`.
    """
    day = day or timezone.localdate()
    key = f"health.integrity.{day}"
    if not fresh:
        kept = cache.get(key)
        if kept is not None:
            return kept
    findings = []
    for probe in PROBES:
        try:
            finding = probe.run(day)
        except Exception as error:  # noqa: BLE001 - a check that crashes is itself a finding
            finding = _finding(False, 1, f"The check could not run: {type(error).__name__}: {error}")
        findings.append({"key": probe.key, "label": probe.label, **finding})
    report = {"checked_at": timezone.now(), "findings": findings}
    cache.set(key, report, KEEP_FOR)
    return report


def backups(now=None):
    """The newest backup in BACKUP_DIR and how old it is; `configured` False where none is named."""
    directory = settings.BACKUP_DIR
    if not directory:
        return {"configured": False, "directory": "", "newest": "", "age_hours": None, "stale": False}
    now = now or timezone.now()
    try:
        names = [name for name in os.listdir(directory) if name.startswith("erp_") and name.endswith(".dump")]
    except OSError:
        names = []
    if not names:
        return {"configured": True, "directory": str(directory), "newest": "", "age_hours": None, "stale": True}
    newest = max(names, key=lambda name: os.path.getmtime(os.path.join(directory, name)))
    written = datetime.datetime.fromtimestamp(os.path.getmtime(os.path.join(directory, newest)),
                                              tz=datetime.timezone.utc)
    age = now - written
    return {"configured": True, "directory": str(directory), "newest": newest,
            "age_hours": round(age.total_seconds() / 3600, 1), "stale": age > BACKUP_STALE_AFTER}


def _written(directory, name, now, stale_after):
    """
    A line the backup side wrote beside the backups (deploy/offsite.sh, deploy/restore_drill.sh) and how old it is:
    `said` is the line, `stale` whether it is older than `stale_after` or missing. The web container reads the
    backups' directory and writes nothing there.
    """
    path = os.path.join(directory, name)
    try:
        with open(path, encoding="utf-8") as kept:
            said = kept.read().strip()[:300]
        written = datetime.datetime.fromtimestamp(os.path.getmtime(path), tz=datetime.timezone.utc)
    except OSError:
        return {"said": "", "age_hours": None, "stale": True}
    age = now - written
    return {"said": said, "age_hours": round(age.total_seconds() / 3600, 1), "stale": age > stale_after}


def offsite(now=None):
    """
    When the off-site copy last arrived (deploy/offsite.sh writes offsite/last_copy beside the backups), asked only
    where ERP_OFFSITE says the plant sends one: `configured` False otherwise, and go_live_check says so.
    """
    directory = settings.BACKUP_DIR
    if not directory or not settings.OFFSITE_REQUIRED:
        return {"configured": False, "said": "", "age_hours": None, "stale": False}
    return {"configured": True, **_written(directory, os.path.join("offsite", "last_copy"),
                                           now or timezone.now(), OFFSITE_STALE_AFTER)}


def drill(now=None):
    """When a backup was last restored and found whole (deploy/restore_drill.sh writes drills/last_drill)."""
    directory = settings.BACKUP_DIR
    if not directory:
        return {"configured": False, "said": "", "age_hours": None, "stale": False}
    return {"configured": True, **_written(directory, os.path.join("drills", "last_drill"),
                                           now or timezone.now(), DRILL_STALE_AFTER)}


def _segment_end(name, segment_size):
    """Where a WAL segment file ends, as a position in the WAL (an LSN as a number); None for any other name."""
    found = re.fullmatch(r"[0-9A-F]{8}([0-9A-F]{8})([0-9A-F]{8})", name or "")
    if not found:
        return None
    return (int(found[1], 16) * (0x100000000 // segment_size) + int(found[2], 16) + 1) * segment_size


def _lsn(text):
    """PostgreSQL's "X/Y" as a number."""
    high, low = text.split("/")
    return (int(high, 16) << 32) + int(low, 16)


def _archived_end(directory, last_wal, timeline, segment_size):
    """
    Where the archive's WAL on this timeline ends: the newest whole segment of the timeline the backups' disk holds
    (wal/, read-only here), else the last file pg_stat_archiver names when that is a segment of this timeline. None
    when neither says: a .backup or .history file archived last says nothing of the segments archived before it.
    """
    prefix = f"{timeline:08X}"
    try:
        held = sorted(name for name in os.listdir(os.path.join(directory, "wal"))
                      if re.fullmatch(prefix + r"[0-9A-F]{16}", name)) if directory else []
    except OSError:
        held = []
    if held:
        return _segment_end(held[-1], segment_size)
    return _segment_end(last_wal, segment_size) if (last_wal or "").startswith(prefix) else None


def archive_verdict(mode, last_wal, last_time, failed_wal, failed_time, now, checkpoint=None, timeline=None,
                    archived_end=None, archive_timeout=300, checkpoint_timeout=300, segment_size=16 * 2**20,
                    started=None):
    """
    What PostgreSQL says of its archiving, in words: ([problems], said). Each case is a test in
    apps/web/tests_wal_archive.py (WhatPgStatArchiverSaysTests).

    A failure since the last success is a problem at once. Otherwise the question is whether a write is waiting
    longer than it can when archiving works, and only the last checkpoint dates a write: its redo pointer
    (pg_control_checkpoint(), anyone's to call) is where the WAL stood when it began, so everything before it was
    written before then. Archiving that works finishes a segment within archive_timeout of a write in it and copies
    it within seconds, so with `archived_end` (where the archive's WAL ends, _archived_end):
      - redo inside the segment after the archive's end: red after the checkpoint began + archive_timeout + margin;
      - redo past that segment (it was finished before the checkpoint began): red after began + margin;
      - redo past two segments: also red once nothing has been archived for archive_timeout + margin. While writes
        go on, a checkpoint begins every checkpoint_timeout and would otherwise reset the clock each time.
    A checkpoint from an older timeline (before a promotion) dates nothing on this one. Nor does one that began before
    the server started (`started`, pg_postmaster_start_time()) with its redo inside the segment after the archive's
    end (O708): that is the shutdown checkpoint, written after the shutdown finished its segment and archived only
    with the next write, so a quiet night after a restart is not red. A shutdown checkpoint a whole segment or more
    past the end still is: segments finished before the shutdown are waiting. Worked in calc_dep2/o708_scenarios.py.

    Where the archive's end is unknown (wal/ cannot be listed, and the last file archived is not a segment of this
    timeline: a .backup, a .history, an older timeline's), the newest checkpoint cannot date the wait: one begins every
    checkpoint_timeout while the plant writes, and a hung archiver read green all day (O704). What dates it is the
    file archived last, and when the server started (`started`, pg_postmaster_start_time()):
      - the server up since before it: the records a base backup's end or a promotion writes force the next
        checkpoint, whose own record archiving that works finishes and copies within checkpoint_timeout (its spread)
        + archive_timeout + margin. So nothing of this timeline archived for 2 * checkpoint_timeout + archive_timeout
        + margin after that file is red, written since or not;
      - restarted since: a checkpoint from before the start is the shutdown one, whose record waits for the next
        write (a quiet night). One after the start says the plant has written since; whether it is the first, only
        wal/ or pg_monitor could say, so it is red once it has waited as above and "cannot tell" until then.
    The cases are worked in calc_dep2/o704_scenarios.py.

    Before O698 a last archive older than 15 minutes while the database had written since was red, and after a
    quiet night the first posting read red until its segment was finished, five minutes later. The write is now
    waited for by its own age: a quiet night, and the first posting's five minutes, are not problems.
    """
    if mode not in ("on", "always"):
        return [f"PostgreSQL is not archiving its WAL: archive_mode is {mode}"], "Not archiving."
    if failed_time is not None and (last_time is None or failed_time > last_time):
        return [f"WAL archiving fails: {failed_wal} could not be archived at {timezone.localtime(failed_time):%Y-%m-%d %H:%M}"
                " and nothing has been archived since (docker compose logs db says why)"], "Failing."
    if last_time is None:
        return ["PostgreSQL is not archiving its WAL: nothing has been archived"], "Not archiving."
    said = f"{last_wal} archived at {timezone.localtime(last_time):%Y-%m-%d %H:%M}."
    if archived_end is None and (started is None or started <= last_time):
        due = last_time + datetime.timedelta(seconds=2 * checkpoint_timeout + archive_timeout) + ARCHIVE_MARGIN
        if now <= due:
            return [], said
        return [f"nothing of timeline {timeline} has reached the archive since {last_wal}, archived at "
                f"{timezone.localtime(last_time):%Y-%m-%d %H:%M}, though the checkpoint that follows it is archived "
                f"within {int((due - last_time).total_seconds() // 60)} minutes when archiving works: a disk lost now "
                "loses everything after it"], said
    if checkpoint is None:
        return [], said
    redo, began, on = checkpoint
    if on != timeline:
        return [], said
    if archived_end is not None:
        if redo <= archived_end:
            return [], said
        if started is not None and began < started and redo < archived_end + segment_size:
            # The shutdown checkpoint (O708): its record follows the shutdown's own switch and waits for the next write.
            return [], said
        due = began + ARCHIVE_MARGIN
        if redo < archived_end + segment_size:
            due += datetime.timedelta(seconds=archive_timeout)
        elif redo >= archived_end + 2 * segment_size:
            # Two whole segments finished and waiting, and the archiver has copied nothing since last_time: working,
            # it copies each within seconds. Dated by the last archive, which a newer checkpoint does not move.
            due = min(due, last_time + datetime.timedelta(seconds=archive_timeout) + ARCHIVE_MARGIN)
    else:
        # Restarted since the last file archived: the shutdown checkpoint (before the start) waits for a write.
        if last_time >= began or began < started:
            return [], said
        due = began + datetime.timedelta(seconds=checkpoint_timeout + archive_timeout) + ARCHIVE_MARGIN
        if now <= due:
            return [f"cannot tell whether the WAL reaches the archive: the database has written since it started at "
                    f"{timezone.localtime(started):%Y-%m-%d %H:%M} (a checkpoint at "
                    f"{timezone.localtime(began):%H:%M}), nothing of timeline {timeline} has been archived since "
                    f"{last_wal} at {timezone.localtime(last_time):%Y-%m-%d %H:%M}, and the archive's wal/ folder "
                    "cannot be listed here (RUNBOOK.md, \"Is it working\")"], said
    if now <= due:
        return [], said
    return [f"the WAL written before {timezone.localtime(began):%Y-%m-%d %H:%M} has not reached the archive, which "
            f"ends at {last_wal}, archived at {timezone.localtime(last_time):%Y-%m-%d %H:%M}: a disk lost now loses "
            "everything after it"], said


def archive(now=None):
    """
    Whether a restore to a moment is possible (RUNBOOK.md, "Restoring to a moment"): PostgreSQL itself is asked
    whether it archives its WAL (pg_stat_archiver), the newest base backup the WAL replays onto is looked for beside
    the backups, and, where a copy leaves the plant, when the WAL last left. Asked only where ERP_WAL_ARCHIVE says
    the plant archives (`configured`); on SQLite it does not apply (`applies` False).
    """
    now = now or timezone.now()
    if connection.vendor != "postgresql":
        return {"applies": False, "configured": settings.WAL_ARCHIVE_REQUIRED, "ok": None, "problems": [],
                "said": "Does not apply: the database is SQLite, which keeps no WAL to archive."}
    if not settings.WAL_ARCHIVE_REQUIRED:
        return {"applies": True, "configured": False, "ok": None, "problems": [],
                "said": "Not asked: ERP_WAL_ARCHIVE does not say this server archives its WAL."}
    try:
        with connection.cursor() as cursor:
            # Everything here is anyone's to read: no pg_monitor (test_the_application_role_may_ask).
            cursor.execute("SELECT current_setting('archive_mode'), a.last_archived_wal, a.last_archived_time, "
                           "a.last_failed_wal, a.last_failed_time, pg_walfile_name(pg_current_wal_lsn()), "
                           "pg_postmaster_start_time(), "
                           "c.redo_lsn::text, c.checkpoint_time, c.timeline_id, "
                           "(SELECT setting::int FROM pg_settings WHERE name = 'archive_timeout'), "
                           "(SELECT setting::int FROM pg_settings WHERE name = 'checkpoint_timeout'), "
                           "(SELECT setting::int FROM pg_settings WHERE name = 'wal_segment_size') "
                           "FROM pg_stat_archiver a, pg_control_checkpoint() c")
            (mode, last_wal, last_time, failed_wal, failed_time, current_wal, started, redo, began, on,
             archive_timeout, checkpoint_timeout, segment_size) = cursor.fetchone()
    except Exception as error:  # noqa: BLE001 - whatever the driver raises is the answer
        return {"applies": True, "configured": True, "ok": False, "said": "",
                "problems": [f"PostgreSQL could not say whether it archives: {type(error).__name__}: {error}"[:200]]}
    timeline = int(current_wal[:8], 16)
    problems, said = archive_verdict(
        mode, last_wal, last_time, failed_wal, failed_time, now, checkpoint=(_lsn(redo), began, on),
        timeline=timeline, archived_end=_archived_end(settings.BACKUP_DIR, last_wal, timeline, segment_size),
        archive_timeout=archive_timeout, checkpoint_timeout=checkpoint_timeout, segment_size=segment_size,
        started=started)
    more, newest = _replay_problems(settings.BACKUP_DIR, now)
    said += f" Newest base backup {newest}." if newest else ""
    problems += more
    return {"applies": True, "configured": True, "ok": not problems, "problems": problems, "said": said}


def _replay_problems(directory, now):
    """
    ([problems], newest base backup's name) beside the backups: a base backup for the WAL to replay onto, taken in
    the last day (deploy/backup.sh writes base/erp_*/finished last), the attachments copied beside the WAL in the
    last half hour (backup.sh media rewrites media/.copied every five minutes; a restore to a moment puts them back
    from there), and, where a copy leaves the plant, the WAL's own copy in the last half hour (deploy/offsite.sh
    writes offsite/last_wal_copy).
    """
    problems, newest = [], ""
    if directory:
        bases = os.path.join(directory, "base")
        try:
            kept = sorted(name for name in os.listdir(bases)
                          if name.startswith("erp_") and os.path.isfile(os.path.join(bases, name, "finished")))
        except OSError:
            kept = []
        if not kept:
            problems.append("no base backup for the archived WAL to replay onto (docker compose run --rm backup base)")
        else:
            written = datetime.datetime.fromtimestamp(os.path.getmtime(os.path.join(bases, kept[-1], "finished")),
                                                      tz=datetime.timezone.utc)
            if now - written > BACKUP_STALE_AFTER:
                problems.append(f"no base backup in the last day: the newest is {kept[-1]}")
            newest = kept[-1]
        copied = os.path.join("media", ".copied")
        attachments = _written(directory, copied, now, MEDIA_COPY_STALE_AFTER)
        if attachments["stale"] and attachments["said"]:
            minutes = int((now.timestamp() - os.path.getmtime(os.path.join(directory, copied))) // 60)
            problems.append(f"the attachments were last copied beside the WAL {minutes} minutes ago")
        elif attachments["stale"]:
            problems.append("the attachments have never been copied beside the WAL (docker compose run --rm backup media)")
        if settings.OFFSITE_REQUIRED:
            copied = os.path.join("offsite", "last_wal_copy")
            away = _written(directory, copied, now, WAL_OFFSITE_STALE_AFTER)
            if away["stale"] and away["said"]:
                # In minutes from the file itself: age_hours is kept to a tenth of an hour, six minutes at a time.
                minutes = int((now.timestamp() - os.path.getmtime(os.path.join(directory, copied))) // 60)
                problems.append(f"the WAL archive last left the plant {minutes} minutes ago")
            elif away["stale"]:
                problems.append("the WAL archive has never left the plant (docker compose run --rm offsite wal)")
    return problems, newest


def scheduled(now=None):
    """
    The timed jobs and how each went on its last due day (apps.core.schedule.standing), asked only where ERP_SCHEDULER
    says the scheduler runs here: `configured` False otherwise, and go_live_check says so.
    """
    if not settings.SCHEDULER_RUNS:
        return {"configured": False, "jobs": []}
    from apps.core.schedule import standing

    return {"configured": True, "jobs": standing(now)}


def _migrations_pending():
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    return len(executor.migration_plan(executor.loader.graph.leaf_nodes()))


def server():
    """The machine's side: database, schema, disk, backups; `ok` and `problems` sum it up."""
    problems = []
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        database = "ok"
    except Exception as error:  # noqa: BLE001 - whatever the driver raises is the answer
        database = f"{type(error).__name__}: {error}"[:200]
        problems.append("the database does not answer")
    pending = None
    if database == "ok":
        pending = _migrations_pending()
        if pending:
            problems.append(f"{pending} migration(s) not applied")
    where = settings.MEDIA_ROOT if os.path.isdir(settings.MEDIA_ROOT) else settings.BASE_DIR
    free_mb = shutil.disk_usage(where).free // (1024 * 1024)
    if free_mb < DISK_LOW_MB:
        problems.append(f"{free_mb} MB of disk left")
    kept = backups()
    if kept["configured"] and kept["stale"]:
        problems.append("no backup in the last day" if kept["newest"] else "no backup found")
    # A night whose backup was taken and never left the plant is a backup a fire takes with the server.
    away = offsite()
    if away["configured"] and away["stale"]:
        problems.append("no off-site copy in the last day" if away["said"] else "no off-site copy found")
    # The WAL that a restore to a moment replays, asked of PostgreSQL itself.
    wal = archive() if database == "ok" else {"applies": True, "configured": settings.WAL_ARCHIVE_REQUIRED,
                                              "ok": None, "problems": [], "said": ""}
    if wal["applies"] and wal["configured"]:
        problems += wal["problems"]
    # A job that did not run, or died running, is the scheduler's: the server's problem. One that ran and failed is the
    # job's own, and the Health screen shows why beside it (apps.core.schedule.standing).
    timed = scheduled() if database == "ok" and not pending else {"configured": settings.SCHEDULER_RUNS, "jobs": []}
    problems += [job["problem"] for job in timed["jobs"]
                 if job["problem"] and (job["run"] is None or job["run"]["succeeded"] is None)]
    return {"ok": not problems, "problems": problems, "database": database, "migrations_pending": pending,
            "disk_free_mb": free_mb, "disk_low": free_mb < DISK_LOW_MB, "backups": kept, "offsite": away,
            "drill": drill(), "schedule": timed, "archive": wal}
