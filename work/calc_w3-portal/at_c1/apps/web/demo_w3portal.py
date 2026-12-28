"""
Wave 3, the customer portal, on the demo (w3-portal), called by its own one-line step in load_demo.

Narmada Sugar Mills' purchase officer, Sanjay Patil, has a portal account, made by the administrator. He signs in
at /portal/ as sanjay@narmada.example with the demo's password, sets up his phone at his first sign-in, and reads
Narmada's orders, deliveries, invoices, statement and what Narmada owes, as the steps before left them: none of it
is made here. The demo plant mails nobody, so no invitation is sent; the password is the demo's, set as the demo
sets every login's.

WhatsApp (part 2): the four templates the plant would have approved (invoice sent, order confirmed, payment
reminder, dispatched with its e-way bill), a rule for each that sends it, and Sanjay's opt-in on his mobile, given on
a signed form. The rules are switched off: the demo has no WhatsApp provider (WHATSAPP_PROVIDER and its keys are not
in its settings), so a message would only be kept as failed, saying so. With a provider set up, switch each rule on
(Settings > Rules) and post one of Narmada's invoices.
"""

from django.apps import apps
from django.contrib.auth import get_user_model
from django.utils import timezone


def load(password):
    PortalAccount = apps.get_model("portal.PortalAccount")
    narmada = apps.get_model("core.Party").objects.get(code="C-NARM")
    admin = get_user_model().objects.get(username="admin")
    account = PortalAccount.open(narmada, "Sanjay Patil", "sanjay@narmada.example", admin, "", phone="98250 41122",
                                 invite=False)
    account.user.set_password(password)
    account.user.save()
    whatsapp(narmada, admin)
    rate_contract()
    return account


TEMPLATES = [
    # (name, purpose, body, the kind a rule watches, its event, field and value, whose people, what fills the places)
    ("invoice_sent", "Invoice sent",
     "Dear customer, our invoice {{1}} for Rs {{2}} is on your account, due on {{3}}. Thank you for your business.",
     "sales.invoice", "posted", "", "", "customer", ["number", "total", "due_date"]),
    ("order_confirmed", "Order confirmed",
     "Your order {{1}} for Rs {{2}} is confirmed. We will write again when it is dispatched.",
     "sales.salesorder", "changed", "status", "confirmed", "customer", ["number", "total"]),
    ("payment_reminder", "Payment reminder",
     "Reminder: invoice {{1}} has Rs {{2}} overdue for {{3}} days. Please arrange payment.",
     "sales.dunningnotice", "created", "", "", "invoice__customer", ["invoice__number", "amount_due", "days_overdue"]),
    ("dispatched", "Dispatched",
     "Your goods on invoice {{1}} have left under e-way bill {{2}}, vehicle {{3}}.",
     "gst.ewaybill", "changed", "number", "", "invoice__customer", ["invoice__number", "number", "vehicle_number"]),
]


def whatsapp(narmada, admin):
    from django.contrib.contenttypes.models import ContentType

    Contact = apps.get_model("core.Contact")
    Template = apps.get_model("core.WhatsAppTemplate")
    Rule = apps.get_model("core.Rule")
    OptIn = apps.get_model("core.WhatsAppOptIn")
    for name, purpose, body, kind, event, field, to_value, to, fills in TEMPLATES:
        template = Template.objects.create(name=name, language="en", purpose=purpose, body=body, created_by=admin,
                                           updated_by=admin)
        Rule.objects.create(
            name=f"{purpose} on WhatsApp", active=False, model=ContentType.objects.get_for_model(apps.get_model(kind)),
            event=event, field=field, to_value=to_value, action="whatsapp", whatsapp_template=template,
            whatsapp_to=to, whatsapp_params=fills, created_by=admin, updated_by=admin)
    sanjay = Contact.objects.create(party=narmada, first_name="Sanjay", last_name="Patil", job_title="Purchase officer",
                                    email="sanjay@narmada.example", mobile="98250 41122", is_primary=True,
                                    created_by=admin, updated_by=admin)
    OptIn.objects.create(contact=sanjay, mobile=sanjay.mobile, given_on=timezone.localdate(), how="form",
                         evidence="Signed form in Narmada's customer file", created_by=admin, updated_by=admin)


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
