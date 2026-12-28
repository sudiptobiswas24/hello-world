"""
What may be set on many records at once: from a list (choose rows, Set a field: apps/web/bulk.py) and by a rule the
plant configures (apps/core/rules.py, "set a field"). One allow-list, per screen: each list's endpoint names the
fields of its records that are safe to set on many at once — who a record is for, a day, a kind — never an amount,
a quantity, a party, a price or an account, which a document's lines and books are built on.

A field named here is still set row by row through the record's own serializer and save(), under the same rights,
so whatever refuses it on one record (a posted invoice, a follow-up that is done) refuses it on each of many.

Core imports no module: the lists are named by their addresses and their models by label. apps/web/tests_bulk.py
(TheAllowListTests) holds that each address serves that model and that every field named is one its list's serializer
takes and may write.
"""

from .endpoints import model_named, served

# endpoint -> (the model its list keeps, the fields set on many of its rows at once)
SETTABLE = {
    "/api/sales/invoices/": ("sales.invoice", ("sales_rep", "reference")),
    "/api/sales/sales-orders/": ("sales.salesorder", ("sales_rep",)),
    "/api/sales/leads/": ("sales.lead", ("owner", "source", "campaign")),
    "/api/sales/activities/": ("sales.activity", ("owner", "due_on", "kind")),
}


# Where a field's choices are some rows of its model, not all: whom a document is for is one of the plant's people.
# model.field -> (the list to pick from, the query that narrows it)
EMPLOYEES = ("/api/core/parties/", {"role_assignments__role": "employee"})
PICKED_FROM = {
    "sales.invoice.sales_rep": EMPLOYEES,
    "sales.salesorder.sales_rep": EMPLOYEES,
    "sales.lead.owner": EMPLOYEES,
    "sales.activity.owner": EMPLOYEES,
}


def picked_from(model, name):
    """(the list a person picks `model.name` from, its query), where the allow-list narrows it; else None."""
    return PICKED_FROM.get(f"{model._meta.label_lower}.{name}")


def fields_of(endpoint):
    """The fields the list at `endpoint` lets a person set on many rows: () where it names none."""
    return tuple(SETTABLE.get(endpoint, ("", ()))[1])


def model_of(endpoint):
    """The model the list at `endpoint` keeps, or None."""
    label = SETTABLE.get(endpoint, ("", ()))[0]
    return model_named(label) if label else None


def settable_on(model):
    """Every field some list of `model`'s records lets a person set on many: what a rule may set on it."""
    label = model._meta.label_lower
    found = []
    for kept, names in SETTABLE.values():
        if kept == label:
            found += [name for name in names if name not in found]
    return found


def endpoints_of(model):
    """The lists of `model`'s records, as the routers serve them."""
    label = model._meta.label_lower
    return sorted(endpoint for endpoint, kept in served()[0].items() if kept == label)
