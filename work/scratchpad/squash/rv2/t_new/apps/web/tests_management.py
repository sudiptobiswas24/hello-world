"""
The managing director's morning and the margin report (morning.py, margins.py).

Every expected figure is worked in calc_g110/scenarios.py on this fixture's own numbers: 500 widgets
on the shelf at 4.00 (SalesTestCase), so forty sold at 10.00 are 400.00 of revenue at 160.00 of
cost, a margin of 240.00 or 60.00%; four of them returned and credited leave 360.00, 144.00, 216.00,
still 60.00%. A drop-ship of ten at 10.00 bought at 6.00 costs 60.00 against 100.00; four sent back
leave 36.00 of cost.
"""

import datetime
import io
from decimal import Decimal as D

from django.contrib.auth.models import Group, Permission, User
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import UnitOfMeasure, UnitOfMeasureCategory
from apps.inventory.models import Item, MovementType, StockMovement
from apps.purchasing.models import GoodsReceipt, PurchaseOrder
from apps.purchasing.tests_drop_ship import DropShipTestCase
from apps.sales.models import Delivery, DeliveryLine, SalesOrder, SalesOrderLine
from apps.sales.tests_base import SalesTestCase

from .morning import management_pack
from .margins import margin_report

MAR = lambda day: datetime.date(2026, 3, day)  # noqa: E731
APR = lambda day: datetime.date(2026, 4, day)  # noqa: E731
WIDGET = "WDG-1 - Widget"
ACME = "C-1 - Acme"


def figures(row):
    return (row["revenue"], row["cost"], row["margin"], row["margin_percent"])


class MarginCase(SalesTestCase):
    def deliver(self, order, quantity, on):
        delivery = Delivery.objects.create(sales_order=order, delivery_date=on)
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=D(quantity))
        delivery.post()
        return delivery

    def sold(self, quantity="40", shipped_on=MAR(3), billed_on=MAR(3)):
        order = self.make_order(quantity, "10")
        delivery = self.deliver(order, quantity, shipped_on)
        self.bill(order, on=billed_on)
        return delivery

    def foots(self, report):
        """The columns are what the cost-of-sales and revenue accounts hold."""
        self.assertEqual((report["total"]["cost"], report["total"]["revenue"]),
                         (self.balance(self.cogs), -self.balance(self.revenue)))


class MarginTests(MarginCase):
    def test_sold_less_what_it_cost(self):
        self.sold()
        report = margin_report()
        self.assertEqual([(row["key"], *figures(row)) for row in report["rows"]],
                         [(ACME, D("400.00"), D("160.00"), D("240.00"), D("60.00"))])
        self.assertEqual(figures(report["total"]), (D("400.00"), D("160.00"), D("240.00"), D("60.00")))
        self.foots(report)

    def test_a_return_takes_back_its_cost_and_its_revenue(self):
        delivery = self.sold()
        delivery.create_return(quantities={delivery.lines.get(): D("4")})
        report = margin_report(group_by="item")
        self.assertEqual([(row["key"], *figures(row)) for row in report["rows"]],
                         [(WIDGET, D("360.00"), D("144.00"), D("216.00"), D("60.00"))])
        self.foots(report)

    def test_each_side_in_the_month_the_books_put_it(self):
        self.sold(shipped_on=MAR(31), billed_on=APR(1))
        report = margin_report(group_by="month")
        self.assertEqual([(row["key"], *figures(row)) for row in report["rows"]],
                         [("2026-04", D("400.00"), D("0"), D("400.00"), D("100.00")),
                          ("2026-03", D("0"), D("160.00"), D("-160.00"), None)])
        self.foots(report)

    def test_a_period_takes_what_its_documents_are_dated_in(self):
        self.sold(shipped_on=MAR(31), billed_on=APR(1))
        self.assertEqual(figures(margin_report(MAR(1), MAR(31))["total"]),
                         (D("0"), D("160.00"), D("-160.00"), None))
        self.assertEqual(figures(margin_report(APR(1), APR(30))["total"]),
                         (D("400.00"), D("0"), D("400.00"), D("100.00")))
        self.assertEqual(figures(margin_report(MAR(1), MAR(30))["total"]), (D("0"), D("0"), D("0"), None))

    def test_an_unknown_grouping_is_refused(self):
        with self.assertRaises(ValueError):
            margin_report(group_by="rep")


class DropShipMarginTests(DropShipTestCase):
    def setUp(self):
        super().setUp()
        self.sale = self.sales_order("10", "10")
        self.order = PurchaseOrder.create_for_drop_ship(self.sale, self.vendor, order_date=datetime.date(2026, 1, 2))
        self.order.confirm()
        self.receipt = self.receive(self.order, "10")

    def test_costed_at_what_the_vendors_receipt_booked(self):
        invoice = self.sale.create_invoice(self.ar, invoice_date=datetime.date(2026, 1, 10))
        invoice.post()
        report = margin_report()
        self.assertEqual(figures(report["total"]), (D("100.00"), D("60.00"), D("40.00"), D("40.00")))
        self.assertEqual(report["total"]["cost"], self.balance(self.cogs))

    def test_a_vendors_drop_ship_is_not_a_load_from_the_plant(self):
        from .morning import dispatch

        self.assertEqual(Delivery.objects.filter(is_drop_ship=True, delivery_date=datetime.date(2026, 1, 10)).count(), 1)
        self.assertEqual(dispatch(datetime.date(2026, 1, 10))["loads"], 0)

    def test_sent_back_takes_its_cost_back(self):
        receipt = GoodsReceipt.objects.get(pk=self.receipt.pk)
        receipt.create_return(quantities={receipt.lines.get(): D("4")}, debit_bills=False)
        report = margin_report(group_by="item")
        self.assertEqual(report["total"]["cost"], D("36.00"))
        self.assertEqual(report["total"]["cost"], self.balance(self.cogs))


class PackTests(MarginCase):
    def granules(self, quantity="250"):
        """A second item, stocked in kilogrammes, so a load has a weight."""
        kg = UnitOfMeasure.objects.create(code="kg", name="Kilogramme", category=UnitOfMeasureCategory.WEIGHT)
        item = Item.objects.create(sku="GR-1", name="Granules", uom=kg, sale_price=D("120"))
        StockMovement.objects.create(item=item, warehouse=self.warehouse, movement_type=MovementType.RECEIPT, uom=kg,
                                     quantity=D("1000"), unit_cost=D("100"), occurred_at=timezone.now())
        order = SalesOrder.objects.create(customer=self.customer, order_date=MAR(1), currency=self.usd)
        SalesOrderLine.objects.create(order=order, item=item, uom=kg, quantity=D(quantity), unit_price=D("120"),
                                      revenue_account=self.revenue)
        order.confirm()
        return self.deliver(order, quantity, MAR(3))

    def test_what_left_the_plant_and_what_was_billed(self):
        self.sold()
        self.granules()
        dispatch = management_pack(MAR(3))["dispatch"]
        self.assertEqual((dispatch["loads"], dispatch["kg"], dispatch["unweighed"], dispatch["billed"]),
                         (2, D("250.000"), [WIDGET], D("400.00")))
        self.assertEqual(management_pack(MAR(4))["dispatch"]["loads"], 0)

    def test_a_return_the_same_day_is_not_a_load(self):
        today = timezone.localdate()
        order = self.make_order("40", "10")
        delivery = self.deliver(order, "40", today)
        delivery.create_return(quantities={delivery.lines.get(): D("4")})  # dated today too
        self.assertEqual(management_pack(today)["dispatch"]["loads"], 1)

    def test_cash_and_collections_on_the_day(self):
        self.receipt("150", on=MAR(3))
        self.receipt("50", on=MAR(4))
        bounced = self.receipt("25", on=MAR(3))
        bounced.void(on_date=MAR(3))
        pack = management_pack(MAR(3))
        self.assertEqual((pack["collections"]["count"], pack["collections"]["amount"]), (1, D("150.00")))
        self.assertEqual(pack["cash"]["accounts"], [{"account": str(self.bank), "balance": D("150.00")}])
        self.assertEqual(pack["cash"]["total"], D("150.00"))
        self.assertEqual(management_pack(MAR(4))["cash"]["total"], D("200.00"))
        collected = management_pack(MAR(4))["collections"]
        self.assertEqual((collected["count"], collected["amount"]), (1, D("50.00")))

    def test_overdue_by_customer(self):
        self.sold()  # billed on 3 March on net 30: due 2 April
        self.assertEqual(management_pack(APR(2))["overdue"]["total"], D("0"))
        overdue = management_pack(APR(15))["overdue"]
        self.assertEqual((overdue["total"], overdue["customers"], overdue["top"]),
                         (D("400.00"), 1, [{"customer": ACME, "amount": D("400.00"), "oldest_days": 13}]))

    def test_lines_promised_and_still_owed(self):
        self.sold()  # forty of forty shipped: not late
        partly = self.make_order("10", "10")  # 1 March, no date of its own: wanted then
        self.deliver(partly, "4", MAR(3))
        later = SalesOrder.objects.create(customer=self.customer, order_date=MAR(1), currency=self.usd)
        SalesOrderLine.objects.create(order=later, item=self.item, uom=self.uom, quantity=D("10"), unit_price=D("10"),
                                      revenue_account=self.revenue, delivery_date=MAR(10))
        later.confirm()
        late = management_pack(MAR(3))["late"]
        self.assertEqual((late["lines"], late["customers"], late["top"]),
                         (1, 1, [{"customer": ACME, "lines": 1, "since": MAR(1), "days_late": 2}]))
        self.assertEqual(management_pack(MAR(10))["late"]["lines"], 2)

    def test_the_months_margin_so_far(self):
        self.sold()
        month = management_pack(MAR(3))["month"]
        self.assertEqual((month["from"], figures(month["total"])),
                         (MAR(1), (D("400.00"), D("160.00"), D("240.00"), D("60.00"))))
        self.assertEqual([row["key"] for row in month["customers"]], [ACME])
        april = management_pack(APR(3))["month"]
        self.assertEqual((april["from"], figures(april["total"]), april["customers"]),
                         (APR(1), (D("0.00"), D("0.00"), D("0.00"), None), []))


class WhoReadsItTests(MarginCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.sold()

    def login(self, name, role=None, permission=None):
        user = User.objects.create_user(name)
        if role:
            user.groups.add(Group.objects.get(name=role))
        if permission:
            app_label, codename = permission.split(".")
            user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
        return user

    def as_(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_director_and_the_controller_read_the_figures(self):
        for role in ("Director", "Controller"):
            client = self.as_(self.login(role.lower(), role))
            got = client.get("/api/web/management/", {"day": "2026-03-03"})
            self.assertEqual(got.status_code, 200, (role, got.content))
            self.assertEqual((got.json()["day"], got.json()["dispatch"]["billed"]), ("2026-03-03", "400.00"))
            margins = client.get("/api/web/margins/", {"group_by": "item"})
            self.assertEqual(margins.status_code, 200, (role, margins.content))
            self.assertEqual(margins.json()["rows"][0]["margin_percent"], "60.00")

    def test_nobody_else_does(self):
        for role in ("Sales Rep", "Sales Manager", "AR Manager", "Stores Manager"):
            client = self.as_(self.login(role.replace(" ", "_").lower(), role))
            self.assertEqual(client.get("/api/web/management/").status_code, 403, role)
            self.assertEqual(client.get("/api/web/margins/").status_code, 403, role)

    def test_a_login_kept_to_its_own_customers_is_refused_whatever_it_holds(self):
        client = self.as_(self.login("kept", permission="core.view_management"))
        got = client.get("/api/web/management/")
        self.assertEqual(got.status_code, 403)
        self.assertIn("whole plant", got.json()["detail"])
        self.assertEqual(client.get("/api/web/margins/").status_code, 403)

    def test_a_mistyped_question_is_a_400(self):
        client = self.as_(self.login("director", "Director"))
        self.assertEqual(client.get("/api/web/management/", {"day": "3 March"}).status_code, 400)
        self.assertEqual(client.get("/api/web/margins/", {"from": "March"}).status_code, 400)
        self.assertEqual(client.get("/api/web/margins/", {"group_by": "rep"}).status_code, 400)

    def test_the_morning_mail_carries_the_figures_to_whoever_may_read_them(self):
        self.login("director", "Director")
        self.login("rep", "Sales Rep")
        out = io.StringIO()
        call_command("morning_checks", "--dry-run", stdout=out)
        told, name = {}, None
        for line in out.getvalue().splitlines():
            if line.endswith(":") and not line.startswith(" "):
                name = line[:-1]
                told[name] = []
            elif name and line.startswith("  "):
                told[name].append(line.strip())
        self.assertTrue(any(line.startswith("Dispatched:") for line in told.get("director", [])), told)
        self.assertTrue(any(line.startswith("This month so far:") for line in told["director"]), told)
        self.assertFalse(any(line.startswith("Dispatched:") for line in told.get("rep", [])), told)
