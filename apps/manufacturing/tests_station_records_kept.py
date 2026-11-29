"""
O639, the station: a figure weighed, a roll mounted, a clock started, a tape loaded, each is a fact the shelf, the
run or the time booked took when it happened. None of these records had a save() of its own: a doff saved with
another net weight read 1 kg while its lot went onto the shelf at what the scale weighed, and nothing refused a
delete. Core's kept_as_made keeps each as it was made, and still lets through what its own methods write after:
a mount taken off, a clock stopped, a void.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from .process_rolls import ProcessRoll, RollMount, dismount_roll, void_roll
from .station_clock import MachineClock, start_clock, stop_clock
from .station_coat import CoatingCheck
from .station_film import FilmRoll
from .station_tape import TapeDoff, void_doff
from .tape_loads import CreelSide, TapeLoad, void_load
from .tests_bag_counts import ConversionTestCase
from .tests_liners import LinerTestCase
from .tests_orders import TODAY
from .tests_process_rolls import RollsTestCase
from .tests_station import at
from .tests_station_tape import TapeTestCase
from .tests_tape_loads import TapeLoadTestCase


class KeptAsMade:
    def assert_kept(self, model, pk, field, value):
        """Changed by a save, with or without update_fields, and deleted: each refused, and the figure stands."""
        stored = getattr(model.objects.get(pk=pk), field)
        for update_fields in (None, [field, "updated_at"]):
            with self.subTest(field=field, update_fields=update_fields):
                record = model.objects.get(pk=pk)
                setattr(record, field, value)
                with self.assertRaisesMessage(ValidationError, "is kept as it was made, and this would change its"):
                    record.save(update_fields=update_fields)
        # Refused before Django's collector, outside any transaction: the queries after each still run.
        for delete in (lambda: model.objects.get(pk=pk).delete(), lambda: model.objects.filter(pk=pk).delete()):
            with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted"):
                delete()
        self.assertEqual(getattr(model.objects.get(pk=pk), field), stored)


class ADoffIsKeptAsWeighedTests(KeptAsMade, TapeTestCase):
    def test_its_weight_stands_and_it_is_still_withdrawn(self):
        doff = self.doff()
        self.assert_kept(TapeDoff, doff.pk, "net_kg", Decimal("1"))
        self.assertEqual(doff.lot.on_hand_at(self.plant), TapeDoff.objects.get(pk=doff.pk).net_kg)
        void_doff(TapeDoff.objects.get(pk=doff.pk), self.tx, self.supervisor, self.operator, "Wrong line")
        self.assertEqual(doff.lot.on_hand_at(self.plant), Decimal("0"))


class AFilmRollIsKeptAsWeighedTests(KeptAsMade, LinerTestCase):
    def test_its_weight_and_length_stand(self):
        roll = self.wind()
        self.assert_kept(FilmRoll, roll.pk, "net_kg", Decimal("1"))
        self.assert_kept(FilmRoll, roll.pk, "metres", Decimal("1"))


class AMountAndAnOffRollAreKeptTests(KeptAsMade, RollsTestCase):
    def test_a_mount_stands_as_mounted_and_is_still_taken_off(self):
        mount = self.mount()
        self.assert_kept(RollMount, mount.pk, "mounted_at", at(TODAY, 9))
        dismount_roll(self.kx, self.operator, self.k1, at=at(TODAY, 10, 55))
        taken_off = RollMount.objects.get(pk=mount.pk)
        self.assertEqual((taken_off.mounted_at, taken_off.finished_at), (at(TODAY, 10, 50), at(TODAY, 10, 55)))
        taken_off.finished_at = at(TODAY, 11)
        with self.assertRaisesMessage(ValidationError, "this would change its finished at"):
            taken_off.save(update_fields=["finished_at", "updated_at"])

    def test_an_off_roll_stands_as_weighed_and_is_still_withdrawn(self):
        self.mount()
        roll = self.laminated()
        self.assert_kept(ProcessRoll, roll.pk, "net_kg", Decimal("1"))
        void_roll(ProcessRoll.objects.get(pk=roll.pk), self.kx, self.supervisor, self.operator, "Wrong roll")
        self.assertIsNotNone(ProcessRoll.objects.get(pk=roll.pk).voided_at)

    def test_a_coating_check_stands_as_weighed(self):
        self.mount()
        check = self.check()
        self.assert_kept(CoatingCheck, check.pk, "mean_gsm", Decimal("1"))


class AClockIsKeptAsStartedTests(KeptAsMade, ConversionTestCase):
    def test_its_start_stands_and_it_is_still_stopped(self):
        clock = start_clock(self.cv, self.operator, self.c1, at=at(TODAY, 16))
        self.assert_kept(MachineClock, clock.pk, "started_at", at(TODAY, 12))
        stop_clock(self.cv, self.operator, self.c1, "1200", at=at(TODAY, 22))
        stopped = MachineClock.objects.get(pk=clock.pk)
        self.assertEqual((stopped.started_at, stopped.stopped_at), (at(TODAY, 16), at(TODAY, 22)))


class ATapeLoadIsKeptAsLoadedTests(KeptAsMade, TapeLoadTestCase):
    def test_its_kilos_stand_and_it_is_still_withdrawn(self):
        load = self.load("D-1", "30", CreelSide.WARP, 9)
        self.assert_kept(TapeLoad, load.pk, "kg", Decimal("1"))
        void_load(TapeLoad.objects.get(pk=load.pk), self.station, self.supervisor, self.operator, "Wrong doff")
        self.assertIsNotNone(TapeLoad.objects.get(pk=load.pk).voided_at)
