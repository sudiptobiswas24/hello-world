"""
O721 (calc_w2-sal/o721.py): 100 Widget shipped from WH1 at 4.00; 20 come back damaged into the inspection area QC,
at 4.00 (80.00): WH1 400, QC 20. Inspected, 15 fit go back to WH1 and 5 stay rejected: WH1 415, QC 5 (20.00).
Undone, WH1 400 and QC 20; inspected again, all 20 fit: WH1 420, QC 0. Nobody picks from QC meanwhile.
Taken back without credit and replaced: a draft delivery of 20 from WH1; shipped, the order line is met again.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TransactionTestCase, tag
from rest_framework.test import APIClient

from apps.inventory.models import StockMovement, Warehouse

from .models import Delivery, DeliveryLine, ReturnInspection, ReturnReason
from .tests_base import SalesTestCase


class ReturnTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.bay = Warehouse.objects.create(code="QC", name="Returns bay", is_quarantine=True)
        self.warehouse.quality_warehouse = self.bay
        self.warehouse.save()
        self.order = self.make_order(quantity="100")

        self.delivery = self.ship(self.order, "100")
        self.stores = self.person("Stores Manager", "sunil")

    def person(self, role, name):
        user = User.objects.create_user(name)
        user.groups.add(Group.objects.get(name=role))
        return User.objects.get(pk=user.pk)  # its permissions read afresh

    def at(self, warehouse):
        return self.item.on_hand_at(warehouse)

    def value_at(self, warehouse):
        return sum((row.value for row in StockMovement.objects.filter(item=self.item, warehouse=warehouse)),
                   Decimal("0"))

    def take_back(self, quantity="20", **kwargs):
        kwargs.setdefault("reason", ReturnReason.DAMAGED)
        kwargs.setdefault("credit_invoices", False)
        return self.delivery.create_return(quantities={self.delivery.lines.get(): Decimal(quantity)}, **kwargs)


class TakenBackIntoTheBayTests(ReturnTestCase):
    def test_only_an_inspection_bay_of_the_companys_own_takes_them(self):
        """
        O851: nobody picks from a place in transit, out for repair, a vendor's consignment bay or a customer's held
        bay either, but the stock rules read what is there as goods on the move or as someone else's. Returned
        company stock goes only into a quarantine bay of the company's own; over the API as the stores do it too.
        """
        from apps.core.models import Party

        vendor = Party.objects.create(code="V-CON", name="Consignor")
        places = [Warehouse.objects.create(code="TR", name="In transit", is_transit=True),
                  Warehouse.objects.create(code="RP", name="Out for repair", is_out_for_repair=True),
                  Warehouse.objects.create(code="CB", name="Consignment bay", consignment_vendor=vendor),
                  Warehouse.objects.create(code="HB", name="Held bay", held_for=self.customer),
                  Warehouse.objects.create(code="HQ", name="Held quarantine", is_quarantine=True,
                                           held_for=self.customer)]
        for place in places:
            with self.assertRaisesMessage(ValidationError, f"{place} is not an inspection bay"):
                self.take_back(into=place)
        self.assertFalse(StockMovement.objects.filter(warehouse__in=places).exists())
        floor = APIClient()
        floor.force_authenticate(self.person("Warehouse Staff", "wendy"))
        refused = floor.post(f"/api/sales/deliveries/{self.delivery.pk}/customer_return/",
                             {"quantities": {str(self.delivery.lines.get().pk): "20"}, "reason": "damaged",
                              "credit_invoices": False, "into": places[0].pk}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("TR - In transit is not an inspection bay", str(refused.json()))
        returned = self.take_back(into=self.bay)
        self.assertEqual(self.at(self.bay), Decimal("20"))
        self.assertEqual(returned.lines.get().warehouse, self.bay)

    def test_refused_without_a_reason_into_a_shelf_or_for_another_reason_unsaid(self):
        with self.assertRaisesMessage(ValidationError, "Say why the goods came back"):
            self.take_back(reason="")
        with self.assertRaisesMessage(ValidationError, "WH1 - Main is a shelf anybody picks from"):
            self.take_back(into=self.warehouse)
        with self.assertRaisesMessage(ValidationError, "Say what the other reason is."):
            self.take_back(reason=ReturnReason.OTHER)
        with self.assertRaisesMessage(ValidationError, "is not a reason goods come back"):
            self.take_back(reason="weather")
        self.assertFalse(Delivery.objects.filter(reverses=self.delivery).exists())

    def test_the_goods_wait_in_the_bay_at_what_they_left_at_and_nobody_picks_them(self):
        returned = self.take_back(note="Torn in the lorry")
        self.assertEqual((returned.return_reason, returned.return_note, returned.lines.get().warehouse),
                         ("damaged", "Torn in the lorry", self.bay))
        self.assertEqual((self.at(self.warehouse), self.at(self.bay), self.value_at(self.bay)),
                         (Decimal("400"), Decimal("20"), Decimal("80.00")))
        picking = Delivery.objects.create(sales_order=self.order, delivery_date=datetime.date(2026, 3, 5))
        DeliveryLine.objects.create(delivery=picking, order_line=self.order.lines.get(), warehouse=self.bay,
                                    quantity_shipped=Decimal("5"))
        with self.assertRaises(ValidationError):
            picking.post()

    def test_a_typed_return_into_a_bay_says_why_too(self):
        typed = Delivery.objects.create(sales_order=self.order, delivery_date=datetime.date(2026, 3, 4),
                                        reverses=self.delivery)
        DeliveryLine.objects.create(delivery=typed, order_line=self.order.lines.get(), warehouse=self.bay,
                                    reverses_line=self.delivery.lines.get(), quantity_shipped=Decimal("5"))
        with self.assertRaisesMessage(ValidationError, "Say why the goods came back"):
            typed.post()

    def test_a_warehouse_without_a_bay_takes_them_back_onto_its_shelf(self):
        self.warehouse.quality_warehouse = None
        self.warehouse.save()
        returned = self.take_back(reason="")
        self.assertEqual((returned.lines.get().warehouse, self.at(self.warehouse)), (self.warehouse, Decimal("420")))


class InspectedTests(ReturnTestCase):
    def setUp(self):
        super().setUp()
        self.returned = self.take_back()
        self.line = self.returned.lines.get()

    def test_refusals(self):
        with self.assertRaisesMessage(ValidationError, "20 of WDG-1 - Widget came back: say how much"):
            ReturnInspection.inspect(self.line, "15", "4", by=self.stores)
        with self.assertRaisesMessage(ValidationError, "QC - Returns bay is not a shelf"):
            ReturnInspection.inspect(self.line, "15", "5", to=self.bay, by=self.stores)
        with self.assertRaisesMessage(ValidationError, "is for somebody who may"):
            ReturnInspection.inspect(self.line, "15", "5", by=self.person("Sales Rep", "dana"))
        ReturnInspection.inspect(self.line, "15", "5", by=self.stores)
        with self.assertRaisesMessage(ValidationError, "is inspected already: undo that first"):
            ReturnInspection.inspect(self.line, "20", "0", by=self.stores)
        with self.assertRaisesMessage(ValidationError, "stays on the return; undo it instead"):
            self.line.inspections.get().delete()

    def test_fit_back_on_the_shelf_rejected_left_in_the_bay_undone_and_again(self):
        inspection = ReturnInspection.inspect(self.line, "15", "5", note="Five torn through", by=self.stores)
        self.assertEqual((inspection.accepted_to, self.at(self.warehouse), self.at(self.bay), self.value_at(self.bay)),
                         (self.warehouse, Decimal("415"), Decimal("5"), Decimal("20.00")))
        with self.assertRaisesMessage(ValidationError, "Say why the inspection is undone."):
            inspection.undo(" ", by=self.stores)
        with self.assertRaisesMessage(ValidationError, "is for somebody who may"):
            inspection.undo("Counted wrong", by=self.person("Quality Inspector", "qi"))
        inspection.undo("Counted wrong", by=self.stores)
        self.assertEqual((self.at(self.warehouse), self.at(self.bay)), (Decimal("400"), Decimal("20")))
        with self.assertRaisesMessage(ValidationError, "undone already"):
            ReturnInspection.objects.get(pk=inspection.pk).undo("Again", by=self.stores)
        ReturnInspection.inspect(self.line, "20", "0", by=self.person("Quality Inspector", "qi2"))
        self.assertEqual((self.at(self.warehouse), self.at(self.bay)), (Decimal("420"), Decimal("0")))

    def test_an_undo_waits_for_the_goods_found_fit_to_be_on_the_shelf(self):
        inspection = ReturnInspection.inspect(self.line, "15", "5", by=self.stores)
        # Everything at WH1 ships but 10: the 15 found fit are not all there to go back.
        rest = self.make_order(quantity="405")

        self.ship(rest, "405")
        with self.assertRaisesMessage(ValidationError, "Only 10 of WDG-1 - Widget is at WH1 - Main now; the 15 found "
                                                       "fit cannot go back into QC - Returns bay."):
            inspection.undo("Counted wrong", by=self.stores)

    def test_an_undo_asks_the_bin_the_goods_found_fit_were_put_in(self):
        """calc_w2-sal/fix_undo_bin.py: WH1 holds 400 when bin A is empty; the 10 put in A cannot go back."""
        from django.utils import timezone

        from apps.inventory.models import MovementType, StorageBin

        bin_a = StorageBin.objects.create(warehouse=self.warehouse, code="A", sequence=1)

        def into_a(quantity):
            StockMovement.objects.create(item=self.item, warehouse=self.warehouse, bin=bin_a, uom=self.uom,
                                         movement_type=MovementType.RECEIPT, quantity=Decimal(quantity),
                                         unit_cost=Decimal("4"), occurred_at=timezone.now())

        def ship_from_a(quantity):
            order = self.make_order(quantity=quantity)
            delivery = Delivery.objects.create(sales_order=order, delivery_date=datetime.date(2026, 3, 3))
            DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                        bin=bin_a, quantity_shipped=Decimal(quantity))
            delivery.post()
            return delivery

        into_a("50")
        shipped = ship_from_a("30")
        returned = shipped.create_return(quantities={shipped.lines.get(): Decimal("10")}, reason=ReturnReason.DAMAGED,
                                         credit_invoices=False)
        inspection = ReturnInspection.inspect(returned.lines.get(), "10", "0", by=self.stores)
        self.assertEqual((self.at(self.warehouse), bin_a.on_hand(self.item), self.at(self.bay)),
                         (Decimal("430"), Decimal("30"), Decimal("20")))
        ship_from_a("30")
        self.assertEqual((self.at(self.warehouse), bin_a.on_hand(self.item)), (Decimal("400"), Decimal("0")))
        with self.assertRaisesMessage(ValidationError, "Only 0 of WDG-1 - Widget is in WH1/A now; the 10 found fit "
                                                       "cannot go back into QC - Returns bay."):
            inspection.undo("Counted wrong", by=self.stores)
        into_a("10")
        inspection.undo("Counted wrong", by=self.stores)
        self.assertEqual((self.at(self.warehouse), bin_a.on_hand(self.item), self.at(self.bay)),
                         (Decimal("400"), Decimal("0"), Decimal("30")))


class ReplacedTests(ReturnTestCase):
    def test_taken_back_without_credit_and_sent_again(self):
        returned = self.take_back()
        replacement = returned.draft_replacement()
        line = replacement.lines.get()
        self.assertEqual((replacement.replaces, replacement.posted, line.warehouse, line.quantity_shipped),
                         (returned, False, self.warehouse, Decimal("20.0000")))
        with self.assertRaisesMessage(ValidationError, "is being replaced already"):
            returned.draft_replacement()
        replacement.delete()  # a draft: it may be drafted again
        replacement = returned.draft_replacement()
        replacement.post()
        self.assertEqual(self.order.lines.get().quantity_shipped(), Decimal("100"))
        self.assertEqual(self.at(self.warehouse), Decimal("380"))

    def test_a_replacement_is_not_sent_before_the_goods_came_back(self):
        returned = self.take_back()
        replacement = returned.draft_replacement()
        replacement.delivery_date = datetime.date(2026, 3, 4)
        replacement.save()
        with self.assertRaisesMessage(ValidationError, f"{returned.number} is not sent again on 2026-03-04: it came "
                                                       f"back on {returned.delivery_date}."):
            replacement.post()
        self.assertEqual(self.at(self.warehouse), Decimal("400"))

    def test_what_was_credited_is_not_sent_again(self):
        self.bill(self.order)
        returned = self.take_back(credit_invoices=True)
        self.assertTrue(returned.is_credited())  # read from the note it raised, which names it
        with self.assertRaisesMessage(ValidationError, "was credited; what is credited is not sent again"):
            returned.draft_replacement()


class CreditedReadFromItsNotesTests(ReturnTestCase):
    """
    Review of w2-sal (probe test_Z): taken back by someone who may not post invoices, the return's credit note
    waits as a draft (O292). Deleted (accounts replace the goods instead), nothing credits the return: it is
    replaced. A stored flag read it credited for good (calc_w2-sal/review_fix.py, Z).
    """

    def test_its_draft_note_deleted_the_return_is_not_credited_and_is_replaced(self):
        self.bill(self.order)
        returned = self.take_back(credit_invoices=True, post_notes=False)
        [note] = returned.credit_notes_created
        self.assertFalse(note.posted)
        note.delete()
        returned.refresh_from_db()
        replacement = returned.draft_replacement()
        self.assertEqual(replacement.lines.get().quantity_shipped, Decimal("20.0000"))
        self.assertFalse(returned.is_credited())

    def test_while_its_draft_note_stands_the_return_is_being_credited_and_not_replaced(self):
        self.bill(self.order)
        returned = self.take_back(credit_invoices=True, post_notes=False)
        [note] = returned.credit_notes_created
        self.assertEqual(note.settles_return, returned)
        with self.assertRaisesMessage(ValidationError, "is being credited: its credit note waits as a draft"):
            returned.draft_replacement()

    def test_its_note_posted_the_return_is_credited_and_not_sent_again(self):
        self.bill(self.order)
        returned = self.take_back(credit_invoices=True, post_notes=False)
        [note] = returned.credit_notes_created
        note.post()
        with self.assertRaisesMessage(ValidationError, "was credited; what is credited is not sent again"):
            returned.draft_replacement()


class OverTheApiTests(ReturnTestCase):
    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_stores_take_back_replace_and_inspect(self):
        floor = self.client_for(self.person("Warehouse Staff", "wes"))
        url = f"/api/sales/deliveries/{self.delivery.pk}/customer_return/"
        line = self.delivery.lines.get()
        refused = floor.post(url, {"quantities": {str(line.pk): "20"}, "credit_invoices": False}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Say why the goods came back", str(refused.json()))
        refused = floor.post(url, {"quantities": {str(line.pk): "20"}, "reason": "damaged", "replace": True},
                             format="json")
        self.assertEqual(refused.status_code, 400)
        made = floor.post(url, {"quantities": {str(line.pk): "20"}, "credit_invoices": False, "reason": "damaged",
                                "note": "Torn", "replace": True, "into": self.bay.pk}, format="json")
        self.assertEqual(made.status_code, 200, made.content)
        body = made.json()
        self.assertEqual((body["return_reason_label"], body["return_note"], body["replacement"]["posted"],
                          body["lines"][0]["inspection"]), ("Damaged in transit", "Torn", False, {"waiting": True}))
        return_line = body["lines"][0]["id"]
        self.assertEqual(floor.post("/api/sales/return-inspections/inspect/",
                                    {"return_line": return_line, "accepted": "20", "rejected": "0"},
                                    format="json").status_code, 403)
        stores = self.client_for(self.stores)
        done = stores.post("/api/sales/return-inspections/inspect/",
                           {"return_line": return_line, "accepted": "15", "rejected": "5", "note": "Five torn"},
                           format="json")
        self.assertEqual(done.status_code, 201, done.content)
        self.assertEqual((done.json()["accepted"], done.json()["accepted_to_code"]), ("15.0000", "WH1"))
        seen = floor.get(f"/api/sales/deliveries/{body['id']}/").json()["lines"][0]["inspection"]
        self.assertEqual((seen["accepted"], seen["rejected"], seen["accepted_to"]), ("15.0000", "5.0000", "WH1"))
        undone = stores.post(f"/api/sales/return-inspections/{done.json()['id']}/undo/", {"reason": "Recount"},
                             format="json")
        self.assertEqual((undone.status_code, self.at(self.bay)), (200, Decimal("20")))
        self.assertEqual(floor.get(f"/api/sales/deliveries/{body['id']}/").json()["lines"][0]["inspection"],
                         {"waiting": True})


# Slow: it unwinds every later migration and replays them.
@tag("migration")
class ReturnsMadeBeforeReplacementsMigrate(TransactionTestCase):
    """
    0103: a return posted before replacements existed counts as credited, the old meaning (create_return credited
    by default and wrote nothing on the return), so none is replaced over the new path; a delivery that is not a
    return, and a return still a draft, are left as they were.
    """

    before = [("sales", "0102_returns_wait_for_inspection")]
    after = [("sales", "0103_returns_made_before_replacements_count_as_credited")]

    def test_every_posted_return_standing_counts_as_credited(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        # Only sales is taken back; what it points at is made as it stands now and pointed at by id.
        now = executor.loader.project_state(executor.loader.graph.leaf_nodes()).apps
        party = now.get_model("core", "Party").objects.create(code="C", name="C")
        order = apps.get_model("sales", "SalesOrder").objects.create(customer_id=party.pk,
                                                                     order_date=datetime.date(2026, 3, 1))
        delivery = apps.get_model("sales", "Delivery")
        shipped = delivery.objects.create(sales_order=order, delivery_date=datetime.date(2026, 3, 3), posted=True)
        returned = delivery.objects.create(sales_order=order, delivery_date=datetime.date(2026, 3, 4), posted=True,
                                           reverses=shipped)
        drafted = delivery.objects.create(sales_order=order, delivery_date=datetime.date(2026, 3, 5), reverses=shipped)
        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        delivery = executor.loader.project_state(self.after).apps.get_model("sales", "Delivery")
        self.assertEqual({row.pk: row.credited for row in delivery.objects.all()},
                         {shipped.pk: False, returned.pk: True, drafted.pk: False})
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


class CreditedByHandFromItsInvoiceTests(ReturnTestCase):
    """
    O836: 100 shipped and billed; 20 taken back without credit. AR then credits 20 by hand from the invoice. The
    note named no return, so the return read not credited and could be replaced: the customer kept the credit and
    the goods. A replacement is refused while a hand credit by quantity leaves the line billed for 80 of the 100 it
    would have shipped; the note may name the return it settles, which then reads credited; a claim moves no goods
    and stops nothing. Refusals first.
    """

    def receivables(self):
        from .tests_base import carries_every_customer

        client = APIClient()
        client.force_authenticate(carries_every_customer(self.person("AR Manager", "asha")))
        return client

    def test_a_note_names_only_a_return_that_brought_those_goods_back(self):
        invoice = self.bill(self.order)
        returned = self.take_back()
        line = invoice.lines.get()
        ar = self.receivables()
        url = f"/api/sales/invoices/{invoice.pk}/credit_note/"
        refused = ar.post(url, {"quantities": {str(line.pk): "25"}, "settles_return": returned.pk}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn(f"{returned.number} brought back 20 of", str(refused.json()))
        refused = ar.post(url, {"quantities": {str(line.pk): "20"}, "settles_return": self.delivery.pk},
                          format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn(f"is numbered {self.delivery.pk}", str(refused.json()))
        credited = ar.post(url, {"quantities": {str(line.pk): "20"}, "settles_return": returned.pk}, format="json")
        self.assertEqual(credited.status_code, 200, credited.content)
        returned.refresh_from_db()
        self.assertTrue(returned.is_credited())
        with self.assertRaisesMessage(ValidationError, "was credited; what is credited is not sent again"):
            returned.draft_replacement()
        once_more = ar.post(url, {"quantities": {str(line.pk): "1"}, "settles_return": returned.pk}, format="json")
        self.assertEqual(once_more.status_code, 400, once_more.content)
        self.assertIn("crediting 21 for it is more than came back", str(once_more.json()))

    def test_credited_by_hand_naming_no_return_it_is_not_sent_again_free(self):
        invoice = self.bill(self.order)
        returned = self.take_back()
        note = invoice.create_credit_note(quantities={invoice.lines.get(): Decimal("20")}, memo="Damaged bags")
        self.assertFalse(returned.is_credited())  # the note names no return
        with self.assertRaisesMessage(ValidationError, f"{note.number} credited WDG-1 - Widget by hand, and sent "
                                                       f"again {returned.number}'s goods would be billed for 80 of "
                                                       "100 shipped"):
            returned.draft_replacement()
        self.assertFalse(Delivery.objects.filter(replaces=returned).exists())

    def test_a_claim_by_amount_moves_no_goods_and_the_return_is_replaced(self):
        invoice = self.bill(self.order)
        returned = self.take_back()
        invoice.credit_claim(Decimal("10.00"), "torn")
        replacement = returned.draft_replacement()
        self.assertEqual(replacement.lines.get().quantity_shipped, Decimal("20.0000"))
