"""
GSTR-9 and GSTR-9C (annual.py) for FY 2025-26. Every figure from calc_w3-gst/gstr9.py (intra-state, 9% + 9%):

  A  B2B invoice 10 May 2025, 10 x 10,000          4B 1,00,000 / 9,000
  B  B2C invoice 15 Aug 2025, 20,000               4A 20,000 / 1,800
  CN1 on A, 5 Aug 2025, 1 of 10                    4I 10,000 / 900; 4N 1,10,000 / 9,900; 5N 1,10,000
  CN2 on A, 10 May 2026, 0.5 of 10                 table 11: 5,000 / 450 (the next year's, to 30 November)
  X  bill 12 May 2025, 40,000, 2B May 2025         6B = 6A = 7J 3,600; 8A 3,600
  Y  bill 25 Mar 2026, 10,000, 2B April 2026       8C = 13: 900; 8D -900
  J  journal 31 Mar 2026, 2,500 to revenue         9C 5A 1,12,500; 5E -5,000; 5O -2,500; 5P = 5Q 1,05,000; 5R 0
  9C 12: 12A 4,500; 12C 900; 12D 3,600; 12E 3,600; 12F 0

Refusals first: a year not ended; a filing before the 24 monthly returns, on a day in the year or to come; 9C
before 9; a second one, an edit, a delete. Then the forward path, and the fact kept: a note posted after the
filing moves a fresh compile but not the return as filed (mistake 4).
"""

import datetime
import json

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, JournalEntry, JournalLine

from .annual import AnnualReturnFiled, gstr9, gstr9_json, gstr9c, periods, reported_gstr9, year_start
from .tests import D, gstin
from .tests_itc import LedgerTestCase

DAY = datetime.date
FY = DAY(2025, 4, 1)


def heads(igst="0", cgst="0", sgst="0", cess="0"):
    return {"igst": D(igst), "cgst": D(cgst), "sgst": D(sgst), "cess": D(cess)}


def money(taxable, cgst):
    return {"taxable": D(taxable), **heads(cgst=cgst, sgst=cgst)}


class AnnualCase(LedgerTestCase):
    def setUp(self):
        super().setUp()
        Account.objects.filter(pk=self.revenue.pk).update(schedule_heading="revenue_from_operations")
        self.unbilled = Account.objects.create(code="1150", name="Unbilled revenue", account_type=AccountType.ASSET)
        self.buyer = self.party("BUY", gstin=gstin("27AAACB1234K1Z"), gst_registration="regular")
        self.walk_in = self.party("WALKIN", gst_state="27", gst_registration="unregistered")

    def year(self, journal=True):
        self.a = self.sell(self.buyer, "10000", quantity="10", day=DAY(2025, 5, 10))
        self.sell(self.walk_in, "20000", day=DAY(2025, 8, 15))
        line = self.a.lines.get()
        self.a.create_credit_note(quantities={line: D("1")}, on_date=DAY(2025, 8, 5))
        self.a.refresh_from_db()
        self.a.create_credit_note(quantities={self.a.lines.get(): D("0.5")}, on_date=DAY(2026, 5, 10))
        self.x = self.bill_on(self.vendor, "40000", DAY(2025, 5, 12))
        self.y = self.bill_on(self.vendor, "10000", DAY(2026, 3, 25))
        self.show_in_2b("2025-05", self.x)
        self.show_in_2b("2026-04", self.y)
        if journal:
            entry = JournalEntry.objects.create(date=DAY(2026, 3, 31), reference="UNB-1", memo="Unbilled job work")
            JournalLine.objects.create(entry=entry, account=self.unbilled, debit=D("2500"))
            JournalLine.objects.create(entry=entry, account=self.revenue, credit=D("2500"))
            entry.post()
            self.journal = entry

    def file_the_months(self, upto=None):
        for period in periods(FY):
            for name in ("gstr1", "gstr3b"):
                if upto and (period, name) == upto:
                    return
                self.file(period, name=name)


class RefusalTests(AnnualCase):
    def test_a_year_not_ended_is_not_compiled(self):
        with self.assertRaisesMessage(ValidationError, "its annual return is compiled once it has ended"):
            gstr9(DAY(2026, 4, 1))

    def test_a_year_is_given_as_a_year(self):
        self.assertEqual(year_start("2025-26"), FY)
        with self.assertRaisesMessage(ValidationError, "is not a financial year; give it as 2025-26"):
            year_start("abc")

    def test_not_recorded_before_every_months_returns(self):
        self.year()
        self.file_the_months(upto=("2026-02", "gstr3b"))
        with self.assertRaisesMessage(ValidationError, "GSTR-3B 2026-02, GSTR-1 2026-03, GSTR-3B 2026-03 not "
                                                       "recorded as filed"):
            AnnualReturnFiled.objects.create(return_name="gstr9", year_start=FY, filed_on=DAY(2026, 11, 25))
        self.assertFalse(AnnualReturnFiled.objects.exists())

    def test_not_filed_in_the_year_nor_on_a_day_to_come(self):
        self.file_the_months()
        with self.assertRaisesMessage(ValidationError, "is filed after the year ends on 31 Mar 2026"):
            AnnualReturnFiled.objects.create(return_name="gstr9", year_start=FY, filed_on=DAY(2026, 3, 31))
        with self.assertRaisesMessage(ValidationError, "that day has come"):
            AnnualReturnFiled.objects.create(return_name="gstr9", year_start=FY, filed_on=DAY(2099, 1, 1))
        with self.assertRaisesMessage(ValidationError, "A financial year's first day, 1 April"):
            AnnualReturnFiled.objects.create(return_name="gstr9", year_start=DAY(2025, 5, 1),
                                             filed_on=DAY(2026, 11, 25))

    def test_9c_waits_for_9_and_neither_is_revised(self):
        self.file_the_months()
        with self.assertRaisesMessage(ValidationError, "GSTR-9 for 2025-26 is not recorded as filed"):
            AnnualReturnFiled.objects.create(return_name="gstr9c", year_start=FY, filed_on=DAY(2026, 11, 25))
        filed = AnnualReturnFiled.objects.create(return_name="gstr9", year_start=FY, filed_on=DAY(2026, 11, 25),
                                                 arn="AA2711250000001")
        filed.arn = "AA2711250000002"
        with self.assertRaisesMessage(ValidationError, "it is not revised"):
            filed.save()
        with self.assertRaisesMessage(ValidationError, "stays filed"):
            filed.delete()
        with self.assertRaises((IntegrityError, ValidationError)), transaction.atomic():
            AnnualReturnFiled.objects.create(return_name="gstr9", year_start=FY, filed_on=DAY(2026, 11, 26))
        self.assertEqual(AnnualReturnFiled.objects.get().arn, "AA2711250000001")


class TheAnnualReturnTests(AnnualCase):
    def setUp(self):
        super().setUp()
        self.year()
        self.file_the_months()

    def test_tables_4_and_5_from_the_years_gstr1(self):
        found = gstr9(FY)
        t4 = found["4"]
        self.assertEqual(t4["A"], money("20000.00", "1800.00"))
        self.assertEqual(t4["B"], money("100000.00", "9000.00"))
        self.assertEqual(t4["H"], money("120000.00", "10800.00"))
        self.assertEqual(t4["I"], money("10000.00", "900.00"))
        self.assertEqual(t4["M"], money("-10000.00", "-900.00"))
        self.assertEqual(t4["N"], money("110000.00", "9900.00"))
        self.assertEqual(found["5"]["N"]["taxable"], D("110000.00"))
        self.assertEqual(found["months"][0], {"period": "2025-04", "gstr1": "Filed 20 May 2025",
                                              "gstr3b": "Filed 20 May 2025"})

    def test_tables_6_to_9_from_the_years_gstr3b(self):
        found = gstr9(FY)
        for table in ("A", "B", "I", "O"):
            self.assertEqual(found["6"][table], heads(cgst="3600.00", sgst="3600.00"), table)
        self.assertEqual(found["6"]["J"], heads())
        self.assertEqual(found["7"]["J"], heads(cgst="3600.00", sgst="3600.00"))
        self.assertEqual(found["8"]["A"], heads(cgst="3600.00", sgst="3600.00"))
        self.assertEqual(found["8"]["B"], heads(cgst="3600.00", sgst="3600.00"))
        self.assertEqual(found["8"]["C"], heads(cgst="900.00", sgst="900.00"))
        self.assertEqual(found["8"]["D"], heads(cgst="-900.00", sgst="-900.00"))
        self.assertEqual((found["9"]["cgst"]["payable"], found["9"]["sgst"]["payable"], found["9"]["igst"]["payable"]),
                         (D("9900.00"), D("9900.00"), D("0")))
        # No set-off is recorded for any month: nothing reads as paid.
        self.assertEqual(found["9"]["cgst"]["cash"], D("0"))

    def test_part_v_is_the_next_years_to_the_cut_off_each_flagged(self):
        found = gstr9(FY)
        self.assertEqual(found["cut_off"], DAY(2026, 11, 30))
        self.assertEqual(found["11"], money("5000.00", "450.00"))
        self.assertEqual(found["10"], money("0", "0"))
        self.assertEqual(found["13"], heads(cgst="900.00", sgst="900.00"))
        self.assertEqual(found["12"], heads())
        tables = sorted((row["table"], row["number"]) for row in found["next_year"])
        self.assertEqual([table for table, _ in tables], ["11", "13"])
        self.assertIn("Part V: 1 note(s) and 1 credit claim(s)", " ".join(found["warnings"]))

    def test_hsn_of_each_side(self):
        found = gstr9(FY)
        (out,) = found["17"]
        self.assertEqual((out["hsn"], out["uqc"], out["quantity"], out["taxable"], out["cgst"]),
                         ("63053300", "KGS", D("10.000"), D("110000.00"), D("9900.00")))
        (inward,) = found["18"]
        self.assertEqual((inward["quantity"], inward["taxable"], inward["cgst"]),
                         (D("2.000"), D("50000.00"), D("4500.00")))

    def test_the_portals_json_carries_each_amount_exact(self):
        payload = gstr9_json(gstr9(FY))
        self.assertEqual(payload["fp"], "032026")
        self.assertEqual(payload["table4"]["b2b"], {"txval": D("100000.00"), "iamt": D("0"), "camt": D("9000.00"),
                                                    "samt": D("9000.00"), "csamt": D("0")})
        self.assertEqual(payload["table10"]["cdn_amd"]["txval"], D("5000.00"))
        self.assertEqual(payload["table10"]["total_turnover"]["txval"], D("105000.00"))
        self.assertEqual(payload["table8"]["differenceABC"]["camt"], D("-900.00"))

    def test_9c_reconciles_the_books_turnover_and_lists_each_difference(self):
        found = gstr9c(FY)
        t5 = found["5"]
        self.assertEqual((t5["A"], t5["E"], t5["O"], t5["P"], t5["Q"], t5["R"]),
                         (D("112500.00"), D("-5000.00"), D("-2500.00"), D("105000.00"), D("105000.00"), D("0")))
        reasons = {row["table"]: row for row in found["6"] if row["table"] in ("5E",)}
        self.assertEqual(reasons["5E"]["amount"], D("-5000.00"))
        (journal,) = [row for row in found["6"] if row.get("entry")]
        self.assertEqual((journal["entry"], journal["amount"]), (self.journal.pk, D("-2500.00")))
        self.assertIn("Revenue booked without an invoice: UNB-1 of 31 Mar 2026, Unbilled job work", journal["reason"])
        self.assertEqual((found["7"]["E"], found["7"]["F"], found["7"]["G"]),
                         (D("105000.00"), D("105000.00"), D("0")))
        (rate,) = found["9"]["rates"]
        self.assertEqual((rate["rate"], rate["taxable"], rate["cgst"]), (D("18"), D("110000.00"), D("9900.00")))
        self.assertEqual(found["12"]["A"], heads(cgst="4500.00", sgst="4500.00"))
        self.assertEqual(found["12"]["C"], heads(cgst="900.00", sgst="900.00"))
        self.assertEqual(found["12"]["D"], heads(cgst="3600.00", sgst="3600.00"))
        self.assertEqual(found["12"]["F"], heads())

    def test_a_credit_note_after_the_cut_off_is_flagged_and_reduces_nothing(self):
        self.a.refresh_from_db()
        late = self.a.create_credit_note(quantities={self.a.lines.get(): D("0.1")}, on_date=DAY(2026, 12, 1))
        found = gstr9(FY)
        self.assertEqual(found["11"], money("5000.00", "450.00"))  # CN2 alone, as before
        self.assertIn(f"Credit note {late.number} of 01 Dec 2026 on {self.a.number} of 10 May 2025 is after the "
                      "cut-off, 30 Nov 2026: it reduces no tax of the year (CGST s.34(2)), and is in no table here",
                      found["warnings"])

    def test_filed_its_figures_are_kept_and_a_later_note_moves_only_a_fresh_compile(self):
        filed = AnnualReturnFiled.objects.create(return_name="gstr9", year_start=FY, filed_on=DAY(2026, 11, 25))
        self.assertIsNotNone(filed.figures)
        self.a.refresh_from_db()
        self.a.create_credit_note(quantities={self.a.lines.get(): D("0.1")}, on_date=DAY(2026, 11, 20))
        self.assertEqual(reported_gstr9(FY)["11"], money("5000.00", "450.00"))
        self.assertEqual(gstr9(FY)["11"], money("6000.00", "540.00"))
        nine_c = AnnualReturnFiled.objects.create(return_name="gstr9c", year_start=FY, filed_on=DAY(2026, 11, 26))
        self.assertEqual(nine_c.figures["5"]["Q"], {"$decimal": "105000.00"})


class ThroughTheApiAsTheRoleTests(AnnualCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.year(journal=False)
        self.file_the_months()

    def client_for(self, role):
        user = User.objects.create_user(role.replace(" ", "").lower(), password="x")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_gst_officer_reads_files_and_downloads(self):
        officer = self.client_for("GST Officer")
        response = officer.get("/api/gst/annual/return/", {"year": "2025-26"})
        self.assertEqual(response.status_code, 200, response.content)
        rows = {row["table"]: row for row in response.json()["rows"]}
        self.assertEqual((rows["4N"]["taxable"], rows["4N"]["cgst"]), ("110000.00", "9900.00"))
        self.assertEqual((rows["11"]["taxable"], rows["11"]["next_year"]), ("5000.00", True))
        self.assertEqual(officer.get("/api/gst/annual/return/", {"year": "abc"}).status_code, 400)

        download = officer.get("/api/gst/annual/return/json/", {"year": "2025-26"})
        self.assertEqual(download.status_code, 200)
        self.assertIn(b'"txval": 100000.00', download.content)
        self.assertEqual(json.loads(download.content)["fp"], "032026")

        nine_c = officer.get("/api/gst/annual/reconciliation/", {"year": "2025-26"})
        self.assertEqual(nine_c.status_code, 200, nine_c.content)
        rows = {row["table"]: row for row in nine_c.json()["rows"]}
        self.assertEqual((rows["5A"]["amount"], rows["5P"]["amount"], rows["5R"]["amount"]),
                         ("110000.00", "105000.00", "0.00"))

        made = officer.post("/api/gst/annual-returns/", {"return_name": "gstr9", "year_start": "2025-04-01",
                                                         "filed_on": "2026-11-25", "arn": "AA2711250000001"},
                            format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["year"], made.json()["figures_kept"]), ("2025-26", True))
        record = f"/api/gst/annual-returns/{made.json()['id']}/"
        self.assertIn(officer.patch(record, {"arn": "X"}, format="json").status_code, (403, 405))
        self.assertIn(officer.delete(record).status_code, (403, 405))
        early = officer.post("/api/gst/annual-returns/", {"return_name": "gstr9c", "year_start": "2026-04-01",
                                                          "filed_on": "2026-11-25"}, format="json")
        self.assertEqual(early.status_code, 400)

    def test_a_clerk_may_not(self):
        clerk = self.client_for("Purchasing Clerk")
        self.assertEqual(clerk.get("/api/gst/annual/return/", {"year": "2025-26"}).status_code, 403)
        self.assertEqual(clerk.post("/api/gst/annual-returns/", {"return_name": "gstr9", "year_start": "2025-04-01",
                                                                 "filed_on": "2026-11-25"}, format="json").status_code,
                         403)
