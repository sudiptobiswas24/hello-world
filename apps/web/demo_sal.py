"""
Wave 2, sales part 1, on the demo (w2-sal), called by its own one-line step in load_demo:

- the fertiliser sack, a printed job, ships complete and bills as delivered: its item policy (L22);
- a return of 200 torn cement sacks from Narmada waiting in the returns bay for inspection, taken back without a
  credit, with its replacement drafted to ship (O721);
- the jumbo-bag opportunity lost to a Gujarat mill, opened again when Narmada came back (O722).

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
