"""
A workbook written without a library (openpyxl is not a dependency here): the one the office's Excel downloads
go through (apps/web/export.py), every list and every report.

An .xlsx file is a zip of a few XML parts. What a cell holds decides how it is written:

- a Decimal is a number, written as the exact text the ledger holds: it never passes through a float on its way
  into the file, so 10,00,000.05 is in the file as 1000000.05, and shown at the places it carries (a unit cost's
  eight, a kilogramme's three, money's two);
- an int is a number shown as it is (a count, a line number: 40, not 40.00);
- a date is a date, Excel's own day number shown dd-mm-yyyy, so it sorts and filters as a date; a moment is the
  plant's clock reading at it (an aware moment is turned to the plant's day first), shown dd-mm-yyyy hh:mm;
- a str is text, kept as text however much it looks like a number (a GSTIN, a code "0012", a pincode);
- a bool is Yes or No; None is an empty cell; Bold(value) is any of these in bold.

apps/accounting/xlsx.py is the older writer of the annual workbooks, dates written as text there.
"""

import datetime
import io
import zipfile
from decimal import Decimal
from xml.sax.saxutils import escape

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Excel's day 0. Its 1900 is a leap year that never was, so counting from 30 December 1899 is right from
# 1 March 1900 on, which is every day this plant has.
EPOCH = datetime.date(1899, 12, 30)
DAY_SECONDS = Decimal(86400)
MOST_PLACES = 8  # a stock line's unit cost (StockMovement.unit_cost)
DATE_FORMAT = "dd-mm-yyyy"
MOMENT_FORMAT = "dd-mm-yyyy hh:mm"


class Bold:
    def __init__(self, value):
        self.value = value


def column_name(index):
    """A, B, ... Z, AA, AB ... for the 0-based column `index`."""
    name = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _text(value):
    # Characters XML 1.0 cannot carry are dropped rather than left to break the file.
    return escape("".join(ch for ch in str(value) if ch in "\t\n\r" or ord(ch) >= 32))


def places(value):
    """How many decimal places an exact figure carries: 1250.50 two, 12.345 three, 100 none."""
    exponent = value.as_tuple().exponent
    return min(-exponent, MOST_PLACES) if isinstance(exponent, int) and exponent < 0 else 0


def day_number(day):
    """Excel's number for a day."""
    return (day - EPOCH).days


def moment_number(moment):
    """Excel's number for a moment on the plant's clock: the day, and the part of it gone by."""
    from django.utils import timezone

    if timezone.is_aware(moment):
        moment = timezone.localtime(moment)
    seconds = moment.hour * 3600 + moment.minute * 60 + moment.second
    return (Decimal(day_number(moment.date())) + Decimal(seconds) / DAY_SECONDS).quantize(Decimal("1E-10"))


class _Styles:
    """The cell formats a workbook uses, numbered as it meets them: 0 plain, 1 bold, then each number format."""

    def __init__(self):
        self.formats = {}  # format code -> numFmtId
        self.cells = [(0, 0), (0, 1)]  # (numFmtId, fontId)

    def _format(self, code):
        if code not in self.formats:
            self.formats[code] = 164 + len(self.formats)
        return self.formats[code]

    def index(self, code, bold):
        key = (self._format(code) if code else 0, 1 if bold else 0)
        if key not in self.cells:
            self.cells.append(key)
        return self.cells.index(key)

    def xml(self):
        formats = "".join(f'<numFmt numFmtId="{number}" formatCode="{_text(code)}"/>'
                          for code, number in self.formats.items())
        applied = {True: ' applyNumberFormat="1"', False: ""}
        bolded = {True: ' applyFont="1"', False: ""}
        cells = "".join(
            f'<xf numFmtId="{number}" fontId="{font}" fillId="0" borderId="0" xfId="0"'
            f'{applied[bool(number)]}{bolded[bool(font)]}/>'
            for number, font in self.cells)
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            + (f'<numFmts count="{len(self.formats)}">{formats}</numFmts>' if self.formats else "")
            + '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(self.cells)}">{cells}</cellXfs></styleSheet>')


def _number_format(digits):
    return "#,##0" + ("." + "0" * digits if digits else "")


def _cell(reference, value, styles):
    bold = isinstance(value, Bold)
    if bold:
        value = value.value
    plain = styles.index(None, bold) if bold else 0
    if value is None or value == "":
        return f'<c r="{reference}" s="{plain}"/>' if bold else ""
    if isinstance(value, bool):
        value = "Yes" if value else "No"
    if isinstance(value, int):
        return f'<c r="{reference}" s="{plain}"><v>{value}</v></c>'
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"{value} is not a figure a workbook can hold.")
        style = styles.index(_number_format(places(value)), bold)
        return f'<c r="{reference}" s="{style}"><v>{format(value + 0, "f")}</v></c>'
    if isinstance(value, datetime.datetime):
        style = styles.index(MOMENT_FORMAT, bold)
        return f'<c r="{reference}" s="{style}"><v>{format(moment_number(value), "f")}</v></c>'
    if isinstance(value, datetime.date):
        style = styles.index(DATE_FORMAT, bold)
        return f'<c r="{reference}" s="{style}"><v>{day_number(value)}</v></c>'
    return f'<c r="{reference}" s="{plain}" t="inlineStr"><is><t xml:space="preserve">{_text(value)}</t></is></c>'


class Sheet:
    """
    One sheet: `rows` a list of lists of cells. `header` rows at the top stay in view as the rest scrolls, and
    the last of them carries Excel's filter buttons when `filters` is set.
    """

    def __init__(self, name, rows, widths=None, header=0, filters=False):
        self.name, self.rows, self.widths, self.header, self.filters = name, rows, widths or [], header, filters

    def xml(self, styles):
        out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
               '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">']
        if self.header:
            out.append(f'<sheetViews><sheetView workbookViewId="0"><pane ySplit="{self.header}" '
                       f'topLeftCell="A{self.header + 1}" activePane="bottomLeft" state="frozen"/>'
                       '</sheetView></sheetViews>')
        if self.widths:
            out.append("<cols>" + "".join(
                f'<col min="{i + 1}" max="{i + 1}" width="{width}" customWidth="1"/>'
                for i, width in enumerate(self.widths)) + "</cols>")
        out.append("<sheetData>")
        for r, row in enumerate(self.rows, start=1):
            cells = "".join(_cell(f"{column_name(c)}{r}", value, styles) for c, value in enumerate(row))
            out.append(f'<row r="{r}">{cells}</row>')
        out.append("</sheetData>")
        if self.filtered():
            out.append(f'<autoFilter ref="{self.filtered()}"/>')
        out.append("</worksheet>")
        return "".join(out)

    def filtered(self, absolute=False):
        """The range Excel's filter buttons cover (A1:F12), from the last header row to the last row; or ''."""
        wide = max((len(row) for row in self.rows), default=0)
        if not (self.filters and self.header and wide):
            return ""
        dollar = "$" if absolute else ""
        last = max(len(self.rows), self.header)
        return f"{dollar}A{dollar}{self.header}:{dollar}{column_name(wide - 1)}{dollar}{last}"


def _sheet_name(name, taken):
    # Excel refuses []:*?/\ in a sheet's name, and more than 31 characters, and the same name twice.
    cleaned = " ".join("".join(" " if ch in "[]:*?/\\" else ch for ch in str(name)).split())[:31].strip() or "Sheet"
    candidate, n = cleaned, 2
    while candidate.lower() in taken:
        suffix = f" ({n})"
        candidate, n = cleaned[:31 - len(suffix)] + suffix, n + 1
    taken.add(candidate.lower())
    return candidate


def workbook(sheets):
    """The bytes of an .xlsx file holding `sheets` (Sheet), in order."""
    styles = _Styles()
    parts = [sheet.xml(styles) for sheet in sheets]  # first, so the styles hold every format they used
    taken = set()
    names = [_sheet_name(sheet.name, taken) for sheet in sheets]
    # The filter buttons need their range named, or Excel repairs the file on opening it.
    named = "".join(f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">'
                    f"'{_text(name)}'!{sheet.filtered(absolute=True)}</definedName>"
                    for i, (name, sheet) in enumerate(zip(names, sheets)) if sheet.filtered())
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
                      'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                      for i in range(1, len(parts) + 1))
            + '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>'))
        archive.writestr("_rels/.rels", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>'))
        archive.writestr("xl/workbook.xml", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
            + "".join(f'<sheet name="{_text(name)}" sheetId="{i}" r:id="rId{i}"/>'
                      for i, name in enumerate(names, start=1))
            + '</sheets>' + (f"<definedNames>{named}</definedNames>" if named else "") + '</workbook>'))
        archive.writestr("xl/_rels/workbook.xml.rels", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" '
                      'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                      f'Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(parts) + 1))
            + f'<Relationship Id="rId{len(parts) + 1}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/></Relationships>'))
        archive.writestr("xl/styles.xml", styles.xml())
        for i, part in enumerate(parts, start=1):
            archive.writestr(f"xl/worksheets/sheet{i}.xml", part)
    return buffer.getvalue()


def file_name(title, extension="xlsx"):
    """'Invoices, by customer' -> invoices-by-customer.xlsx: letters, digits and hyphens only."""
    stem = "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in str(title).lower())
    stem = "-".join(part for part in stem.split("-") if part) or "export"
    return f"{stem[:80]}.{extension}"


def response(title, sheets):
    from django.http import HttpResponse

    reply = HttpResponse(workbook(sheets), content_type=CONTENT_TYPE)
    reply["Content-Disposition"] = f'attachment; filename="{file_name(title)}"'
    return reply
