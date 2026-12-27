"""
L25: machine counters turned into output on the running run (calc_w2-mfg/l25_counters.py).

Loom L-17 weaves F-60 (tests_station's fixture): 10 picks an inch, and the mesh's own 87.4891 GSM, not the 87
quoted, so 104.9869 g a metre as kept. 50,000 picks are 127 m and 13.333336 kg; after the counter is replaced and
reset to nought, 30,000 more are 76.2 m and 8.000002 kg, so the run's counters say 21.333 kg. An extruder counting
5,000.0 then 5,320.5 kg made 320.5 kg, and 79.5 more by 5,400. The 13.333 kg counted against nothing weighed is 13.333
over; against a 104.4 kg roll booked, 91.067 under.
"""

from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TransactionTestCase, tag
from rest_framework.test import APIClient

from .counters import CounterReading, counted_for, last_readings, post_reading, reset
from .machines import Machine
from .tests_station import StationTestCase


class CounterTestCase(StationTestCase):
    def read(self, value, machine="L-17", kind="picks", key=None):
        return post_reading(machine, kind, value, key=key)


class ACounterReadingIsRefusedTests(CounterTestCase):
    def test_a_total_lower_than_the_last(self):
        self.read("1000000")
        self.read("1050000")
        with self.assertRaisesMessage(ValidationError, "L-17's loom picks went backwards, from 1,050,000 to "
                                                       "1,049,000. If the counter was reset or replaced"):
            self.read("1049000")
        self.assertEqual(CounterReading.objects.count(), 2)

    def test_what_is_not_a_reading(self):
        for machine, kind, value, words in (
                ("", "picks", "1", "Say which machine this is."), ("L-99", "picks", "1", "No machine L-99."),
                ("L-17", "rpm", "1", "A counter is one of picks, kg."), ("L-17", "picks", "x", "reads a number"),
                ("L-17", "picks", "-1", "nought or more"), ("L-17", "picks", "1.0001", "three places")):
            with self.assertRaisesMessage(ValidationError, words):
                post_reading(machine, kind, value)
        Machine.objects.filter(code="L-20").update(is_active=False)
        with self.assertRaisesMessage(ValidationError, "L-20 is not in use."):
            post_reading("L-20", "picks", "1")

    def test_a_reading_is_never_edited_or_deleted_and_the_later_is_voided_first(self):
        first = self.read("1000000")
        second = self.read("1050000")
        first.value = Decimal("1")
        with self.assertRaisesMessage(ValidationError, "voided, never edited"):
            first.save()
        with self.assertRaisesMessage(ValidationError, "not deleted"):
            first.delete()
        with self.assertRaisesMessage(ValidationError, "came after it and counts from it: void that first."):
            first.void("spike")
        with self.assertRaisesMessage(ValidationError, "Say why"):
            second.void("")

    def test_a_reset_needs_a_reason_and_a_new_figure(self):
        self.read("1050000")
        with self.assertRaisesMessage(ValidationError, "Say why the counter starts again"):
            reset(self.l17, "picks", "0", "")
        with self.assertRaisesMessage(ValidationError, "already stands at 1,050,000"):
            reset(self.l17, "picks", "1050000", "replaced")


class ACounterBecomesOutputTests(CounterTestCase):
    def test_picks_are_metres_and_kilogrammes_of_the_run_on_the_loom(self):
        first = self.read("1000000")
        self.assertEqual((first.moved, first.work_order, first.kg), (Decimal("0"), None, None))
        self.assertIn("first reading", first.no_run)
        second = self.read("1050000")
        self.assertEqual((second.moved, second.work_order, second.picks_per_inch, second.grams_per_metre),
                         (Decimal("50000"), self.run, Decimal("10"), Decimal("104.9869")))
        self.assertEqual((second.metres, second.kg), (Decimal("127.000000"), Decimal("13.333336")))

        replaced = reset(self.l17, "picks", "0", "Counter replaced after the sensor failed")
        self.assertEqual((replaced.is_reset, replaced.moved, replaced.kg), (True, Decimal("0"), None))
        third = self.read("30000")
        self.assertEqual((third.moved, third.metres, third.kg), (Decimal("30000"), Decimal("76.200000"),
                                                                 Decimal("8.000002")))
        self.assertEqual(counted_for(self.run)["kg"], Decimal("21.333"))
        self.assertEqual(counted_for(self.run)["metres"], Decimal("203.200"))

        third.void("Sensor chatter while the loom stood")
        self.assertEqual(counted_for(self.run)["kg"], Decimal("13.333"))
        replaced.void("Entered on the wrong loom")
        # The reset gone, the next reading counts from 1,050,000 again.
        self.assertEqual(self.read("1060000").moved, Decimal("10000"))

    def test_what_the_counters_say_against_what_was_weighed_off_the_run(self):
        self.read("1000000")
        self.read("1050000")
        counted = counted_for(self.run)
        self.assertEqual((counted["kg"], counted["booked_kg"], counted["difference_kg"]),
                         (Decimal("13.333"), Decimal("0.000"), Decimal("13.333")))
        self.weigh()  # 106.8 kg gross on a 2.4 kg core: 104.4 kg booked off L-17
        counted = counted_for(self.run)
        self.assertEqual((counted["booked_uom"], counted["booked_kg"], counted["difference_kg"]),
                         ("kg", Decimal("104.400"), Decimal("-91.067")))

    def test_an_extruder_counts_kilogrammes_and_an_idle_machine_keeps_its_reading(self):
        extruder = Machine.objects.create(work_centre=self.centre, code="EXT-1")
        self.read("5000.0", machine="EXT-1", kind="kg")
        later = self.read("5320.5", machine="EXT-1", kind="kg")
        # The run is weaving's, and EXT-1 sits in the same section here, so it is that run's.
        self.assertEqual((later.moved, later.kg), (Decimal("320.5"), Decimal("320.500000")))
        self.run.close()
        idle = self.read("5400", machine="EXT-1", kind="kg")
        self.assertEqual((idle.work_order, idle.kg), (None, Decimal("79.500000")))
        self.assertIn("No released run is on EXT-1.", idle.no_run)
        self.assertEqual(extruder.counter_readings.count(), 3)

    def test_the_same_key_is_the_same_reading_and_the_last_of_each_counter(self):
        self.read("1000000", key="L-17:1")
        again = self.read("1000000", key="L-17:1")
        self.assertTrue(again.kept_again)
        self.assertEqual(CounterReading.objects.count(), 1)
        self.read("1000500")
        self.read("700", machine="L-20")
        self.assertEqual([(row.machine.code, row.value) for row in last_readings()],
                         [("L-17", Decimal("1000500.000")), ("L-20", Decimal("700.000"))])


class CountersOverTheApiTests(CounterTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_bridge_posts_the_supervisor_resets_and_voids_and_nobody_else_posts(self):
        bridge, supervisor, engineer = (self.as_(role) for role in
                                        ("Counter bridge", "Production Supervisor", "Process Engineer"))
        url = "/api/manufacturing/counter-readings/"
        self.assertEqual(supervisor.post(url, {"machine": "L-17", "kind": "picks", "value": "1"},
                                         format="json").status_code, 403)
        self.assertEqual(bridge.post(url, {"machine": "L-17", "kind": "picks", "value": "1000000", "key": "k1"},
                                     format="json").status_code, 201)
        self.assertEqual(bridge.post(url, {"machine": "L-17", "kind": "picks", "value": "1000000", "key": "k1"},
                                     format="json").status_code, 200)
        made = bridge.post(url, {"machine": "L-17", "kind": "picks", "value": "1050000"}, format="json")
        self.assertEqual(made.status_code, 201)
        self.assertEqual((made.json()["kg"], made.json()["work_order_number"]), ("13.333336", self.run.number))
        back = bridge.post(url, {"machine": "L-17", "kind": "picks", "value": "1049000"}, format="json")
        self.assertEqual(back.status_code, 400)
        self.assertIn("went backwards", str(back.json()))
        self.assertEqual(bridge.post(url, {"machine": "L-17", "kind": "picks", "value": "1", "extra": 1},
                                     format="json").status_code, 400)
        self.assertEqual(bridge.get(url).status_code, 403)

        self.assertEqual(engineer.post(f"{url}reset/", {"machine": self.l17.pk, "kind": "picks", "value": "0",
                                                        "reason": "x"}, format="json").status_code, 403)
        done = supervisor.post(f"{url}reset/", {"machine": self.l17.pk, "kind": "picks", "value": "0",
                                                "reason": "Counter replaced"}, format="json")
        self.assertEqual(done.status_code, 201, done.content)
        self.assertEqual(bridge.post(url, {"machine": "L-17", "kind": "picks", "value": "30000"},
                                     format="json").status_code, 201)
        last = CounterReading.objects.order_by("-id").first()
        self.assertEqual(supervisor.post(f"{url}{last.pk}/void/", {"reason": "Sensor chatter"},
                                         format="json").status_code, 200)
        counted = engineer.get(f"{url}counted/?work_order={self.run.pk}").json()
        # The first only started the count.
        self.assertEqual((counted["kg"], counted["readings"], counted["difference_kg"]), ("13.333", 1, "13.333"))
        latest = engineer.get(f"{url}latest/").json()
        self.assertEqual([(row["machine_code"], row["value"], row["is_reset"]) for row in latest],
                         [("L-17", "0.000", True)])


def _at(hour, minute):
    import datetime

    from django.utils import timezone

    return timezone.make_aware(datetime.datetime(2026, 6, 1, hour, minute))


class ACounterReadsOneRunAtATimeTests(CounterTestCase):
    """
    O813: a reading's whole movement since the one before went to the run on the loom when it arrived. Changed over
    from WO-A to WO-B between two readings, WO-B was given every pick WO-A wove; a bridge that held its readings
    through an outage gave hours of WO-A's picks to whatever was on the loom when it got through. Worked in
    calc_w3-fix/scenarios.py: 50,000 picks on A (13.333336 kg); 30,000 across the changeover are nobody's; 20,000 on
    B are 5.333335 kg. B used to read 13.333.
    """

    def changed_over(self, released_at=None):
        from .orders import WorkOrder

        b = self.released_run()
        b.operations.update(machine=self.l17)
        if released_at is not None:
            WorkOrder.objects.filter(pk=b.pk).update(released_at=released_at)
            b.refresh_from_db()
        return b

    def test_a_changeover_between_two_readings_is_neither_runs(self):
        self.read("1000000")
        self.assertEqual(self.read("1050000").work_order, self.run)
        b = self.changed_over()
        across = self.read("1080000")
        self.assertEqual((across.moved, across.work_order, across.kg, across.running), (Decimal("30000"), None, None, b))
        self.assertIn(f"L-17 was on {self.run.number} when the counter showed the reading before", across.no_run)
        self.assertIn(f"and on {b.number} at this one: what it moved in between is not one run's.", across.no_run)
        after = self.read("1100000")
        self.assertEqual((after.moved, after.work_order, after.metres, after.kg),
                         (Decimal("20000"), b, Decimal("50.800000"), Decimal("5.333335")))
        self.assertEqual((counted_for(self.run)["kg"], counted_for(b)["kg"]), (Decimal("13.333"), Decimal("5.333")))

    def test_readings_held_through_an_outage_are_read_for_when_the_counter_showed_them(self):
        from .orders import WorkOrder

        WorkOrder.objects.filter(pk=self.run.pk).update(released_at=_at(6, 0))
        first = post_reading("L-17", "picks", "1000000", taken_at=_at(9, 0).isoformat())
        self.assertEqual((first.running, first.taken_at), (self.run, _at(9, 0)))
        b = self.changed_over(released_at=_at(10, 30))
        held = [post_reading("L-17", "picks", value, taken_at=_at(*moment).isoformat()) for value, moment in (
            ("1020000", (10, 5)), ("1040000", (10, 20)), ("1070000", (10, 45)), ("1100000", (11, 0)))]
        self.assertEqual([(row.moved, row.work_order, row.running) for row in held],
                         [(Decimal("20000"), None, None), (Decimal("20000"), None, None),
                          (Decimal("30000"), None, b), (Decimal("30000"), b, b)])
        self.assertIn(f"{b.number} was released at 10:30 on 01 Jun 2026, after the counter showed this (10:05 on 01 "
                      "Jun 2026): which run L-17 was on then is not known.", held[0].no_run)
        self.assertIn("L-17 was on no run known when the counter showed the reading before (10:20 on 01 Jun 2026)",
                      held[2].no_run)
        # Read for when it arrived, all 100,000 picks were B's: 26.667 kg.
        self.assertEqual((held[3].kg, counted_for(b)["kg"], counted_for(self.run)["kg"]),
                         (Decimal("8.000002"), Decimal("8.000"), Decimal("0.000")))

    def test_a_moment_to_come_or_one_before_the_reading_it_counts_from_is_refused(self):
        import datetime

        from django.utils import timezone

        with self.assertRaisesMessage(ValidationError, "has not come: the bridge's clock is ahead of the server's."):
            post_reading("L-17", "picks", "1000000", taken_at=(timezone.now() + datetime.timedelta(hours=1)).isoformat())
        with self.assertRaisesMessage(ValidationError, "as a date and time"):
            post_reading("L-17", "picks", "1000000", taken_at="this morning")
        post_reading("L-17", "picks", "1000000", taken_at=_at(9, 0).isoformat())
        with self.assertRaisesMessage(ValidationError, "the bridge posts its readings in the order the counter "
                                                       "showed them."):
            post_reading("L-17", "picks", "1010000", taken_at=_at(8, 55).isoformat())
        self.assertEqual(CounterReading.objects.count(), 1)

    def test_the_bridge_says_when_over_the_api(self):
        from .orders import WorkOrder

        call_command("setup_roles", verbosity=0)
        bridge = User.objects.create_user("bridge")
        bridge.groups.add(Group.objects.get(name="Counter bridge"))
        client = APIClient()
        client.force_authenticate(bridge)
        WorkOrder.objects.filter(pk=self.run.pk).update(released_at=_at(6, 0))
        url = "/api/manufacturing/counter-readings/"
        self.assertEqual(client.post(url, {"machine": "L-17", "kind": "picks", "value": "1000000",
                                           "taken_at": _at(9, 0).isoformat()}, format="json").status_code, 201)
        made = client.post(url, {"machine": "L-17", "kind": "picks", "value": "1050000",
                                 "taken_at": _at(9, 30).isoformat()}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["kg"], made.json()["running"], made.json()["work_order_number"]),
                         ("13.333336", self.run.pk, self.run.number))
        self.assertTrue(made.json()["taken_at"].startswith("2026-06-01T"))
        early = client.post(url, {"machine": "L-17", "kind": "picks", "value": "1060000",
                                  "taken_at": _at(9, 10).isoformat()}, format="json")
        self.assertEqual(early.status_code, 400)
        self.assertIn("taken_at", early.json())


class AHeldReadingIsReadOnTheRunOnTheLoomWhenItWasTakenTests(CounterTestCase):
    """
    Review of O813: a held reading was refused the run on the loom when it arrived only if that run was released after
    the reading. WO-A names L-17 (released 06:00); WO-B waits for the bank (released 07:00). Read live at 09:00, A.
    The bridge loses touch; A is closed at 10:00; readings taken at 09:30, 09:50, 10:30 and 11:00 arrive together,
    20,000 picks each (50.8 m, 5.333335 kg: calc_w3-fix/review_scenarios.py). By hand 09:30 and 09:50 were taken on A,
    which was closed after them, so which run they were taken on is no longer known; 09:50 to 10:30 straddles the
    changeover; only 10:30 to 11:00 is B's: 5.333 kg. The 09:50, 10:30 and 11:00 movements all went to B: 16.000 kg.
    """

    def a_named_and_b_waiting(self):
        from .orders import WorkOrder

        a = self.run
        a.operations.update(machine=self.l17)
        WorkOrder.objects.filter(pk=a.pk).update(released_at=_at(6, 0))
        b = self.released_run()
        WorkOrder.objects.filter(pk=b.pk).update(released_at=_at(7, 0))
        first = post_reading("L-17", "picks", "1000000", taken_at=_at(9, 0).isoformat())
        self.assertEqual(first.running, a)
        return a, b

    def held(self, *readings):
        return [post_reading("L-17", "picks", value, taken_at=_at(*moment).isoformat()) for value, moment in readings]

    def test_a_run_closed_after_the_counter_showed_a_reading_leaves_it_on_no_run_known(self):
        from .orders import WorkOrder

        a, b = self.a_named_and_b_waiting()
        WorkOrder.objects.filter(pk=a.pk).update(status="closed", closed_at=_at(10, 0))
        held = self.held(("1020000", (9, 30)), ("1040000", (9, 50)), ("1060000", (10, 30)), ("1080000", (11, 0)))
        self.assertEqual([(row.moved, row.running, row.work_order, row.kg) for row in held],
                         [(Decimal("20000"), None, None, None), (Decimal("20000"), None, None, None),
                          (Decimal("20000"), b, None, None), (Decimal("20000"), b, b, Decimal("5.333335"))])
        self.assertIn(f"{a.number} was closed at 10:00 on 01 Jun 2026, after the counter showed this (09:30 on 01 Jun "
                      "2026): which run L-17 was on then is not known.", held[0].no_run)
        self.assertIn("L-17 was on no run known when the counter showed the reading before (09:50 on 01 Jun 2026)",
                      held[2].no_run)
        self.assertEqual((counted_for(b)["kg"], counted_for(a)["kg"]), (Decimal("5.333"), Decimal("0.000")))

    def test_a_run_cancelled_after_it_likewise_and_cancelling_keeps_when(self):
        a, b = self.a_named_and_b_waiting()
        a.cancel()
        a.refresh_from_db()
        self.assertIsNotNone(a.cancelled_at)
        held = self.held(("1020000", (9, 30)))[0]
        self.assertEqual((held.running, held.work_order), (None, None))
        self.assertIn(f"{a.number} was cancelled at ", held.no_run)

    def test_the_run_on_the_loom_reopened_after_it_was_not_on_it_then(self):
        from .orders import WorkOrder

        a, _b = self.a_named_and_b_waiting()
        WorkOrder.objects.filter(pk=a.pk).update(status="closed", closed_at=_at(9, 10))
        a.refresh_from_db()
        a.reopen()
        a.refresh_from_db()
        self.assertIsNotNone(a.reopened_at)
        held = self.held(("1020000", (9, 30)))[0]
        self.assertEqual((held.running, held.work_order), (None, None))
        self.assertIn(f"{a.number} was reopened at ", held.no_run)
        self.assertIn("after the counter showed this (09:30 on 01 Jun 2026)", held.no_run)

    def test_a_bank_run_that_left_changes_nothing_for_the_run_named_on_the_loom(self):
        from .orders import WorkOrder

        a, b = self.a_named_and_b_waiting()
        WorkOrder.objects.filter(pk=b.pk).update(status="closed", closed_at=_at(10, 0))
        held = self.held(("1020000", (9, 30)))[0]
        self.assertEqual((held.running, held.work_order, held.kg), (a, a, Decimal("5.333335")))
        self.assertEqual(counted_for(a)["kg"], Decimal("5.333"))


@tag("migration")
class AKeptReadingWasReadOnTheRunItCountedForTests(TransactionTestCase):
    """
    O813's upgrade: a reading already kept whose movement went to a run is taken to have been read on that run, so the
    first reading after the upgrade counts on it as before. One that counted for no run knew none.
    """

    before = [("manufacturing", "0100_print_design_artwork")]
    after = [("manufacturing", "0101_counter_reading_taken_and_running")]

    def test_the_run_it_counted_for_is_the_run_it_was_read_on(self):
        import datetime

        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        from django.utils import timezone

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        kg = apps.get_model("core", "UnitOfMeasure").objects.create(code="kg", name="kg", category="weight")
        fabric = apps.get_model("inventory", "Item").objects.create(sku="F-60", name="Fabric", uom=kg)
        bom = apps.get_model("manufacturing", "BillOfMaterials").objects.create(
            item=fabric, quantity_produced=Decimal("100"), uom=kg)
        plant = apps.get_model("inventory", "Warehouse").objects.create(code="P", name="P")
        run = apps.get_model("manufacturing", "WorkOrder").objects.create(
            item=fabric, bom=bom, quantity_ordered=Decimal("10"), uom=kg, warehouse=plant, status="released")
        weave = apps.get_model("manufacturing", "WorkCentre").objects.create(code="WEAVE", name="Weaving")
        loom = apps.get_model("manufacturing", "Machine").objects.create(work_centre=weave, code="L-17")
        Reading = apps.get_model("manufacturing", "CounterReading")
        moment = timezone.make_aware(datetime.datetime(2026, 6, 1, 9, 0))
        first = Reading.objects.create(machine=loom, kind="picks", value=Decimal("1000000"), read_at=moment,
                                       no_run="The counter's first reading: it starts the count.")
        second = Reading.objects.create(machine=loom, kind="picks", value=Decimal("1050000"), read_at=moment,
                                        previous=first, moved=Decimal("50000"), work_order=run)
        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        apps = executor.loader.project_state(self.after).apps
        kept = dict(apps.get_model("manufacturing", "CounterReading").objects.values_list("pk", "running_id"))
        self.assertEqual(kept, {first.pk: None, second.pk: run.pk})
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
