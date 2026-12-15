"""
Payroll's go-live outputs (g21 items 1 to 4): the employee's bank and
return details, the run's bank file and its one payment, the payslip on
paper and the employee's own payslips, and advances recovered by the runs.

Bank file, June 2026: E1 12,000.00, E2 8,450.50, E3 3,375.00, a total of
23,825.50; E2's transfer comes back, and 8,450.50 is owed again.

Advance of 5,000 given on 20 May, 2,000 a run from June: June, July and
August take 2,000, 2,000 and 1,000. A leaver earning 3,000 with 360 of
tax (12%) has half, 1,500.00, less 360.00 = 1,140.00 of room under the
deduction cap: 1,140.00 is taken and 3,860.00 stays owed on the advance.
(worked in scratchpad/calc_fix_people/scenarios.py)
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, Payment, PaymentDirection

from .advances import SalaryAdvance
from .bank_file import SalaryTransferFile
from .pay_details import EmployeePayDetails
from .models import Employee, EmploymentStatus
from .payroll import ComponentBasis, ComponentKind, PayComponent, PayslipLine
from .tests_payroll import PayrollTestCase

D = datetime.date
JUNE = (D(2026, 6, 1), D(2026, 6, 30))


class OutputsTestCase(PayrollTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.advances = Account.objects.create(code="1300", name="Employee advances", account_type=AccountType.ASSET)
        self.recovery = PayComponent.objects.create(
            code="ADV", name="Advance recovered", kind=ComponentKind.DEDUCTION, basis=ComponentBasis.FIXED,
            liability_account=self.advances, sequence=80)

    def as_role(self, role, employee=None):
        user = User.objects.create_user(f"{role.replace(' ', '_')}-{User.objects.count()}")
        user.groups.add(Group.objects.get(name=role))
        if employee is not None:
            employee.user = user
            employee.save()
        client = APIClient()
        client.force_authenticate(user)
        return client

    def banked(self, person):
        details = EmployeePayDetails.objects.create(employee=person, account_holder=f"{person.employee_number} Das",
                                                    account_number=f"3001{person.pk:08d}", ifsc="SBIN0001234")
        # Checked against the person's passbook by somebody other than whoever entered it (g101): the salary file
        # pays no account that is not.
        EmployeePayDetails.objects.filter(pk=details.pk).update(confirmed_at=timezone.now())
        details.refresh_from_db()
        return details

    def money(self, party, amount, counterpart=None, direction=PaymentDirection.DISBURSEMENT, day=JUNE[1], post=True):
        payment = Payment.objects.create(party=party, direction=direction, payment_date=day, amount=Decimal(amount),
                                         currency=self.usd, bank_account=self.bank,
                                         counterpart_account=counterpart or self.net_pay)
        if post:
            payment.post()
        return payment

    def june(self, *people):
        run = self.pay_run(*JUNE, pay_date=JUNE[1])
        run.calculate(employees=list(people) or None)
        run.post()
        return run


class PayDetailsTests(OutputsTestCase):
    def test_the_shapes_are_refused(self):
        person = self.employee("E1")
        for fields, said in [({"ifsc": "SBIN012345"}, "is not an IFSC"), ({"ifsc": "SBIN1234567"}, "is not an IFSC"),
                             ({"pan": "ABCDE1234"}, "is not a PAN"), ({"account_number": "12345"}, "nine to eighteen"),
                             ({"account_holder": ""}, "all three")]:
            values = {"account_holder": "E1 Das", "account_number": "300100001111", "ifsc": "SBIN0001234", **fields}
            with self.subTest(fields), self.assertRaisesMessage(ValidationError, said):
                EmployeePayDetails.objects.create(employee=person, **values)
        kept = EmployeePayDetails.objects.create(employee=person, account_holder="E1 Das", account_number="3001 0000 1111",
                                                 ifsc="sbin0001234", pan="abcde1234f")
        self.assertEqual((kept.account_number, kept.ifsc, kept.pan), ("300100001111", "SBIN0001234", "ABCDE1234F"))

    def test_only_those_who_run_payroll_read_them(self):
        person = self.employee("E1")
        self.banked(person)
        for role in ("Payroll Officer", "Controller"):
            self.assertEqual(self.as_role(role).get("/api/hr/pay-details/").status_code, 200, role)
        for role in ("HR Admin", "Line Manager", "Employee Self Service"):
            self.assertEqual(self.as_role(role).get("/api/hr/pay-details/").status_code, 403, role)
        manager = self.as_role("Line Manager")
        self.assertNotIn(b"300100", manager.get(f"/api/hr/employees/{person.pk}/").content)

    def test_entered_by_payroll_and_refused_in_words(self):
        person = self.employee("E1")
        officer = self.as_role("Payroll Officer")
        refused = officer.post("/api/hr/pay-details/", {"employee": person.pk, "account_holder": "E1 Das",
                                                        "account_number": "300100001111", "ifsc": "SBIN1234"},
                               format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("is not an IFSC", refused.content.decode())
        made = officer.post("/api/hr/pay-details/", {"employee": person.pk, "account_holder": "E1 Das",
                                                     "account_number": "300100001111", "ifsc": "SBIN0001234"},
                            format="json")
        self.assertEqual(made.status_code, 201, made.content)


class BankFileTests(OutputsTestCase):
    def setUp(self):
        super().setUp()
        self.people = [self.employee(code) for code in ("E1", "E2", "E3")]
        for person, amount in zip(self.people, ("12000", "8450.50", "3375")):
            self.pay(person, self.salary, amount)
        self.paid_run = self.june()

    def test_refused_while_anybody_lacks_bank_details_naming_them(self):
        self.banked(self.people[0])
        with self.assertRaisesMessage(ValidationError, "No bank account on E2, E3"):
            SalaryTransferFile.prepare(self.paid_run)

    def test_one_row_a_slip_the_total_and_one_payment_that_settles_them(self):
        for person in self.people:
            self.banked(person)
        made = SalaryTransferFile.prepare(self.paid_run)
        lines = made.text.splitlines()
        self.assertEqual(lines[0], "Beneficiary name,Account number,IFSC,Amount,Narration")
        self.assertEqual(lines[2], f"E2 Das,3001{self.people[1].pk:08d},SBIN0001234,8450.50,Salary Jun 2026")
        self.assertEqual(lines[-1], "Total,,,23825.50,3 transfers")
        self.assertEqual(made.total, Decimal("23825.50"))
        bank = self.people[0].party
        for wrong, said in [(self.money(bank, "23825.00"), "totals 23825.50"),
                            (self.money(bank, "23825.50", direction=PaymentDirection.RECEIPT), "not money received"),
                            (self.money(bank, "23825.50", counterpart=self.wages), "not net pay payable")]:
            with self.subTest(said), self.assertRaisesMessage(ValidationError, said):
                made.mark_paid(wrong)
            wrong.void(on_date=D(2026, 7, 1))
        paid = self.money(bank, "23825.50")
        made.mark_paid(paid)
        self.assertEqual(self.paid_run.unpaid_net(), Decimal("0"))
        self.assertEqual(self.balance(self.net_pay), Decimal("0.00"))
        with self.assertRaisesMessage(ValidationError, "already been paid"):
            self.paid_run.void(on_date=D(2026, 7, 1))
        # One transfer comes back: that slip alone is owed again.
        row = made.rows.get(payslip__employee=self.people[1])
        short = self.money(self.people[1].party, "8450.00", direction=PaymentDirection.RECEIPT)
        with self.assertRaisesMessage(ValidationError, "The receipt is 8450.00"):
            row.return_transfer(short)
        short.void(on_date=D(2026, 7, 1))
        receipt = self.money(self.people[1].party, "8450.50", direction=PaymentDirection.RECEIPT)
        row.return_transfer(receipt)
        self.assertEqual([slip.is_paid() for slip in self.paid_run.payslips.order_by("employee__employee_number")],
                         [True, False, True])
        self.assertEqual(self.paid_run.unpaid_net(), Decimal("8450.50"))
        self.assertEqual(self.balance(self.net_pay), Decimal("-8450.50"))
        twice = self.money(self.people[1].party, "8450.50", direction=PaymentDirection.RECEIPT)
        with self.assertRaisesMessage(ValidationError, "already been returned"):
            row.return_transfer(twice)
        twice.void(on_date=D(2026, 7, 1))
        # Written again, the file holds only what is still owed.
        again = SalaryTransferFile.prepare(self.paid_run)
        self.assertEqual([r.payslip.employee.employee_number for r in again.rows.all()], ["E2"])
        # The file's payment is not voided under the return (review RP2).
        with self.assertRaisesMessage(ValidationError, "Void those receipts first"):
            paid.void(on_date=D(2026, 7, 1))
        # The receipt voided: the transfer went through after all.
        again.delete()
        receipt.void(on_date=D(2026, 7, 1))
        self.assertTrue(self.paid_run.payslips.get(employee=self.people[1]).is_paid())
        # The payment voided: every slip it paid is owed again.
        paid.void(on_date=D(2026, 7, 1))
        self.assertEqual(self.paid_run.unpaid_net(), Decimal("23825.50"))

    def test_the_run_list_asks_whether_each_slip_is_paid_in_one_query_for_them_all(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def paid_by_a_file(run):
            for person in run.payslips.values_list("employee", flat=True):
                EmployeePayDetails.objects.get_or_create(employee_id=person, defaults={
                    "account_holder": "Das", "account_number": f"3001{person:08d}", "ifsc": "SBIN0001234",
                    "confirmed_at": timezone.now()})
            made = SalaryTransferFile.prepare(run)
            made.mark_paid(self.money(self.people[0].party, made.total, day=run.pay_date))

        controller = self.as_role("Controller")
        paid_by_a_file(self.paid_run)

        def reads(run):
            with CaptureQueriesContext(connection) as seen:
                self.assertEqual(controller.get(f"/api/hr/pay-runs/{run.pk}/").status_code, 200)
            return len(seen)

        for code in ("E4", "E5", "E6"):
            self.pay(self.employee(code), self.salary, "1000")
        july = self.pay_run(D(2026, 7, 1), D(2026, 7, 31), pay_date=D(2026, 7, 31))
        july.calculate()
        july.post()
        paid_by_a_file(july)
        reads(july)  # The login's permissions are read once, on its first request.
        # Three slips or six, each paid by a file: the same reads.
        self.assertEqual(reads(july), reads(self.paid_run))

    def owed_and_unpaid(self):
        return -self.balance(self.net_pay), self.paid_run.unpaid_net()

    def test_net_pay_payable_foots_to_the_slips_in_every_order_of_void_return_and_repay(self):
        """Review RP2 and RP3: E2's 8,450.50 comes back; each way of undoing it leaves the books and slips agreed."""
        for person in self.people:
            self.banked(person)
        made = SalaryTransferFile.prepare(self.paid_run)
        paid = self.money(self.people[0].party, "23825.50")
        made.mark_paid(paid)
        row = made.rows.get(payslip__employee=self.people[1])
        receipt = self.money(self.people[1].party, "8450.50", direction=PaymentDirection.RECEIPT)
        row.return_transfer(receipt)
        self.assertEqual(self.owed_and_unpaid(), (Decimal("8450.50"), Decimal("8450.50")))
        # E2 paid by a payment of their own: the receipt is not voided under it.
        own = self.money(self.people[1].party, "8450.50")
        self.paid_run.payslips.get(employee=self.people[1]).pay(own)
        self.assertEqual(self.owed_and_unpaid(), (Decimal("0.00"), Decimal("0")))
        with self.assertRaisesMessage(ValidationError, "paid again since the transfer came back"):
            receipt.void(on_date=D(2026, 7, 1))
        # Their own payment voided, then the receipt: the slip is the file's again, paid once.
        own.void(on_date=D(2026, 7, 1))
        self.assertEqual(self.owed_and_unpaid(), (Decimal("8450.50"), Decimal("8450.50")))
        receipt.void(on_date=D(2026, 7, 1))
        self.assertEqual(self.owed_and_unpaid(), (Decimal("0.00"), Decimal("0")))
        self.assertEqual(self.paid_run.payslips.get(employee=self.people[1]).payment_id, paid.pk)
        # And now the file's payment can go: everyone is owed again, and the books say so.
        paid.void(on_date=D(2026, 7, 1))
        self.assertEqual(self.owed_and_unpaid(), (Decimal("23825.50"), Decimal("23825.50")))

    def test_a_file_whose_payment_was_voided_reads_unpaid(self):
        """Review RP6: the file still names its payment; the screen reads whether it pays anybody."""
        for person in self.people:
            self.banked(person)
        made = SalaryTransferFile.prepare(self.paid_run)
        paid = self.money(self.people[0].party, "23825.50")
        made.mark_paid(paid)
        controller = self.as_role("Controller")
        read = lambda: controller.get(f"/api/hr/salary-files/{made.pk}/").json()
        self.assertEqual((read()["paid"], read()["payment_voided"]), (True, False))
        paid.void(on_date=D(2026, 7, 1))
        self.assertEqual((read()["paid"], read()["payment_voided"]), (False, True))

    def test_written_by_payroll_and_paid_by_whoever_posts_payroll(self):
        for person in self.people:
            self.banked(person)
        officer, controller = self.as_role("Payroll Officer"), self.as_role("Controller")
        made = officer.post("/api/hr/salary-files/", {"run": self.paid_run.pk}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        number = made.json()["id"]
        text = officer.get(f"/api/hr/salary-files/{number}/csv/")
        self.assertEqual((text.status_code, text["X-Total-Amount"]), (200, "23825.50"))
        paid = self.money(self.people[0].party, "23825.50")
        self.assertEqual(officer.post(f"/api/hr/salary-files/{number}/mark_paid/", {"payment": paid.pk},
                                      format="json").status_code, 403)
        response = controller.post(f"/api/hr/salary-files/{number}/mark_paid/", {"payment": paid.pk}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.paid_run.unpaid_net(), Decimal("0"))


class PayslipsOnPaperTests(OutputsTestCase):
    def test_the_payslip_prints_and_each_employee_reads_only_their_own(self):
        mine, theirs = self.employee("E1"), self.employee("E2")
        self.pay(mine, self.salary, "12000")
        self.pay(theirs, self.salary, "9000")
        run = self.june()
        later = self.pay_run(D(2026, 7, 1), D(2026, 7, 31), pay_date=D(2026, 7, 31))
        later.calculate()
        slip, other = run.payslips.get(employee=mine), run.payslips.get(employee=theirs)
        printed = self.as_role("Payroll Officer").get(f"/api/hr/payslips/{slip.pk}/pdf/")
        self.assertEqual((printed.status_code, printed["Content-Type"], printed.content[:4]),
                         (200, "application/pdf", b"%PDF"))
        me = self.as_role("Employee Self Service", employee=mine)
        listed = me.get("/api/hr/my-payslips/")
        self.assertEqual([(row["employee"], row["net"]) for row in listed.json()], [("E1", "12000.00")])
        self.assertEqual(me.get(f"/api/hr/my-payslips/{other.pk}/").status_code, 404)
        self.assertEqual(me.get(f"/api/hr/my-payslips/{other.pk}/pdf/").status_code, 404)
        own = me.get(f"/api/hr/my-payslips/{slip.pk}/pdf/")
        self.assertEqual((own.status_code, own.content[:4]), (200, b"%PDF"))
        self.assertEqual(me.get(f"/api/hr/payslips/{other.pk}/").status_code, 403)
        nobody = self.as_role("Employee Self Service").get("/api/hr/my-payslips/")
        self.assertEqual((nobody.status_code, nobody.json()), (200, []))
        self.assertEqual(self.as_role("Line Manager", employee=self.employee("E9")).get(
            "/api/hr/my-payslips/").status_code, 403)


class AdvancesTests(OutputsTestCase):
    def setUp(self):
        super().setUp()
        self.person = self.employee("A1")
        self.pay(self.person, self.salary, "12000")

    def give(self, amount="5000", instalment="2000", person=None, counterpart=None):
        person = person or self.person
        payment = self.money(person.party, amount, counterpart=counterpart or self.advances, day=D(2026, 5, 20))
        return SalaryAdvance.objects.create(employee=person, payment=payment, component=self.recovery,
                                            amount=Decimal(amount), instalment=Decimal(instalment),
                                            recover_from=D(2026, 6, 1))

    def month(self, number, post=True):
        first = D(2026, number, 1)
        last = (first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
        run = self.pay_run(first, last, pay_date=last)
        run.calculate()
        if post:
            run.post()
        return run

    def recovered_on(self, run, person=None):
        return [line.amount for line in PayslipLine.objects.filter(payslip__run=run, advance__isnull=False,
                                                                   payslip__employee=person or self.person)]

    def test_what_is_given_must_have_been_paid_out_to_them_against_the_receivable(self):
        other = self.employee("A2")
        for build, said in [
                (lambda: SalaryAdvance.objects.create(
                    employee=self.person, payment=self.money(other.party, "5000", counterpart=self.advances),
                    component=self.recovery, amount=Decimal("5000"), instalment=Decimal("2000"),
                    recover_from=D(2026, 6, 1)), "not A1"),
                (lambda: self.give(counterpart=self.wages), "would never meet"),
                (lambda: SalaryAdvance.objects.create(
                    employee=self.person, payment=self.money(self.person.party, "4000", counterpart=self.advances),
                    component=self.recovery, amount=Decimal("5000"), instalment=Decimal("2000"),
                    recover_from=D(2026, 6, 1)), "The payment is 4000"),
                (lambda: SalaryAdvance.objects.create(
                    employee=self.person, component=self.recovery, amount=Decimal("5000"),
                    payment=self.money(self.person.party, "5000", counterpart=self.advances, post=False),
                    instalment=Decimal("2000"), recover_from=D(2026, 6, 1)), "nothing was given")]:
            with self.subTest(said), self.assertRaisesMessage(ValidationError, said):
                build()

    def test_recovered_in_instalments_the_balance_derived_and_the_ledger_cleared(self):
        advance = self.give()
        runs = [self.month(n) for n in (6, 7, 8, 9)]
        self.assertEqual([self.recovered_on(run) for run in runs],
                         [[Decimal("2000.00")], [Decimal("2000.00")], [Decimal("1000.00")], []])
        self.assertEqual(advance.balance(), Decimal("0.00"))
        self.assertEqual(self.balance(self.advances), Decimal("0.00"))
        self.assertEqual(runs[0].payslips.get().net(), Decimal("10000.00"))

    def test_a_run_voided_after_it_recovered_gives_the_balance_back_and_only_then_the_advance_voids(self):
        advance = self.give()
        june = self.month(6)
        self.assertEqual(advance.balance(), Decimal("3000.00"))
        self.assertEqual(self.balance(self.advances), Decimal("3000.00"))
        with self.assertRaisesMessage(ValidationError, "Void that run first"):
            advance.void(on_date=D(2026, 7, 1))
        with self.assertRaisesMessage(ValidationError, "Void that run first"):
            Payment.objects.get(pk=advance.payment_id).void(on_date=D(2026, 7, 1))
        june.void(on_date=D(2026, 7, 1))
        self.assertEqual(advance.balance(), Decimal("5000.00"))
        advance.void(on_date=D(2026, 7, 1))
        self.assertTrue(Payment.objects.get(pk=advance.payment_id).is_voided())
        self.assertEqual(self.balance(self.advances), Decimal("0.00"))
        self.assertEqual(self.recovered_on(self.month(7, post=False)), [])

    def test_never_past_the_deduction_cap_and_a_leaver_owes_the_rest(self):
        self.pay(self.person, self.tax, "12")
        leaver = self.employee("A3", termination_date=D(2026, 6, 30), employment_status=EmploymentStatus.TERMINATED)
        self.pay(leaver, self.salary, "3000")
        self.pay(leaver, self.tax, "12")
        stayer = self.employee("A4")
        self.pay(stayer, self.salary, "3000")
        self.pay(stayer, self.tax, "12")
        advance, theirs = self.give(person=leaver), self.give(person=stayer)
        june = self.month(6)
        self.assertEqual(self.recovered_on(june, leaver), [Decimal("1140.00")])
        self.assertEqual(advance.balance(), Decimal("3860.00"))
        self.assertEqual(self.recovered_on(june, stayer), [Decimal("1140.00")])
        self.assertEqual(theirs.balance(), Decimal("3860.00"))

    def test_recovery_is_credited_where_the_advance_was_given_whatever_the_component_says_now(self):
        """Review RP4: given against 1300; the component re-pointed to 1301; June recovers 2,000 from 1300."""
        advance = self.give()
        moved = Account.objects.create(code="1301", name="Employee advances (new)", account_type=AccountType.ASSET)
        self.recovery.liability_account = moved
        self.recovery.save()
        self.month(6)
        self.assertEqual((self.balance(self.advances), self.balance(moved), advance.balance()),
                         (Decimal("3000.00"), Decimal("0"), Decimal("3000.00")))
        self.assertEqual(advance.receivable_account, self.advances)

    def test_an_instalment_is_a_months_however_many_runs_pay_the_month(self):
        """Review A7, decided 15 October: June in two runs takes 2,000 once; July 2,000 again."""
        advance = self.give()
        runs = []
        for first, last in ((D(2026, 6, 1), D(2026, 6, 15)), (D(2026, 6, 16), D(2026, 6, 30)),
                            (D(2026, 7, 1), D(2026, 7, 31))):
            run = self.pay_run(first, last, pay_date=last)
            run.calculate()
            run.post()
            runs.append(run)
        self.assertEqual([self.recovered_on(run) for run in runs], [[Decimal("2000.00")], [], [Decimal("2000.00")]])
        self.assertEqual(advance.balance(), Decimal("1000.00"))

    def test_an_advance_whose_payment_alone_was_voided_is_owed_nothing(self):
        """Review RP8."""
        advance = self.give()
        Payment.objects.get(pk=advance.payment_id).void(on_date=D(2026, 5, 25))
        self.assertEqual((self.balance(self.advances), advance.balance()), (Decimal("0.00"), Decimal("0.00")))

    def test_given_and_voided_by_whoever_pays_it_out(self):
        payment = self.money(self.person.party, "5000", counterpart=self.advances, day=D(2026, 5, 20))
        officer, controller = self.as_role("Payroll Officer"), self.as_role("Controller")
        given = {"employee": self.person.pk, "payment": payment.pk, "component": self.recovery.pk, "amount": "5000",
                 "instalment": "2000", "recover_from": "2026-06-01"}
        self.assertEqual(officer.post("/api/hr/salary-advances/", given, format="json").status_code, 403)
        made = controller.post("/api/hr/salary-advances/", given, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["balance"], "5000.00")
        number = made.json()["id"]
        self.assertEqual(officer.post(f"/api/hr/salary-advances/{number}/void/", {"on_date": "2026-07-01"},
                                      format="json").status_code, 403)
        voided = controller.post(f"/api/hr/salary-advances/{number}/void/", {"on_date": "2026-07-01"}, format="json")
        self.assertEqual((voided.status_code, voided.json()["voided"]), (200, True))


class ALeaverNoLongerSignsInOrDecides(OutputsTestCase):
    """O300: a leaver's login is off from the day after the leaving date, and nobody who has left decides."""

    def leaver_with_a_login(self, code="E1", password="a-long-pass-phrase-41"):
        person = self.employee(code)
        self.as_role("Stores Manager", person)
        person.user.set_password(password)
        person.user.save()
        return person, password

    def test_a_leavers_login_stops_signing_in_on_the_day_they_go(self):
        # E1, a Stores Manager's login, left on 30 September 2026; on 20 October the login is off.
        person, password = self.leaver_with_a_login()
        person.terminate(datetime.date(2026, 9, 30))
        user = User.objects.get(pk=person.user_id)
        self.assertFalse(user.is_active)
        self.assertFalse(APIClient().login(username=user.username, password=password))

    def test_a_leaving_date_withdrawn_switches_the_login_on_again(self):
        person, password = self.leaver_with_a_login()
        person.terminate(datetime.date(2026, 9, 30))
        person.termination_date, person.employment_status = None, EmploymentStatus.ACTIVE
        person.save()
        self.assertTrue(User.objects.get(pk=person.user_id).is_active)
        self.assertTrue(APIClient().login(username=person.user.username, password=password))

    def test_a_login_another_reason_switched_off_stays_off_when_the_date_is_withdrawn(self):
        person, _ = self.leaver_with_a_login()
        person.user.is_active = False
        person.user.save()
        person.terminate(timezone.localdate() + datetime.timedelta(days=10))
        person.termination_date, person.employment_status = None, EmploymentStatus.ACTIVE
        person.save()
        self.assertFalse(User.objects.get(pk=person.user_id).is_active)

    def test_a_login_an_administrator_switched_off_stays_off_when_a_past_leaving_date_is_withdrawn(self):
        # Review of O300: admin switches the login off; HR sets 30 September (nothing to switch), then withdraws it.
        person, _ = self.leaver_with_a_login()
        person.user.is_active = False
        person.user.save()
        person.terminate(datetime.date(2026, 9, 30))
        person.termination_date, person.employment_status = None, EmploymentStatus.ACTIVE
        person.save()
        self.assertFalse(User.objects.get(pk=person.user_id).is_active)

    def test_the_switch_off_and_on_are_kept_with_who_and_when(self):
        from .models import LeaverLoginSwitch

        person, _ = self.leaver_with_a_login()
        hr = User.objects.create_user("hr-officer")
        person.updated_by = hr
        person.terminate(datetime.date(2026, 9, 30))
        switch = LeaverLoginSwitch.objects.get(user=person.user)
        self.assertEqual((switch.switched_off_by, switch.switched_on_at), (hr, None))
        person.termination_date, person.employment_status = None, EmploymentStatus.ACTIVE
        person.save()
        switch.refresh_from_db()
        self.assertEqual(switch.switched_on_by, hr)
        self.assertIsNotNone(switch.switched_on_at)

    def test_a_leaving_date_to_come_keeps_the_login_until_it_and_ends_it_the_day_after(self):
        from apps.core.models import login_ended

        today = timezone.localdate()
        person, password = self.leaver_with_a_login()
        person.terminate(today)
        self.assertTrue(User.objects.get(pk=person.user_id).is_active)
        self.assertIsNone(login_ended(person.user, today))
        self.assertIn("has left", login_ended(person.user, today + datetime.timedelta(days=1)))
        # The day has come with nobody switching the login off: a session open then ends, and it signs in no more.
        client = APIClient()
        self.assertTrue(client.login(username=person.user.username, password=password))
        self.assertEqual(client.get("/api/inventory/items/").status_code, 200)
        Employee.objects.filter(pk=person.pk).update(termination_date=today - datetime.timedelta(days=1))
        self.assertIn(client.get("/api/inventory/items/").status_code, (401, 403))
        self.assertFalse(APIClient().login(username=person.user.username, password=password))

    def test_a_manager_on_leave_still_decides_their_reports_leave(self):
        # O332: employed that day is enough; On Leave is still on the roll.
        from .models import LeaveRequest, LeaveStatus

        boss, report = self.employee("E2"), self.employee("E1")
        report.manager = boss
        report.save()
        boss.employment_status = EmploymentStatus.ON_LEAVE
        boss.save()
        leave = LeaveRequest.objects.create(employee=report, leave_type="vacation",
                                            start_date=datetime.date(2026, 11, 2), end_date=datetime.date(2026, 11, 3))
        leave.approve(by=boss)
        self.assertEqual(LeaveRequest.objects.get(pk=leave.pk).status, LeaveStatus.APPROVED)

    def test_a_manager_who_has_left_decides_no_leave_hours_or_claims(self):
        from .expenses import ExpenseClaim
        from .models import LeaveRequest
        from .timesheets import Timesheet

        boss, report = self.employee("E2"), self.employee("E1")
        report.manager = boss
        report.save()
        leave = LeaveRequest.objects.create(employee=report, leave_type="vacation",
                                            start_date=datetime.date(2026, 11, 2), end_date=datetime.date(2026, 11, 3))
        boss.terminate(datetime.date(2026, 6, 1))
        with self.assertRaisesMessage(ValidationError, "has left (leaving date 01-06-2026)"):
            leave.approve(by=boss)
        with self.assertRaisesMessage(ValidationError, "has left (leaving date 01-06-2026)"):
            ExpenseClaim(employee=report, purpose="Taxi")._check_decider(boss, as_hr=False)
        with self.assertRaisesMessage(ValidationError, "has left (leaving date 01-06-2026)"):
            Timesheet(employee=report).check_approver(boss)


class WhoARunLeftOffTests(OutputsTestCase):
    """O305: a run names who was employed in its period and has no slip on it."""

    def test_the_forgotten_joiner_is_named_and_the_paid_and_the_gone_are_not(self):
        paid, forgotten = self.employee("E1"), self.employee("ZED9", hire=datetime.date(2026, 6, 16))
        gone = self.employee("OLD1")
        gone.terminate(datetime.date(2026, 5, 31))
        self.employee("NEW1", hire=datetime.date(2026, 7, 1))
        self.pay(paid, self.salary, "5000")
        run = self.pay_run()
        said = self.as_role("Payroll Officer").post(f"/api/hr/pay-runs/{run.pk}/calculate/", {}, format="json")
        self.assertEqual(said.status_code, 200, said.content)
        self.assertEqual([row["employee_number"] for row in said.json()["skipped"]], ["ZED9"])
        self.assertEqual(run.skipped(), [forgotten])

    def test_a_run_for_some_names_only_the_chosen_with_no_pay_set_up(self):
        """
        O365: worked out for E1 alone, the run names nobody: E2 has a pay row of 5,000 and ZED9 none, and neither
        was asked for. The answer said "no pay set up for the period" of both. Worked out for everyone, it names
        ZED9 alone, as before.
        """
        paid, other = self.employee("E1"), self.employee("E2")
        forgotten = self.employee("ZED9", hire=datetime.date(2026, 6, 16))
        for person in (paid, other):
            self.pay(person, self.salary, "5000")
        run = self.pay_run()
        officer = self.as_role("Payroll Officer")
        said = officer.post(f"/api/hr/pay-runs/{run.pk}/calculate/", {"employees": [paid.pk]}, format="json")
        self.assertEqual(said.status_code, 200, said.content)
        self.assertEqual([slip["employee"] for slip in said.json()["payslips"]], ["E1"])
        self.assertEqual(said.json()["skipped"], [])
        everyone = officer.post(f"/api/hr/pay-runs/{run.pk}/calculate/", {}, format="json")
        self.assertEqual([row["employee_number"] for row in everyone.json()["skipped"]], ["ZED9"])
        self.assertEqual(run.skipped(), [forgotten])

class APayDateNearItsPeriodTests(OutputsTestCase):
    """O308: a run is posted for a pay date from its period's start to ten days after its end (or today, if late)."""

    def posted(self, pay_date):
        person = self.employee("E1")
        self.pay(person, self.salary, "5000")
        run = self.pay_run(pay_date=pay_date)
        run.calculate()
        return run

    def test_a_typed_year_is_refused(self):
        run = self.posted(datetime.date(2062, 6, 30))
        with self.assertRaisesMessage(ValidationError, "Is the year right?"):
            run.post()

    def test_a_day_before_the_period_is_refused(self):
        run = self.posted(datetime.date(2026, 5, 31))
        with self.assertRaisesMessage(ValidationError, "before the period starts"):
            run.post()

    def test_posted_on_the_last_day_the_tenth_day_after_is_taken_and_the_eleventh_is_not(self):
        from unittest import mock

        with mock.patch("apps.hr.payroll.timezone.localdate", return_value=datetime.date(2026, 6, 30)):
            run = self.posted(datetime.date(2026, 7, 11))
            with self.assertRaisesMessage(ValidationError, "past 2026-07-10"):
                run.post()
            run.pay_date = datetime.date(2026, 7, 10)
            run.save()
            run.post()
        self.assertEqual(run.status, "posted")

    def test_paid_late_the_window_ends_today(self):
        """Review 3: June posted on 23 October: 23 October is taken, 2 November (ten days on) is not."""
        from unittest import mock

        with mock.patch("apps.hr.payroll.timezone.localdate", return_value=datetime.date(2026, 10, 23)):
            run = self.posted(datetime.date(2026, 11, 2))
            with self.assertRaisesMessage(ValidationError, "past 2026-10-23"):
                run.post()
            run.pay_date = datetime.date(2026, 10, 23)
            run.save()
            run.post()
        self.assertEqual(run.status, "posted")

    def test_paid_late_today_is_taken(self):
        run = self.posted(timezone.localdate())
        run.post()
        self.assertEqual(run.status, "posted")


class APeriodClosesWithItsPayRunsPostedTests(OutputsTestCase):
    """O310: hr tells the period's close what it still owes it."""

    def test_june_does_not_close_with_its_run_calculated_and_closes_once_it_is_posted(self):
        from apps.accounting.models import AccountingPeriod

        person = self.employee("E1")
        self.pay(person, self.salary, "5000")
        run = self.pay_run()
        run.calculate()
        june = AccountingPeriod.objects.create(name="June 2026", start_date=datetime.date(2026, 6, 1),
                                               end_date=datetime.date(2026, 6, 30))
        with self.assertRaisesMessage(ValidationError, "1 pay run(s) are still to post or delete"):
            june.close()
        run.post()
        june.close()
        self.assertTrue(AccountingPeriod.objects.get(pk=june.pk).closed)

    def test_a_run_paid_in_july_does_not_hold_june(self):
        from apps.accounting.models import AccountingPeriod

        self.pay_run(pay_date=datetime.date(2026, 7, 7))
        june = AccountingPeriod.objects.create(name="June 2026", start_date=datetime.date(2026, 6, 1),
                                               end_date=datetime.date(2026, 6, 30))
        june.close()
        self.assertTrue(AccountingPeriod.objects.get(pk=june.pk).closed)


class WhoReadsStatutoryNumbersTests(OutputsTestCase):
    """O311: UAN and ESI numbers are served to HR and payroll, not to the floor or a line manager."""

    def test_the_floor_reads_names_and_hr_and_payroll_read_the_numbers(self):
        person = self.employee("E1")
        person.uan, person.esi_number = "100000000001", "2200012345"
        person.save()
        for role in ("Quality Inspector", "Maintenance", "Production Supervisor", "Process Engineer",
                     "Quality Manager", "Line Manager"):
            said = self.as_role(role).get("/api/hr/employees/")
            self.assertEqual(said.status_code, 200, role)
            self.assertNotIn("100000000001", said.content.decode(), role)
            self.assertNotIn("2200012345", said.content.decode(), role)
        for role in ("HR Admin", "Payroll Officer"):
            [row] = self.as_role(role).get("/api/hr/employees/").json()
            self.assertEqual((row["uan"], row["esi_number"]), ("100000000001", "2200012345"), role)


class ALeaversAdvanceLeftIsSettledTests(OutputsTestCase):
    """
    O262. A3 leaves on 30 June on 3,000 with 12% tax (360.00), owing an advance of 5,000: June's final pay
    takes 1,140.00 within the cap, and 3,860.00 stays on the advance. 1,000.00 is paid back on 10 July and the
    Controller writes off the other 2,860.00, each against the final slip and the advance; each voids back.
    Figures: calc_fix_hrlocks/o262.py.
    """

    def setUp(self):
        super().setUp()
        from apps.core.models import Company

        self.loss = Account.objects.create(code="6900", name="Bad debts", account_type=AccountType.EXPENSE)
        Company.objects.update(bad_debt_account=self.loss)
        self.leaver = self.employee("A3", termination_date=D(2026, 6, 30), employment_status=EmploymentStatus.TERMINATED)
        self.pay(self.leaver, self.salary, "3000")
        self.pay(self.leaver, self.tax, "12")
        self.stayer = self.employee("A4")
        self.pay(self.stayer, self.salary, "3000")
        self.advance = self.give(self.leaver)
        self.theirs = self.give(self.stayer)
        self.final = self.pay_run(*JUNE, pay_date=JUNE[1])
        self.final.calculate()
        self.final.post()
        self.slip = self.final.payslips.get(employee=self.leaver)

    def give(self, person):
        payment = self.money(person.party, "5000", counterpart=self.advances, day=D(2026, 5, 20))
        return SalaryAdvance.objects.create(employee=person, payment=payment, component=self.recovery,
                                            amount=Decimal("5000"), instalment=Decimal("2000"),
                                            recover_from=D(2026, 6, 1))

    def owed_by(self, person):
        from apps.accounting.models import JournalLine

        return sum((line.debit - line.credit for line in JournalLine.objects.filter(
            account=self.advances, party=person.party, entry__posted=True)), Decimal("0"))

    def paid_back(self, amount, day=D(2026, 7, 10), person=None, counterpart=None):
        return self.money((person or self.leaver).party, amount, counterpart=counterpart or self.advances,
                          direction=PaymentDirection.RECEIPT, day=day)

    def settle(self, kind, amount, payment=None, slip=None, advance=None, reason="Left the state"):
        from apps.hr.shortfalls import ShortfallSettlement

        return ShortfallSettlement.objects.create(
            payslip=slip or self.slip, advance=advance or self.advance, kind=kind, amount=Decimal(amount),
            payment=payment, reason=reason if kind == "write_off" else "", date=D(2026, 7, 10))

    def test_what_is_left_is_paid_back_then_written_off_through_the_api_and_each_voids_back(self):
        self.assertEqual((self.advance.balance(), self.owed_by(self.leaver)), (Decimal("3860.00"), Decimal("3860.00")))
        controller = self.as_role("Controller")
        payment = self.paid_back("1000.00")
        answer = controller.post("/api/hr/shortfall-settlements/", {
            "payslip": self.slip.pk, "advance": self.advance.pk, "kind": "receipt", "amount": "1000.00",
            "payment": payment.pk}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        self.assertEqual((answer.json()["owed_back"], self.advance.balance(), self.owed_by(self.leaver)),
                         ("2860.00", Decimal("2860.00"), Decimal("2860.00")))
        refused = self.as_role("Payroll Officer").post("/api/hr/shortfall-settlements/", {
            "payslip": self.slip.pk, "advance": self.advance.pk, "kind": "write_off", "amount": "2860.00",
            "reason": "Left the state"}, format="json")
        self.assertEqual(refused.status_code, 403)
        written = controller.post("/api/hr/shortfall-settlements/", {
            "payslip": self.slip.pk, "advance": self.advance.pk, "kind": "write_off", "amount": "2860.00",
            "reason": "Left the state", "date": "2026-07-10"}, format="json")
        self.assertEqual(written.status_code, 201, written.content)
        self.assertEqual((self.advance.balance(), self.owed_by(self.leaver), self.balance(self.loss)),
                         (Decimal("0.00"), Decimal("0.00"), Decimal("2860.00")))
        # The advance and the money that gave it stand while what settled its rest does.
        with self.assertRaisesMessage(ValidationError, "Void that run first"):
            self.advance.void(on_date=D(2026, 7, 10))
        with self.assertRaisesMessage(ValidationError, "Void it before voiding the run"):
            self.final.void(on_date=D(2026, 7, 10))
        # Reversed: the write-off, then the receipt and its payment. Owed again, in full.
        voided = controller.post(f"/api/hr/shortfall-settlements/{written.json()['id']}/void/",
                                 {"on_date": "2026-07-10"}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual((voided.json()["owed_back"], self.owed_by(self.leaver), self.balance(self.loss)),
                         ("2860.00", Decimal("2860.00"), Decimal("0.00")))
        voided = controller.post(f"/api/hr/shortfall-settlements/{answer.json()['id']}/void/",
                                 {"on_date": "2026-07-10"}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        payment.refresh_from_db()
        self.assertEqual((payment.is_voided(), self.advance.balance(), self.owed_by(self.leaver)),
                         (True, Decimal("3860.00"), Decimal("3860.00")))

    def test_an_advance_never_recovered_stands_while_a_write_off_of_it_does(self):
        """Nothing recovered, so only the settlement holds the advance and its payment up."""
        from apps.hr.shortfalls import ShortfallSettlement

        late = self.give(self.leaver)
        late.recover_from = D(2026, 8, 1)
        late.save()
        self.assertEqual(late.balance(), Decimal("5000.00"))
        written = self.settle("write_off", "5000.00", advance=late)
        with self.assertRaisesMessage(ValidationError, "settles what was left of"):
            SalaryAdvance.objects.get(pk=late.pk).void(on_date=D(2026, 7, 10))
        with self.assertRaisesMessage(ValidationError, "settles what was left of it"):
            Payment.objects.get(pk=late.payment_id).void(on_date=D(2026, 7, 10))
        ShortfallSettlement.objects.get(pk=written.pk).void(on_date=D(2026, 7, 10))
        SalaryAdvance.objects.get(pk=late.pk).void(on_date=D(2026, 7, 10))
        self.assertEqual(self.owed_by(self.leaver), Decimal("3860.00"))

    def test_what_it_is_settled_against_and_with_is_checked(self):
        stayers = self.final.payslips.get(employee=self.stayer)
        other = Account.objects.create(code="1390", name="Owed by former employees", account_type=AccountType.ASSET)
        for build, said in [
                (lambda: self.settle("write_off", "3860.01"), "owes 3860.00 on"),
                (lambda: self.settle("write_off", "100.00", advance=self.theirs), "was given to A4 - A4, not A3 - A3"),
                (lambda: self.settle("write_off", "100.00", slip=stayers, advance=self.theirs), "not A4 - A4's final pay"),
                (lambda: self.settle("receipt", "100.00", payment=self.paid_back("100.00", day=D(2026, 6, 29))),
                 "did not pay back on 2026-06-29"),
                (lambda: self.settle("receipt", "100.00", payment=self.paid_back("100.00", counterpart=other)),
                 "would never meet"),
                (lambda: self.settle("receipt", "100.00", payment=self.paid_back("100.00", person=self.stayer)),
                 "not A3"),
                (lambda: self.settle("write_off", "100.00", reason=" "), "says why")]:
            with self.subTest(said), self.assertRaisesMessage(ValidationError, said):
                build()
        self.assertEqual(self.advance.balance(), Decimal("3860.00"))


class AWriteOffReadsItsOwnDocumentsFigureTests(ALeaversAdvanceLeftIsSettledTests):
    """
    O270. A3 owes 3,860.00 of advance X after June, and all 5,000 of advance Y, recovered from August, both
    against 1300; 1,000.00 is paid back and not yet matched. The books show 7,860.00, of which 3,860.00 is X's:
    Y's figure is 4,000.00. A write-off of Y's 5,000 is refused at 4,000.00; 4,000 is written off and the
    1,000 matched to Y. Figures: calc_fix_hrlocks/o270.py.
    """

    def test_a_write_off_is_held_to_its_own_advances_figure_not_the_persons_whole_balance(self):
        late = self.give(self.leaver)
        late.recover_from = D(2026, 8, 1)
        late.save()
        payment = self.paid_back("1000.00")
        self.assertEqual(self.owed_by(self.leaver), Decimal("7860.00"))
        with self.assertRaisesMessage(ValidationError, "the books show 4000.00 still owed, not 5000.00"):
            self.settle("write_off", "5000.00", advance=late)
        self.settle("write_off", "4000.00", advance=late)
        self.settle("receipt", "1000.00", payment=payment, advance=late)
        late = SalaryAdvance.objects.get(pk=late.pk)
        self.assertEqual((late.balance(), self.advance.balance(), self.owed_by(self.leaver)),
                         (Decimal("0.00"), Decimal("3860.00"), Decimal("3860.00")))

    # The parent's tests run once, there.
    test_what_is_left_is_paid_back_then_written_off_through_the_api_and_each_voids_back = None
    test_an_advance_never_recovered_stands_while_a_write_off_of_it_does = None
    test_what_it_is_settled_against_and_with_is_checked = None


class AStrayDebitIsNoDocumentsDebtTests(ALeaversAdvanceLeftIsSettledTests):
    """
    O372. A3 owes 3,860.00 of advance X after June, against 1300. On 5 July 500.00 is paid out to A3 against
    1300 with no advance recording it, and on 10 July 1,000.00 is paid back and not yet matched. The books
    show 3,360.00; X's figure is 3,860.00 - 1,000.00 = 2,860.00, the stray 500.00 no document's debt.
    Figures: calc_g32_o372/o372.py.
    """

    def setUp(self):
        super().setUp()
        self.stray = self.money(self.leaver.party, "500.00", counterpart=self.advances, day=D(2026, 7, 5))
        self.unmatched = self.paid_back("1000.00")

    def written_off(self):
        from apps.hr.shortfalls import ShortfallSettlement

        return ShortfallSettlement.objects.filter(kind="write_off", voided_at__isnull=True)

    def test_a_stray_debit_does_not_raise_what_may_be_written_off(self):
        self.assertEqual(self.owed_by(self.leaver), Decimal("3360.00"))
        with self.assertRaisesMessage(ValidationError, "the books show 2860.00 still owed, not 3360.00"):
            self.settle("write_off", "3360.00")
        with self.assertRaisesMessage(ValidationError, "the books show 2860.00 still owed, not 2860.01"):
            self.settle("write_off", "2860.01")
        # A part, then the rest: 860.00 is left to give up on, not 1,360.00.
        self.settle("write_off", "2000.00")
        with self.assertRaisesMessage(ValidationError, "the books show 860.00 still owed, not 860.01"):
            self.settle("write_off", "860.01")
        self.settle("write_off", "860.00")
        self.settle("receipt", "1000.00", payment=self.unmatched)
        self.assertEqual((self.advance.balance(), self.owed_by(self.leaver), self.balance(self.loss)),
                         (Decimal("0.00"), Decimal("500.00"), Decimal("2860.00")))

    def test_without_a_stray_the_whole_figure_goes_and_a_stray_alone_lowers_nothing(self):
        from apps.hr.shortfalls import ShortfallSettlement

        bounced = Payment.objects.get(pk=self.unmatched.pk)
        bounced.void(on_date=D(2026, 7, 10))
        self.assertEqual(self.owed_by(self.leaver), Decimal("4360.00"))
        with self.assertRaisesMessage(ValidationError, "owes 3860.00 on"):
            self.settle("write_off", "3860.01")
        written = self.settle("write_off", "3860.00")
        ShortfallSettlement.objects.get(pk=written.pk).void(on_date=D(2026, 7, 10))
        Payment.objects.get(pk=self.stray.pk).void(on_date=D(2026, 7, 10))
        self.assertEqual(self.owed_by(self.leaver), Decimal("3860.00"))
        self.settle("write_off", "3860.00")
        self.assertEqual((self.advance.balance(), self.owed_by(self.leaver), self.balance(self.loss)),
                         (Decimal("0.00"), Decimal("0.00"), Decimal("3860.00")))

    def test_through_the_api_and_back_each_void_reads_the_documents_again(self):
        controller = self.as_role("Controller")

        def write_off(amount):
            return controller.post("/api/hr/shortfall-settlements/", {
                "payslip": self.slip.pk, "advance": self.advance.pk, "kind": "write_off", "amount": amount,
                "reason": "Left the state", "date": "2026-07-10"}, format="json")

        refused = write_off("3360.00")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("the books show 2860.00 still owed, not 3360.00", refused.content.decode())
        written = write_off("2860.00")
        self.assertEqual(written.status_code, 201, written.content)
        self.assertEqual((self.advance.balance(), self.owed_by(self.leaver)), (Decimal("1000.00"), Decimal("500.00")))
        refused = write_off("0.01")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("the books show 0.00 still owed, not 0.01", refused.content.decode())
        # The write-off voided: 2,860.00 may go again, not 3,360.00.
        voided = controller.post(f"/api/hr/shortfall-settlements/{written.json()['id']}/void/",
                                 {"on_date": "2026-07-10"}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual((self.advance.balance(), self.owed_by(self.leaver)), (Decimal("3860.00"), Decimal("3360.00")))
        self.assertEqual(write_off("3360.00").status_code, 400)
        written = write_off("2860.00")
        self.assertEqual(written.status_code, 201, written.content)
        # The 1,000.00 bounced: 1,000.00 more may go, which is all X has left.
        Payment.objects.get(pk=self.unmatched.pk).void(on_date=D(2026, 7, 10))
        self.assertEqual(self.owed_by(self.leaver), Decimal("1500.00"))
        self.assertEqual(write_off("1000.01").status_code, 400)
        self.assertEqual(write_off("1000.00").status_code, 201)
        self.assertEqual((self.advance.balance(), self.owed_by(self.leaver), self.balance(self.loss),
                          self.written_off().count()),
                         (Decimal("0.00"), Decimal("500.00"), Decimal("3860.00"), 2))

    # The parent's tests run once, there.
    test_what_is_left_is_paid_back_then_written_off_through_the_api_and_each_voids_back = None
    test_an_advance_never_recovered_stands_while_a_write_off_of_it_does = None
    test_what_it_is_settled_against_and_with_is_checked = None


class ALeaverNoRunPaidSettlesTheirAdvanceTests(ALeaversAdvanceLeftIsSettledTests):
    """
    O262's reverse path. E5 is given 5,000 on 20 May, recovered from June, and leaves on 25 May: no run ever
    pays them, so there is no final slip and all 5,000 is owed. 2,000.00 is paid back on 1 June and the other
    3,000.00 written off, each naming the advance and no slip, dated no earlier than the leaving day, the
    person held as a receipt from them holds them; each voids back. Figures: calc_fix_hrlocks/o262b.py.
    """

    def setUp(self):
        super().setUp()
        self.gone = self.employee("E5", termination_date=D(2026, 5, 25), employment_status=EmploymentStatus.TERMINATED)
        self.owing = self.give(self.gone)

    test_what_is_left_is_paid_back_then_written_off_through_the_api_and_each_voids_back = None
    test_an_advance_never_recovered_stands_while_a_write_off_of_it_does = None
    test_what_it_is_settled_against_and_with_is_checked = None

    def test_paid_back_and_written_off_without_a_slip_through_the_api_and_each_voids_back(self):
        controller = self.as_role("Controller")
        payment = self.paid_back("2000.00", day=D(2026, 6, 1), person=self.gone)
        answer = controller.post("/api/hr/shortfall-settlements/", {
            "advance": self.owing.pk, "kind": "receipt", "amount": "2000.00", "payment": payment.pk}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        self.assertEqual((answer.json()["employee"], answer.json()["payslip"], answer.json()["owed_back"]),
                         ("E5", None, "3000.00"))
        written = controller.post("/api/hr/shortfall-settlements/", {
            "advance": self.owing.pk, "kind": "write_off", "amount": "3000.00", "reason": "Cannot be traced",
            "date": "2026-06-01"}, format="json")
        self.assertEqual(written.status_code, 201, written.content)
        self.assertEqual((self.owing.balance(), self.owed_by(self.gone), self.balance(self.loss)),
                         (Decimal("0.00"), Decimal("0.00"), Decimal("3000.00")))
        with self.assertRaisesMessage(ValidationError, "settles what was left of"):
            SalaryAdvance.objects.get(pk=self.owing.pk).void(on_date=D(2026, 6, 1))
        for made in (written, answer):
            voided = controller.post(f"/api/hr/shortfall-settlements/{made.json()['id']}/void/",
                                     {"on_date": "2026-06-01"}, format="json")
            self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual((self.owing.balance(), self.owed_by(self.gone), self.balance(self.loss)),
                         (Decimal("5000.00"), Decimal("5000.00"), Decimal("0.00")))

    def test_without_a_slip_only_for_someone_gone_whom_no_run_paid_and_not_before_they_left(self):
        from apps.hr.shortfalls import ShortfallSettlement

        def without_a_slip(advance, kind="write_off", amount="100.00", payment=None):
            return ShortfallSettlement.objects.create(advance=advance, kind=kind, amount=Decimal(amount),
                                                      payment=payment, reason="Gone", date=D(2026, 6, 1))

        for build, said in [
                (lambda: without_a_slip(self.owing, kind="receipt", payment=self.paid_back(
                    "100.00", day=D(2026, 5, 24), person=self.gone)), "did not pay back on 2026-05-24"),
                (lambda: without_a_slip(self.owing, amount="5000.01"), "owes 5000.00 on"),
                (lambda: without_a_slip(self.theirs), "A4 - A4 has not left"),
                (lambda: without_a_slip(self.advance), "settle what is left of"),
                (lambda: ShortfallSettlement.objects.create(kind="write_off", amount=Decimal("1"), reason="x"),
                 "Say which final slip, or which advance")]:
            with self.subTest(said), self.assertRaisesMessage(ValidationError, said):
                build()
        self.assertEqual(self.owing.balance(), Decimal("5000.00"))


class AStrandedSalaryPaymentTests(OutputsTestCase):
    """
    O383, ThePayrollLocks' void-first order in sequence (/home/user/work/calc_g43_people/calc.py): June's net
    23,825.50 paid by the bank file; E2's 8,450.50 comes back (receipt R), E2 is paid 8,450.50 again (own), R is
    voided (the transfer went through after all, the slip is paid by the file), and own's application is refused:
    own stands on net pay payable, Dr 8,450.50. The Controller, who pays the pay, finds it among the payments
    applied to nothing, and only it, and voids it: 0.00. Before, every salary payment read as applied to nothing.
    """

    def setUp(self):
        super().setUp()
        self.people = [self.employee(code) for code in ("E1", "E2", "E3")]
        for person, amount in zip(self.people, ("12000", "8450.50", "3375")):
            self.pay(person, self.salary, amount)
            self.banked(person)
        self.paid_run = self.june()

    def test_the_controller_finds_the_payment_a_refused_application_left_and_voids_it(self):
        made = SalaryTransferFile.prepare(self.paid_run)
        made.mark_paid(self.money(self.people[0].party, "23825.50"))
        row = made.rows.get(payslip__employee=self.people[1])
        receipt = self.money(self.people[1].party, "8450.50", direction=PaymentDirection.RECEIPT)
        row.return_transfer(receipt)
        own = self.money(self.people[1].party, "8450.50")
        slip = self.paid_run.payslips.get(employee=self.people[1])
        receipt.void(on_date=D(2026, 7, 1))
        with self.assertRaisesMessage(ValidationError, "already been paid"):
            slip.pay(own)
        self.assertEqual((self.paid_run.unpaid_net(), self.balance(self.net_pay)), (Decimal("0"), Decimal("8450.50")))
        controller = self.as_role("Controller")
        listed = controller.get("/api/accounting/payments/", {"unapplied": "true"})
        self.assertEqual(listed.status_code, 200, listed.content)
        rows = listed.json()["results"] if isinstance(listed.json(), dict) else listed.json()
        # The file's 23,825.50 settles the run: not applied to nothing. Only own is.
        self.assertEqual([(r["id"], r["amount"]) for r in rows], [(own.pk, "8450.50")])
        voided = controller.post(f"/api/accounting/payments/{own.pk}/void/", {"date": "2026-07-01"}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual((self.paid_run.unpaid_net(), self.balance(self.net_pay)), (Decimal("0"), Decimal("0.00")))
        listed = controller.get("/api/accounting/payments/", {"unapplied": "true"}).json()
        self.assertEqual(listed["results"] if isinstance(listed, dict) else listed, [])
        # The Payroll Officer works the pay out and neither reads nor voids the ledger's payments.
        self.assertEqual(self.as_role("Payroll Officer").get("/api/accounting/payments/").status_code, 403)
