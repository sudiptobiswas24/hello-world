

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
