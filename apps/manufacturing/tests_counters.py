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
