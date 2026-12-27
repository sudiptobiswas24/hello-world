"""
The WIP and sales-order job view, from calc_w2-mfg/wip_jobs.py. Deccan Cement's confirmed order: line 1, 4,000 kg
of tape promised 20 Sep 2026, on WO-A (2,500 kg: 1,800 off Extrude, 1,200 off Wind, finishing 22 Sep, late) and
WO-B (1,500 kg, not started, the run's own end 18 Sep); WO-C cancelled covers nothing. Line 2, 1,000 kg, is on no
run. A draft order, a cancelled one and one shipped in full are left out.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.sales.models import SalesOrder, SalesOrderLine

from .job_view import job_rows, open_jobs
from .routing import RoutingOperation
from .tests_conversion import ConversionTestCase

PROMISED, LATER = datetime.date(2026, 9, 20), datetime.date(2026, 9, 25)
# Read before either promised day, so only a finish expected after one is late; the day after each, below.
BEFORE = datetime.date(2026, 9, 15)


class JobViewTestCase(ConversionTestCase):
    def setUp(self):
        super().setUp()
        RoutingOperation.objects.create(routing=self.plan, sequence=20, name="Wind", work_centre=self.loom,
                                        setup_minutes=Decimal("0"), units_per_hour=Decimal("400"), rate_uom=self.kg)
        self.customer = Party.objects.create(code="CEM", name="Deccan Cement")
        PartyRoleAssignment.objects.create(party=self.customer, role=PartyRole.CUSTOMER)
        self.sale = self.sale_of("SO-0001", "confirmed")
        self.first = self.line(self.sale, "4000", PROMISED)
        self.second = self.line(self.sale, "1000", LATER)

    def sale_of(self, number, status):
        sale = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 9, 1),
                                         currency=self.usd)
        SalesOrder.objects.filter(pk=sale.pk).update(number=number, status=status)
        sale.refresh_from_db()
        return sale

    def line(self, sale, quantity, due):
        return SalesOrderLine.objects.create(order=sale, item=self.tape, uom=self.kg, quantity=Decimal(quantity),
                                             unit_price=Decimal("120"), delivery_date=due)

    def run_for(self, line, quantity):
        order = self.order(quantity)
        order.sales_order_line = line
        order.save()
        order.release(datetime.date(2026, 6, 1))
        return order

    def counted(self, order, sequence, completed):
        # Extrude does 180 kg an hour and Wind 400: 700 minutes is time enough for 1,800 kg, 300 for 1,200.
        minutes = "700" if sequence == 10 else "300"
        self.book(order, minutes, completed, operation=order.operations.get(sequence=sequence)).post()


class WhatIsBeingMadeForEachOpenOrderTests(JobViewTestCase):
    def test_each_line_its_runs_the_stage_each_reached_and_when_it_finishes(self):
        a = self.run_for(self.first, "2500")
        self.counted(a, 10, "1800")
        self.counted(a, 20, "1200")
        wind = a.operations.get(sequence=20)
        wind.planned_finish = timezone.make_aware(datetime.datetime(2026, 9, 22, 15, 0))
        wind.save(update_fields=["planned_finish"])
        b = self.run_for(self.first, "1500")
        b.scheduled_end = datetime.date(2026, 9, 18)
        b.save(update_fields=["scheduled_end"])
        c = self.run_for(self.first, "500")
        c.cancel()

        (order,) = open_jobs(on=BEFORE)
        self.assertEqual((order["number"], order["customer"], order["late"]), ("SO-0001", "Deccan Cement", True))
        first, second = order["lines"]
        self.assertEqual((first["ordered"], first["on_runs"], first["uncovered"], first["promised"]),
                         (Decimal("4000.0000"), Decimal("4000.0000"), Decimal("0.0000"), PROMISED))
        self.assertEqual([run["run"] for run in first["runs"]], [a.number, b.number])
        on_a, on_b = first["runs"]
        self.assertEqual([(stage["sequence"], stage["name"], stage["completed"]) for stage in on_a["stages"]],
                         [(10, "Extrude", Decimal("1800.0000")), (20, "Wind", Decimal("1200.0000"))])
        self.assertEqual((on_a["stage"], on_a["expected"], on_a["expected_from"], on_a["late"]),
                         ("20 Wind", datetime.date(2026, 9, 22), "schedule", True))
        self.assertEqual((on_b["stage"], on_b["expected"], on_b["expected_from"], on_b["late"]),
                         ("Not started", datetime.date(2026, 9, 18), "run", False))
        self.assertEqual((second["uncovered"], second["runs"]), (Decimal("1000.0000"), []))

        rows = job_rows(on=BEFORE)
        self.assertEqual([(row["run"], row["stage"], row["at_each_stage"], row["late"]) for row in rows], [
            (a.number, "20 Wind", "10 Extrude 1800 · 20 Wind 1200", True),
            (b.number, "Not started", "10 Extrude 0 · 20 Wind 0", False),
            ("", "Nothing on a run", "", False),
        ])
        self.assertEqual([(step["sequence"], step["name"], step["completed"]) for step in rows[0]["steps"]],
                         [(10, "Extrude", Decimal("1800")), (20, "Wind", Decimal("1200"))])
        self.assertEqual(rows[2]["steps"], [])

    def test_a_draft_a_cancelled_and_a_shipped_order_are_left_out(self):
        for number, status in (("SO-0002", "draft"), ("SO-0003", "cancelled")):
            sale = self.sale_of(number, "draft")
            self.run_for(self.line(sale, "800", PROMISED), "800")
            SalesOrder.objects.filter(pk=sale.pk).update(status=status)
        SalesOrderLine.objects.filter(pk__in=[self.first.pk, self.second.pk]).update(closed_short_at=timezone.now())
        self.assertEqual(open_jobs(), [])

    def test_a_closed_run_shows_closed_and_is_never_late(self):
        a = self.run_for(self.first, "4000")
        a.scheduled_end = datetime.date(2026, 9, 30)
        a.save(update_fields=["scheduled_end"])
        a.close(datetime.date(2026, 6, 1))
        # Expected after the promise, and read after the promised day too: it made what it made.
        for on in (BEFORE, LATER):
            (run,) = open_jobs(on=on)[0]["lines"][0]["runs"]
            self.assertEqual((run["stage"], run["late"]), ("Closed", False))

    def test_a_promised_day_gone_is_late_with_no_schedule_and_with_nothing_on_a_run(self):
        # The demo plant's SO-2026-00011, promised 15 Nov and read on 27 Dec with nothing on a run, read on time:
        # late was only a finish expected after the promise, and a line with no run or no schedule has none.
        a = self.run_for(self.first, "2500")  # its run's own end blank, its steps not placed: no finish expected
        b = self.run_for(self.first, "1500")
        b.scheduled_end = datetime.date(2026, 9, 18)  # expected before the promise
        b.save(update_fields=["scheduled_end"])
        rows = {row["run"]: row["late"] for row in job_rows(on=BEFORE)}
        self.assertEqual(rows, {a.number: False, b.number: False, "": False})
        # 21 Sep: line 1's day (20 Sep) has gone with it still owed; line 2's (25 Sep) has not.
        (order,) = open_jobs(on=datetime.date(2026, 9, 21))
        first, second = order["lines"]
        self.assertEqual((order["late"], first["late"], [run["late"] for run in first["runs"]], second["late"]),
                         (True, True, [True, True], False))
        self.assertEqual({row["run"]: row["late"] for row in job_rows(on=datetime.date(2026, 9, 21))},
                         {a.number: True, b.number: True, "": False})
        # 26 Sep: line 2's day has gone too, with nothing making it.
        self.assertEqual({row["run"]: row["late"] for row in job_rows(on=datetime.date(2026, 9, 26))},
                         {a.number: True, b.number: True, "": True})
        # On the promised day itself, nothing is late yet: it may still go out today.
        self.assertEqual(open_jobs(on=PROMISED)[0]["late"], False)


class OverTheApiTests(JobViewTestCase):
    URL = "/api/manufacturing/work-orders/open-jobs/"

    def as_(self, role):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_planner_reads_it_a_sales_rep_does_not(self):
        a = self.run_for(self.first, "2500")
        self.counted(a, 10, "1800")
        rows = self.as_("Production Planner").get(self.URL).json()
        self.assertEqual([(row["order"], row["run"], row["stage"], row["made"]) for row in rows], [
            ("SO-0001", a.number, "10 Extrude", "0.0000"), ("SO-0001", "", "Nothing on a run", None)])
        self.assertEqual(rows[0]["line_ordered"], "4000.0000")
        other = Party.objects.create(code="OTH", name="Other")
        self.assertEqual(self.as_("Production Supervisor").get(self.URL, {"customer": other.pk}).json(), [])
        self.assertEqual(self.as_("Sales Rep").get(self.URL).status_code, 403)


class WhatTheFloorCountedTests(JobViewTestCase):
    """
    Review of the job view: the stage reached and the quantity at each step read only the counts typed on time
    bookings. The floor counts a step on its own screen (an OperationReport, the "Step counts" screen and the
    stations), and the last step's output is what the run books (rolls weighed, a production entry), so a run in
    production read "Not started", 0 at every step, beside a "made" column showing its output.
    """

    def test_a_step_count_and_the_runs_output_are_what_came_off_its_steps(self):
        from .scrap import report

        a = self.run_for(self.first, "2500")
        report(a.operations.get(sequence=10), Decimal("1800"), datetime.date(2026, 6, 2))
        progress = open_jobs()[0]["lines"][0]["runs"][0]
        self.assertEqual((progress["stage"], [stage["completed"] for stage in progress["stages"]]),
                         ("10 Extrude", [Decimal("1800.0000"), Decimal("0.0000")]))
        self.full_issue(a).post()
        self.produce(a, "1200").post()
        progress = open_jobs()[0]["lines"][0]["runs"][0]
        self.assertEqual((progress["made"], progress["stage"], [stage["completed"] for stage in progress["stages"]]),
                         (Decimal("1200.0000"), "20 Wind", [Decimal("1800.0000"), Decimal("1200.0000")]))
        self.assertEqual(job_rows()[0]["at_each_stage"], "10 Extrude 1800 · 20 Wind 1200")

    def test_a_step_counted_twice_over_is_not_added_up(self):
        # The shift counted 1,800 on its time booking and the floor counted 1,500 on the step: two claims about one
        # flow. Added, they would read 3,300 off a 2,500 run. The step's own count is the one the flow is held to
        # (scrap.py), so it is the one that came off (O820); the larger read 1,800, which the step never passed on.
        from .scrap import report

        a = self.run_for(self.first, "2500")
        self.counted(a, 10, "1800")
        report(a.operations.get(sequence=10), Decimal("1500"), datetime.date(2026, 6, 2))
        progress = open_jobs()[0]["lines"][0]["runs"][0]
        self.assertEqual((progress["stage"], progress["stages"][0]["completed"]), ("10 Extrude", Decimal("1500")))
        self.book(a, "40", "100", operation=a.operations.get(sequence=10)).post()
        report(a.operations.get(sequence=10), Decimal("600"), datetime.date(2026, 6, 3))
        self.assertEqual(open_jobs()[0]["lines"][0]["runs"][0]["stages"][0]["completed"], Decimal("2100"))

    def test_the_steps_own_count_is_what_came_off_and_bookings_only_where_it_keeps_none(self):
        # O820: 600 on the time bookings and 400 on the step screen read 600 (the larger), which neither said. The
        # step's count is 400; a step nobody counted reads its bookings' 700. Worked in calc_w3-fix/scenarios.py.
        from .scrap import report

        a = self.run_for(self.first, "2500")
        self.counted(a, 10, "600")
        report(a.operations.get(sequence=10), Decimal("400"), datetime.date(2026, 6, 2))
        self.assertEqual(open_jobs()[0]["lines"][0]["runs"][0]["stages"][0]["completed"], Decimal("400"))
        b = self.run_for(self.first, "2500")
        self.counted(b, 10, "700")
        runs = {run["id"]: run for run in open_jobs()[0]["lines"][0]["runs"]}
        self.assertEqual(runs[b.pk]["stages"][0]["completed"], Decimal("700.0000"))


class APrintedBagIsReleasedOnlyToApprovedArtworkTests(JobViewTestCase):
    """
    O821: WorkOrder.release never asked sales' artwork gate, whose docstring called it the gate for whatever
    releases a production order for a printed bag. Deccan Cement approved v1 of their bag's artwork on 21 May; v2,
    a new BIS licence number, was sent on 28 May and has no answer. A run for their order is refused until v2 is
    approved, and so is a stock run of the bag; a bag with no artwork on record is not printed, and passes.
    """

    def setUp(self):
        super().setUp()
        from apps.sales.artwork import Artwork, ArtworkVersion

        self.artwork = Artwork.objects.create(customer=self.customer, item=self.tape, title="Deccan Cement 50 kg")
        first = ArtworkVersion.objects.create(artwork=self.artwork, changes="As agreed at the plant visit")
        first.send(on_date=datetime.date(2026, 5, 20))
        first.decide(True, "R. Kulkarni", on_date=datetime.date(2026, 5, 21))
        self.second = ArtworkVersion.objects.create(artwork=self.artwork, changes="New BIS licence number")
        self.second.send(on_date=datetime.date(2026, 5, 28))

    def test_v2_sent_and_not_approved_refuses_the_release(self):
        from django.core.exceptions import ValidationError

        with self.assertRaisesMessage(ValidationError, "Deccan Cement 50 kg (") as refused:
            self.run_for(self.first, "2500")
        self.assertIn("v2 is sent to the customer, not approved by the customer. A printed bag is made only to "
                      "approved artwork.", str(refused.exception))
        self.assertEqual(list(self.first.work_orders.values_list("status", flat=True)), ["draft"])

    def test_a_stock_run_of_the_bag_is_refused_too(self):
        from django.core.exceptions import ValidationError

        stock = self.order("500")
        with self.assertRaisesMessage(ValidationError, "v2 is sent to the customer"):
            stock.release(datetime.date(2026, 6, 1))

    def test_approved_it_releases(self):
        self.second.decide(True, "R. Kulkarni", on_date=datetime.date(2026, 5, 30))
        run = self.run_for(self.first, "2500")
        self.assertEqual(run.status, "released")
        # The customer took the answer back: the gate closes again for the next run, and the one released stands.
        self.second.withdraw_decision("Wrong licence number on the back panel")
        from django.core.exceptions import ValidationError

        with self.assertRaisesMessage(ValidationError, "v2 is sent to the customer"):
            self.run_for(self.first, "1500")
        run.refresh_from_db()
        self.assertEqual(run.status, "released")

    def test_a_bag_with_no_artwork_on_record_is_not_printed_and_passes(self):
        self.artwork.is_active = False
        self.artwork.save()
        # Retired with nothing in its place, the customer's bag is refused (sales' own rule); a stock run of it,
        # naming no customer, asks only what stands: nothing.
        from django.core.exceptions import ValidationError

        with self.assertRaisesMessage(ValidationError, "was retired, and no artwork stands for CEM - Deccan Cement's bag"):
            self.run_for(self.first, "2500")
        stock = self.order("500")
        stock.release(datetime.date(2026, 6, 1))
        self.assertEqual(stock.status, "released")
