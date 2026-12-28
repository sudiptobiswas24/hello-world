"""
A balance confirmation on paper, on the plant's letterhead (apps.core.documents.render_document): the balance as at
the run's day as the letter keeps it, the open documents behind it, and a slip to sign and send back.
"""

from django.utils.html import escape
from reportlab.lib.units import mm

from apps.core.documents import money, render_document
from apps.core.models import Company

from .confirmations import ConfirmationSide, LineKind


def _owed_words(side, amount):
    """Which way round a balance is, in words the party reads: due to us, or to them."""
    if not amount:
        return "nil: nothing is due either way"
    theirs = side == ConfirmationSide.PAYABLE
    if amount < 0:
        theirs = not theirs
    return "due to you from us" if theirs else "due to us from you"


def render_confirmation_pdf(confirmation):
    run = confirmation.run
    company = Company.get()
    currency = company.base_currency
    as_at = run.as_at.strftime("%d %b %Y")
    meta = [["Letter", confirmation.number], ["As at", as_at],
            ["Account", f"{confirmation.party.code}"]]
    rows = []
    for line in confirmation.lines.order_by("pk"):
        if line.kind == LineKind.OTHER:
            label = "Entries in our books on no open document"
        elif line.kind == LineKind.ON_ACCOUNT:
            label = f"{line.reference} paid on account"
        elif line.kind == LineKind.NOTE:
            label = f"{line.reference} (note owed back)"
        else:
            label = line.reference
        if line.their_reference and line.kind != LineKind.OTHER:
            label = f"{label}, your ref. {escape(line.their_reference)}"
        in_currency = (f"{line.currency_code} {line.open_in_currency:,.2f}"
                       if line.currency_code and line.open_in_currency is not None else "")
        rows.append([label, line.date.strftime("%d %b %Y") if line.date else "", in_currency,
                     money(line.amount, currency)])
    if not rows:
        rows.append(["Nothing open on your account", "", "", ""])
    balance = confirmation.balance
    note = escape(run.note.strip()) if run.note else ""
    wording = (f"As per our books, your account stood at {money(abs(balance), currency)} "
               f"{_owed_words(run.side, balance)} at the close of business on {as_at}, made up of the items above. "
               "Please confirm it by signing the slip below and returning this letter to us, or, if your books "
               "differ, write your balance and list the items that make the difference. This is not a demand for "
               "payment.")
    return render_document(
        heading="Balance Confirmation", document=confirmation, party=confirmation.party,
        address=confirmation.party.billing_address(), meta=meta, party_label="TO",
        table=(["Document", "Dated", "Open in its currency", "Open"], rows, [70 * mm, 28 * mm, 38 * mm, 38 * mm]),
        totals=[["Balance as at " + as_at, balance]], currency=currency,
        note=f"{note} {wording}".strip(),
        blocks=(("Your reply", f"We confirm the balance of {money(abs(balance), currency)} "
                               f"{_owed_words(run.side, balance)} as at {as_at}. / Our books show a balance of "
                               "________________, and the items listed overleaf make the difference.<br/><br/>"
                               f"For {escape(confirmation.party.name)}: signature, name and seal ________________  "
                               "Date ________"),),
        signatory=None,
    )
