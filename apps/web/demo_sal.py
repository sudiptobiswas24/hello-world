"""
Wave 2, sales part 1, on the demo (w2-sal), called by its own one-line step in load_demo:

- the fertiliser sack, a printed job, ships complete and bills as delivered: its item policy (L22);
- a return of 200 torn cement sacks from Narmada waiting in the returns bay for inspection, taken back without a
  credit, with its replacement drafted to ship (O721);
- the jumbo-bag opportunity lost to a Gujarat mill, opened again when Narmada came back (O722).

Part 2 (load_part2, called at the end of load): a tender ranked L2 with its EMD to pay, a broker's scheme, a free
sample drafted, an approved artwork with its next version being drawn, a quotation template, and an activity plan
started on a lead. None of it moves money or stock.

The pending-orders report reads the open orders the steps before made. No rate contract is made here: the demo's
own test reads the price lists as the dealers' list alone (apps/web/tests_load_demo.py, not this builder's); the
change that lets one be shown is in the w2-sal report.
"""

from decimal import Decimal as D

from django.apps import apps
from django.utils import timezone


def M(label):
    return apps.get_model(label)


def load(today=None):
    today = today or timezone.localdate()
    Party, Item, Warehouse = M("core.Party"), M("inventory.Item"), M("inventory.Warehouse")
    narmada = Party.objects.get(code="C-NARM")
    cement, fert = Item.objects.get(sku="SACK-CEM50"), Item.objects.get(sku="SACK-FERT50")

    M("sales.ItemSalesTerms").objects.create(item=fert, invoice_policy="delivered", shipping_policy="complete")

    bay = Warehouse.objects.create(code="RET-BAY", name="Customer returns bay", is_quarantine=True)
    # Narmada's, not Sahyadri's: a later step puts the price variation clause on Sahyadri's latest cement shipment,
    # and a return from it, dated today, is varied back on the days its bill runs to today (on 1 March, -200 at
    # 0.296 beside the story's 135,000 sacks: apps.web.tests_load_demo found it).
    shipped = M("sales.DeliveryLine").objects.filter(
        delivery__posted=True, delivery__reverses__isnull=True, delivery__is_drop_ship=False,
        delivery__sales_order__customer=narmada, order_line__item=cement, quantity_shipped__gte=D("200"),
    ).order_by("-delivery__delivery_date", "-pk").first()
    returned = shipped.delivery.create_return(credit_invoices=False, reason="damaged",
                                              note="Torn in the lorry: the driver's own count",
                                              quantities={shipped: D("200")}, into=bay)
    returned.draft_replacement()

    lost = M("sales.Opportunity").objects.get(customer=narmada, title="Jumbo bags")
    lost.reopen("Narmada asked again after the Gujarat mill's sacks failed their drop test", on_date=today)
    load_part2(today)


def load_part2(today=None):
    """
    Wave 2, sales part 2, on the demo: nothing here moves money or stock, so every figure the steps before set stands.

    - a state warehousing corporation's tender for 50 kg fertiliser sacks, our bid submitted and the bids opened:
      we are L2 at 9,72,000.00 to a Gujarat mill's 9,60,000.00; its earnest money of 20,000.00 waits to be paid;
    - a broker's scheme of 1.5% of the goods, and the broker who works the Vidarbha rice mills on it;
    - a free sample of 200 fertiliser sacks for Narmada drafted, its cost to be booked to samples as it ships;
    - the fertiliser sack's artwork for Narmada: version 1 approved by their purchase head, version 2 being drawn
      (a draft changes nothing, so the bag still releases on version 1);
    - a quotation template for 50 kg cement sacks, and an activity plan for a new lead started on Satpura Pulses.
    """
    import datetime

    today = today or timezone.localdate()
    Party, Item = M("core.Party"), M("inventory.Item")
    narmada = Party.objects.get(code="C-NARM")
    cement, fert = Item.objects.get(sku="SACK-CEM50"), Item.objects.get(sku="SACK-FERT50")

    tender = M("sales.Tender").objects.create(
        customer=narmada, reference="NSWC/PUR/2026/118", title="HDPE woven sacks for fertiliser, 50 kg",
        due_on=today + datetime.timedelta(days=10), emd_amount=D("20000"))
    M("sales.TenderLine").objects.create(tender=tender, item=fert, quantity=D("100000"), rate=D("9.72"))
    tender.submit(on_date=today)
    for bidder, amount, rank in (("Gujarat Polysacks", "960000", 1), ("Narmada Woven", "985000", 3)):
        M("sales.TenderBid").objects.create(tender=tender, bidder=bidder, amount=D(amount), rank=rank)
    tender.our_rank = 2  # 100,000 at 9.72: 9,72,000.00
    tender.save()

    M("sales.BrokerScheme").objects.create(code="BRK-RICE", name="Rice mills, 1.5% of the goods", basis="percent",
                                           rate=D("1.5"))

    sold = M("sales.SalesOrderLine").objects.filter(item=fert).order_by("pk").first()
    order = M("sales.SalesOrder").objects.create(customer=narmada, order_date=today, currency=sold.order.currency,
                                                 sample="free")
    M("sales.SalesOrderLine").objects.create(order=order, item=fert, uom=fert.uom, quantity=D("200"),
                                             unit_price=D("0"), revenue_account=sold.revenue_account)

    artwork = M("sales.Artwork").objects.create(customer=narmada, item=fert, title="Narmada urea, 50 kg, two colour")
    first = M("sales.ArtworkVersion").objects.create(artwork=artwork, changes="As agreed at the plant visit",
                                                     file_reference="ART/NARM/UREA-50/v1.pdf")
    first.send(on_date=today)
    first.decide(True, by="Mr Deshpande, purchase head", on_date=today)
    M("sales.ArtworkVersion").objects.create(artwork=artwork, changes="Batch box moved to the back panel",
                                             file_reference="ART/NARM/UREA-50/v2.pdf")

    template = M("sales.QuotationTemplate").objects.create(name="Cement sacks, 50 kg",
                                                           notes="The usual offer to a cement plant")
    for position, kind, text, item, quantity in (
            (1, "section", "HDPE woven sacks, 50 kg, valve type", None, None),
            (2, "item", "", cement, D("100000")),
            (3, "note", "Rates ex-works Nagpur; freight as the order says.", None, None)):
        M("sales.QuotationTemplateLine").objects.create(template=template, position=position, kind=kind, text=text,
                                                        item=item, quantity=quantity)

    plan = M("sales.ActivityPlan").objects.create(name="New lead")
    for kind, summary, days in (("call", "Introductory call", 1), ("visit", "Visit with samples", 7),
                                ("call", "Ask for the order", 14)):
        M("sales.ActivityPlanStep").objects.create(plan=plan, kind=kind, summary=summary, days_after=days)
    satpura = M("sales.Lead").objects.get(company_name="Satpura Pulses")
    plan.start(today, lead=satpura)
