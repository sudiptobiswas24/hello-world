"""
Wave 3, trade part 1 (L20 export papers), on the demo, called by its own one-line step in load_demo:

- the IGST refund receivable named in the sales settings, so an export made on payment of IGST moves its IGST off
  the buyer as it posts (the demo's two exports to Gulf Bulk went under the LUT and bore none, so no refund claim
  is made here);
- each Gulf Bulk export's shipping bill at Nhava Sheva (INNSA1), dated the day it was invoiced: GSTR-1 table 6A
  reports them, and the FEMA period of nine months runs from them;
- the bank's eBRC on the August export's dollars, against the money already applied to it; the October export is
  still owed, on the export proceeds list until nine months from its shipping bill.

Nothing here moves money or stock.
"""

from django.apps import apps
from django.utils import timezone


def M(label):
    return apps.get_model(label)


def load(today=None):
    from apps.sales.exports import FEMA_NINE_MONTHS

    today = today or timezone.localdate()
    refund = M("accounting.Account").objects.create(code="1325", name="IGST refund receivable (exports)",
                                                    account_type="asset")
    SalesSettings = M("sales.SalesSettings")
    settings = SalesSettings.get()
    settings.export_igst_refund_account = refund
    settings.save()
    # Loaded by migration 0112 on a migrated database; a test database built without migrations has none.
    M("sales.RealisationPeriod").objects.get_or_create(shipped_from=FEMA_NINE_MONTHS["shipped_from"],
                                                       defaults=FEMA_NINE_MONTHS)

    exports = M("sales.Invoice").objects.filter(customer__code="C-GULF", posted=True, credits__isnull=True,
                                                invoice_date__lte=today).order_by("invoice_date", "pk")
    ShippingBill = M("sales.ShippingBill")
    for number, invoice in zip(("4471203", "4519877"), exports):
        ShippingBill.objects.create(invoice=invoice, sb_number=number, sb_date=invoice.invoice_date, port_code="INNSA1")
    realised = M("sales.InvoicePayment").objects.filter(
        invoice__in=exports, payment__voided_entry__isnull=True).order_by("date", "pk").first()
    if realised is not None:
        M("sales.ExportRealisation").objects.create(allocation=realised, ebrc_number="HDFC2026EBRC0841",
                                                    ebrc_date=realised.date)
