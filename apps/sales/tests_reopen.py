"""
O722: cancelling an order opens again what it closed.

Dana's opportunity OP for Shree Cement is worth 250,000.00; she quotes it, the customer accepts the quotation
into an order, and she wins the opportunity with it: the campaign reads 250,000.00 won and nothing open. The
customer then calls the order off before anything ships. Cancelled, the quotation is sent again (draft, had it
never gone out; expired, had its day gone, which says revise it), the opportunity is quoted again with nothing
won, and the campaign reads 250,000.00 open, 0.00 won (calc_w2-sal/o722.py). A lost opportunity is opened again
with a reason; a win stands while its order does.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from .crm import Opportunity
from .models import OrderStatus, Quotation, QuotationLine, QuotationStatus, SalesOrder
from .tests_crm import CrmTestCase


class CancellingAnOrderOpensWhatItClosedTests(CrmTestCase):
    def won_through_a_quotation(self, sent=True, valid_days=30):
        lead = self.lead()
        self.dana.post(f"/api/sales/leads/{lead['id']}/convert/", {"code": "C-SHREE"}, format="json")
        opportunity = Opportunity.objects.get(lead_id=lead["id"])
        url = f"/api/sales/opportunities/{opportunity.pk}/"
        self.assertEqual(self.dana.patch(url, {"value": "250000"}, format="json").status_code, 200)
        quoted = self.dana.post(url + "quote/", {"quotation_date": str(self.today),
                                                 "valid_until": str(self.today + datetime.timedelta(days=valid_days))},
                                format="json")
        quotation = Quotation.objects.get(pk=quoted.json()["quotation"])
        QuotationLine.objects.create(quotation=quotation, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                     unit_price=Decimal("100"), revenue_account=self.revenue)
        if sent:
            quotation.mark_sent()
        order = quotation.accept(order_date=self.today)
        won = self.dana.post(url + "win/", {"sales_order": order.pk}, format="json")
        self.assertEqual(won.status_code, 200, won.content)
        return opportunity, quotation, order

    def results(self):
        found = self.manager.get(f"/api/sales/campaigns/{self.expo.pk}/results/").json()
        return found["won"], found["won_value"], found["open_value"]

    def test_the_quotation_is_sent_again_and_the_opportunity_quoted_again(self):
        opportunity, quotation, order = self.won_through_a_quotation()
        self.assertEqual(self.results(), (1, "250000.00", "0.00"))
        cancelled = self.dana.post(f"/api/sales/sales-orders/{order.pk}/cancel/", {}, format="json")
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        self.assertEqual(cancelled.json()["reopened"], [f"{quotation.number} is open again, sent.",
                                                         f"{opportunity.number} is open again, quoted."])
        quotation.refresh_from_db()
        opportunity.refresh_from_db()
        self.assertEqual((quotation.status, quotation.sales_order), (QuotationStatus.SENT, None))
        self.assertEqual((opportunity.stage, opportunity.sales_order, opportunity.closed_on, opportunity.reopened_on,
                          opportunity.reopened_reason),
                         ("quoted", None, None, self.today, f"{order.number} cancelled"))
        self.assertEqual(self.results(), (0, "0.00", "250000.00"))
        pipeline = self.dana.get("/api/sales/opportunities/pipeline/").json()
        [quoted] = [row for row in pipeline if row["stage"] == "quoted"]
        self.assertEqual((quoted["count"], quoted["value"], quoted["weighted"]), (1, "250000.00", "150000.00"))
        # Accepted again, it becomes a second order, which the opportunity can win.
        second = quotation.accept(order_date=self.today)
        self.assertNotEqual(second.pk, order.pk)
        won = self.dana.post(f"/api/sales/opportunities/{opportunity.pk}/win/", {"sales_order": second.pk},
                             format="json")
        self.assertEqual((won.status_code, won.json()["stage"]), (200, "won"))
        self.assertEqual(self.results(), (1, "250000.00", "0.00"))

    def test_a_quotation_never_sent_goes_back_to_draft(self):
        _opportunity, quotation, order = self.won_through_a_quotation(sent=False)
        order.cancel()
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, QuotationStatus.DRAFT)
        self.assertEqual(order.reopened[0], f"{quotation.number} is open again, draft.")

    def test_a_quotation_whose_day_has_gone_is_marked_expired_and_says_revise_it(self):
        opportunity, quotation, order = self.won_through_a_quotation()
        # Accepted while it stood; offered forty days ago for thirty, its day has gone by the cancel.
        Quotation.objects.filter(pk=quotation.pk).update(quotation_date=self.today - datetime.timedelta(days=40),
                                                         valid_until=self.today - datetime.timedelta(days=10))
        order.cancel()
        quotation.refresh_from_db()
        self.assertEqual((quotation.status, quotation.sales_order), (QuotationStatus.EXPIRED, None))
        lapsed = (self.today - datetime.timedelta(days=10)).strftime("%d %b %Y")
        self.assertEqual(order.reopened, [f"{quotation.number} lapsed on {lapsed} and is not open again: revise it "
                                          "to offer it again.", f"{opportunity.number} is open again, quoted."])
        revision = quotation.create_revision()
        self.assertEqual((revision.status, revision.valid_until),
                         (QuotationStatus.DRAFT, self.today + datetime.timedelta(days=30)))

    def test_an_order_that_shipped_is_not_cancelled_and_opens_nothing(self):
        opportunity, quotation, order = self.won_through_a_quotation()
        self.ship(order, "4")
        refused = self.dana.post(f"/api/sales/sales-orders/{order.pk}/cancel/", {}, format="json")
        self.assertEqual(refused.status_code, 400)
        quotation.refresh_from_db()
        opportunity.refresh_from_db()
        self.assertEqual((quotation.status, opportunity.stage), (QuotationStatus.ACCEPTED, "won"))

    def test_an_order_from_neither_opens_nothing(self):
        order = self.make_order("10", "100")
        order.cancel()
        self.assertEqual(order.reopened, [])

    def test_a_cancelled_order_wins_nothing(self):
        order = self.make_order("10", "100")
        order.cancel()
        opportunity = Opportunity.objects.create(customer=self.customer, title="Sacks", value=Decimal("100000"))
        refused = self.manager.post(f"/api/sales/opportunities/{opportunity.pk}/win/", {"sales_order": order.pk},
                                    format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn(f"{order.number} is cancelled; it wins nothing.", refused.content.decode())

    def test_a_win_into_an_order_cancelled_before_the_rule_is_not_won_value(self):
        """A win made before O722 into an order since cancelled: in the database only, never counted won."""
        order = self.make_order("10", "100")
        opportunity = Opportunity.objects.create(customer=self.customer, title="Sacks", value=Decimal("100000"),
                                                 campaign=self.expo)
        opportunity.win(order)
        self.assertEqual(self.results(), (1, "100000.00", "0.00"))
        SalesOrder.objects.filter(pk=order.pk).update(status=OrderStatus.CANCELLED)
        self.assertEqual(self.results(), (0, "0.00", "0.00"))
        [won] = [row for row in self.manager.get("/api/sales/opportunities/pipeline/").json() if row["stage"] == "won"]
        self.assertEqual((won["count"], won["value"]), (0, "0.00"))
        # And it can be opened again: its order no longer stands.
        opened = self.manager.post(f"/api/sales/opportunities/{opportunity.pk}/reopen/", {"reason": "Order lapsed"},
                                   format="json")
        self.assertEqual((opened.status_code, opened.json()["stage"]), (200, "qualified"))


class ReopeningAnOpportunityTests(CrmTestCase):
    def test_lost_and_open_again_saying_why(self):
        opportunity = Opportunity.objects.create(customer=self.customer, title="Liners", value=Decimal("80000"),
                                                 owner=self.dana_party)
        url = f"/api/sales/opportunities/{opportunity.pk}/"
        self.assertEqual(self.dana.post(url + "reopen/", {"reason": "Came back"}, format="json").status_code, 400)
        self.dana.post(url + "lose/", {"reason": "Price"}, format="json")
        refused = self.dana.post(url + "reopen/", {"reason": "  "}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Say why it is open again.", refused.content.decode())
        opened = self.dana.post(url + "reopen/", {"reason": "They came back after the tender"}, format="json")
        self.assertEqual(opened.status_code, 200, opened.content)
        body = opened.json()
        self.assertEqual((body["stage"], body["lost_reason"], body["closed_on"], body["reopened_on"],
                          body["reopened_reason"], body["weighted_value"]),
                         ("qualified", "", None, str(self.today), "They came back after the tender", "24000.00"))
        # Its history stays: lost again, not deleted.
        self.assertEqual(self.dana.delete(url).status_code, 400)
        self.assertEqual(self.dana.post(url + "lose/", {"reason": "Price again"}, format="json").status_code, 200)

    def test_a_win_stands_while_its_order_does(self):
        order = self.make_order("10", "100")
        opportunity = Opportunity.objects.create(customer=self.customer, title="Sacks", value=Decimal("100000"),
                                                 owner=self.dana_party)
        opportunity.win(order)
        with self.assertRaisesMessage(ValidationError, f"was won with {order.number}, which stands"):
            opportunity.reopen("Changed their mind")
        opportunity.refresh_from_db()
        self.assertEqual((opportunity.stage, opportunity.sales_order), ("won", order))

    def test_a_win_with_no_order_opens_again(self):
        opportunity = Opportunity.objects.create(customer=self.customer, title="Sacks", value=Decimal("100000"))
        opportunity.win()
        opportunity.reopen("The order never came")
        self.assertEqual(opportunity.stage, "qualified")

    def test_only_the_reps_own_and_only_whoever_may_change_one(self):
        opportunity = Opportunity.objects.create(customer=self.customer, title="Sacks", owner=self.dana_party)
        opportunity.lose("Price")
        url = f"/api/sales/opportunities/{opportunity.pk}/reopen/"
        self.assertEqual(self.ravi.post(url, {"reason": "Mine now"}, format="json").status_code, 404)
        stores = self.as_("Warehouse Staff")
        self.assertIn(stores.post(url, {"reason": "x"}, format="json").status_code, (403, 404))
        self.assertEqual(Opportunity.objects.get(pk=opportunity.pk).stage, "lost")
