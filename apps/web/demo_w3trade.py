"""
Wave 3, trade part 1 (L20 export papers), on the demo, called by its own one-line step in load_demo:

- the IGST refund receivable named in the sales settings, so an export made on payment of IGST moves its IGST off
  the buyer as it posts (the demo's two exports to Gulf Bulk went under the LUT and bore none, so no refund claim
  is made here);
- each Gulf Bulk export's shipping bill at Nhava Sheva (INNSA1), dated the day it was invoiced: GSTR-1 table 6A
  reports them, and the FEMA period of nine months runs from them;
- the bank's eBRC on the August export's dollars, against the money already applied to it; the October export is
  still owed, on the export proceeds list until nine months from its shipping bill.

Nothing in load() moves money or stock.

And L37 export incentives and licences (load_incentives, its own step):

- the five accounts the sales settings name for them, and RoDTEP and drawback rates on 63053300 as demo figures,
  unconfirmed (the tax adviser confirms each against Appendix 4R and the All Industry Rates schedule);
- RoDTEP booked on both shipping bills, drawback on the first (the second was filed under an Advance
  Authorisation, which bars it) and received into the bank; a scrip credits the first bill's RoDTEP and half its
  face is sold at 98%, the rest held;
- the obligation rules (loaded by purchasing 0002_squashed_2026_special on a migrated database), and an Advance
  Authorisation issued sixteen months ago whose obligation the second export has only begun: Export obligations
  lists it, about two months from its end.
"""

import datetime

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
    # Loaded by sales 0002_squashed_2026_special on a migrated database; a test database built without migrations
    # has none.
    M("sales.RealisationPeriod").objects.get_or_create(shipped_from=FEMA_NINE_MONTHS["shipped_from"],
                                                       defaults=FEMA_NINE_MONTHS)

    exports = M("sales.Invoice").objects.filter(customer__code="C-GULF", posted=True, credits__isnull=True,
                                                invoice_date__lte=today).order_by("invoice_date", "pk")
    ShippingBill = M("sales.ShippingBill")
    ExchangeRate = M("core.ExchangeRate")
    # Each states its FOB (the dollars billed: under the LUT there is no IGST in it) at the customs rate of its day,
    # read off the rates the demo keeps (L37); the second was filed under the demo's Advance Authorisation.
    for (number, filed_under), invoice in zip((("4471203", ""), ("4519877", "advance")), exports):
        rate = ExchangeRate.objects.filter(currency=invoice.currency, valid_from__lte=invoice.invoice_date).order_by(
            "-valid_from").first()
        ShippingBill.objects.create(invoice=invoice, sb_number=number, sb_date=invoice.invoice_date, port_code="INNSA1",
                                    fob=invoice.total(), customs_rate=rate.rate if rate else None,
                                    filed_under=filed_under)
    realised = M("sales.InvoicePayment").objects.filter(
        invoice__in=exports, payment__voided_entry__isnull=True).order_by("date", "pk").first()
    if realised is not None:
        M("sales.ExportRealisation").objects.create(allocation=realised, ebrc_number="HDFC2026EBRC0841",
                                                    ebrc_date=realised.date)


def load_incentives(today=None):
    from decimal import Decimal

    from apps.accounting.money import hold_money_account
    from apps.purchasing.licences import RULES
    from apps.sales.exports import add_months
    from apps.sales.incentives import receive_drawback, sell

    today = today or timezone.localdate()
    Account = M("accounting.Account")

    def account(code, name, kind):
        return Account.objects.create(code=code, name=name, account_type=kind)

    SalesSettings = M("sales.SalesSettings")
    settings = SalesSettings.get()
    settings.rodtep_receivable_account = account("1336", "RoDTEP receivable", "asset")
    settings.drawback_receivable_account = account("1337", "Duty drawback receivable", "asset")
    settings.rodtep_scrip_account = account("1338", "RoDTEP scrips held", "asset")
    settings.export_incentive_income_account = account("4956", "Export incentives (RoDTEP and drawback)", "income")
    settings.scrip_loss_account = account("5956", "Loss on RoDTEP scrips sold", "expense")
    settings.save()
    Rate = M("sales.IncentiveRate")
    since = datetime.date(2021, 1, 1)
    Rate.objects.create(scheme="rodtep", tariff_code="63053300", valid_from=since, rate_percent=Decimal("1.40"),
                        citation="Demo figure: RoDTEP Appendix 4R rate for 63053300, to be confirmed")
    Rate.objects.create(scheme="drawback", tariff_code="63053300", valid_from=since, rate_percent=Decimal("1.20"),
                        citation="Demo figure: All Industry Rate of drawback for 6305 33, to be confirmed")

    Incentive = M("sales.ExportIncentive")
    bills = list(M("sales.ShippingBill").objects.filter(invoice__customer__code="C-GULF").order_by("sb_date", "pk"))
    bank = Account.objects.get(code="1010")
    # Booked as each bill was filed and cleared as customs paid, in the order of their days: the step is one
    # transaction, and a period is never locked after a later one in it (apps.core.lock_order). Its bank is shared
    # first for the same reason: booking an incentive takes its period, and the drawback received then shares the
    # bank, which ranks before the period. A request does one or the other; this step does both (g135 pg-b).
    hold_money_account(bank)
    if bills:
        first = bills[0]
        rodtep = Incentive.objects.create(shipping_bill=first, scheme="rodtep", booked_on=first.sb_date)
        drawback = Incentive.objects.create(shipping_bill=first, scheme="drawback", booked_on=first.sb_date)
        paid_on = min(first.sb_date + datetime.timedelta(days=21), today)
        receive_drawback(drawback, drawback.amount, bank, on_date=paid_on, reference="DBK scroll 2026/0318")
        made = min(first.sb_date + datetime.timedelta(days=30), today)
        scrip = M("sales.IncentiveScrip").objects.create(scrip_number="RD2026000418", scrip_date=made,
                                                         expires_on=add_months(made, 12))
        M("sales.ScripLine").objects.create(scrip=scrip, incentive=rodtep)
        scrip.credit()
        half = (scrip.face() / 2).quantize(Decimal("0.01"))
        sell(scrip, half, (half * Decimal("0.98")).quantize(Decimal("0.01")), bank,
             on_date=min(made + datetime.timedelta(days=10), today), reference="Sold through Parekh Scrip Brokers")
    for bill in bills[1:]:
        Incentive.objects.create(shipping_bill=bill, scheme="rodtep", booked_on=bill.sb_date)

    Rule = M("purchasing.ObligationRule")
    for rule in RULES:
        Rule.objects.get_or_create(kind=rule["kind"], valid_from=rule["valid_from"], defaults=rule)
    UnitOfMeasure = M("core.UnitOfMeasure")
    licence = M("purchasing.Licence").objects.create(
        kind="advance", number="0310987654", issued_on=add_months(today, -16), port_code="INNSA1",
        export_product="Fertiliser sacks 50 kg with liner", eo_value=Decimal("1500000.00"),
        eo_quantity=Decimal("100000"), eo_unit=UnitOfMeasure.objects.get(code="nos"),
        import_cif=Decimal("1200000.00"), import_quantity=Decimal("60000"),
        import_unit=UnitOfMeasure.objects.get(code="kg"))
    for bill in bills:
        if bill.filed_under == "advance" and bill.sb_date >= licence.issued_on:
            quantity = sum((line.quantity for line in bill.invoice.lines.filter(item__isnull=False)), Decimal("0"))
            M("purchasing.LicenceExport").objects.create(licence=licence, shipping_bill=bill, quantity=quantity)
