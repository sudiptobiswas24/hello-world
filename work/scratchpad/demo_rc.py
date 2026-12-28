

def rate_contract(today=None):
    """
    O876: Sahyadri's rate contract on the demo, and a draft order priced on it. RC-SAHY agrees 9.70 a 50 kg cement
    sack, in rupees, over the financial year the demo is loaded in; Imran's draft for 20,000 sacks types no price and
    takes the contract's: 1,94,000.00, and central and state tax at 9% each, the sack's own (Sahyadri is at Pune, in
    the plant's state): 2,28,920.00. The dealers' list stays the only list with no customer, and nobody's default.
    Worked in /home/user/work/calc_w3-portal/part3_demo.py.
    """
    import datetime
    from decimal import Decimal as D

    today = today or timezone.localdate()
    Party, Item = apps.get_model("core.Party"), apps.get_model("inventory.Item")
    PriceList, PriceListItem = apps.get_model("sales.PriceList"), apps.get_model("sales.PriceListItem")
    SalesOrder, SalesOrderLine = apps.get_model("sales.SalesOrder"), apps.get_model("sales.SalesOrderLine")
    sahyadri, cement = Party.objects.get(code="C-SAHY"), Item.objects.get(sku="SACK-CEM50")
    sold = SalesOrderLine.objects.filter(order__customer=sahyadri, item=cement).order_by("pk").first()
    start = datetime.date(today.year if today.month >= 4 else today.year - 1, 4, 1)
    contract = PriceList.objects.create(code="RC-SAHY", name="Sahyadri Cement Works, rate contract",
                                        currency=sold.order.currency, customer=sahyadri, valid_from=start,
                                        valid_to=datetime.date(start.year + 1, 3, 31))
    PriceListItem.objects.create(price_list=contract, item=cement, min_quantity=D("1"), unit_price=D("9.70"))
    imran = get_user_model().objects.filter(username="imran").first()
    order = SalesOrder.objects.create(customer=sahyadri, order_date=today, currency=sold.order.currency,
                                      created_by=imran, updated_by=imran)
    SalesOrderLine.objects.create(order=order, item=cement, uom=cement.uom, quantity=D("20000"),
                                  revenue_account=sold.revenue_account)
    return order
