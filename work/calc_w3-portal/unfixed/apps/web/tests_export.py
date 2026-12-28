"""
Any list or report downloaded as an Excel workbook (apps/web/export.py, apps/core/xlsx.py): what the screen shows,
figures as numbers at their own places, days as dates, codes as text, the narrowing said on an About sheet, and
only for whoever may read the list or report it is a download of.

The day numbers are Excel's, worked by hand in /home/user/work/calc_w2-plat/excel_scenarios.py:
2026-03-01 is 46082, and 10:30 that morning 46082.4375.
"""

import datetime
import io
import re
import zipfile
from decimal import Decimal
from xml.etree import ElementTree

from django.contrib.auth.models import User
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from apps.core import xlsx
from apps.sales.tests_screens_api import ScreensTestCase

EXPORT = "/api/web/export/"
INVOICES = "/api/sales/invoices/"
NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def read_workbook(content):
    """
    {sheet name: [[(value, format), ...], ...]} as Excel would read the file: a number cell's value as a Decimal
    with the number format its style names ('' for none), text as str with format 'text'.
    """
    archive = zipfile.ZipFile(io.BytesIO(content))
    styles = ElementTree.fromstring(archive.read("xl/styles.xml"))
    codes = {fmt.get("numFmtId"): fmt.get("formatCode") for fmt in styles.iterfind(".//x:numFmt", NS)}
    formats = [codes.get(xf.get("numFmtId"), "") for xf in styles.find("x:cellXfs", NS)]
    book = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    names = [sheet.get("name") for sheet in book.iterfind(".//x:sheet", NS)]
    sheets = {}
    for index, name in enumerate(names, start=1):
        root = ElementTree.fromstring(archive.read(f"xl/worksheets/sheet{index}.xml"))
        rows = []
        for row in root.iterfind(".//x:row", NS):
            cells = {}
            for c in row.iterfind("x:c", NS):
                column = re.match(r"[A-Z]+", c.get("r")).group()
                position = 0
                for letter in column:
                    position = position * 26 + ord(letter) - 64
                if c.get("t") == "inlineStr":
                    cells[position - 1] = ("".join(c.find("x:is", NS).itertext()), "text")
                elif c.find("x:v", NS) is not None:
                    cells[position - 1] = (Decimal(c.find("x:v", NS).text), formats[int(c.get("s", 0))])
                else:
                    cells[position - 1] = (None, formats[int(c.get("s", 0))])
            rows.append([cells.get(i, (None, "")) for i in range(max(cells, default=-1) + 1)])
        sheets[name] = rows
    return sheets


class WriterTests(SimpleTestCase):
    def test_each_kind_of_cell_is_written_as_what_it_is(self):
        moment = datetime.datetime(2026, 3, 1, 10, 30)
        content = xlsx.workbook([xlsx.Sheet("Kinds", [
            ["0012", Decimal("1250.50"), Decimal("12.345"), Decimal("10.00000000"), 40, datetime.date(2026, 3, 1),
             moment, True, None, Decimal("1000000.05"), Decimal("-0.50")],
        ])])
        [row] = read_workbook(content)["Kinds"]
        self.assertEqual(row, [
            ("0012", "text"), (Decimal("1250.50"), "#,##0.00"), (Decimal("12.345"), "#,##0.000"),
            (Decimal("10.00000000"), "#,##0.00000000"), (Decimal("40"), ""), (Decimal("46082"), "dd-mm-yyyy"),
            (Decimal("46082.4375000000"), "dd-mm-yyyy hh:mm"), ("Yes", "text"), (None, ""),
            (Decimal("1000000.05"), "#,##0.00"), (Decimal("-0.50"), "#,##0.00"),
        ])

    def test_a_sheet_name_excel_refuses_is_made_one_it_takes(self):
        content = xlsx.workbook([xlsx.Sheet("Sales: by [customer]/month and a very long name", [["a"]]),
                                 xlsx.Sheet("about", [["b"]]), xlsx.Sheet("About", [["c"]])])
        self.assertEqual(list(read_workbook(content)), ["Sales by customer month and a v", "about", "About (2)"])

    def test_the_file_name_is_letters_digits_and_hyphens(self):
        self.assertEqual(xlsx.file_name("Invoices, by customer"), "invoices-by-customer.xlsx")
        self.assertEqual(xlsx.file_name("बिक्री"), "export.xlsx")


class ExportTests(ScreensTestCase):
    def setUp(self):
        super().setUp()
        for quantity in ("10", "3"):
            self.make_order(quantity=quantity).create_invoice(self.ar).post()

    def book(self, **changes):
        body = {
            "endpoint": INVOICES, "query": {"posted": "true"}, "title": "Invoices",
            "columns": [{"label": "Number", "kind": "text"}, {"label": "Date", "kind": "date"},
                        {"label": "Total", "kind": "money"}, {"label": "Signed", "kind": "moment"}],
            "rows": [["0012", {"d": "2026-03-01"}, {"n": "1000.00"}, {"t": "2026-03-01T10:30:00+05:30"}],
                     ["INV-2", {"d": "2026-04-01"}, {"n": "300.00"}, None]],
            "foot": [None, None, {"n": "1300.00"}, None],
            "narrowing": ["Posted: Yes"],
        }
        body.update(changes)
        return body

    def export(self, role="AR Manager", **changes):
        return self.as_(role).post(EXPORT, self.book(**changes), format="json")

    # Refusals first.
    def test_refusals(self):
        def refused(changes, status=400, key=None, role="AR Manager"):
            answer = self.export(role, **changes)
            self.assertEqual(answer.status_code, status, (changes, answer.content))
            if key:
                self.assertIn(key, answer.json(), answer.content)
            return answer

        refused({"endpoint": "/app/sales/invoices"}, key="endpoint")
        refused({"endpoint": "/api/sales/nowhere/"}, key="endpoint")
        refused({"endpoint": f"{INVOICES}?posted=true"}, key="endpoint")
        refused({"endpoint": EXPORT}, key="endpoint")
        refused({"rows": [[{"x": "1"}]]}, key="rows")
        refused({"rows": [[{"n": "12,5"}]]}, key="rows")
        refused({"rows": [[{"n": "1e5"}]]}, key="rows")
        refused({"rows": [[{"d": "2026-13-01"}]]}, key="rows")
        refused({"rows": [[{"t": "yesterday"}]]}, key="rows")
        refused({"rows": [["a", "b", "c", "d", "e"]]}, key="rows")
        refused({"rows": [[]] * 20_001}, key="rows")
        refused({"columns": []}, key="columns")
        refused({"columns": [{"label": "Total", "kind": "pie"}]}, key="columns")
        refused({"title": " "}, key="title")
        refused({"query": {"posted": ["true"]}}, key="query")
        refused({"query": {"meter": "1"}})  # the list itself refuses a narrowing it does not take
        # Whoever may not read the list may not download it: a payroll officer reads no invoices.
        answer = refused({}, status=403, role="Payroll Officer")
        self.assertIn("may not read", answer.json()["detail"])
        self.assertEqual(APIClient().post(EXPORT, self.book(), format="json").status_code, 403)

    def listed(self, role="AR Manager"):
        """The invoice list as the screen reads it, as `role`: its rows, and the workbook's rows and ids from them."""
        rows = self.as_(role).get(INVOICES, {"posted": "true", "page_size": "500"}).json()
        cells = [[row["number"], {"d": row["invoice_date"]}, {"n": row["total"]}] for row in rows]
        return rows, cells, [row["id"] for row in rows]

    def list_book(self, role="AR Manager", **changes):
        rows, cells, ids = self.listed(role)
        return {**self.book(), "columns": [{"label": "Number", "kind": "text", "key": "number"},
                                           {"label": "Date", "kind": "date", "key": "invoice_date"},
                                           {"label": "Total", "kind": "money", "key": "total"}],
                "rows": cells, "ids": ids, "foot": None, **changes}

    def test_a_list_downloads_as_the_screen_shows_it(self):
        rows, cells, ids = self.listed()
        self.assertEqual(len(rows), 2)
        answer = self.as_("AR Manager").post(EXPORT, self.list_book(), format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(answer["Content-Type"], xlsx.CONTENT_TYPE)
        self.assertEqual(answer["Content-Disposition"], 'attachment; filename="invoices.xlsx"')
        book = read_workbook(answer.content)
        self.assertEqual(list(book), ["Invoices", "About"])
        header, first, second = book["Invoices"]
        self.assertEqual([value for value, _ in header], ["Number", "Date", "Total"])
        serial = (datetime.date.fromisoformat(rows[0]["invoice_date"]) - datetime.date(1899, 12, 30)).days
        self.assertEqual(first, [(rows[0]["number"], "text"), (Decimal(serial), "dd-mm-yyyy"),
                                 (Decimal(rows[0]["total"]), "#,##0.00")])
        self.assertEqual(second[0], (rows[1]["number"], "text"))
        about = {row[0][0]: row[1][0] for row in book["About"] if len(row) > 1}
        self.assertEqual((about["Narrowed by"], about["Rows"], about["Read from"]), ("Posted: Yes", Decimal("2"), INVOICES))
        self.assertEqual(about["Downloaded by"], "AR_Manager")
        self.assertNotIn("Worked out on the screen", about)

    def test_o855_rows_the_list_does_not_hold_are_refused(self):
        """O855: typed-in rows were written under "Read from /api/sales/invoices/" and "Downloaded by"."""
        rows, cells, ids = self.listed()

        def refused(changes, key, words):
            answer = self.as_("AR Manager").post(EXPORT, self.list_book(**changes), format="json")
            self.assertEqual(answer.status_code, 400, (changes, answer.content))
            self.assertIn(words, answer.json()[key][0])

        typed = [cells[0][:2] + [{"n": "999.00"}], cells[1]]
        refused({"rows": typed}, "rows", f"Row 1: 999.00 is not what {INVOICES} holds for that row in total.")
        refused({"rows": [cells[0]]}, "rows", f"The screen sent 1 rows; {INVOICES} finds 2 with this narrowing.")
        refused({"rows": [cells[0], cells[0]], "ids": [ids[0], ids[0]]}, "ids", "These are not the rows")
        refused({"ids": [ids[0], ids[0] + 1000]}, "ids", "These are not the rows")
        refused({"ids": None}, "ids", "Send each row's id")
        # A row the list holds, sent with another row's id, is not that row.
        refused({"ids": list(reversed(ids))}, "rows", "is not what")
        refused({"rows": [[cells[0][0], {"d": "2026-01-01"}, cells[0][2]], cells[1]]}, "rows",
                "2026-01-01 is not what")
        # Words are the screen's own and are not compared ("Draft" where there is no number yet).
        words = [["Draft", cells[0][1], cells[0][2]], cells[1]]
        self.assertEqual(self.as_("AR Manager").post(EXPORT, self.list_book(rows=words), format="json").status_code, 200)

    def test_a_rep_downloads_from_the_list_they_read(self):
        # A rep reads the invoice list (their own customers'); the download asks the same list the same way, and
        # compares the rows with what the rep reads there (O855).
        rows, _cells, _ids = self.listed("Sales Rep")
        self.assertEqual(len(rows), 2)
        answer = self.as_("Sales Rep").post(EXPORT, self.list_book("Sales Rep"), format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(self.export("Sales Rep").status_code, 400)  # rows typed in, not the list's

    def test_a_report_downloads_with_its_own_refusals(self):
        # The margins report, as whoever reads the plant's figures; a group it does not offer is its own refusal.
        report = {"endpoint": "/api/web/margins/", "title": "Margins",
                  "columns": [{"label": "Customer", "kind": "text"}, {"label": "Sold", "kind": "money"}],
                  "rows": [["Acme", {"n": "1300.00"}]], "foot": ["Total", {"n": "1,300.00".replace(",", "")}]}
        controller = User.objects.create_user("controller")
        from django.contrib.auth.models import Group

        controller.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(controller)
        made = client.post(EXPORT, {**report, "query": {"group_by": "customer"}}, format="json")
        self.assertEqual(made.status_code, 200, made.content)
        self.assertEqual(read_workbook(made.content)["Margins"][2], [("Total", "text"), (Decimal("1300.00"), "#,##0.00")])
        # A figure the report did not answer is the screen's own working, and the About sheet says so (O855).
        about = {row[0][0]: row[1][0] for row in read_workbook(made.content)["About"] if len(row) > 1}
        typed = client.post(EXPORT, {**report, "rows": [["Acme", {"n": "999.00"}]], "query": {"group_by": "customer"}},
                            format="json")
        typed_about = {row[0][0]: row[1][0] for row in read_workbook(typed.content)["About"] if len(row) > 1}
        self.assertEqual(typed_about["Worked out on the screen"], "Sold")
        self.assertEqual((about.get("Worked out on the screen"), about["Read from"]), (None, "/api/web/margins/"))
        # A moment is written on the plant's clock: 10:30 in Kolkata is 46082.4375 there (calc_w2-plat).
        with override_settings(TIME_ZONE="Asia/Kolkata"):
            signed = client.post(EXPORT, {**report, "columns": [*report["columns"], {"label": "Signed", "kind": "moment"}],
                                          "rows": [["Acme", {"n": "1300.00"}, {"t": "2026-03-01T10:30:00+05:30"}]],
                                          "foot": None, "query": {"group_by": "customer"}}, format="json")
        self.assertEqual(signed.status_code, 200, signed.content)
        self.assertEqual(read_workbook(signed.content)["Margins"][1][2], (Decimal("46082.4375000000"), "dd-mm-yyyy hh:mm"))
        wrong = client.post(EXPORT, {**report, "query": {"group_by": "colour"}}, format="json")
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("Group by one of", str(wrong.json()))
        self.assertEqual(self.export("AR Manager", **{**report, "query": {}}).status_code, 403)


class ExportReviewTests(ExportTests):
    """The review of w3-portal: a list's foot, and a figure in a column that is not its own field."""

    def test_a_lists_foot_is_its_columns_total(self):
        # Two invoices of 300.00 and 1000.00: a foot of 99,999,999.00 was written bold under "Read from" the list.
        rows, cells, ids = self.listed()
        self.assertEqual(sorted(Decimal(row["total"]) for row in rows), [Decimal("300.00"), Decimal("1000.00")])
        forged = self.as_("AR Manager").post(EXPORT, self.list_book(foot=["Total", "", {"n": "99999999.00"}]),
                                             format="json")
        self.assertEqual(forged.status_code, 400, forged.content)
        self.assertEqual(forged.json()["foot"], ["The foot's 99999999.00 under Total is not its column's total over "
                                                 "the rows (1300.00): a list's foot is worked out of the rows it reads."])
        a_day = self.as_("AR Manager").post(EXPORT, self.list_book(foot=["Total", {"d": "2026-03-01"}, None]),
                                            format="json")
        self.assertEqual(a_day.status_code, 400, a_day.content)
        footed = self.as_("AR Manager").post(EXPORT, self.list_book(foot=["Total", "", {"n": "1300.00"}]),
                                             format="json")
        self.assertEqual(footed.status_code, 200, footed.content)
        self.assertEqual(read_workbook(footed.content)["Invoices"][-1],
                         [("Total", "text"), (None, ""), (Decimal("1300.00"), "#,##0.00")])

    def test_a_figure_is_compared_with_its_own_columns_field(self):
        # Each row's id in the Total column (2 and 1 for 300.00 and 1000.00) was a figure the row holds, and passed.
        rows, cells, ids = self.listed()
        swapped = [[c[0], c[1], {"n": str(r["id"])}] for c, r in zip(cells, rows)]
        answer = self.as_("AR Manager").post(EXPORT, self.list_book(rows=swapped), format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertIn(f"is not what {INVOICES} holds for that row in total.", answer.json()["rows"][0])
        # A column holding figures that names no field of the rows cannot be compared, and is refused.
        unnamed = self.list_book()
        unnamed["columns"] = [{"label": "Number", "kind": "text"}, {"label": "Date", "kind": "date"},
                              {"label": "Total", "kind": "money"}]
        refused = self.as_("AR Manager").post(EXPORT, unnamed, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("names no field", refused.json()["columns"][0])

    def test_a_reports_foot_not_in_its_answer_is_named_as_worked_out(self):
        report = {"endpoint": "/api/web/margins/", "title": "Margins", "query": {"group_by": "customer"},
                  "columns": [{"label": "Customer", "kind": "text"}, {"label": "Sold", "kind": "money"}],
                  "rows": [["Acme", {"n": "1300.00"}]], "foot": ["Total", {"n": "99999999.00"}]}
        controller = User.objects.create_user("controller")
        from django.contrib.auth.models import Group

        controller.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(controller)
        made = client.post(EXPORT, report, format="json")
        self.assertEqual(made.status_code, 200, made.content)
        about = {row[0][0]: row[1][0] for row in read_workbook(made.content)["About"] if len(row) > 1}
        self.assertEqual(about["Worked out on the screen"], "Sold (total)")
