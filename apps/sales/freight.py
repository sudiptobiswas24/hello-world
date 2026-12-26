"""
Freight terms that change money (w2-sal, part 2).

The terms an order is agreed on decide two things about freight, and both are money:

- Whether it is billed to the customer on the invoice. Only on 'paid' terms: the plant pays the transporter and
  bills the freight beside the goods. Ex works the customer collects, FOR destination the freight is already in
  the price, and to pay the customer settles the transporter at the far end: on all three a freight line on the
  invoice bills the customer for something they pay otherwise, or twice. Blank (never said) bills as before.
- Who bears the transporter's bill: the plant on FOR destination and paid terms; nobody on ex works (the
  customer's own lorry) and the customer on to pay. `borne_by_the_plant()` answers it for the freight bill side.

Freight billed on the invoice is part of the value of the supply (CGST Act s.15(2)(c): incidental expenses the
supplier charges), so it bears the goods' tax, not the transporter's service rate: a composite supply taxed as
its principal supply (s.8(a)). The principal supply is the goods line of the greatest value; where the goods all
bear one tax, as a sack plant's invoice nearly always does, that is simply theirs. A freight line takes those taxes
when it is made where goods lines exist, and posting asks again, because lines can be added in any order.

The terms extend accounting's FreightTerms by 'paid', which only a sale has: the plant pays and bills. Kept here
so no other module's migrations move; accounting.trade_terms may take it over (left in the w2-sal report).
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models

from apps.accounting.trade_terms import FreightTerms


class SalesFreightTerms(models.TextChoices):
    EX_WORKS = FreightTerms.EX_WORKS.value, FreightTerms.EX_WORKS.label
    FOR_DESTINATION = FreightTerms.FOR_DESTINATION.value, FreightTerms.FOR_DESTINATION.label
    TO_PAY = FreightTerms.TO_PAY.value, FreightTerms.TO_PAY.label
    PAID = "paid", "Paid: the seller pays the transporter and bills the freight on the invoice"


# Why each of the other terms bills no freight on the invoice.
NOT_BILLED = {
    SalesFreightTerms.EX_WORKS: "ex works: the customer collects the goods, so there is no freight to bill",
    SalesFreightTerms.FOR_DESTINATION: "FOR destination: the freight is in the price, not billed beside it",
    SalesFreightTerms.TO_PAY: "to pay: the customer pays the transporter, so the freight is not billed to them",
}

# Who bears the transporter's bill, in words, by terms; blank is the plant's, as before terms were kept.
BORNE_BY = {
    SalesFreightTerms.EX_WORKS: "Nobody here: the customer collects",
    SalesFreightTerms.FOR_DESTINATION: "The plant: the freight is in the price",
    SalesFreightTerms.TO_PAY: "The customer: they pay the transporter",
    SalesFreightTerms.PAID: "The plant, billed to the customer on the invoice",
    "": "The plant",
}


def freight_charge_id():
    from .sales_settings import SalesSettings

    return SalesSettings.get().freight_charge_id


def is_freight(line, charge_id=None):
    """Whether `line` bills freight: a line of the charge the sales settings name as freight."""
    if not getattr(line, "charge_id", None):
        return False
    return line.charge_id == (charge_id if charge_id is not None else freight_charge_id())


def borne_by_the_plant(terms):
    """Whether the transporter's bill for goods sent on `terms` is the plant's to pay."""
    return terms not in (SalesFreightTerms.EX_WORKS, SalesFreightTerms.TO_PAY)


def refuse_freight_on(terms, document):
    """A freight line on a document whose terms bill none: refused, saying why."""
    why = NOT_BILLED.get(terms)
    if why:
        raise ValidationError({"charge": [f"{document} is agreed {why}. Take the freight line off, or agree "
                                          "'paid' terms first."]})


def principal_line(lines):
    """The goods line of the greatest value among `lines`: the principal supply freight is taxed as."""
    goods = [line for line in lines if not line.is_charge() and line.unit_price is not None]
    return max(goods, key=lambda line: (line.net_amount(), -(line.pk or 0)), default=None)


def goods_taxes_for(line):
    """The taxes a freight line takes when made: its document's principal goods line's; None for any other."""
    if not is_freight(line):
        return None
    document = line.tax_document()
    if document is None or document.pk is None:
        return None
    principal = principal_line([other for other in document.lines.all() if other.pk != line.pk])
    return None if principal is None else list(principal.taxes.all())


def _named(taxes):
    return ", ".join(sorted(tax.name or tax.code for tax in taxes)) or "no tax"


def dispatched_goods(lines):
    """The lines that bill goods sent: not a charge, and not a price clause's variation of goods billed before."""
    return [line for line in lines if not line.is_charge() and not getattr(line, "varies_id", None)
            and line.unit_price is not None]


def freight_billed_before(invoice, lines, charge_id):
    """
    Whether freight has been billed already, on another posted invoice, for an order this invoice bills: the
    order it names, or an order one of its lines names. Net of what notes gave back. Paid freight may be agreed
    once for the order: its one freight line billed with the first lorry, the second lorry's invoice bills goods
    alone, and asked again it could post only by billing the customer the freight twice.
    """
    from django.db.models import Q

    from .models import InvoiceLine

    orders = {invoice.sales_order_id} | {line.order_line.order_id for line in lines if line.order_line_id}
    orders.discard(None)
    if not orders:
        return False
    billed = (InvoiceLine.objects.filter(charge_id=charge_id, invoice__posted=True).exclude(invoice_id=invoice.pk)
              .filter(Q(invoice__sales_order_id__in=orders) | Q(order_line__order_id__in=orders))
              .select_related("invoice").distinct())
    net = sum(((-1 if line.invoice.credits_id else 1) * line.net_amount() for line in billed), Decimal("0"))
    return net > 0


def refuse_at_posting(invoice):
    """
    Asked as an invoice for goods posts (not a note, an advance or an opening balance): the terms bill freight
    or not, a 'paid' invoice bills it, and every freight line bears the goods' taxes.

    'Paid' asks for a freight line where the invoice bills goods sent and no freight has been billed yet for its
    order: the order's first invoice, or an invoice naming no order. A later lorry's invoice bills its freight if
    the freight was agreed by the lorry, and may leave it off where it was agreed once for the order; a price
    clause's variation bills no dispatch at all.
    """
    charge_id = freight_charge_id()
    terms = invoice.freight_terms
    lines = list(invoice.lines.all())
    freight = [line for line in lines if is_freight(line, charge_id)]
    if freight:
        refuse_freight_on(terms, invoice.number or "This invoice")
    if terms == SalesFreightTerms.PAID:
        if charge_id is None:
            raise ValidationError("The invoice is on 'paid' freight terms, and the sales settings name no freight "
                                  "charge to bill it under. Name one there first.")
        if (dispatched_goods(lines) and not any(line.net_amount() > 0 for line in freight)
                and not freight_billed_before(invoice, lines, charge_id)):
            raise ValidationError(f"{invoice.number or 'This invoice'} is on 'paid' freight terms: the plant pays "
                                  "the transporter and the freight is billed here. Add the freight line.")
    principal = principal_line(lines)
    if principal is None:
        return
    goods = {tax.pk for tax in principal.taxes.all()}
    for line in freight:
        taxes = list(line.taxes.all())
        if {tax.pk for tax in taxes} != goods:
            raise ValidationError(
                f"Freight billed on the invoice is part of the value of the goods (section 15) and bears their "
                f"tax: {_named(principal.taxes.all())}, as {principal.label()}. The freight line carries "
                f"{_named(taxes)}.")
