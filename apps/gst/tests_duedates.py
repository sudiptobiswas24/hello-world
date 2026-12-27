"""
The statutory calendar (duedates.py): each due in a span, with what is unfiled or unpaid for it, read from the records
that say so. Figures from calc_w3-gst/part2.py and calendar.py:

  November 2026, read on 12 Nov: TCS and TDS for October due 7 Nov, GSTR-1 for October 11 Nov, GSTR-3B 20 Nov.
    1,000 deducted 15 Oct and not paid: late, 5 days; paid on 12 Nov: done; its challan voided: late again.
    GSTR-1 October not recorded: late, 1 day; recorded: done. GSTR-3B: open, not yet due.
  December 2026, read on 12 Nov: November's TDS, TCS, GSTR-1 and GSTR-3B (the month not over), advance tax 15 Dec
    (75%, not kept here), GSTR-9 and 9C for 2025-26 on 31 Dec.

Refusals first: a span backwards or of more than a year; a clerk reading it. And the s.234E fee on 24Q and 27EQ,
whose statements this module reads for accounting (calc_w3-gst/fees_other_forms.py).
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.gst import GstReturnFiled
from apps.accounting.tds import TdsStatement
from apps.hr.tests_salary_tax import SalaryTaxTestCase
from apps.hr.tests_statutory import JUNE, StatutoryTestCase
from apps.purchasing.tds import fee_owed
from apps.purchasing.tests_tds_charges import ChargesCase
from apps.sales.tests_tcs import TcsTestCase

from .duedates import calendar

D = datetime.date
READ_ON = D(2026, 11, 12)


def by_obligation(rows):
    return {row["obligation"]: row for row in rows}


class RefusalTests(ChargesCase):
    def test_a_span_runs_forward_and_for_at_most_a_year(self):
        with self.assertRaisesMessage(ValidationError, "from a day to a later one"):
            calendar(D(2026, 11, 30), D(2026, 11, 1))
        with self.assertRaisesMessage(ValidationError, "at most a year"):
            calendar(D(2026, 1, 1), D(2027, 6, 30))


class NovemberTests(ChargesCase):
    def test_each_due_says_what_is_left_for_it(self):
        deduction = self.deducted("1000", D(2026, 10, 15))
        rows = calendar(D(2026, 11, 1), D(2026, 11, 30), as_of=READ_ON)
        self.assertEqual([(row["due_on"], row["obligation"]) for row in rows],
                         [(D(2026, 11, 7), "tcs_deposit"), (D(2026, 11, 7), "tds_deposit"),
                          (D(2026, 11, 11), "gstr1"), (D(2026, 11, 20), "gstr3b")])
        found = by_obligation(rows)
        self.assertEqual((found["tds_deposit"]["state"], found["tds_deposit"]["outstanding"]), ("late", 1000))
        self.assertEqual(found["tds_deposit"]["detail"], "1 of 1 deduction(s) from bills not paid over: 1,000.00; "
                                                         "5 day(s) past its due date")
        self.assertEqual((found["tcs_deposit"]["state"], found["tcs_deposit"]["detail"]), ("done", "Nothing collected"))
        self.assertEqual((found["gstr1"]["state"], found["gstr1"]["detail"]),
                         ("late", "Not filed; 1 day(s) past its due date"))
        self.assertEqual((found["gstr3b"]["state"], found["gstr3b"]["detail"]), ("open", "Not filed"))

        challan = self.pay(deduction, READ_ON)
        GstReturnFiled.objects.create(return_name="gstr1", period="2026-10", filed_on=READ_ON, arn="AA271026000001")
        found = by_obligation(calendar(D(2026, 11, 1), D(2026, 11, 30), as_of=READ_ON))
        self.assertEqual((found["tds_deposit"]["state"], found["tds_deposit"]["detail"]),
                         ("done", "All 1 deduction(s) from bills paid over"))
        self.assertEqual((found["gstr1"]["state"], found["gstr1"]["detail"]),
                         ("done", "Filed on 12 Nov 2026, ARN AA271026000001"))

        # The reverse: the challan voided, the month's tax reads unpaid again.
        challan.void(on_date=READ_ON)
        found = by_obligation(calendar(D(2026, 11, 1), D(2026, 11, 30), as_of=READ_ON))
        self.assertEqual(found["tds_deposit"]["state"], "late")

    def test_a_month_not_over_and_the_yearly_dues(self):
        found = by_obligation(calendar(D(2026, 12, 1), D(2026, 12, 31), as_of=READ_ON))
        self.assertEqual(sorted(found), ["advance_tax", "gstr1", "gstr3b", "gstr9", "gstr9c", "tcs_deposit",
                                         "tds_deposit"])
        self.assertEqual((found["gstr1"]["due_on"], found["gstr1"]["state"], found["gstr1"]["detail"]),
                         (D(2026, 12, 11), "open", "The month is not over"))
        self.assertEqual((found["tds_deposit"]["state"], found["tds_deposit"]["detail"]),
                         ("open", "The month is not over; nothing deducted"))
        self.assertEqual((found["advance_tax"]["due_on"], found["advance_tax"]["state"]),
                         (D(2026, 12, 15), "not_kept"))
        self.assertIn("75% of the year's tax", found["advance_tax"]["detail"])
        self.assertEqual((found["gstr9"]["due_on"], found["gstr9"]["period_start"], found["gstr9"]["state"]),
                         (D(2026, 12, 31), D(2025, 4, 1), "open"))

    def test_the_statements_of_a_quarter(self):
        # Nothing deducted or collected from April to June 2026: no statement is owed for the quarter, as its deposits
        # read "Nothing deducted", and what 27Q reports is not kept here at all (its fee refuses it). Each read "open"
        # and then "late", every quarter, with no deduction at all (O894, gst review probe C).
        july = (D(2026, 7, 1), D(2026, 7, 31))
        found = by_obligation(calendar(*july, as_of=D(2026, 8, 3)))
        self.assertEqual((found["26q"]["due_on"], found["26q"]["state"], found["26q"]["detail"]),
                         (D(2026, 7, 31), "done", "Nothing deducted"))
        self.assertEqual((found["27eq"]["due_on"], found["27eq"]["state"], found["27eq"]["detail"]),
                         (D(2026, 7, 15), "done", "Nothing collected"))
        # What 27Q reports from April 2026 has no form named for it yet (names.csv, the adviser's to give): it is said
        # in words, never as the 1961 Act's 27Q, as each other statement is named for its quarter (O967).
        self.assertEqual((found["27q"]["state"], found["27q"]["detail"], found["27q"]["label"]),
                         ("not_kept", "What the statement of tax deducted from non-residents deducts is not kept here",
                          "Tax deducted from non-residents"))
        self.assertEqual((found["24q"]["state"], found["24q"]["detail"]), ("done", "Nothing deducted"))
        self.assertEqual([found[key]["label"] for key in ("24q", "26q", "27eq")],
                         ["Form 138, tax deducted from salary", "Form 140, tax deducted from residents",
                          "Form 143, tax collected"])

        # 1,000.00 deducted on 15 June: the quarter's 26Q is owed, due 31 July, and three days late on 3 August.
        self.deducted("1000", D(2026, 6, 15))
        found = by_obligation(calendar(*july, as_of=D(2026, 8, 3)))
        self.assertEqual((found["26q"]["state"], found["26q"]["detail"]),
                         ("late", "Form 140 not recorded as filed; 3 day(s) past its due date"))
        TdsStatement.objects.create(form="26Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 8, 2))
        found = by_obligation(calendar(*july, as_of=D(2026, 8, 3)))
        self.assertEqual((found["26q"]["state"], found["26q"]["detail"]), ("done", "Filed on 02 Aug 2026"))

    def test_the_last_quarter_of_the_1961_act_keeps_its_forms(self):
        # January to March 2026 is the 1961 Act's: its statements, due by 31 May (15 May for 27EQ), keep 26Q's names,
        # 27Q's among them (O967).
        found = by_obligation(calendar(D(2026, 5, 1), D(2026, 5, 31), as_of=D(2026, 5, 1)))
        self.assertEqual([(found[key]["period_start"], found[key]["label"]) for key in ("24q", "26q", "27q", "27eq")],
                         [(D(2026, 1, 1), "Form 24Q, tax deducted from salary"),
                          (D(2026, 1, 1), "Form 26Q, tax deducted from residents"),
                          (D(2026, 1, 1), "Form 27Q, tax deducted from non-residents"),
                          (D(2026, 1, 1), "Form 27EQ, tax collected")])
        self.assertEqual(found["27q"]["detail"], "What Form 27Q deducts is not kept here")

    def test_a_statement_of_a_quarter_not_over(self):
        # Read on 12 November, January 2027's calendar holds October to December's statements: nothing deducted yet is
        # not nothing owed while the quarter runs.
        found = by_obligation(calendar(D(2027, 1, 1), D(2027, 1, 31), as_of=READ_ON))
        self.assertEqual((found["26q"]["due_on"], found["26q"]["state"], found["26q"]["detail"]),
                         (D(2027, 1, 31), "open", "The quarter is not over; nothing deducted so far"))
        self.assertEqual((found["27q"]["state"]), "not_kept")


class TheApiAsTheRoleTests(ChargesCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def client_for(self, role):
        user = User.objects.create_user(role.replace(" ", "").lower(), password="x")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_read_by_those_who_read_due_dates(self):
        clients = {role: self.client_for(role) for role in ("AP Manager", "GST Officer", "Payroll Officer", "Controller")}
        for role, client in clients.items():
            with mock.patch("apps.gst.annual_api.timezone.localdate", return_value=READ_ON):  # read as of 12 Nov
                response = client.get("/api/gst/calendar/", {"start": "2026-11-01", "end": "2026-11-30"})
            self.assertEqual(response.status_code, 200, (role, response.content))
        self.assertEqual(response.json()["as_of"], "2026-11-12")
        rows = by_obligation(response.json()["rows"])
        self.assertEqual((rows["gstr1"]["due_on"], rows["gstr1"]["state"]), ("2026-11-11", "late"))
        self.assertEqual(clients["AP Manager"].get("/api/gst/calendar/", {"start": "x"}).status_code, 400)

    def test_not_by_a_clerk(self):
        self.assertEqual(self.client_for("Purchasing Clerk").get("/api/gst/calendar/").status_code, 403)


class PayrollDuesTests(StatutoryTestCase):
    """
    Professional tax read from payroll's own liabilities: June 2026's run owes 400.00 into PT payable (the figure
    hr.tests_statutory holds), due by 30 June in Maharashtra (the month's own last day, statutory/due_dates.csv).
    """

    def setUp(self):
        super().setUp()
        self.pt.statutory = "pt"
        self.pt.save()
        self.run_for(*JUNE)

    def pt_rows(self, as_of):
        return {row["period_start"]: row for row in calendar(D(2026, 5, 1), D(2026, 6, 30), as_of=as_of)
                if row["obligation"] == "pt"}

    def test_owed_until_paid_over_and_owed_again_when_the_payment_bounces(self):
        rows = self.pt_rows(D(2026, 7, 1))
        june = rows[D(2026, 6, 1)]
        self.assertEqual((june["due_on"], june["state"], june["outstanding"]),
                         (D(2026, 6, 30), "late", Decimal("400.00")))
        self.assertEqual(june["detail"], "PT payable 400.00 of 400.00 outstanding; 1 day(s) past its due date")
        # May has no run: not "nothing owed", since payroll has owed PT, but a run still to post.
        self.assertEqual((rows[D(2026, 5, 1)]["state"], rows[D(2026, 5, 1)]["detail"]),
                         ("late", "No pay run is posted for the month; 31 day(s) past its due date"))

        remittance = self.remit(self.pt_payable, "400")  # paid over on 15 July
        june = self.pt_rows(D(2026, 7, 31))[D(2026, 6, 1)]
        self.assertEqual((june["state"], june["detail"], june["outstanding"]),
                         ("done", "PT payable 400.00 remitted", Decimal("0")))

        remittance.payment.void(on_date=D(2026, 7, 20))  # it bounced
        june = self.pt_rows(D(2026, 7, 31))[D(2026, 6, 1)]
        self.assertEqual((june["state"], june["outstanding"]), ("late", Decimal("400.00")))


class SalaryStatementFeeTests(SalaryTaxTestCase):
    """
    The s.234E fee on 24Q, capped at what the quarter deducted from salary, read here because accounting may not read
    payroll (calc_w3-gst/fees_other_forms.py): B's 110,000 a month deducts 3,900, so April to June holds 11,700.00.
    Due 31 July 2026; unfiled on 31 October, 92 days at 200 is 18,400, capped at 11,700.00; filed 2 August, 400.00.
    """

    def setUp(self):
        super().setUp()
        self.person("B", "110000")
        self.months((2026, 4), (2026, 6))

    def test_capped_at_the_salary_tax_unfiled_and_two_days_once_filed(self):
        row = fee_owed("24Q", D(2026, 4, 1), as_of=D(2026, 10, 31))
        self.assertEqual((row["due_on"], row["days"], row["base"], row["worked"]),
                         (D(2026, 7, 31), 92, Decimal("11700.00"), Decimal("11700.00")))
        TdsStatement.objects.create(form="24Q", quarter_start=D(2026, 4, 1), filed_on=D(2026, 8, 2))
        row = fee_owed("24Q", D(2026, 4, 1), as_of=D(2026, 10, 31))
        self.assertEqual((row["filed_on"], row["days"], row["worked"]), (D(2026, 8, 2), 2, Decimal("400.00")))


class CollectionStatementFeeTests(TcsTestCase):
    """
    The fee on 27EQ, capped at what the quarter collected net of what credit notes gave back: 1,062.00 collected on
    10 September 2026 less 266.00 given back on 20 September is 796.00. Due 15 October; unfiled on 19 October, 4 days
    at 200 is 800, capped at 796.00; filed on 16 October, 200.00. 27Q is not kept here, and says so.
    """

    def test_capped_at_the_collections_net_of_give_backs(self):
        self.credit(self.t1(), "500", D(2026, 9, 20))
        row = fee_owed("27EQ", D(2026, 7, 1), as_of=D(2026, 10, 19))
        self.assertEqual((row["due_on"], row["days"], row["base"], row["worked"]),
                         (D(2026, 10, 15), 4, Decimal("796.00"), Decimal("796.00")))
        TdsStatement.objects.create(form="27EQ", quarter_start=D(2026, 7, 1), filed_on=D(2026, 10, 16))
        row = fee_owed("27EQ", D(2026, 7, 1), as_of=D(2026, 10, 19))
        self.assertEqual((row["days"], row["worked"]), (1, Decimal("200.00")))

    def test_a_form_not_kept_says_so(self):
        # In the quarter's own name: the 1961 Act's 27Q to March 2026, and, with no form named after it, in words.
        with self.assertRaisesMessage(ValidationError, "What the statement of tax deducted from non-residents deducts "
                                                       "is not kept here"):
            fee_owed("27Q", D(2026, 7, 1), as_of=D(2026, 11, 2))
        with self.assertRaisesMessage(ValidationError, "What Form 27Q deducts is not kept here"):
            fee_owed("27Q", D(2026, 1, 1), as_of=D(2026, 11, 2))
