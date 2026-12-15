"""
Costing and quoting a sack. The figures were worked by an independent
script from the fixture chain before the code was written:

  Rates: virgin PP 102, regrind 60, CaCO3 28, masterbatch 165, thread
  160 a kg; tape 7, weaving 6, cutting 4 a kg, packing 0.15 a sack;
  overhead 8%, margin 12%.

  Per sack: fabric 110.23628 g net, 113.063 g with 2.5% cutting waste;
  tape 115.370 g with 2% loom waste; granules at 3% extrusion waste:
  virgin 89.2038 g, regrind 17.8408, CaCO3 9.5151, masterbatch 2.3788;
  thread 1.2308 g. Regrind recovered: 1.9786 (cutting) + 1.9613
  (loom) + 2.8545 (extrusion) = 6.7944 g.

  Material 11.025076, conversion 2.088220 (tape 0.115370 x 7, weaving
  and cutting 0.113063 x 6 and x 4, packing 0.15), credit 0.407665,
  overhead 1.016450: cost 13.722082, price 15.368731, quoted 15.37.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.models import Tax
from apps.core.models import Currency, Party, PartyRole, PartyRoleAssignment
from apps.inventory.models import Item, MovementType, StockMovement, Warehouse
from apps.sales.models import Quotation, QuotationStatus

from .bom import BillOfMaterials, BomComponent
from .quoting import CostSheet, MaterialRate, QuotePolicy, StageRate, cost, quote
from .tests_woven import WovenTestCase, close

DAY = datetime.date(2026, 9, 1)


def settled_before(day):
    """
    Every recipe and work centre as it stood before `day`: made and last
    changed the day before. Costing on a past day asks, by timestamps,
    whether any part of the chain was edited after it, an edit being a
    save more than a second after the create; a fixture's own saves then
    read as edits made today whenever the machine is slow enough to take
    a second over them. A test that wants an edit after the day makes one.
    """
    from .liners import FilmSpecification, LinerSpecification
    from .orders import WorkCentre
    from .woven import BagSpecification, FabricSpecification, TapeSpecification

    moment = timezone.make_aware(datetime.datetime.combine(day - datetime.timedelta(days=1),
                                                           datetime.time(9)))
    for model in (BagSpecification, FabricSpecification, TapeSpecification, LinerSpecification,
                  FilmSpecification, WorkCentre):
        model.objects.update(created_at=moment, updated_at=moment)


class QuotingTestCase(WovenTestCase):
    def setUp(self):
        super().setUp()
        self.sack = self.bag()
        for item, rate in ((self.virgin, "102"), (self.regrind, "60"), (self.filler, "28"),
                           (self.colour, "165"), (self.thread, "160")):
            MaterialRate.objects.create(item=item, rate=Decimal(rate), valid_from=DAY)
        for stage, rate in (("tape", "7"), ("weaving", "6"), ("cutting", "4"),
                            ("packing", "0.15")):
            StageRate.objects.create(stage=stage, rate=Decimal(rate), valid_from=DAY)
        QuotePolicy.objects.create(overhead_percent=Decimal("8"), margin_percent=Decimal("12"),
                                   valid_from=DAY)
        settled_before(DAY)
        # Read again: the one in hand still carries the times it was saved at.
        self.sack = type(self.sack).objects.get(pk=self.sack.pk)

    def line(self, sheet, kind, item=None, stage=""):
        return sheet.lines.get(kind=kind, item=item, stage=stage)

    def refused(self, message, call, *args, **kwargs):
        with self.assertRaises(ValidationError) as caught:
            call(*args, **kwargs)
        self.assertIn(message, str(caught.exception))


class WorkedByHandTests(QuotingTestCase):
    def test_the_sack_costed_to_the_polymer(self):
        sheet = cost(self.sack, Decimal("50000"), DAY)
        for field, expected in (("material", "11.025076"), ("conversion", "2.088220"),
                                ("credit", "0.407665"), ("overhead", "1.016450"),
                                ("cost", "13.722082"), ("price", "15.368731")):
            self.assertTrue(close(getattr(sheet, field), expected, "0.00001"), field)
        self.assertEqual(sheet.quoted_price, Decimal("15.37"))
        self.assertEqual(sheet.order_value(), Decimal("768500.00"))
        # From what the sheet froze: 13.722082 over the sack's 111.4363 g
        self.assertTrue(close(sheet.per_kg(), "123.138349", "0.000001"))

    def test_each_granule_at_what_the_chain_asks_of_it(self):
        sheet = cost(self.sack, Decimal("1000"), DAY)
        # Kilogrammes a sack, to the six places a line keeps.
        for item, kg in ((self.virgin, "0.089204"), (self.regrind, "0.017841"),
                         (self.filler, "0.009515"), (self.colour, "0.002379"),
                         (self.thread, "0.001231")):
            self.assertEqual(self.line(sheet, "material", item).quantity, Decimal(kg), item.sku)
        self.assertEqual(self.line(sheet, "credit", self.regrind).quantity, Decimal("0.006794"))

    def test_each_stage_on_what_it_makes(self):
        sheet = cost(self.sack, Decimal("1000"), DAY)
        self.assertTrue(close(self.line(sheet, "conversion", stage="tape").quantity, "0.115370"))
        self.assertTrue(close(self.line(sheet, "conversion", stage="weaving").quantity, "0.113063"))
        self.assertTrue(close(self.line(sheet, "conversion", stage="cutting").quantity, "0.113063"))
        self.assertEqual(self.line(sheet, "conversion", stage="packing").quantity, Decimal("1"))
        self.assertFalse(sheet.lines.filter(stage__in=["lamination", "printing"]).exists())

    def test_a_laminated_printed_sack_adds_its_stages_on_the_roll(self):
        lam_pp = Item.objects.create(sku="LAM-PP", name="Lam PP", uom=self.kg)
        ldpe = Item.objects.create(sku="LDPE", name="LDPE", uom=self.kg)
        ink = Item.objects.create(sku="INK", name="Ink", uom=self.kg)
        for item, rate in ((lam_pp, "108"), (ldpe, "96"), (ink, "240")):
            MaterialRate.objects.create(item=item, rate=Decimal(rate), valid_from=DAY)
        for stage, rate in (("lamination", "4.5"), ("printing", "5")):
            StageRate.objects.create(stage=stage, rate=Decimal(rate), valid_from=DAY)
        sack = self.bag(code="LAM", is_laminated=True, lamination_gsm=Decimal("15"),
                        coating=[(lam_pp, 80), (ldpe, 20)], print_colours=2, ink_item=ink,
                        bag_item=Item.objects.create(sku="BAG-LAM", name="Lam", uom=self.pcs))
        settled_before(DAY)
        sheet = cost(type(sack).objects.get(pk=sack.pk), Decimal("1000"), DAY)
        # roll = fabric 0.113063 + coat 0.01575 + 0.0039375
        self.assertTrue(close(self.line(sheet, "conversion", stage="lamination").amount, "0.597377"))
        self.assertTrue(close(self.line(sheet, "conversion", stage="printing").amount, "0.663752"))
        self.assertTrue(close(self.line(sheet, "conversion", stage="cutting").amount, "0.531001"))
        self.assertTrue(close(self.line(sheet, "material", lam_pp).amount
                              + self.line(sheet, "material", ldpe).amount, "2.079"))
        self.assertTrue(close(self.line(sheet, "material", ink).amount, "0.147692"))

    def test_a_margin_of_its_own(self):
        sheet = cost(self.sack, Decimal("1000"), DAY, margin_percent=Decimal("20"))
        self.assertTrue(close(sheet.price, "16.466498", "0.00001"))
        self.assertEqual(sheet.quoted_price, Decimal("16.47"))

    def received(self, warehouse, day, unit_cost):
        StockMovement.objects.create(
            item=self.virgin, warehouse=warehouse, uom=self.kg, movement_type=MovementType.RECEIPT,
            quantity=Decimal("100"), unit_cost=Decimal(unit_cost),
            occurred_at=timezone.make_aware(datetime.datetime.combine(day, datetime.time(10))))

    def test_the_last_receipt_is_shown_beside_the_rate(self):
        # Received the day before it was costed: before O669 the receipt came in today, months after the day the
        # sack was costed on, and the sheet showed it.
        self.received(Warehouse.objects.create(code="WH", name="Main"), DAY - datetime.timedelta(days=1), "99")
        sheet = cost(self.sack, Decimal("1000"), DAY)
        self.assertEqual(self.line(sheet, "material", self.virgin).last_receipt_cost, Decimal("99"))
        self.assertIsNone(self.line(sheet, "material", self.filler).last_receipt_cost)

    def test_the_last_receipt_is_the_plants_own_by_the_day_costed(self):
        """
        O669. The plant's polymer came in at 99 ten days before, a customer's for job work at nothing the day
        before, and the plant's at 120 five days after. Costed on the day the sheet shows 99, not the customer's
        nothing (the demo's polymer read 0.0000 beside a rate of 109) and not the 120 still to come; costed five
        days after, 120.
        """
        own = Warehouse.objects.create(code="WH", name="Main")
        customer = Party.objects.create(code="C-JW", name="Job-work customer")
        theirs = Warehouse.objects.create(code="JW", name="Their granules", held_for=customer)
        self.received(own, DAY - datetime.timedelta(days=10), "99")
        self.received(theirs, DAY - datetime.timedelta(days=1), "0")
        self.received(own, DAY + datetime.timedelta(days=5), "120")
        on_the_day = cost(self.sack, Decimal("1000"), DAY)
        self.assertEqual(self.line(on_the_day, "material", self.virgin).last_receipt_cost, Decimal("99"))
        later = cost(self.sack, Decimal("1000"), DAY + datetime.timedelta(days=5))
        self.assertEqual(self.line(later, "material", self.virgin).last_receipt_cost, Decimal("120"))

    def test_a_vendors_consignment_is_not_what_the_plant_paid(self):
        vendor = Party.objects.create(code="V-CON", name="Consignment vendor")
        self.received(Warehouse.objects.create(code="CON", name="On consignment", consignment_vendor=vendor),
                      DAY - datetime.timedelta(days=1), "0")
        sheet = cost(self.sack, Decimal("1000"), DAY)
        self.assertIsNone(self.line(sheet, "material", self.virgin).last_receipt_cost)


class APriceAboveNothingTests(QuotingTestCase):
    """
    O670. A sheet is a price to offer: at a margin of -100% or below it was written at nothing or less (-150% gave
    -5.99, refused only when quoted; -100% quoted a sack at 0.00). The cost before margin is 13.722082
    (WorkedByHandTests); at -99.99% that is 0.001372, quoted 0.00, and at -99% 0.137221, quoted 0.14
    (calc_g85/scenarios.py).
    """

    def test_a_margin_that_gives_the_sack_away_is_refused_and_writes_nothing(self):
        for margin in ("-150", "-100", "-99.99"):
            with self.subTest(margin=margin):
                with self.assertRaises(ValidationError) as caught:
                    cost(self.sack, Decimal("1000"), DAY, margin_percent=Decimal(margin))
                self.assertIn("gives it away", " ".join(caught.exception.message_dict["margin_percent"]))
        self.assertFalse(CostSheet.objects.exists())

    def test_a_loss_short_of_giving_it_away_is_a_price(self):
        sheet = cost(self.sack, Decimal("1000"), DAY, margin_percent=Decimal("-99"))
        self.assertTrue(close(sheet.price, "0.137221", "0.000001"))
        self.assertEqual(sheet.quoted_price, Decimal("0.14"))


class RatesTests(QuotingTestCase):
    def test_the_rate_in_force_on_the_day(self):
        MaterialRate.objects.create(item=self.virgin, rate=Decimal("110"),
                                    valid_from=DAY + datetime.timedelta(days=1))
        before = cost(self.sack, Decimal("1000"), DAY)
        after = cost(self.sack, Decimal("1000"), DAY + datetime.timedelta(days=1))
        self.assertTrue(close(after.material - before.material, "0.713630", "0.00001"))

    def test_not_on_a_day_before_the_recipe_was_changed(self):
        fabric = self.sack.fabric
        type(fabric).objects.filter(pk=fabric.pk).update(
            created_at=fabric.created_at - datetime.timedelta(days=60))
        fabric.refresh_from_db()
        fabric.picks_per_inch = Decimal("10.5")
        fabric.save()
        self.refused("cannot be costed on that day", cost, self.sack, Decimal("1"), DAY)
        self.assertTrue(cost(self.sack, Decimal("1"), timezone.localdate()).material > 0)

    def test_every_missing_rate_is_named_at_once(self):
        MaterialRate.objects.filter(item__in=[self.filler, self.thread]).delete()
        StageRate.objects.filter(stage="cutting").delete()
        with self.assertRaises(ValidationError) as caught:
            cost(self.sack, Decimal("1000"), DAY)
        message = str(caught.exception)
        for missing in ("no rate for CACO3", "no rate for THREAD",
                        "no rate for cutting and stitching"):
            self.assertIn(missing, message)
        self.assertFalse(CostSheet.objects.exists())

    def test_before_any_policy(self):
        self.refused("no overhead and margin in force", cost, self.sack, Decimal("1"),
                     DAY - datetime.timedelta(days=1))

    def test_an_item_made_here_outside_the_chain_needs_a_rate(self):
        MaterialRate.objects.filter(item=self.thread).delete()
        bom = BillOfMaterials.objects.create(item=self.thread, quantity_produced=Decimal("1"),
                                             uom=self.kg)
        BomComponent.objects.create(bom=bom, item=self.virgin, quantity=Decimal("1"), uom=self.kg)
        self.refused("THREAD is made here outside this sack's chain", cost, self.sack,
                     Decimal("1"), DAY)

    def test_a_rate_is_superseded_not_edited(self):
        rate = MaterialRate.objects.get(item=self.virgin)
        rate.rate = Decimal("1")
        self.refused("Enter a new one", rate.save)
        self.refused("Supersede it", rate.delete)
        future = MaterialRate.objects.create(item=self.virgin, rate=Decimal("104"),
                                             valid_from=timezone.localdate() + datetime.timedelta(days=5))
        future.delete()
        self.assertFalse(MaterialRate.objects.filter(pk=future.pk).exists())

    def test_an_ended_or_inactive_specification(self):
        BagSpecificationModel = type(self.sack)
        BagSpecificationModel.objects.filter(pk=self.sack.pk).update(
            valid_to=DAY - datetime.timedelta(days=1))
        self.sack.refresh_from_db()
        self.refused("no longer in force", cost, self.sack, Decimal("1"), DAY)
        BagSpecificationModel.objects.filter(pk=self.sack.pk).update(valid_to=None, is_active=False)
        self.sack.refresh_from_db()
        self.refused("is not active", cost, self.sack, Decimal("1"), DAY)


class FrozenTests(QuotingTestCase):
    def test_a_later_rate_does_not_move_a_costed_sheet(self):
        sheet = cost(self.sack, Decimal("1000"), DAY)
        MaterialRate.objects.create(item=self.virgin, rate=Decimal("150"),
                                    valid_from=DAY + datetime.timedelta(days=1))
        sheet = CostSheet.objects.get(pk=sheet.pk)
        self.assertEqual(sheet.quoted_price, Decimal("15.37"))
        self.assertEqual(self.line(sheet, "material", self.virgin).rate, Decimal("102"))

    def test_nothing_edits_a_sheet_or_its_lines(self):
        sheet = cost(self.sack, Decimal("1000"), DAY)
        sheet.quantity = Decimal("5")
        self.refused("Cost it again", sheet.save)
        line = sheet.lines.first()
        self.refused("written when it is costed", line.save)


class QuoteTests(QuotingTestCase):
    def setUp(self):
        super().setUp()
        self.customer = Party.objects.create(code="C1", name="Safe Agri")
        PartyRoleAssignment.objects.create(party=self.customer, role=PartyRole.CUSTOMER)
        self.quotation = Quotation.objects.create(customer=self.customer, quotation_date=DAY)
        self.sheet = cost(self.sack, Decimal("50000"), DAY)

    def test_the_price_goes_on_the_draft(self):
        line = quote(self.sheet, self.quotation, [])
        self.assertEqual((line.item, line.quantity, line.unit_price),
                         (self.bag_item, Decimal("50000"), Decimal("15.37")))
        self.assertIn("B60X100: unlaminated", line.description)
        self.assertEqual(CostSheet.objects.get(pk=self.sheet.pk).quotation_line, line)

    def test_a_quoted_sheet_is_still_not_edited(self):
        quote(self.sheet, self.quotation, [])
        self.sheet.quoted_price = Decimal("1")
        with self.assertRaisesMessage(ValidationError, "Cost it again rather than change it"):
            self.sheet.save()

    def test_the_line_carries_the_taxes_named(self):
        from apps.accounting.models import Account, AccountType

        payable = Account.objects.create(code="2210", name="GST payable", account_type=AccountType.LIABILITY)
        gst = Tax.objects.create(code="GST5", name="GST 5%", rate=Decimal("5"), scope="sales",
                                 collected_account=payable)
        line = quote(self.sheet, self.quotation, [gst])
        self.assertEqual(list(line.taxes.all()), [gst])

    def test_not_on_a_quotation_in_another_currency(self):
        usd = Currency.objects.create(code="USD", name="US dollar", is_base=False)
        Quotation.objects.filter(pk=self.quotation.pk).update(currency=usd)
        self.quotation.refresh_from_db()
        self.refused("costed in the base currency", quote, self.sheet, self.quotation, [])
        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)
        Quotation.objects.filter(pk=self.quotation.pk).update(currency=inr)
        self.quotation.refresh_from_db()
        self.assertEqual(quote(self.sheet, self.quotation, []).unit_price, Decimal("15.37"))

    def test_once(self):
        quote(self.sheet, self.quotation, [])
        self.refused("already quoted", quote, self.sheet, self.quotation, [])

    def test_only_on_a_draft(self):
        Quotation.objects.filter(pk=self.quotation.pk).update(status=QuotationStatus.SENT)
        self.quotation.refresh_from_db()
        self.refused("added to a draft", quote, self.sheet, self.quotation, [])

    def test_a_quoted_sheet_stays_while_its_line_does(self):
        line = quote(self.sheet, self.quotation, [])
        sheet = CostSheet.objects.get(pk=self.sheet.pk)
        self.refused("Remove the line first", sheet.delete)
        line.delete()
        sheet = CostSheet.objects.get(pk=self.sheet.pk)
        self.assertIsNone(sheet.quotation_line)
        quote(sheet, self.quotation, [])


class QuotingApiTests(QuotingTestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_superuser("costing"))

    def test_costed_over_the_api(self):
        response = self.client.post("/api/manufacturing/cost-sheets/", {
            "specification": self.sack.pk, "quantity": "50000", "costed_on": str(DAY),
        }, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        # O202: who costed it is on the record.
        from apps.manufacturing.quoting import CostSheet

        self.assertEqual(CostSheet.objects.get(pk=response.json()["id"]).created_by.username, "costing")
        self.assertEqual(response.json()["quoted_price"], "15.37")
        self.assertEqual(len(response.json()["lines"]), 10)
        url = f"/api/manufacturing/cost-sheets/{response.json()['id']}/"
        self.assertEqual(self.client.patch(url, {"quantity": "1"}, format="json").status_code, 405)

    def test_a_missing_rate_is_a_sentence(self):
        MaterialRate.objects.filter(item=self.filler).delete()
        response = self.client.post("/api/manufacturing/cost-sheets/", {
            "specification": self.sack.pk, "quantity": "1", "costed_on": str(DAY)}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("no rate for CACO3", str(response.content))

    def test_rates_are_added_not_edited(self):
        rate = MaterialRate.objects.get(item=self.virgin)
        url = f"/api/manufacturing/material-rates/{rate.pk}/"
        self.assertEqual(self.client.put(url, {}, format="json").status_code, 405)
        self.assertEqual(self.client.patch(url, {}, format="json").status_code, 405)

    def test_quoting_needs_the_right_to_quote(self):
        user = User.objects.create_user("coster")
        user.user_permissions.add(*Permission.objects.filter(
            codename__in=["add_costsheet", "view_costsheet"]))
        client = APIClient()
        client.force_authenticate(User.objects.get(pk=user.pk))
        sheet = client.post("/api/manufacturing/cost-sheets/", {
            "specification": self.sack.pk, "quantity": "1", "costed_on": str(DAY)},
            format="json").json()
        customer = Party.objects.create(code="C2", name="Anmol")
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        quotation = Quotation.objects.create(customer=customer, quotation_date=DAY)
        url = f"/api/manufacturing/cost-sheets/{sheet['id']}/quote/"
        body = {"quotation": quotation.pk, "taxes": []}
        self.assertEqual(client.post(url, body, format="json").status_code, 403)
        response = self.client.post(url, body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["unit_price"], "15.37")

    def test_a_sack_put_on_naming_no_taxes_takes_its_own(self):
        """
        O667. Required as it was, `taxes` was named [] by the screen for everyone, and every sack it put on went
        out with no tax. Named, even as [], the line's taxes are as sent; not named, the sack's own, as a line
        typed on the quotation takes them (O459).
        """
        from apps.accounting.models import Account, AccountType

        payable = Account.objects.create(code="2210", name="GST payable", account_type=AccountType.LIABILITY)
        gst = Tax.objects.create(code="GST18", name="GST 18%", rate=Decimal("18"), scope="sales",
                                 collected_account=payable)
        self.bag_item.sales_taxes.set([gst])
        customer = Party.objects.create(code="C3", name="Viotonic")
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        # No subTest: this class keeps its API client on self, and a failed subtest carries the test case to the
        # parallel runner pickled, which the client's handler cannot be; the run stopped instead of reporting.
        for body, expected in (({}, [gst]), ({"taxes": []}, [])):
            sheet = cost(self.sack, Decimal("1"), DAY)
            quotation = Quotation.objects.create(customer=customer, quotation_date=DAY)
            response = self.client.post(f"/api/manufacturing/cost-sheets/{sheet.pk}/quote/",
                                        {"quotation": quotation.pk, **body}, format="json")
            self.assertEqual(response.status_code, 201, f"{body}: {response.content}")
            self.assertEqual(list(quotation.lines.get().taxes.all()), expected, body)

    def test_a_margin_that_gives_the_sack_away_is_refused_beside_it(self):
        response = self.client.post("/api/manufacturing/cost-sheets/", {
            "specification": self.sack.pk, "quantity": "1", "costed_on": str(DAY), "margin_percent": "-100"},
            format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("gives it away", " ".join(response.json()["margin_percent"]))
        self.assertFalse(CostSheet.objects.exists())


class ConversionFromTheWorkCentreTests(QuotingTestCase):
    """
    The tape line costs 800 machine + 300 labour + 100 overhead = 1,200
    an hour and is rated at 400 kg an hour, 80% achieved: 320 kg, so
    3.75 a kilogramme — what a run of it absorbs. The sack's 0.115370
    kg of tape then costs 0.4326375 instead of 0.80759 at the typed 7.

    The cutting tables cost 900 an hour and do 600 sacks: 1.50 a sack,
    whatever the roll weighs. Two passes, 3.00.
    """

    def setUp(self):
        super().setUp()
        from .orders import WorkCentre

        self.extruder = WorkCentre.objects.create(
            code="EXT", name="Tape line", machine_rate_per_hour=Decimal("800"),
            labour_rate_per_hour=Decimal("300"), overhead_rate_per_hour=Decimal("100"),
            efficiency_percent=Decimal("80"))
        self.tables = WorkCentre.objects.create(code="CUT", name="Cutting",
                                                machine_rate_per_hour=Decimal("900"))
        settled_before(DAY)

    def route(self, bom, *steps):
        from .routing import Routing, RoutingOperation

        self.routes = getattr(self, "routes", 0) + 1
        routing = Routing.objects.create(code=f"R-{self.routes}", name="Route")
        for sequence, (centre, per_hour, uom) in enumerate(steps, start=1):
            RoutingOperation.objects.create(routing=routing, sequence=sequence, name="Step",
                                            work_centre=centre, setup_minutes=Decimal("30"),
                                            units_per_hour=Decimal(per_hour), rate_uom=uom)
        BillOfMaterials.objects.filter(pk=bom.pk).update(routing=routing)
        bom.refresh_from_db()
        return routing

    def from_centre(self, stage, centre):
        StageRate.objects.create(stage=stage, work_centre=centre,
                                 valid_from=DAY + datetime.timedelta(days=1))

    def test_the_tape_stage_at_what_the_line_absorbs(self):
        tape = self.sack.fabric.warp_tape
        self.route(tape.bom, (self.extruder, "400", self.kg))
        self.from_centre("tape", self.extruder)
        on = DAY + datetime.timedelta(days=1)
        sheet = cost(self.sack, Decimal("1000"), on)
        line = self.line(sheet, "conversion", stage="tape")
        self.assertEqual(line.rate, Decimal("3.7500"))
        self.assertTrue(close(line.amount, "0.4326375", "0.000001"))
        # Nothing else moved: the other stages cost what they did typed.
        typed = cost(self.sack, Decimal("1000"), DAY)
        # Each side is two figures stored to six places: within two in the last.
        self.assertLessEqual(abs((sheet.conversion - line.amount) - (
            typed.conversion - self.line(typed, "conversion", stage="tape").amount)),
            Decimal("0.000002"))
        # The same hour a run is charged: 320 kg take an hour of the line.
        step = tape.bom.routing.operations.get()
        self.assertEqual(step.minutes_for(Decimal("320"), self.kg, setup=Decimal("0"),
                                          bom=tape.bom), Decimal("60"))

    def test_warp_and_weft_each_at_their_own_speed(self):
        weft_item = Item.objects.create(sku="TAPE-WEFT", name="Weft tape", uom=self.kg)
        weft = self.tape(code="T-WEFT", tape_item=weft_item)
        fabric = self.fabric(tape=self.sack.fabric.warp_tape, code="F-WW",
                             fabric_item=Item.objects.create(sku="FAB-WW", name="Fabric",
                                                             uom=self.kg), weft_tape=weft)
        sack = self.bag(code="B-WW", fabric=fabric, bag_item=Item.objects.create(
            sku="BAG-WW", name="Sack", uom=self.pcs))
        self.route(fabric.warp_tape.bom, (self.extruder, "400", self.kg))
        self.route(weft.bom, (self.extruder, "200", self.kg))
        self.from_centre("tape", self.extruder)
        settled_before(DAY)
        sack = type(sack).objects.get(pk=sack.pk)
        line = self.line(cost(sack, Decimal("1000"), DAY + datetime.timedelta(days=1)),
                         "conversion", stage="tape")
        # Equal ends and picks of the same tape: half the tape each, at
        # 3.75 and 7.50, so 5.625 a kilogramme of it - 5.625/7 of what the
        # same tape costs at the typed 7.
        self.assertEqual(line.rate, Decimal("5.6250"))
        typed = self.line(cost(sack, Decimal("1000"), DAY), "conversion", stage="tape")
        self.assertLessEqual(abs(line.amount - typed.amount * Decimal("5.625") / 7),
                             Decimal("0.000002"))

    def test_two_passes_on_the_line_cost_two(self):
        tape = self.sack.fabric.warp_tape
        self.route(tape.bom, (self.extruder, "400", self.kg), (self.extruder, "400", self.kg))
        self.from_centre("tape", self.extruder)
        line = self.line(cost(self.sack, Decimal("1000"), DAY + datetime.timedelta(days=1)),
                         "conversion", stage="tape")
        self.assertEqual(line.rate, Decimal("7.5000"))

    def test_a_per_sack_operation_at_its_own_speed(self):
        from .orders import WorkCentre

        press = WorkCentre.objects.create(code="BALE", name="Baling",
                                          labour_rate_per_hour=Decimal("300"))
        self.route(self.sack.bom, (press, "2000", self.pcs))
        self.from_centre("packing", press)
        settled_before(DAY)
        line = self.line(cost(self.sack, Decimal("1000"), DAY + datetime.timedelta(days=1)),
                         "conversion", stage="packing")
        self.assertEqual((line.quantity, line.rate, line.amount),
                         (Decimal("1.000000"), Decimal("0.1500"), Decimal("0.150000")))

    def test_a_sack_stage_at_what_the_tables_do_an_hour(self):
        self.route(self.sack.bom, (self.tables, "600", self.pcs))
        self.from_centre("cutting", self.tables)
        on = DAY + datetime.timedelta(days=1)
        self.assertTrue(close(self.line(cost(self.sack, Decimal("1000"), on), "conversion",
                                        stage="cutting").amount, "1.5", "0.000001"))
        self.route(self.sack.bom, (self.tables, "600", self.pcs), (self.tables, "600", self.pcs))
        self.assertTrue(close(self.line(cost(self.sack, Decimal("1000"), on), "conversion",
                                        stage="cutting").amount, "3", "0.000001"))

    def test_refused_where_the_centre_cannot_say(self):
        on = DAY + datetime.timedelta(days=1)
        self.from_centre("cutting", self.tables)
        self.refused("does not pass CUT", cost, self.sack, Decimal("1000"), on)
        from apps.core.models import UnitOfMeasure, UnitOfMeasureCategory

        metres = UnitOfMeasure.objects.create(code="m", name="Metres",
                                              category=UnitOfMeasureCategory.LENGTH)
        self.route(self.sack.bom, (self.tables, "600", metres))
        self.refused("cutting and stitching cannot be costed from CUT", cost, self.sack,
                     Decimal("1000"), on)
        self.route(self.sack.bom, (self.extruder, "600", self.pcs))
        self.refused("does not pass CUT", cost, self.sack, Decimal("1000"), on)

    def test_not_on_a_day_before_the_centre_was_changed(self):
        from .orders import WorkCentre

        self.route(self.sack.bom, (self.tables, "600", self.pcs))
        self.from_centre("cutting", self.tables)
        # Made before the day, changed today.
        WorkCentre.objects.filter(pk=self.tables.pk).update(updated_at=timezone.now())
        self.refused("CUT was changed after", cost, self.sack, Decimal("1000"),
                     DAY + datetime.timedelta(days=1))
        cost(self.sack, Decimal("1000"), timezone.localdate())

    def test_typed_or_from_a_centre_never_both_nor_neither(self):
        from django.db import IntegrityError, transaction

        for values in ({"rate": Decimal("4"), "work_centre": self.tables}, {}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                StageRate.objects.create(stage="cutting", valid_from=DAY
                                         + datetime.timedelta(days=5), **values)


class QuotedAgainstTheOrderTests(QuoteTests):
    """The sheet a line was quoted on is the line's, through acceptance."""

    def test_an_accepted_line_carries_its_quote(self):
        from apps.sales.models import SalesOrderLine

        from .profitability import quoted

        quote_line = quote(self.sheet, self.quotation, [])
        self.quotation.mark_sent()
        self.quotation.accept(order_date=DAY)
        line = SalesOrderLine.objects.get(quotation_line=quote_line)
        found = quoted(line)
        sheet = CostSheet.objects.get(pk=self.sheet.pk)
        self.assertEqual((found["sheet"], found["price"], found["cost"]),
                         (sheet, Decimal("15.37"), sheet.cost))
        self.assertEqual(found["direct"], sheet.material + sheet.conversion - sheet.credit)

    def test_a_sack_made_to_order_is_costed_from_its_sheet_for_the_margin_floor(self):
        # O682: nothing of it is in stock to average, and the floor tripped nothing. The sheet it was quoted on
        # costs it now, a sack at the sheet's cost per sack.
        from apps.accounting.models import round_money
        from apps.sales.models import ApprovalPolicy, SalesOrderLine

        quote_line = quote(self.sheet, self.quotation, [])
        self.quotation.mark_sent()
        self.quotation.accept(order_date=DAY)
        line = SalesOrderLine.objects.get(quotation_line=quote_line)
        order, sheet = line.order, CostSheet.objects.get(pk=self.sheet.pk)
        self.assertEqual(self.bag_item.average_cost(), 0)
        self.assertEqual((order.cost_total(), order.uncosted_lines()),
                         (round_money(sheet.cost * line.quantity_in_stock_units()), 0))
        ApprovalPolicy.objects.create(code="STD", name="Standard", min_margin_percent=Decimal("90"))
        reasons = order.approval_reasons()
        self.assertTrue(any("below the 90" in reason for reason in reasons), reasons)

    def test_a_sack_neither_in_stock_nor_quoted_is_named_not_passed(self):
        from apps.sales.models import ApprovalPolicy, SalesOrder, SalesOrderLine

        sale = SalesOrder.objects.create(customer=self.customer, order_date=DAY)
        SalesOrderLine.objects.create(order=sale, item=self.bag_item, uom=self.bag_item.uom, quantity=Decimal("10"),
                                      unit_price=Decimal("15"))
        self.assertEqual((sale.margin_percent(), sale.uncosted_lines()), (None, 1))
        self.assertEqual(sale.approval_reasons(), [])
        ApprovalPolicy.objects.create(code="STD", name="Standard", min_margin_percent=Decimal("10"))
        self.assertEqual(sale.approval_reasons(), [
            "1 line(s) have no cost on file, neither stock to average nor a quoted cost sheet, so the 10.00% "
            "margin floor cannot be asked of them."])

    def test_a_line_not_quoted_so_has_none(self):
        from apps.sales.models import SalesOrder, SalesOrderLine

        from .profitability import quoted

        sale = SalesOrder.objects.create(customer=self.customer, order_date=DAY)
        line = SalesOrderLine.objects.create(order=sale, item=self.bag_item,
                                             uom=self.bag_item.uom, quantity=Decimal("10"),
                                             unit_price=Decimal("15"))
        self.assertIsNone(quoted(line))
