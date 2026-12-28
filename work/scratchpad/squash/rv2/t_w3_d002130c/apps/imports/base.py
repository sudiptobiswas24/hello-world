"""
What every kind of import shares: the report, the cell readers, and the
two helpers that turn a model's refusal into a row-and-column message.
importer.py holds the opening position's kinds and cutover.py the rest;
both are built on this.
"""

import contextlib
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db.models.signals import pre_save

from apps.core.csvrows import RowError, date, decimal, read, required, yes_no

__all__ = ["Report", "RowError", "by_code", "clean", "codes", "date", "decimal", "once_only", "rated_on", "read",
           "required", "saved", "stamped_by", "whole_number", "yes_no"]


@contextlib.contextmanager
def stamped_by(user):
    """
    Every record made while this holds says `user` made it. The views
    stamp created_by on what they save; an import makes its records in
    code, deep under the kind's handler, so the stamp is put on as each
    one is saved. Nothing with a maker already keeps it.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        yield
        return

    def stamp(sender, instance, **kwargs):
        if hasattr(instance, "created_by_id") and instance._state.adding and instance.created_by_id is None:
            instance.created_by = user
        if hasattr(instance, "updated_by_id") and instance.updated_by_id is None:
            instance.updated_by = user

    pre_save.connect(stamp, weak=False, dispatch_uid="imports.stamped_by")
    try:
        yield
    finally:
        pre_save.disconnect(dispatch_uid="imports.stamped_by")


@dataclass
class Report:
    kind: str
    rows: int = 0
    created: int = 0
    errors: list = field(default_factory=list)  # (row number, column, message)
    committed: bool = False
    # (user name, first password) for each login an employees file made:
    # handed out once, and changed at the first sign-in.
    passwords: list = field(default_factory=list)

    def refuse(self, row, column, message):
        self.errors.append((row, column, str(message)))


def by_code(model, row, column, field_name="code", required_=True, **extra):
    value = row.get(column, "")
    if not value:
        if required_:
            raise RowError(column, "is required.")
        return None
    found = model.objects.filter(**{field_name: value}, **extra).first()
    if found is None:
        raise RowError(column, f"no {model._meta.verbose_name} {value!r}.")
    return found


def clean(instance, columns=None):
    """full_clean(), its complaints put on the columns they came from."""
    try:
        instance.full_clean()
    except ValidationError as error:
        raise _on_its_column(error, columns) from None


def saved(instance, columns=None):
    """save(), a refusal it makes put on its column as clean() puts one: a check only save() can make (a PAN on
    another party, which needs the numbering row held) is said beside its cell, not as the row's."""
    try:
        instance.save()
    except ValidationError as error:
        raise _on_its_column(error, columns) from None


def _on_its_column(error, columns):
    if hasattr(error, "error_dict"):
        name, messages = next(iter(error.error_dict.items()))
        column = (columns or {}).get(name, name if name != "__all__" else "")
        return RowError(column, " ".join(m for e in messages for m in e.messages))
    return RowError("", " ".join(error.messages))


def whole_number(row, column, required_=False):
    value = row.get(column, "")
    if value == "":
        if required_:
            raise RowError(column, "is required.")
        return None
    try:
        return int(value)
    except ValueError:
        raise RowError(column, f"{value!r} is not a whole number.") from None


def codes(row, column):
    """Several codes in one cell, split on semicolons: taxes, roles."""
    return [part.strip() for part in row.get(column, "").split(";") if part.strip()]


def taxes_named(row, column):
    """
    The taxes a cell names, split on semicolons: a tax's code, or a tax group's, which means every tax in it
    (GST5 is CGST2.5 and SGST2.5, as setup_indian_books seeds it). A clerk writes the group: the order book
    of the go-live loading run named GST5 and GST18 and was refused (O467).
    """
    from apps.accounting.models import Tax, TaxGroup

    taxes, missing = [], []
    for code in codes(row, column):
        tax = Tax.objects.filter(code=code).first()
        if tax is not None:
            taxes.append(tax)
            continue
        group = TaxGroup.objects.filter(code=code).first()
        if group is not None and group.taxes.exists():
            taxes.extend(group.taxes.order_by("sequence", "code"))
            continue
        missing.append(code)
    if missing:
        raise RowError(column, f"no tax or tax group {', '.join(missing)}.")
    return taxes


def rated_on(currency, on, column="exchange_rate"):
    """
    Refuse a row in a foreign currency whose day the rate table has no rate for, beside `column`, before anything
    is made for it (O714). An invoice, bill or receipt posts at the rate in force on its day, and an order is weighed
    at it when it is confirmed; the file's exchange_rate is only checked against that rate, never used in its place,
    so the rate has to be entered first. Without this the row read the model's "No exchange rate for USD effective
    on 2026-12-09.": no column, and nothing on where a rate is entered.
    """
    if currency is None or currency.is_base:
        return
    try:
        currency.rate_on(on)
    except ValidationError:
        checked = ", and an exchange_rate in the file is only checked against it" if column == "exchange_rate" else ""
        raise RowError(column, f"the rate table has no rate for {currency.code} on or before {on:%d-%m-%Y}. Enter it "
                               "first (Settings, Exchange rates): the row is valued in the base currency at its "
                               f"day's rate{checked}.") from None


def once_only(what, standing, undo, column=""):
    """
    The opening position comes in once: refuse a second run of what an earlier one brought in.

    The caller holds the opening imports' shared lock (importer.run takes the company row for
    every kind in importer.OPENING), so two runs at once ask it one after the other.
    Every opening kind asks this before it writes anything, with `standing` the records an earlier
    run made of the same thing that still stand (posted and not reversed). A double click on Import,
    or a re-run after a failed cutover step, otherwise counts the position twice. A record that has
    since been reversed no longer stands, so the way to bring a corrected figure in is to undo the
    first, as `undo` says, and run again.
    """
    earlier = standing.first()
    if earlier is not None:
        raise RowError(column, f"{what} already came in as {earlier}; a second run would count it twice. {undo}")
