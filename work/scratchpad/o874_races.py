@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class ACounterReadsOnceRaceTests(RaceCase):
    """
    O874, wave 2's counter intake (L25). post_reading and reset hold the machine before they read the reading they
    count from (counters.lock_rows). Each second here reads behind a first that holds the company's numbering row
    until the second is seen waiting (stale_behind_a_lock): it reads after the first commits, or, with the machine's
    lock taken away, before it, and writes on what it read. Figures: calc_w3-fix/races_o874.py, M1 and M2.
    """

    def scenario(self):
        from apps.manufacturing import tests_counters

        made = fixture(self, tests_counters.CounterTestCase)
        made.read("1000000")
        return made

    def readings(self):
        from apps.manufacturing.counters import CounterReading

        return list(CounterReading.objects.filter(machine__code="L-17", voided_at__isnull=True).order_by("value")
                    .values_list("value", "moved", "previous__value", "kg"))

    def test_two_readings_at_once_count_each_pick_once(self):
        from apps.manufacturing.counters import post_reading

        self.scenario()
        outcomes = stale_behind_a_lock(lambda: post_reading("L-17", "picks", "1050000"),
                                       lambda: post_reading("L-17", "picks", "1080000"))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        # 50,000 then 30,000: the second counts from the first. 80,000 picks moved, 21.333338 kg.
        self.assertEqual(self.readings(), [
            (Decimal("1000000.000"), Decimal("0.000"), None, None),
            (Decimal("1050000.000"), Decimal("50000.000"), Decimal("1000000.000"), Decimal("13.333336")),
            (Decimal("1080000.000"), Decimal("30000.000"), Decimal("1050000.000"), Decimal("8.000002"))])

    def test_with_the_lock_taken_away_the_second_counts_the_first_readings_picks_again(self):
        from unittest import mock

        from apps.manufacturing import counters

        self.scenario()
        with mock.patch.object(counters, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = stale_behind_a_lock(lambda: counters.post_reading("L-17", "picks", "1050000"),
                                           lambda: counters.post_reading("L-17", "picks", "1080000"))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        # Both from 1,000,000: 130,000 picks and 34.666674 kg for the 80,000 the counter moved.
        self.assertEqual(self.readings()[1:], [
            (Decimal("1050000.000"), Decimal("50000.000"), Decimal("1000000.000"), Decimal("13.333336")),
            (Decimal("1080000.000"), Decimal("80000.000"), Decimal("1000000.000"), Decimal("21.333338"))])

    def reading_and_reset(self, counters, made):
        return (lambda: counters.post_reading("L-17", "picks", "1050000"),
                lambda: counters.reset(type(made.l17).objects.get(pk=made.l17.pk), "picks", "0",
                                       "Counter replaced after the sensor failed"))

    def test_a_reset_as_a_reading_arrives_counts_from_it_and_the_next_reading_from_the_reset(self):
        from apps.manufacturing import counters

        made = self.scenario()
        outcomes = stale_behind_a_lock(*self.reading_and_reset(counters, made))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        standing = counters.latest(made.l17, "picks")
        self.assertEqual((standing.is_reset, standing.value, standing.previous.value),
                         (True, Decimal("0.000"), Decimal("1050000.000")))
        after = counters.post_reading("L-17", "picks", "30000")
        self.assertEqual((after.moved, after.previous_id, after.kg), (Decimal("30000.000"), standing.pk,
                                                                      Decimal("8.000002")))

    def test_with_the_lock_taken_away_the_reset_is_buried_under_the_reading(self):
        from unittest import mock

        from django.core.exceptions import ValidationError

        from apps.manufacturing import counters

        made = self.scenario()
        with mock.patch.object(counters, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = stale_behind_a_lock(*self.reading_and_reset(counters, made))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        # The reset read 1,000,000 as the one before it, and arrived before 1,050,000 did: the reading stands last,
        # and the new counter's first figure is refused as going backwards.
        standing = counters.latest(made.l17, "picks")
        self.assertEqual((standing.is_reset, standing.value), (False, Decimal("1050000.000")))
        with self.assertRaisesMessage(ValidationError, "went backwards, from 1,050,000 to 30,000"):
            counters.post_reading("L-17", "picks", "30000")


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class AReEngravingIsRecordedInOrderRaceTests(RaceCase):
    """
    O874, O724's re-engraving: ToolRenewal.save holds the tool before it reads the last re-engraving. One on 1 June
    recorded as one on 2 June commits is refused, as it is one after the other; with the tool's lock taken away, it
    read "none since" and both stand, the earlier recorded after the later. M3.
    """

    def scenario(self):
        from apps.manufacturing import tests_tooling
        from apps.manufacturing.tooling import ToolStatus

        made = fixture(self, tests_tooling.ToolingTestCase)
        return made.cylinder(limit="800", status=ToolStatus.WORN)

    def both(self, tool):
        from apps.manufacturing.tests_orders import TODAY
        from apps.manufacturing.tooling import Tool, ToolRenewal

        return (lambda: ToolRenewal.objects.create(tool=Tool.objects.get(pk=tool.pk),
                                                   renewed_on=TODAY + datetime.timedelta(days=1)),
                lambda: ToolRenewal.objects.create(tool=Tool.objects.get(pk=tool.pk), renewed_on=TODAY))

    def standing(self, tool):
        return [str(day) for day in tool.renewals.filter(voided_at__isnull=True).order_by("renewed_on")
                .values_list("renewed_on", flat=True)]

    def test_the_earlier_behind_the_later_is_refused(self):
        tool = self.scenario()
        outcomes = stale_behind_a_lock(*self.both(tool))
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "was last re-engraved on 2026-06-02" in outcomes[1],
                        outcomes)
        self.assertEqual(self.standing(tool), ["2026-06-02"])

    def test_with_the_lock_taken_away_both_stand(self):
        from unittest import mock

        from apps.manufacturing import tooling

        tool = self.scenario()
        with mock.patch.object(tooling, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = stale_behind_a_lock(*self.both(tool))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual(self.standing(tool), ["2026-06-01", "2026-06-02"])


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class OneTargetForASlotRaceTests(RaceCase):
    """
    O874, O736's production targets: ProductionTarget.save holds the section before it asks whether the slot has a
    target from that day. A second made while the first stands uncommitted (asked_before_the_first_commits) waits
    for it and is refused; with the section's lock taken away it asks before the first commits, and two targets
    stand for one slot and day, the report left to pick one. M4.
    """

    def both(self):
        from django.utils import timezone

        from apps.core.models import UnitOfMeasure
        from apps.manufacturing.orders import WorkCentre
        from apps.manufacturing.targets import ProductionTarget

        centre = WorkCentre.objects.create(code="EXT", name="Extrusion")
        kg = UnitOfMeasure.objects.create(code="kg", name="Kilogramme")
        # A week ahead: from a day still to come, as a target is entered (O817), and still to come at midnight.
        day = timezone.localdate() + datetime.timedelta(days=7)
        return [lambda quantity=quantity: ProductionTarget.objects.create(
            work_centre=WorkCentre.objects.get(pk=centre.pk), quantity=Decimal(quantity), uom=kg, valid_from=day)
            for quantity in ("120", "130")]

    def standing(self):
        from apps.manufacturing.targets import ProductionTarget

        return sorted(ProductionTarget.objects.values_list("quantity", flat=True))

    def test_the_second_is_refused_as_the_first_stands(self):
        outcomes = asked_before_the_first_commits(*self.both())
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "already stands" in outcomes[1], outcomes)
        self.assertEqual(self.standing(), [Decimal("120.000")])

    def test_with_the_lock_taken_away_two_stand_for_one_slot_and_day(self):
        from unittest import mock

        from apps.manufacturing import targets

        made = self.both()
        with mock.patch.object(targets, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = asked_before_the_first_commits(*made)
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual(self.standing(), [Decimal("120.000"), Decimal("130.000")])


@tag("race")
@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="erp-race-photo-checks-"))
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class NoPhotoLandsOnARunAsItEndsRaceTests(RaceCase):
    """
    O874, L11's photo checks: take_photo holds the run before the photo asks whether the run is released. A photo
    taken while the run's close (or cancel) stands uncommitted waits for it and is refused; with the run's lock
    taken away it asks before the close commits, and a photo lands on a closed run, its step now reading as having
    run and owing the check nobody took. M5, M6.
    """

    def scenario(self, drawn):
        from apps.manufacturing import tests_photo_checks

        made = fixture(self, tests_photo_checks.PhotoTestCase)
        if drawn:
            # 100 kg of warp drawn: the run is closed, its work in progress to variance, not cancelled; the step
            # has not run, so no photo is owed (tests_photo_checks.AStepThatNeverRanTests).
            from apps.manufacturing.orders import MaterialIssueLine
            from apps.manufacturing.tests_orders import TODAY

            issue = MaterialIssue.objects.create(work_order=made.run, issue_date=TODAY, warehouse=made.plant)
            MaterialIssueLine.objects.create(issue=issue, item=made.spec.warp_tape.tape_item, quantity=Decimal("100"),
                                             uom=made.kg, line_number=1)
            issue.post()
        return made

    def photo(self, made, take_photo):
        from apps.manufacturing.tests_photo_checks import FIRST, png

        operation = made.operation
        return lambda: take_photo(type(operation).objects.get(pk=operation.pk), FIRST, png(), made.operator,
                                  station=made.station, machine=made.l17)

    def ended(self, made, how):
        from apps.manufacturing.tests_orders import TODAY

        if how == "close":
            return lambda: WorkOrder.objects.get(pk=made.run.pk).close(TODAY)
        return lambda: WorkOrder.objects.get(pk=made.run.pk).cancel()

    def race_it(self, how, locked=True):
        from unittest import mock

        from apps.manufacturing import photo_checks

        made = self.scenario(drawn=how == "close")
        with (contextlib.nullcontext() if locked else
              mock.patch.object(photo_checks, "lock_rows", lambda *rows, **kwargs: None)):
            outcomes = asked_before_the_first_commits(self.ended(made, how), self.photo(made, photo_checks.take_photo))
        made.run.refresh_from_db()
        return outcomes, made.run.status, photo_checks.PhotoCheck.objects.filter(operation=made.operation).count()

    def test_a_photo_behind_a_close_is_refused(self):
        outcomes, status, photos = self.race_it("close")
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "is closed; a photo check is taken while the run is "
                        "released" in outcomes[1], outcomes)
        self.assertEqual((status, photos), ("closed", 0))

    def test_with_the_lock_taken_away_a_photo_lands_on_the_closed_run(self):
        outcomes, status, photos = self.race_it("close", locked=False)
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual((status, photos), ("closed", 1))

    def test_a_photo_behind_a_cancel_is_refused(self):
        outcomes, status, photos = self.race_it("cancel")
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "is cancelled; a photo check is taken while the run "
                        "is released" in outcomes[1], outcomes)
        self.assertEqual((status, photos), ("cancelled", 0))

    def test_with_the_lock_taken_away_a_photo_lands_on_the_cancelled_run(self):
        outcomes, status, photos = self.race_it("cancel", locked=False)
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual((status, photos), ("cancelled", 1))


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class AFaultIsTakenUpOrDeclinedRaceTests(RaceCase):
    """
    O874, L11's faults from the floor: take_up and decline are serialised on the request (declined_at, withdrawn_at,
    job). One taken up as a decline commits waits for it and is refused; with the request's lock taken away it reads
    the request open, and the request is both declined and on the board with a job. M7.
    """

    def scenario(self):
        from apps.manufacturing import tests_maintenance_requests

        made = fixture(self, tests_maintenance_requests.RequestTestCase)
        return made, made.reported()

    def both(self, request):
        from apps.manufacturing.maintenance_requests import MaintenanceRequest
        from apps.manufacturing.tests_orders import TODAY

        return (lambda: MaintenanceRequest.objects.get(pk=request.pk).decline("Reported already, on the night shift"),
                lambda: MaintenanceRequest.objects.get(pk=request.pk).take_up(TODAY, Decimal("60")))

    def test_one_taken_up_behind_a_decline_is_refused(self):
        from apps.manufacturing.maintenance import MaintenanceJob

        made, request = self.scenario()
        outcomes = stale_behind_a_lock(*self.both(request))
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "is declined; only an open request is taken up"
                        in outcomes[1], outcomes)
        request.refresh_from_db()
        self.assertEqual((request.declined_at is not None, request.job_id, MaintenanceJob.objects.count()),
                         (True, None, 0))

    def test_with_the_lock_taken_away_it_is_declined_and_on_the_board(self):
        from unittest import mock

        from apps.core import models as core_models
        from apps.manufacturing import maintenance_requests
        from apps.manufacturing.maintenance import MaintenanceJob

        made, request = self.scenario()
        unlocked = lambda *rows, **kwargs: None  # noqa: E731
        with mock.patch.object(core_models, "lock_rows", unlocked), \
                mock.patch.object(maintenance_requests, "lock_rows", unlocked):
            outcomes = stale_behind_a_lock(*self.both(request))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        request.refresh_from_db()
        self.assertEqual((request.declined_at is not None, request.job_id is not None, MaintenanceJob.objects.count()),
                         (True, True, 1))


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class ARecipeIsProposedOnceFromARunRaceTests(RaceCase):
    """
    O874, L27's recipe from a run: propose_from_run raises its change through raise_change, which holds the recipe
    before it asks whether a change is open (O624). Proposed twice at once from one closed run, the second is told
    in words that the first is open; with the recipe's lock taken away it asks and numbers before the first commits,
    and the database refuses the version the first made, in its own words. M8.
    """

    def both(self):
        from apps.manufacturing import tests_bom_from_run
        from apps.manufacturing.tests_orders import TODAY

        made = fixture(self, tests_bom_from_run.ProposedFromARunTestCase)
        run = made.used_and_made()
        run.close(TODAY)

        def propose(reason):
            from apps.manufacturing.bom_from_run import propose_from_run

            return lambda: propose_from_run(WorkOrder.objects.get(pk=run.pk), tests_bom_from_run.FROM, reason)

        return run, propose("first"), propose("second")

    def test_the_second_is_told_the_first_is_open(self):
        from apps.manufacturing.changes import BomChangeOrder

        run, first, second = self.both()
        outcomes = stale_behind_a_lock(first, second)
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "already has a change order open" in outcomes[1],
                        outcomes)
        self.assertEqual(list(BomChangeOrder.objects.values_list("reason", flat=True)), ["first"])

    def test_with_the_lock_taken_away_the_database_refuses_it_in_its_own_words(self):
        from unittest import mock

        from apps.manufacturing import changes

        run, first, second = self.both()
        with mock.patch.object(changes, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = stale_behind_a_lock(first, second)
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertIn("one_bom_per_item_and_version", outcomes[1])


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class TheNightsReorderRaisedOnceRaceTests(RaceCase):
    """
    O874, wave 2's nightly reorder: raise_nightly_reorder holds the active rules before it reads what is short
    (_held_reorder_rows). Two nights at once (the scheduler started twice): the second, run while the first's
    requisition stands uncommitted, waits for it and reads the 85 as asked for; with the rules' lock taken away it
    reads before, and 170 are asked for 85 short. P1.
    """

    def scenario(self):
        from apps.purchasing import tests_reorder_nightly

        return fixture(self, tests_reorder_nightly.NightTestCase)

    def asked(self):
        from apps.purchasing.models import PurchaseRequisitionLine

        return sorted(PurchaseRequisitionLine.objects.values_list("quantity", flat=True))

    def test_two_nights_at_once_ask_for_the_need_once(self):
        from apps.purchasing.models import raise_nightly_reorder

        self.scenario()
        outcomes = asked_before_the_first_commits(raise_nightly_reorder, raise_nightly_reorder)
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual(self.asked(), [Decimal("85.0000")])

    def test_with_the_lock_taken_away_the_need_is_asked_for_twice(self):
        from unittest import mock

        from apps.purchasing import models as purchasing

        self.scenario()
        with mock.patch.object(purchasing, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = asked_before_the_first_commits(purchasing.raise_nightly_reorder,
                                                      purchasing.raise_nightly_reorder)
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual(self.asked(), [Decimal("85.0000"), Decimal("85.0000")])


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class ATenderAndItsDepositOnceRaceTests(RaceCase):
    """
    O874, wave 2's tender register: make_order and pay_emd are serialised on the tender (status, sales_order,
    rate_contract; status, emd_amount). The second, behind a first that holds the numbering row until it is seen
    waiting, reads what the first did; with the tender's lock taken away (core_models.lock_rows, which serialised
    takes) it reads before, and the won tender makes two orders, or the deposit leaves the bank twice. S1, S2.
    """

    def scenario(self):
        from apps.sales import tests_tenders

        return fixture(self, tests_tenders.TenderTestCase)

    def won(self, made):
        from apps.sales.tests_tenders import OPENED

        tender = made.opened()
        tender.record_result(True, on_date=OPENED)
        return tender

    def make_twice(self, tender):
        from apps.sales.tenders import Tender
        from apps.sales.tests_tenders import OPENED

        return [lambda: Tender.objects.get(pk=tender.pk).make_order(on_date=OPENED)] * 2

    def pay_twice(self, made, tender):
        from apps.sales.tenders import Tender
        from apps.sales.tests_tenders import MAY

        return [lambda: Tender.objects.get(pk=tender.pk).pay_emd(made.bank, on_date=MAY)] * 2

    def orders(self):
        return SalesOrder.objects.filter(reference="BSNL/2026/114").count()

    def test_a_won_tender_makes_one_order_however_many_press_make(self):
        made = self.scenario()
        tender = self.won(made)
        outcomes = stale_behind_a_lock(*self.make_twice(tender))
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "has made" in outcomes[1], outcomes)
        tender.refresh_from_db()
        self.assertEqual((self.orders(), tender.sales_order.reference), (1, "BSNL/2026/114"))

    def test_with_the_lock_taken_away_it_makes_two(self):
        from unittest import mock

        from apps.core import models as core_models

        made = self.scenario()
        tender = self.won(made)
        with mock.patch.object(core_models, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = stale_behind_a_lock(*self.make_twice(tender))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual(self.orders(), 2)

    def test_the_deposit_is_paid_once_however_many_press_pay(self):
        made = self.scenario()
        tender = made.tender()
        outcomes = stale_behind_a_lock(*self.pay_twice(made, tender))
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "has been paid already" in outcomes[1], outcomes)
        self.assertEqual((made.balance(made.deposits), made.balance(made.bank)),
                         (Decimal("50000.00"), Decimal("-50000.00")))

    def test_with_the_lock_taken_away_the_deposit_leaves_the_bank_twice(self):
        from unittest import mock

        from apps.core import models as core_models

        made = self.scenario()
        tender = made.tender()
        with mock.patch.object(core_models, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = stale_behind_a_lock(*self.pay_twice(made, tender))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual((made.balance(made.deposits), made.balance(made.bank)),
                         (Decimal("100000.00"), Decimal("-100000.00")))


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class ABrokersAccrualsAreBilledOnceRaceTests(RaceCase):
    """
    O874, wave 2's broker bills: BrokerBill.bill holds the broker, then the broker's unbilled accruals FOR UPDATE,
    before it adds them up. Two bills at once for one broker: the second, behind the first, finds nothing left to
    bill. The control takes both locks away (sales.brokers.lock_rows and the accruals' select_for_update): each
    takes the company's numbering row first, so either alone serialises the second behind the first. Unlocked, the
    12,000 accrued is billed twice and the broker is owed 24,000. S3.
    """

    def scenario(self):
        from apps.sales import tests_brokers

        made = fixture(self, tests_brokers.BrokerTestCase)
        day = tests_brokers.APRIL
        made.invoiced(made.order(quantity="1", price="600000", day=day), day=day)  # 2%: 12,000 accrued
        return made

    def twice(self, made):
        from apps.core.models import Party
        from apps.sales.brokers import BrokerBill
        from apps.sales.tests_brokers import APRIL

        return [lambda: BrokerBill.bill(Party.objects.get(pk=made.broker.pk), APRIL)] * 2

    def test_two_bills_at_once_bill_the_accruals_once(self):
        from apps.sales.brokers import BrokerBill

        made = self.scenario()
        outcomes = stale_behind_a_lock(*self.twice(made))
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "is owed nothing in commission" in outcomes[1],
                        outcomes)
        self.assertEqual(list(BrokerBill.objects.values_list("amount", flat=True)), [Decimal("12000.00")])
        self.assertEqual((made.balance(made.accrued), made.balance(made.payable)),
                         (Decimal("0.00"), Decimal("-12000.00")))

    def test_with_the_locks_taken_away_the_accruals_are_billed_twice(self):
        from unittest import mock

        from django.db.models import QuerySet

        from apps.sales import brokers

        made = self.scenario()
        with mock.patch.object(brokers, "lock_rows", lambda *rows, **kwargs: None), \
                mock.patch.object(QuerySet, "select_for_update", lambda self, *args, **kwargs: self):
            outcomes = stale_behind_a_lock(*self.twice(made))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        self.assertEqual((made.balance(made.accrued), made.balance(made.payable)),
                         (Decimal("12000.00"), Decimal("-24000.00")))


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class OneAnswerOnAVersionOfArtworkRaceTests(RaceCase):
    """
    O874, wave 2's artwork approval: decide is serialised on the version's status. The customer's approval and a
    rejection recorded at once by two people: the second waits and is told the version is answered; with the
    version's lock taken away it reads the version still sent, and its rejection silently overwrites the approval
    the release gate may already have read. S4.
    """

    def scenario(self):
        from apps.sales import tests_artwork

        made = fixture(self, tests_artwork.ArtworkTestCase)
        version = made.version(made.artwork())
        version.send(tests_artwork.SENT)
        return version

    def both(self, version):
        from apps.sales.artwork import ArtworkVersion
        from apps.sales.tests_artwork import ANSWERED

        return (lambda: ArtworkVersion.objects.get(pk=version.pk).decide(True, "Mr Rao", on_date=ANSWERED),
                lambda: ArtworkVersion.objects.get(pk=version.pk).decide(False, "Ms Iyer", note="Grade printed wrong",
                                                                         on_date=ANSWERED))

    def test_the_second_answer_is_refused(self):
        version = self.scenario()
        outcomes = stale_behind_a_lock(*self.both(version))
        self.assertEqual(outcomes[0], "done", outcomes)
        self.assertTrue(outcomes[1].startswith("refused: ") and "is approved by the customer: only a version sent"
                        in outcomes[1], outcomes)
        version.refresh_from_db()
        self.assertEqual((version.status, version.decided_by), ("approved", "Mr Rao"))

    def test_with_the_lock_taken_away_the_rejection_overwrites_the_approval(self):
        from unittest import mock

        from apps.core import models as core_models

        version = self.scenario()
        with mock.patch.object(core_models, "lock_rows", lambda *rows, **kwargs: None):
            outcomes = stale_behind_a_lock(*self.both(version))
        self.assertEqual(outcomes, ["done", "done"], outcomes)
        version.refresh_from_db()
        self.assertEqual((version.status, version.decided_by), ("rejected", "Ms Iyer"))


