"""
The annual accounts (L30): Schedule III balance sheet and profit and loss with the year before beside them, the
cash-flow statement that ties to cash and bank, the day book, and each as an Excel workbook.

Every expected figure is worked in calc_w1-acct/l30_annual.py: two financial years of a small plant, April to
March, with a machine bought each year, a term loan, tax provided and paid, and salaries paid from an overdraft.
"""

import datetime
import io
import re
import zipfile
from decimal import Decimal
from xml.sax.saxutils import unescape

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.core.models import Company, Currency

from . import annual
from .models import Account, AccountType, JournalEntry, JournalLine, PartyTaxProfile
from .xlsx import _column

D = Decimal


def read_back(content):
    """The sheet's cells as a list of rows of text, for tests and for reading a file back."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    rows = []
    for row in re.findall(r"<row [^>]*>(.*?)</row>", sheet):
        cells = {}
        for reference, body in re.findall(r'<c r="([A-Z]+)\d+"[^>]*?(?:/>|>(.*?)</c>)', row):
            value = re.search(r"<t[^>]*>(.*?)</t>|<v>(.*?)</v>", body or "")
            cells[reference] = (value.group(1) if value.group(1) is not None else value.group(2)) if value else ""
        width = max((sum((ord(ch) - 64) * 26 ** i for i, ch in enumerate(reversed(ref))) for ref in cells), default=0)
        rows.append([cells.get(_column(i), "") for i in range(width)])
    return [[unescape(cell) for cell in row] for row in rows]

A, L, E, I, X = (AccountType.ASSET, AccountType.LIABILITY, AccountType.EQUITY, AccountType.INCOME,
                 AccountType.EXPENSE)
LAST_YEAR = datetime.date(2025, 4, 1)
THIS_YEAR = datetime.date(2026, 4, 1)
YEAR_END = datetime.date(2027, 3, 31)


class AnnualAccountsCase(TestCase):
    def setUp(self):
        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)

        def acc(code, name, kind, heading="", **more):
            return Account.objects.create(code=code, name=name, account_type=kind, schedule_heading=heading, **more)

        self.a = {
            "bank": acc("1200", "Bank", A, holds_money=True),
            "od": acc("1250", "Cash credit", A, holds_money=True),
            "ar": acc("1100", "Trade receivables", A),
            "inventory": acc("1300", "Inventory", A, "inventories"),
            "ppe": acc("1500", "Plant and machinery", A, "property_plant_equipment"),
            "accum": acc("1510", "Accumulated depreciation", A, "property_plant_equipment"),
            "ap": acc("2000", "Trade payables", L, "trade_payables_others"),
            "taxpay": acc("2500", "Provision for tax", L, "short_term_provisions"),
            "loan": acc("2600", "Term loan", L, "long_term_borrowings"),
            "capital": acc("3000", "Capital", E, "share_capital"),
            "revenue": acc("4000", "Sales", I, "revenue_from_operations"),
            "cogs": acc("5010", "Cost of goods sold", X, "cost_of_materials_consumed"),
            "salaries": acc("5400", "Salaries", X, "employee_benefits_expense"),
            "dep": acc("5500", "Depreciation", X, "depreciation_and_amortisation"),
            "interest": acc("5600", "Interest", X, "finance_costs"),
            "tax": acc("5700", "Income tax", X, "current_tax"),
        }
        Company.objects.create(name="Sacks Ltd", base_currency=inr, fiscal_year_start_month=4,
                               default_receivable_account=self.a["ar"])
        day = LAST_YEAR
        for debit, amount, credit in [
            ("bank", 500000, "capital"), ("ppe", 300000, "bank"), ("bank", 200000, "loan"),
            ("ar", 400000, "revenue"), ("inventory", 250000, "ap"), ("cogs", 180000, "inventory"),
            ("bank", 300000, "ar"), ("ap", 200000, "bank"), ("salaries", 60000, "bank"),
            ("dep", 30000, "accum"), ("interest", 12000, "bank"), ("tax", 20000, "taxpay"),
        ]:
            self.post(day, debit, amount, credit)
            day += datetime.timedelta(days=20)
        day = THIS_YEAR
        for debit, amount, credit in [
            ("ar", 600000, "revenue"), ("inventory", 350000, "ap"), ("cogs", 290000, "inventory"),
            ("bank", 550000, "ar"), ("ap", 300000, "bank"), ("salaries", 90000, "od"),
            ("dep", 30000, "accum"), ("interest", 18000, "bank"), ("taxpay", 20000, "bank"),
            ("tax", 35000, "taxpay"), ("loan", 50000, "bank"), ("ppe", 100000, "bank"),
        ]:
            self.post(day, debit, amount, credit)
            day += datetime.timedelta(days=20)

    def post(self, day, debit, amount, credit, posted=True):
        entry = JournalEntry.objects.create(date=day, reference=f"{debit}-{credit}", memo=f"{debit} from {credit}")
        JournalLine.objects.create(entry=entry, account=self.a[debit], debit=D(amount))
        JournalLine.objects.create(entry=entry, account=self.a[credit], credit=D(amount))
        if posted:
            entry.post()
        return entry


def heading(report_side, key):
    return next(h for group in report_side["groups"] for h in group["headings"] if h["key"] == key)


class ScheduleIIIBalanceSheetTests(AnnualAccountsCase):
    def test_each_heading_beside_the_year_before(self):
        report = annual.balance_sheet(as_of=YEAR_END)
        self.assertEqual(report["previous_as_of"], datetime.date(2026, 3, 31))
        el, assets = report["equity_and_liabilities"], report["assets"]
        sides = {"el": el, "assets": assets}
        expected = {
            ("share_capital", "el"): (D("500000"), D("500000")),
            ("reserves_and_surplus", "el"): (D("235000"), D("98000")),
            ("long_term_borrowings", "el"): (D("150000"), D("200000")),
            ("short_term_borrowings", "el"): (D("90000"), D("0")),
            ("trade_payables_others", "el"): (D("100000"), D("50000")),
            ("short_term_provisions", "el"): (D("35000"), D("20000")),
            ("property_plant_equipment", "assets"): (D("340000"), D("270000")),
            ("inventories", "assets"): (D("130000"), D("70000")),
            ("trade_receivables", "assets"): (D("150000"), D("100000")),
            ("cash_and_cash_equivalents", "assets"): (D("490000"), D("428000")),
        }
        for (key, side), (current, previous) in expected.items():
            row = heading(sides[side], key)
            self.assertEqual((row["current"], row["previous"]), (current, previous), key)
        self.assertEqual((assets["current"], assets["previous"]), (D("1110000"), D("868000")))
        self.assertEqual((el["current"], el["previous"]), (D("1110000"), D("868000")))
        self.assertTrue(report["balanced"])

    def test_current_and_non_current_are_apart(self):
        report = annual.balance_sheet(as_of=YEAR_END)
        groups = {group["key"]: group for side in ("assets", "equity_and_liabilities")
                  for group in report[side]["groups"]}
        self.assertEqual(groups["non_current_liabilities"]["current"], D("150000"))
        self.assertEqual(groups["current_liabilities"]["current"], D("225000"))
        self.assertEqual(groups["non_current_assets"]["current"], D("340000"))
        self.assertEqual(groups["current_assets"]["current"], D("770000"))

    def test_an_overdraft_is_a_borrowing_not_a_negative_asset(self):
        row = heading(annual.balance_sheet(as_of=YEAR_END)["equity_and_liabilities"], "short_term_borrowings")
        self.assertEqual([(a["code"], a["current"]) for a in row["accounts"]], [("1250", D("90000"))])

    def test_an_account_nobody_classified_is_listed(self):
        # The receivable has no heading: the company's default says what it is, and the report says so.
        inferred = annual.balance_sheet(as_of=YEAR_END)["inferred"]
        self.assertEqual([(row["code"], row["heading"]) for row in inferred],
                         [("1100", "trade_receivables"), ("1200", "cash_and_cash_equivalents"),
                          ("1250", "cash_and_cash_equivalents")])

    def test_a_heading_from_the_other_side_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "not a heading for an asset account"):
            Account.objects.create(code="1999", name="Wrong", account_type=A, schedule_heading="trade_payables_others")
        with self.assertRaisesMessage(ValidationError, "not a Schedule III heading"):
            Account.objects.create(code="1998", name="Typo", account_type=A, schedule_heading="cash")
        # Edited onto the wrong side as well, not only made there.
        self.a["ar"].schedule_heading = "revenue_from_operations"
        with self.assertRaises(ValidationError):
            self.a["ar"].save()

    def test_a_child_reads_its_parents_heading(self):
        child = Account.objects.create(code="1101", name="Export debtors", account_type=A, parent=self.a["inventory"])
        self.post(YEAR_END, "ar", 1000, "revenue")
        JournalLine.objects.filter(entry__date=YEAR_END, account=self.a["ar"]).update(account=child)
        self.assertEqual(annual.Classification().heading[child.pk], "inventories")


class ScheduleIIIProfitAndLossTests(AnnualAccountsCase):
    def test_the_steps_beside_the_year_before(self):
        report = annual.profit_and_loss(end=YEAR_END)
        self.assertEqual((report["start"], report["previous_start"], report["previous_end"]),
                         (THIS_YEAR, LAST_YEAR, datetime.date(2026, 3, 31)))
        steps = {step["key"]: (step["current"], step["previous"]) for step in report["steps"]}
        self.assertEqual(steps["total_income"], (D("600000"), D("400000")))
        self.assertEqual(steps["expenses"], (D("428000"), D("282000")))
        self.assertEqual(steps["profit_before_tax"], (D("172000"), D("118000")))
        self.assertEqual(steps["tax_expense"], (D("35000"), D("20000")))
        self.assertEqual(steps["profit_for_the_period"], (D("137000"), D("98000")))
        self.assertTrue(report["ties"])
        expenses = {h["key"]: h["current"] for h in next(s for s in report["steps"] if s["key"] == "expenses")["headings"]}
        self.assertEqual(expenses, {"cost_of_materials_consumed": D("290000"), "employee_benefits_expense": D("90000"),
                                    "finance_costs": D("18000"), "depreciation_and_amortisation": D("30000")})

    def test_an_unposted_entry_is_not_in_it(self):
        self.post(YEAR_END, "ar", 5000, "revenue", posted=False)
        report = annual.profit_and_loss(end=YEAR_END)
        self.assertEqual(report["profit"]["current"], D("137000"))


class CashFlowTests(AnnualAccountsCase):
    def test_it_ties_to_the_change_in_cash_and_bank(self):
        report = annual.cash_flow(end=YEAR_END)
        sections = {s["key"]: (s["current"], s["previous"]) for s in report["sections"]}
        self.assertEqual(sections["operating"], (D("140000"), D("40000")))
        self.assertEqual(sections["investing"], (D("-100000"), D("-300000")))
        self.assertEqual(sections["financing"], (D("-68000"), D("688000")))
        self.assertEqual(report["net_change"], {"current": D("-28000"), "previous": D("428000")})
        # Bank and cash net of the overdraft: 490,000 less 90,000.
        self.assertEqual(report["opening_cash"], {"current": D("428000"), "previous": D("0")})
        self.assertEqual(report["closing_cash"], {"current": D("400000"), "previous": D("428000")})
        self.assertTrue(report["ties"])

    def test_the_working_capital_lines(self):
        # Review: this read 'Income taxes paid -35,000' (the expense) and +15,000 for the provision's rise, as
        # working capital. Of the 35,000 provided 20,000 was paid (last year's provision, from the bank): AS 3
        # para 34 shows that, and the provision is not working capital.
        operating = next(s for s in annual.cash_flow(end=YEAR_END)["sections"] if s["key"] == "operating")
        lines = {line["key"]: line["current"] for line in operating["lines"]}
        self.assertEqual(lines, {
            "profit_before_tax": D("172000"), "depreciation_and_amortisation": D("30000"),
            "finance_costs": D("18000"), "working_capital:trade_payables_others": D("50000"),
            "working_capital:inventories": D("-60000"),
            "working_capital:trade_receivables": D("-50000"), "income_taxes_paid": D("-20000"),
        })
        previous = {line["key"]: line["previous"] for line in operating["lines"]}
        self.assertEqual(previous["income_taxes_paid"], D("0"))  # 20,000 provided, none of it paid

    def test_interest_paid_is_what_was_paid_and_the_accrual_is_not_working_capital(self):
        # Review: 'Interest paid' read the finance cost, and the 40,000 accrued at the year end was an operating
        # inflow under other current liabilities.
        self.a["accrued"] = Account.objects.create(code="2550", name="Interest accrued", account_type=L)
        self.post(YEAR_END, "interest", 40000, "accrued")
        sections = {s["key"]: s for s in annual.cash_flow(end=YEAR_END)["sections"]}
        financing = {line["key"]: line["current"] for line in sections["financing"]["lines"]}
        operating = {line["key"]: line["current"] for line in sections["operating"]["lines"]}
        self.assertEqual((financing["interest_paid"], sections["financing"]["current"], sections["operating"]["current"],
                          operating["finance_costs"]), (D("-18000"), D("-68000"), D("140000"), D("58000")))
        self.assertNotIn("working_capital:other_current_liabilities", operating)

    def test_an_account_that_takes_more_than_interest_stays_working_capital(self):
        # A vendor's interest booked to the trade payable: the payable is not interest owed, so its payments are
        # not interest paid.
        self.post(YEAR_END, "interest", 5000, "ap")
        financing = {line["key"]: line["current"]
                     for line in next(s for s in annual.cash_flow(end=YEAR_END)["sections"]
                                      if s["key"] == "financing")["lines"]}
        self.assertEqual(financing["interest_paid"], D("-23000"))

    def test_every_balance_sheet_heading_but_cash_has_one_line(self):
        # The sections add up to the change in cash only if no heading is left out or counted twice.
        lines = list(annual.cash_flow(end=YEAR_END)["sections"])
        keys = annual._cash_flow_year(THIS_YEAR, YEAR_END, annual.Classification())[0]
        placed = [key.split(":")[1] for key in keys if ":" in key] + sorted(annual.FIXED_ASSETS)
        sheet = [key for key, _l, side, _g in annual.HEADINGS
                 if side in (annual.ASSETS, annual.EQUITY_AND_LIABILITIES) and key != annual.CASH]
        self.assertEqual(sorted(placed), sorted(sheet))
        self.assertEqual(len(lines), 3)


class AFirstYearOpensOnTheBooksOpeningTests(TestCase):
    """
    O747 (drive acct2): books opened inside the year, against 3900. The opening balances are the position the year
    starts from, not cash that moved: read from the day before the year alone, the opening bank and stock, the
    machine typed in and the open bill read as movements in every section and the 3900 credit as money raised.
    Figures: calc_w1f-acct/acct2_cash_flow.py.
    """

    def setUp(self):
        from .models import BooksOpening

        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)

        def acc(code, name, kind, heading="", **more):
            return Account.objects.create(code=code, name=name, account_type=kind, schedule_heading=heading, **more)

        self.a = {
            "bank": acc("1200", "Bank", A, holds_money=True),
            "inventory": acc("1300", "Inventory", A, "inventories"),
            "ppe": acc("1500", "Plant and machinery", A, "property_plant_equipment"),
            "accum": acc("1510", "Accumulated depreciation", A, "property_plant_equipment"),
            "ap": acc("2000", "Trade payables", L, "trade_payables_others"),
            "opening": acc("3900", "Opening balances", E),
            "revenue": acc("4000", "Sales", I, "revenue_from_operations"),
        }
        Company.objects.create(name="Sacks Ltd", base_currency=inr, fiscal_year_start_month=4)
        BooksOpening.objects.create(opened_on=datetime.date(2026, 6, 30), opening_account=self.a["opening"])
        self.entry(datetime.date(2026, 6, 30), "Opening balances", [
            ("bank", "45000.00"), ("ppe", "95000.00"), ("accum", "-1583.34"), ("inventory", "16587.80"),
            ("ap", "-4000.00"), ("opening", "-151004.46")])
        self.entry(datetime.date(2026, 7, 10), "Cash sale", [("bank", "1000.00"), ("revenue", "-1000.00")])
        self.entry(datetime.date(2026, 8, 1), "Machine bought", [("ppe", "10000.00"), ("bank", "-10000.00")])
        self.entry(datetime.date(2026, 8, 20), "Open bill paid", [("ap", "4000.00"), ("bank", "-4000.00")])
        # An opening balance found wrong in September and corrected against the opening account: the opening.
        self.entry(datetime.date(2026, 9, 15), "Opening stock corrected", [("opening", "587.80"), ("inventory", "-587.80")])

    def entry(self, day, memo, lines):
        entry = JournalEntry.objects.create(date=day, reference=memo[:20], memo=memo)
        for key, amount in lines:
            amount = D(amount)
            JournalLine.objects.create(entry=entry, account=self.a[key], debit=max(amount, D("0")),
                                       credit=max(-amount, D("0")))
        entry.post()

    def test_the_opening_balances_are_where_the_year_starts_not_cash_that_moved(self):
        report = annual.cash_flow(start=THIS_YEAR, end=YEAR_END)
        sections = {s["key"]: s for s in report["sections"]}
        lines = {line["key"]: line["current"] for s in report["sections"] for line in s["lines"]}
        self.assertEqual(report["opening_cash"]["current"], D("45000.00"))
        self.assertEqual(lines, {"profit_before_tax": D("1000.00"),
                                 "working_capital:trade_payables_others": D("-4000.00"),
                                 "fixed_assets": D("-10000.00")})
        self.assertEqual([sections[key]["current"] for key in ("operating", "investing", "financing")],
                         [D("-3000.00"), D("-10000.00"), D("0.00")])
        self.assertEqual((report["net_change"]["current"], report["closing_cash"]["current"]),
                         (D("-13000.00"), D("32000.00")))
        self.assertTrue(report["ties"])

    def test_without_a_books_opening_the_year_opens_on_the_day_before(self):
        from .models import BooksOpening

        BooksOpening.objects.all().delete()  # the queryset's delete: the row's own refuses, with entries posted
        report = annual.cash_flow(start=THIS_YEAR, end=YEAR_END)
        lines = {line["key"]: line["current"] for s in report["sections"] for line in s["lines"]}
        # The figures before the fix (calc): every opening balance read as a movement, and still tied.
        self.assertEqual((report["opening_cash"]["current"], lines["working_capital:inventories"], lines["fixed_assets"],
                          lines["financing:reserves_and_surplus"]), (D("0.00"), D("-16000.00"), D("-103416.66"), D("150416.66")))
        self.assertTrue(report["ties"])


class ADisposalInTheCashFlowTests(AnnualAccountsCase):
    """
    Review: plant of cost 50,000 with 40,000 depreciated, sold for 16,000 paid into the bank (O729 books it so),
    read operating +6,000 (the gain in profit) and investing +10,000 (the book value). AS 3 paras 12 and 15(b):
    the gain comes out of operating, and the 16,000 received is shown under investing.
    """

    def setUp(self):
        super().setUp()
        self.a["gain"] = Account.objects.create(code="4900", name="Gain on disposal of assets", account_type=I,
                                                schedule_heading="other_income")
        self.sale = JournalEntry.objects.create(date=datetime.date(2027, 3, 20), reference="FA-1")
        for account, debit, credit in (("bank", 16000, 0), ("accum", 40000, 0), ("ppe", 0, 50000),
                                       ("gain", 0, 6000)):
            JournalLine.objects.create(entry=self.sale, account=self.a[account], debit=D(debit), credit=D(credit))
        self.sale.post()

    def lines(self):
        report = annual.cash_flow(end=YEAR_END)
        self.assertTrue(report["ties"])
        return ({s["key"]: s["current"] for s in report["sections"]},
                {line["key"]: line["current"] for s in report["sections"] for line in s["lines"]}, report)

    def test_the_gain_is_out_of_operating_and_the_proceeds_are_investing(self):
        sections, lines, report = self.lines()
        self.assertEqual((sections["operating"], lines["fixed_asset_disposals"], lines["fixed_assets"],
                          lines["fixed_asset_proceeds"], sections["investing"], report["net_change"]["current"]),
                         (D("140000"), D("-6000"), D("-100000"), D("16000"), D("-84000"), D("-12000")))

    def test_reinstated_in_the_year_it_is_as_though_never_sold(self):
        self.sale.create_reversal(entry_date=datetime.date(2027, 3, 25), memo="reinstated")
        sections, lines, report = self.lines()
        self.assertEqual((sections["operating"], sections["investing"], lines["fixed_assets"]),
                         (D("140000"), D("-100000"), D("-100000")))
        self.assertNotIn("fixed_asset_proceeds", lines)

    def test_through_the_api_as_the_controller(self):
        user = User.objects.create_user("controller-cf")
        call_command("setup_roles", verbosity=0)
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)
        reply = client.get("/api/accounting/financial-statements/cash-flow/", {"end": "2027-03-31"})
        self.assertEqual(reply.status_code, 200, reply.content)
        investing = next(s for s in reply.json()["sections"] if s["key"] == "investing")
        self.assertEqual([(line["label"], line["current"]) for line in investing["lines"]], [
            ("Purchase of property, plant and equipment and intangibles, net of disposals on credit", "-100000.00"),
            ("Proceeds from disposal of property, plant and equipment and intangibles", "16000.00")])


class MicroAndSmallEnterprisesDuesTests(AnnualAccountsCase):
    """
    Review: Schedule III Division I splits trade payables into the dues of micro and small enterprises and the
    others'. Every vendor posts to the one control account, classified as others, so a micro vendor's 50,000 was
    reported among the others and no MSME line was ever shown.
    """

    def setUp(self):
        super().setUp()
        from apps.core.models import Party

        self.micro = Party.objects.create(code="V-TINY", name="Tiny Twine Works")
        PartyTaxProfile.objects.create(party=self.micro, msme_category="micro", udyam_number="UDYAM-MH-01-0000001")
        self.medium = Party.objects.create(code="V-MID", name="Middling Mills")
        PartyTaxProfile.objects.create(party=self.medium, msme_category="medium", udyam_number="UDYAM-MH-01-0000002")
        for party, amount in ((self.micro, 50000), (self.medium, 7000)):
            entry = JournalEntry.objects.create(date=datetime.date(2027, 3, 20), reference=f"BILL-{party.pk}")
            JournalLine.objects.create(entry=entry, account=self.a["inventory"], debit=D(amount))
            JournalLine.objects.create(entry=entry, account=self.a["ap"], party=party, credit=D(amount))
            entry.post()

    def test_the_balance_sheet_shows_them_apart(self):
        report = annual.balance_sheet(as_of=YEAR_END)
        side = report["equity_and_liabilities"]
        self.assertEqual((heading(side, "trade_payables_msme")["current"], heading(side, "trade_payables_others")["current"],
                          heading(side, "trade_payables_msme")["previous"]),
                         (D("50000"), D("107000"), D("0")))
        self.assertTrue(report["balanced"])

    def test_the_cash_flow_shows_the_change_in_each(self):
        operating = next(s for s in annual.cash_flow(end=YEAR_END)["sections"] if s["key"] == "operating")
        lines = {line["key"]: line["current"] for line in operating["lines"]}
        self.assertEqual((lines["working_capital:trade_payables_msme"], lines["working_capital:trade_payables_others"],
                          lines["working_capital:inventories"], operating["current"]),
                         (D("50000"), D("57000"), D("-117000"), D("140000")))


class AMoneyAccountThatIsALiabilityTests(AnnualAccountsCase):
    """
    Review: a cash credit kept as a liability that holds money (Account._check_money allows one) was read as other
    current liabilities. Its drawings showed as a working-capital inflow, so salaries paid from it moved no cash.
    """

    def setUp(self):
        super().setUp()
        self.a["cc"] = Account.objects.create(code="2450", name="Cash credit (liability)", account_type=L,
                                              holds_money=True)
        self.post(datetime.date(2027, 3, 20), "salaries", 90000, "cc")

    def test_drawn_on_it_is_a_borrowing(self):
        row = heading(annual.balance_sheet(as_of=YEAR_END)["equity_and_liabilities"], "short_term_borrowings")
        self.assertEqual([(a["code"], a["current"]) for a in row["accounts"]], [("1250", D("90000")),
                                                                               ("2450", D("90000"))])
        self.assertTrue(annual.balance_sheet(as_of=YEAR_END)["balanced"])

    def test_its_drawings_are_a_fall_in_cash_not_working_capital(self):
        report = annual.cash_flow(end=YEAR_END)
        sections = {s["key"]: s["current"] for s in report["sections"]}
        self.assertEqual((sections["operating"], report["net_change"]["current"], report["closing_cash"]["current"]),
                         (D("50000"), D("-118000"), D("310000")))
        self.assertTrue(report["ties"])


class DayBookTests(AnnualAccountsCase):
    def test_every_posted_entry_in_date_order(self):
        self.post(YEAR_END, "ar", 5000, "revenue", posted=False)
        rows = annual.day_book_rows(annual.day_book(THIS_YEAR, YEAR_END))
        self.assertEqual(len(rows), 12)
        self.assertEqual([row["date"] for row in rows], sorted(row["date"] for row in rows))
        self.assertEqual(rows[0]["lines"][0]["debit"], D("600000"))

    def test_a_window_that_ends_before_it_starts_is_refused(self):
        with self.assertRaises(ValidationError):
            annual.day_book(YEAR_END, THIS_YEAR)


class AnnualAccountsApiTests(AnnualAccountsCase):
    BASE = "/api/accounting/financial-statements/"

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user, made = User.objects.get_or_create(username=role.replace(" ", "_"))
        if made:
            user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_controller_reads_them_and_a_sales_rep_does_not(self):
        controller, rep = self.as_("Controller"), self.as_("Sales Rep")
        for path in ("schedule-iii-balance-sheet/?as_of=2027-03-31", "schedule-iii-profit-and-loss/?end=2027-03-31",
                     "cash-flow/?end=2027-03-31", "day-book/?from=2026-04-01&to=2027-03-31",
                     "trial-balance/?as_of=2027-03-31&download=xlsx", "headings/"):
            self.assertEqual(controller.get(self.BASE + path).status_code, 200, path)
            self.assertEqual(rep.get(self.BASE + path).status_code, 403, path)
        self.assertEqual(rep.get(f"/api/accounting/accounts/{self.a['bank'].pk}/ledger/?download=xlsx").status_code,
                         403)

    def test_the_figures_leave_as_exact_text(self):
        reply = self.as_("Controller").get(self.BASE + "schedule-iii-balance-sheet/?as_of=2027-03-31").json()
        self.assertEqual(reply["assets"]["current"], "1110000.00")
        self.assertTrue(reply["balanced"])
        flow = self.as_("Controller").get(self.BASE + "cash-flow/?end=2027-03-31").json()
        self.assertEqual(flow["closing_cash"]["current"], "400000.00")

    def test_the_day_book_pages_and_counts(self):
        reply = self.as_("Controller").get(self.BASE + "day-book/?from=2026-04-01&to=2027-03-31&page_size=5")
        self.assertEqual(reply["X-Total-Count"], "12")
        body = reply.json()
        self.assertEqual(len(body["entries"]), 5)
        self.assertEqual((body["debit"], body["credit"], body["balanced"]), ("2433000.00", "2433000.00", True))

    def workbook(self, path):
        reply = self.as_("Controller").get(self.BASE + path)
        self.assertEqual(reply.status_code, 200, path)
        self.assertEqual(reply["Content-Type"],
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        return read_back(reply.content)

    def test_each_statement_downloads_as_a_workbook(self):
        sheet = self.workbook("schedule-iii-balance-sheet/?as_of=2027-03-31&download=xlsx")
        self.assertIn(["TOTAL", "", "1110000.00", "868000.00"], sheet)
        sheet = self.workbook("schedule-iii-profit-and-loss/?end=2027-03-31&download=xlsx")
        self.assertIn(["XI. Profit (loss) for the period (IX - X)", "", "137000.00", "98000.00"], sheet)
        sheet = self.workbook("cash-flow/?end=2027-03-31&download=xlsx")
        self.assertIn(["Cash and cash equivalents at the end of the year", "", "400000.00", "428000.00"], sheet)
        sheet = self.workbook("day-book/?from=2026-04-01&to=2027-03-31&download=xlsx")
        self.assertEqual(sheet[-1][-2:], ["2433000.00", "2433000.00"])
        sheet = self.workbook("trial-balance/?as_of=2027-03-31&download=xlsx")
        self.assertIn(["Balances"], sheet)

    def test_the_day_book_workbook_reads_as_the_others_do(self):
        """Drive acct9: entry ids in the money style (40 read 40.00), ISO dates, and fixed names that overwrote."""
        controller = self.as_("Controller")
        reply = controller.get(self.BASE + "day-book/?from=2026-04-01&to=2027-03-31&download=xlsx")
        self.assertEqual(reply["Content-Disposition"], 'attachment; filename="day-book-2026-04-01-2027-03-31.xlsx"')
        sheet = read_back(reply.content)
        self.assertEqual(sheet[1], ["Day book", "01-04-2026 to 31-03-2027"])
        first = JournalEntry.objects.filter(posted=True, date__gte=THIS_YEAR).order_by("date", "pk").first()
        self.assertEqual(sheet[4][:2], ["01-04-2026", str(first.pk)])
        with zipfile.ZipFile(io.BytesIO(reply.content)) as archive:
            xml = archive.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn(f'<c r="B5" s="0"><v>{first.pk}</v></c>', xml)  # a number, not money
        reply = controller.get(self.BASE + "trial-balance/?as_of=2027-03-31&download=xlsx")
        self.assertEqual(reply["Content-Disposition"], 'attachment; filename="trial-balance-2027-03-31.xlsx"')

    def test_a_window_typed_backwards_is_refused_in_the_dates_the_screens_show(self):
        controller = self.as_("Controller")
        reply = controller.get(self.BASE + "day-book/?from=2026-12-20&to=2026-12-01")
        self.assertEqual((reply.status_code, reply.json()),
                         (400, ["The day book starts on 20-12-2026, after it ends on 01-12-2026."]))
        reply = controller.get(self.BASE + "cash-flow/?start=2026-12-20&end=2026-12-01")
        self.assertEqual((reply.status_code, reply.json()),
                         (400, ["The year starts on 20-12-2026, after it ends on 01-12-2026."]))
        reply = controller.get(self.BASE + "profit-and-loss/?start=2026-12-20&end=2026-12-01")
        self.assertEqual((reply.status_code, reply.json()),
                         (400, ["The window starts on 20-12-2026, after it ends on 01-12-2026."]))

    def test_every_report_over_a_window_refuses_it_backwards_where_it_is_worked_out(self):
        """Review of acct9: the trial balance still printed ISO dates, and the P&L's check sat in its view, so costs
        by centre, which works the P&L out too, answered 200 with zeros that 'foot'. Words in
        calc_w1g-acct/item2_windows.py."""
        from .analytic import costs_by_centre
        from .reports import profit_and_loss

        controller = self.as_("Controller")
        for path, words in (
            (self.BASE + "trial-balance/?start=2026-12-20&as_of=2026-12-01", "The period"),
            ("/api/accounting/cost-centres/report/?from=2026-12-20&to=2026-12-01", "The window"),
            (f"/api/accounting/accounts/{self.a['bank'].pk}/ledger/?from=2026-12-20&to=2026-12-01", "The ledger"),
            (f"/api/accounting/accounts/{self.a['bank'].pk}/ledger/?from=2026-12-20&to=2026-12-01&download=xlsx",
             "The ledger"),
        ):
            reply = controller.get(path)
            self.assertEqual((reply.status_code, reply.json()),
                             (400, [f"{words} starts on 20-12-2026, after it ends on 01-12-2026."]), path)
        for report in (profit_and_loss, costs_by_centre):
            with self.assertRaisesMessage(ValidationError,
                                          "The window starts on 20-12-2026, after it ends on 01-12-2026."):
                report("2026-12-20", "2026-12-01")
        reply = controller.get(self.BASE + "schedule-iii-balance-sheet/?as_of=2027-03-31&previous=2027-03-31")
        self.assertEqual((reply.status_code, reply.json()),
                         (400, ["The comparative date 31-03-2027 is not before 31-03-2027."]))

    def test_the_ledger_downloads_with_its_running_balance(self):
        reply = self.as_("Controller").get(
            f"/api/accounting/accounts/{self.a['bank'].pk}/ledger/?from=2026-04-01&to=2027-03-31&download=xlsx")
        sheet = read_back(reply.content)
        self.assertEqual(sheet[4][-1], "428000.00")  # the opening
        self.assertEqual(sheet[-1][-1], "490000.00")  # the closing

    def test_an_amount_at_ten_lakh_and_above_is_written_exactly(self):
        self.post(YEAR_END, "bank", "1234567.89", "capital")
        sheet = self.workbook("trial-balance/?as_of=2027-03-31&download=xlsx")
        self.assertIn("1724567.89", [row[5] for row in sheet if row and row[0] == "1200"])
