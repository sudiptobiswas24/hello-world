"""
Any list, grouped: ?endpoint=/api/sales/invoices/&by=customer with the
list's own narrowing (posted=true, from, to, search) gives each group's
count and the sum of every figure the list shows. One endpoint over
every list rather than a report a screen: the list's view does the
reading — its permission, its scoping (a rep's own customers), its
filters, its serializer — and this groups the rows it would have paged.

The figures are the list's own, added up in Python: an invoice's total
is derived from its lines, not a column, so the database cannot sum it
and the screen's number is the one to add. A list too long to add up
at once says so and asks to be narrowed.

What may be grouped by is what the list narrows by (and its date, by
month); what is summed is every exact figure a row carries.

Grouped by two (`then`), each group also carries its cells, one for each
value of the second field, and the answer carries those values with their
own totals: the rows, columns and cells of a pivot table, every total
added up here. Each group's `share` of each figure is its total as a
percentage of the largest group's, at two places, for a chart to draw: the
browser draws the bar from it and never turns an amount into a number.

Amounts in two currencies are never added. A trading document's row names
its currency when it is not the base (`foreign_currency`, O611); a money
figure is totalled for a group, a column, a cell or the whole only where
every row in it is in one currency, and is null elsewhere, its count
standing. A chart of a money figure is offered only when the whole list
is in one currency: a bar of rupees beside a bar of dollars compares
nothing. A quantity is a quantity in any currency, and is added.
"""

import copy
from collections import OrderedDict
from decimal import Decimal

from django.http import QueryDict
from django.urls import Resolver404, resolve
from rest_framework.exceptions import ValidationError

from apps.core.api import _field_at

OWN = frozenset({"endpoint", "by", "then"})
PAGING = frozenset({"page", "page_size", "ordering", "format"})
MONTH = ":month"
AT_MOST = 5000
MOST_COLUMNS = 40  # a second grouping wider than this is a list, not a table
ZERO = Decimal("0")
HUNDRED = Decimal("100")
PLACES = Decimal("0.01")


def list_view(request, endpoint, params):
    """The list's own view, set up as if the request had been to it, and what it would have listed."""
    try:
        match = resolve(endpoint)
    except Resolver404:
        raise ValidationError({"endpoint": [f"{endpoint!r} is not a list."]})
    cls, actions = getattr(match.func, "cls", None), getattr(match.func, "actions", None) or {}
    if cls is None or actions.get("get") != "list" or not hasattr(cls, "get_queryset"):
        raise ValidationError({"endpoint": [f"{endpoint!r} is not a list."]})
    view = cls(**getattr(match.func, "initkwargs", {}))
    view.action_map, view.action, view.format_kwarg = actions, "list", None
    view.args, view.kwargs = (), {}
    asked = copy.copy(request._request)
    asked.GET = QueryDict(mutable=True)
    for name, value in params.items():
        if name not in OWN and name not in PAGING:
            asked.GET[name] = value
    view.request = view.initialize_request(asked)
    view.headers = view.default_response_headers
    view.check_permissions(view.request)
    return view, view.filter_queryset(view.get_queryset())


def groupings(view, model):
    """[{key, label}]: what this list can be grouped by — what it narrows by, and its date by month."""
    by = []
    for name in getattr(view, "filter_fields", ()):
        if name.endswith("__isnull"):
            continue
        by.append({"key": name, "label": str(_field_at(model, name).verbose_name).capitalize()})
    date_field = getattr(view, "date_field", None)
    if date_field:
        by.append({"key": f"{date_field}{MONTH}",
                   "label": f"{str(_field_at(model, date_field).verbose_name).capitalize()}, by month"})
    return by


def _figure(value):
    """The exact figure a row's cell holds, or None where it is not one (text, a flag, an id)."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, str) and value and value.replace(".", "", 1).replace("-", "", 1).isdigit() and "." in value:
        return Decimal(value)
    return None


def _label(model, by, row):
    """What a row's group is called: the related record's name the row carries, the month, the choice's name."""
    if by.endswith(MONTH):
        day = str(row.get(by[:-len(MONTH)]) or "")
        return f"{day[:7]}" if len(day) >= 7 else "—"
    value = row.get(by)
    if value in (None, ""):
        return "—"
    if f"{by}_name" in row and row[f"{by}_name"]:
        return str(row[f"{by}_name"])
    field = _field_at(model, by)
    if field.choices:
        return str(dict(field.flatchoices).get(value, value))
    if field.get_internal_type() == "BooleanField":
        return "Yes" if value else "No"
    return str(value)


def _value(by, row):
    """What a row's group is under `by`: the month of its date, or the field's own value."""
    if by.endswith(MONTH):
        return str(row.get(by[:-len(MONTH)]) or "")[:7]
    return row.get(by)


def _shares(groups, names):
    """Each group's count and figures as a percentage of the largest group's (by size, sign kept), two places."""
    largest = {"count": max((group["count"] for group in groups), default=0)}
    for name in names:
        largest[name] = max((abs(group["sums"][name]) for group in groups), default=ZERO)
    for group in groups:
        values = {"count": Decimal(group["count"]), **group["sums"]}
        group["share"] = {name: format(((values[name] / most * HUNDRED) if most else ZERO).quantize(PLACES) + 0, "f")
                          for name, most in largest.items()}


def _name_related(model, by, groups):
    """Related records the rows do not name (no <field>_name): one query for their names."""
    if by.endswith(MONTH):
        return
    field = _field_at(model, by)
    if field.is_relation and all(group["label"] == group["key"] for group in groups if group["key"]):
        named = {str(row.pk): str(row) for row in field.related_model._default_manager.filter(
            pk__in=[group["key"] for group in groups if group["key"]])}
        for group in groups:
            group["label"] = named.get(group["key"], group["label"])


def _ordered(by, groups):
    """Months in the order they came; anything else largest count first, then by name."""
    if by.endswith(MONTH):
        return sorted(groups, key=lambda group: (group["key"] == "", group["key"]))
    return sorted(groups, key=lambda group: (-group["count"], group["label"]))


def _group(groups, by, model, row):
    value = _value(by, row)
    return groups.setdefault(value, {"key": "" if value is None else str(value), "label": _label(model, by, row),
                                     "count": 0, "sums": {}})


def _currency(row):
    """The currency a row's amounts are in: the code it names when not the base (O611), "" for the base."""
    return row.get("foreign_currency") or ""


def _add(group, row, figures, skip):
    group["count"] += 1
    group.setdefault("currencies", set()).add(_currency(row))
    for name, cell in row.items():
        figure = _figure(cell)
        if figure is None or name in skip or name.endswith("_id"):
            continue
        figures.setdefault(name, figure.as_tuple().exponent)
        group["sums"][name] = group["sums"].get(name, ZERO) + figure


def summarise(view, queryset, by, then=""):
    """
    Each group's count and the sum of every figure its rows carry, labelled, largest count first (months in
    order); grouped by `then` as well, each group's cells and the columns' totals. Every total is exact text.
    """
    model = queryset.model
    allowed = {entry["key"] for entry in groupings(view, model)}
    if by not in allowed:
        raise ValidationError({"by": [f"This list is grouped by {', '.join(sorted(allowed)) or 'nothing'}, not {by!r}."]})
    if then and then not in allowed:
        raise ValidationError({"then": [f"Then by one of {', '.join(sorted(allowed - {by})) or 'nothing'}, not {then!r}."]})
    if then and then == by:
        raise ValidationError({"then": ["Then by another field than the first."]})
    rows = queryset.count()
    if rows > AT_MOST:
        raise ValidationError({"by": [f"{rows:,} rows is more than this adds up at once ({AT_MOST:,}); narrow the list first."]})
    data = view.get_serializer(queryset, many=True).data
    skip = {"id", by[:-len(MONTH)] if by.endswith(MONTH) else by}
    if then:
        skip.add(then[:-len(MONTH)] if then.endswith(MONTH) else then)
    groups, columns, cells, figures = OrderedDict(), OrderedDict(), {}, OrderedDict()
    total = {"count": 0, "sums": {}}
    row_currencies = set()
    for row in data:
        row_currencies.add(_currency(row))
        group = _group(groups, by, model, row)
        _add(group, row, figures, skip)
        _add(total, row, figures, skip)
        if then:
            column = _group(columns, then, model, row)
            _add(column, row, figures, skip)
            _add(_group(cells.setdefault(group["key"], OrderedDict()), then, model, row), row, figures, skip)
    if len(columns) > MOST_COLUMNS:
        raise ValidationError({"then": [f"{len(columns)} columns is more than a table shows ({MOST_COLUMNS}); "
                                        "group the other way round, or narrow the list first."]})
    sums = [{"key": name, "label": name.replace("_", " ").capitalize(), "kind": "money" if exponent == -2 else "quantity"}
            for name, exponent in figures.items()]
    money = [sum_["key"] for sum_ in sums if sum_["kind"] == "money"]
    every = [*groups.values(), *columns.values(), total, *(cell for line in cells.values() for cell in line.values())]
    currencies = _currency_codes(row_currencies)
    mixed = len(currencies) > 1
    base = _base_code() if mixed else ""
    for group in every:
        for name in figures:
            group["sums"].setdefault(name, ZERO)
        found = group.pop("currencies", set())
        if len(found) > 1:
            # Its rows are in more than one currency: what they are worth together is not a sum of their amounts.
            for name in money:
                group["sums"][name] = None
        # In a list in two currencies, the one each group's, column's or cell's amounts are in, named on its own
        # row: 18,240.00 among rupee totals is dollars, and says so. "" in a one-currency list (the note names it)
        # and for one in two, whose money is withheld.
        group["currency"] = (next(iter(found)) or base) if mixed and len(found) == 1 else ""
    ordered = _ordered(by, groups.values())
    _name_related(model, by, ordered)
    _shares(ordered, [name for name in figures if not (mixed and name in money)])
    answer = {"by": groupings(view, model), "grouped_by": by, "sums": sums, "rows": ordered, "total": total,
              "currencies": currencies, "note": _note(currencies, money)}
    if then:
        heads = _ordered(then, columns.values())
        _name_related(model, then, heads)
        named = {column["key"]: column["label"] for column in heads}
        for group in ordered:
            # In the columns' order, a cell only where the two meet: a table reads across in one order.
            line = {cell["key"]: cell for cell in cells.get(group["key"], {}).values()}
            group["cells"] = [{**line[key], "label": named[key]} for key in named if key in line]
        answer.update(then=then, columns=heads)
    return answer


def _currency_codes(found):
    """The codes of the currencies the rows' amounts are in, the base named by its own code, in order."""
    if not found - {""}:
        return []  # all in the base, or no row says: nothing to say
    base = _base_code()
    return sorted(code or base for code in found)


def _base_code():
    """The base currency's code: what a row that names no currency (O611) is in."""
    from apps.core.models import Currency

    return Currency.objects.filter(is_base=True).values_list("code", flat=True).first() or "the base currency"


def _note(currencies, money):
    """What a person is told of the currencies: what the amounts are in, or why some are not totalled."""
    if not money or not currencies:
        return ""
    if len(currencies) == 1:
        return f"Amounts in {currencies[0]}."
    named = ", ".join(currencies[:-1]) + f" and {currencies[-1]}"
    return (f"These rows are in {named}: an amount is totalled only where its rows share one currency. "
            "Group by currency to total each.")
