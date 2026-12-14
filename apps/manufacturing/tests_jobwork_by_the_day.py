"""
What goes out to a job worker and comes back, asked by the day (O659).

The run is 1,000 kg of tape out to be coated; it can make at most 1,100. Every check on the step compared
totals: 600 back on 22 May against a challan of 1 June passed, as it was no more than the challan sent, and
ITC-04 laid it against a challan that went out ten days later. Now each day from the change on is asked, at
the day's end: no more back than the challans had out (less what the job worker lost), and never less than
nothing back. Its reverse paths ask it too: a challan withdrawn, work back voided, and a rework return
voided, which asked nothing before, not even the run's ceiling. Worked in calc_g81/calc_g81.py.

A loss at the job worker counts on the out side from its own date, and asks the same (O661): it was asked
only what its line has out now. Worked in calc_g82/calc_g82.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from . import tests_jobwork as jobwork
from .jobwork import JobWorkLoss, allocation, first_day_unaccounted
from .outside import OutsideMovement

D = datetime.date


def june(day):
    return D(2026, 6, day)


class WhatComesBackIsAskedByTheDayTests(jobwork.JobWorkTestCase):
    def moved(self, quantity, day, is_return=False):
        movement = OutsideMovement.objects.create(
            operation=self.coat, movement_date=day, is_return=is_return,
            quantity=Decimal(quantity), value=Decimal(quantity) * 2, credit_account=self.grni,
        )
        movement.post()
        return movement

    def refused(self, said, quantity, day, is_return=False):
        with self.assertRaisesMessage(ValidationError, said):
            self.moved(quantity, day, is_return)
        self.assertFalse(OutsideMovement.objects.filter(posted=True, movement_date=day, quantity=quantity,
                                                        is_return=is_return).exists())

    def test_work_back_before_its_challan_went_out(self):
        self.challan("600", day=june(1))
        self.refused(f"{self.coat} had 0 out on challans on 2026-05-22, and with 600 back on 2026-05-22 would "
                     "have had 600 back by then.", "600", D(2026, 5, 22))

    def test_work_back_beyond_what_was_out_that_day(self):
        self.challan("600", day=june(1))
        self.challan("400", day=june(10))
        self.refused(f"{self.coat} had 600 out on challans on 2026-06-05, and with 700 back on 2026-06-05 would "
                     "have had 700 back by then.", "700", june(5))

    def test_work_back_that_leaves_a_later_day_unaccounted_for(self):
        self.challan("600", day=june(1))
        self.challan("400", day=june(10))
        self.moved("600", june(5))
        self.refused(f"{self.coat} had 600 out on challans on 2026-06-05, and with 300 back on 2026-06-03 would "
                     "have had 900 back by then.", "300", june(3))

    def test_work_sent_back_before_it_came(self):
        self.challan("600", day=june(1))
        self.moved("600", june(5))
        self.refused(f"{self.coat} had 0 back from the vendor by 2026-06-03, so 100 cannot go back to them on "
                     "2026-06-03. Nothing can be returned that never came.", "100", june(3), is_return=True)

    def test_a_challan_the_work_had_come_back_against_by_then(self):
        first = self.challan("600", day=june(1))
        self.challan("400", day=june(10))
        self.moved("300", june(5))
        with self.assertRaisesMessage(ValidationError, f"Work has come back against {first} by 2026-06-05: without "
                                                       f"it {self.coat} had 0 out on challans that day and 300 back. "
                                                       "It cannot be withdrawn."):
            first.void()
        first.refresh_from_db()
        self.assertIsNone(first.voided_at)

    def test_work_back_voided_under_what_went_back_of_it(self):
        self.challan("600", day=june(1))
        first = self.moved("200", june(3))
        self.moved("150", june(4), is_return=True)
        self.moved("400", june(5))
        with self.assertRaisesMessage(ValidationError, f"Some of {first} had gone back to the vendor by 2026-06-04. "
                                                       "Void that return first."):
            first.void()

    def test_a_return_voided_under_work_that_came_back_after_it(self):
        self.challan("600", day=june(1))
        self.moved("600", june(5))
        rework = self.moved("100", june(6), is_return=True)
        self.moved("100", june(8))
        with self.assertRaisesMessage(ValidationError, f"Work came back again after {rework} sent it: voided, "
                                                       f"{self.coat} would have had 700 back on 2026-06-08 against "
                                                       "600 out on challans."):
            rework.void()

    def test_a_return_voided_past_what_the_run_could_hold(self):
        self.assertEqual(self.lamination.maximum_output(), Decimal("1100"))
        self.moved("1100", june(1))
        rework = self.moved("100", june(2), is_return=True)
        self.moved("100", june(3))
        with self.assertRaisesMessage(ValidationError, f"can make at most {self.lamination.maximum_output()}, and "
                                                       f"voided, {rework} would leave the vendor having processed "
                                                       "1200"):
            rework.void()

    def test_back_the_day_it_went_out(self):
        challan = self.challan("600", day=june(1))
        self.moved("600", june(1))
        state = allocation(self.coat, as_of=june(1))[challan.lines.get().pk]
        self.assertEqual((state["back"], state["outstanding"]), (Decimal("600"), Decimal("0")))

    def test_sent_back_for_rework_after_it_came(self):
        challan = self.challan("600", day=june(1))
        self.moved("600", june(5))
        rework = self.moved("100", june(6), is_return=True)
        state = allocation(self.coat, as_of=june(6))[challan.lines.get().pk]
        self.assertEqual(state["outstanding"], Decimal("100"))
        rework.void()
        self.assertEqual(self.coat.quantity_back(), Decimal("600"))

    def test_a_challan_withdrawn_over_the_api_by_the_stores_manager(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("stores")
        user.groups.add(Group.objects.get(name="Stores Manager"))
        client = APIClient()
        client.force_authenticate(user)
        first = self.challan("600", day=june(1))
        self.challan("400", day=june(10))
        self.moved("300", june(5))
        response = client.post(f"/api/manufacturing/job-work-challans/{first.pk}/void/", {}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("by 2026-06-05", response.content.decode())
        self.assertIn("It cannot be withdrawn.", response.content.decode())


class ALossIsAskedByTheDayTests(jobwork.JobWorkTestCase):
    """
    600 out on 1 June. A loss was asked only what its line has out now, so with everything back on the 3rd and 100
    sent back for rework on the 10th, 100 lost on the 5th passed, though nothing was at the job worker that day.
    """

    moved = WhatComesBackIsAskedByTheDayTests.moved

    def lose(self, challan, quantity, day):
        return JobWorkLoss.objects.create(line=challan.lines.get(), loss_date=day, quantity=Decimal(quantity),
                                          note="Edge trim")

    def refused_loss(self, said, challan, quantity, day):
        with self.assertRaisesMessage(ValidationError, said):
            self.lose(challan, quantity, day)
        self.assertFalse(JobWorkLoss.objects.exists())

    def test_lost_on_a_day_nothing_was_there(self):
        challan = self.challan("600", day=june(1))
        self.moved("600", june(3))
        self.moved("100", june(10), is_return=True)
        self.assertEqual(allocation(self.coat)[challan.lines.get().pk]["outstanding"], Decimal("100"))
        self.refused_loss(f"{self.coat} had 0 at the job worker on 2026-06-05, so 100 cannot have been lost there "
                          "on 2026-06-05.", challan, "100", june(5))

    def test_lost_on_a_day_less_was_there(self):
        challan = self.challan("600", day=june(1))
        self.moved("550", june(3))
        self.moved("100", june(10), is_return=True)
        self.refused_loss(f"{self.coat} had 50 at the job worker on 2026-06-05, so 100 cannot have been lost there "
                          "on 2026-06-05.", challan, "100", june(5))

    def test_lost_before_a_day_it_all_came_back(self):
        challan = self.challan("600", day=june(1))
        self.moved("400", june(3))
        self.moved("200", june(8))
        self.moved("100", june(12), is_return=True)
        self.refused_loss(f"{self.coat} had 0 at the job worker on 2026-06-08, so 100 cannot have been lost there "
                          "on 2026-06-05.", challan, "100", june(5))

    def test_lost_once_the_rework_went_out(self):
        challan = self.challan("600", day=june(1))
        self.moved("600", june(3))
        self.moved("100", june(10), is_return=True)
        self.lose(challan, "100", june(10))
        # Nothing is left at the job worker, and the line says so: the 3rd's 600 is all laid on it, the rework
        # opens 100 of it again, and the loss of the 10th closes that (O663). Counted from before everything, the
        # loss left room for only 500 on the 3rd, and the line read 100 still out.
        self.assertIsNone(first_day_unaccounted(self.coat, june(1)))
        state = allocation(self.coat)[challan.lines.get().pk]
        self.assertEqual((state["back"], state["lost"], state["outstanding"]),
                         (Decimal("500"), Decimal("100"), Decimal("0")))
        self.assertEqual([quantity for _movement, quantity in state["events"]], [Decimal("600"), Decimal("-100")])

    def test_as_of_a_day_before_the_loss_it_is_not_there_yet(self):
        challan = self.challan("600", day=june(1))
        self.moved("500", june(3))
        self.lose(challan, "100", june(20))
        line = challan.lines.get().pk
        self.assertEqual((allocation(self.coat, june(19))[line]["lost"], allocation(self.coat, june(19))[line][
            "outstanding"]), (Decimal("0"), Decimal("100")))
        self.assertEqual(allocation(self.coat, june(20))[line]["outstanding"], Decimal("0"))

    def test_lost_after_the_rework_went_out(self):
        challan = self.challan("600", day=june(1))
        self.moved("400", june(3))
        self.moved("200", june(8))
        self.moved("100", june(12), is_return=True)
        self.lose(challan, "100", june(12))
        self.assertIsNone(first_day_unaccounted(self.coat, june(1)))

    def test_recorded_over_the_api_by_the_stores_manager(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("stores")
        user.groups.add(Group.objects.get(name="Stores Manager"))
        client = APIClient()
        client.force_authenticate(user)
        challan = self.challan("600", day=june(1))
        self.moved("600", june(3))
        self.moved("100", june(10), is_return=True)
        response = client.post("/api/manufacturing/job-work-losses/", {
            "line": challan.lines.get().pk, "loss_date": "2026-06-05", "quantity": "100", "note": "Edge trim",
        }, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("had 0 at the job worker on 2026-06-05, so 100 cannot have been lost there on 2026-06-05.",
                      response.content.decode())
        self.assertFalse(JobWorkLoss.objects.exists())
        response = client.post("/api/manufacturing/job-work-losses/", {
            "line": challan.lines.get().pk, "loss_date": "2026-06-10", "quantity": "100", "note": "Edge trim",
        }, format="json")
        self.assertEqual(response.status_code, 201, response.content)
