"""
What a customer may be told of a record by WhatsApp that is worked out rather than stored (apps/core/whatsapp.py,
register_figure): an invoice's total, what is still due on it, an order's total, the e-way bill a delivery or an
invoice moves under. A rule fills a template's places with these, or with the record's own fields. The portal is the
customer's side of the plant, so it says what the customer's side may read; core cannot import sales.
"""

from apps.core.whatsapp import register_figure


def _standing_eway_bill(bills):
    """The number of the standing e-way bill among `bills`, or "" while none is generated."""
    return bills.filter(cancelled_at__isnull=True).exclude(number="").order_by("-pk").values_list(
        "number", flat=True).first() or ""


def register():
    register_figure("sales.invoice", "total", "Total", lambda invoice: invoice.total())
    register_figure("sales.invoice", "amount_due", "Amount due", lambda invoice: invoice.amount_due())
    register_figure("sales.invoice", "eway_bill", "E-way bill", lambda invoice: _standing_eway_bill(invoice.eway_bills))
    register_figure("sales.salesorder", "total", "Total", lambda order: order.total())
    register_figure("sales.delivery", "eway_bill", "E-way bill", lambda delivery: (
        _standing_eway_bill(delivery.eway_bills) or _standing_eway_bill(delivery.consignment_bills)))
