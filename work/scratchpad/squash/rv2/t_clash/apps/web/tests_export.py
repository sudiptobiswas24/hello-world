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

    @override_settings(TIME_ZONE="Asia/Kolkata")
    def test_a_list_downloads_as_the_screen_shows_it(self):
        # A moment is written on the plant's clock: 10:30 in Kolkata is 46082.4375 there.
        answer = self.export()
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(answer["Content-Type"], xlsx.CONTENT_TYPE)
        self.assertEqual(answer["Content-Disposition"], 'attachment; filename="invoices.xlsx"')
        book = read_workbook(answer.content)
        self.assertEqual(list(book), ["Invoices", "About"])
        header, first, second, foot = book["Invoices"]
        self.assertEqual([value for value, _ in header], ["Number", "Date", "Total", "Signed"])
        self.assertEqual(first, [("0012", "text"), (Decimal("46082"), "dd-mm-yyyy"), (Decimal("1000.00"), "#,##0.00"),
                                 (Decimal("46082.4375000000"), "dd-mm-yyyy hh:mm")])
        self.assertEqual(second[:3], [("INV-2", "text"), (Decimal("46113"), "dd-mm-yyyy"), (Decimal("300.00"), "#,##0.00")])
        self.assertEqual(foot[2], (Decimal("1300.00"), "#,##0.00"))
        about = {row[0][0]: row[1][0] for row in book["About"] if len(row) > 1}
        self.assertEqual((about["Narrowed by"], about["Rows"], about["Read from"]), ("Posted: Yes", Decimal("2"), INVOICES))
        self.assertEqual(about["Downloaded by"], "AR_Manager")

    def test_a_rep_downloads_from_the_list_they_read(self):
        # A rep reads the invoice list (their own customers'); the download asks the same list the same way.
        self.assertEqual(self.export("Sales Rep").status_code, 200)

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
        wrong = client.post(EXPORT, {**report, "query": {"group_by": "colour"}}, format="json")
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("Group by one of", str(wrong.json()))
        self.assertEqual(self.export("AR Manager", **{**report, "query": {}}).status_code, 403)
