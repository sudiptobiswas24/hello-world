"""
The plant's documents on paper: one A4 layout every printed document
shares (letterhead, the party, the details block, a table, totals, a
note, the footer), built on reportlab, which is pure Python. WeasyPrint
would give nicer typography but needs cairo and pango on the server, a
deployment burden for documents this plain.

Each module renders its own documents with `render_document`; what is
here knows nothing about invoices or challans.
"""

from decimal import Decimal
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from django.utils.html import conditional_escape, format_html
from django.utils.safestring import SafeString, mark_safe
from reportlab.platypus import Paragraph as _ReportlabParagraph
from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle

from apps.core import barcode, company_logo
from apps.core.models import Company

INK = colors.HexColor("#1a1a1a")
MUTED = colors.HexColor("#666666")
RULE = colors.HexColor("#d4d4d4")
BAND = colors.HexColor("#f4f4f4")


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "title", parent=base["Heading1"], fontSize=20, leading=24, textColor=INK, spaceAfter=2
        ),
        "h2": ParagraphStyle(
            "h2", parent=base["Normal"], fontSize=8, leading=11, textColor=MUTED,
            spaceAfter=3, fontName="Helvetica-Bold",
        ),
        "body": ParagraphStyle("body", parent=base["Normal"], fontSize=9, leading=12, textColor=INK),
        "right": ParagraphStyle(
            "right", parent=base["Normal"], fontSize=9, leading=12, alignment=TA_RIGHT, textColor=INK
        ),
        "muted": ParagraphStyle(
            "muted", parent=base["Normal"], fontSize=8, leading=11, textColor=MUTED
        ),
    }


def printable(value):
    """
    Text as reportlab must be given it (O319). A Paragraph reads its text as
    markup, so a party called "Sharma <Raipur> & Sons" printed "Sharma & Sons":
    the brackets were taken for a tag and dropped. Everything is escaped
    unless it was built as markup on purpose, with `format_html`, `lines` or
    `bold` (Django's safe strings), so a caller cannot forget.
    """
    # Quotes are not markup to reportlab outside a tag, and its numeric entity printed "buyer ' s": only
    # &, < and > are escaped, here and in what format_html escaped for its arguments.
    escaped = conditional_escape("" if value is None else value)
    return mark_safe(escaped.replace("&#x27;", "'").replace("&quot;", '"'))


def Paragraph(text, style):
    """The only Paragraph this module builds: its text escaped unless it is markup made on purpose."""
    return _ReportlabParagraph(printable(text), style)


def lines(parts):
    """Lines one under another, each escaped unless it is markup already."""
    return mark_safe("<br/>".join(printable(part) for part in parts))


def bold(value):
    return format_html("<b>{}</b>", value)


def address_block(address):
    return "" if address is None else lines(address.formatted().splitlines())


def grouped(value, places=2, indian=True):
    """
    A figure with its thousands marked, the Indian way unless told otherwise:
    17,64,000.00, not 1,764,000.00 (O409). Every PDF printed the western way
    under an amount in words that said "seventeen lakh", while every screen
    showed lakhs. The last three digits, then pairs.
    """
    value = Decimal(value)
    text = f"{abs(value):.{places}f}"
    whole, _, fraction = text.partition(".")
    if indian and len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        pairs = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([head, *pairs, tail])
    elif not indian:
        whole = f"{int(whole):,}"
    sign = "-" if value < 0 and Decimal(text) != 0 else ""
    return sign + whole + (f".{fraction}" if fraction else "")


def counted(quantity):
    """A quantity as a document prints it: whole sacks as 18,00,000, a part as many places as it has, up to four."""
    quantity = Decimal(quantity)
    if quantity == quantity.to_integral_value():
        return grouped(quantity, places=0)
    places = min(max(-quantity.normalize().as_tuple().exponent, 1), 4)
    return grouped(quantity, places=places)


def money(amount, currency):
    """
    Money as a document prints it (O409). Rupees in lakhs and no sign: the
    letterhead fonts have no glyph for the rupee sign, which printed as a
    black box before every amount, and the amount in words already says
    "Rupees". Another currency, the western way, with its sign where the font
    can draw it and its code where it cannot.
    """
    if currency is None or currency.code == "INR":
        return grouped(amount)
    symbol = currency.symbol or ""
    try:
        symbol.encode("cp1252")
    except UnicodeEncodeError:
        symbol = ""
    return f"{symbol or currency.code + ' '}{grouped(amount, indian=False)}"


def in_words_of_money(*amounts):
    """
    Base-currency figures as a person reads money, through the one money
    formatter: 1,28,82,100.00 against 1,20,00,000.00, not 12882100.00
    against 12000000.00 (O426). The credit limit and the exposure it is
    weighed against are both in the base currency, as a purchase budget and
    what it would be over are (O440).
    """
    from apps.core.models import Currency

    base = Currency.objects.filter(is_base=True).first()
    return tuple(money(amount, base) for amount in amounts)


# render_document's `logo` when the caller says nothing: the company's logo as it stands, unless the letterhead it
# was given was kept with the logo it printed (printed_letterhead: a kept head reprints the logo it was issued with).
CURRENT = object()


def render_document(*, heading, document, party, address, meta, totals,
                     party_label="BILL TO", note=None, table=None, currency=None,
                     number="", qr=None, letterhead_text=None, party_text=None,
                     subheading=None, blocks=(), signatory=None, footer=None, logo=CURRENT):
    """
    `meta` is [[label, value]] for the details block; `totals` is
    [[label, Decimal]] with the last row emphasised as the bottom line.

    `table` is (header, rows, col_widths) for documents whose body isn't a
    list of priced lines — a statement, for instance. Without it the body
    is built from `document.lines`.

    A document that prints what it was issued as, rather than the company
    and the party as they stand today (a tax invoice), passes
    `letterhead_text` and `party_text`. `subheading` prints under the
    heading (which copy this is); `blocks` are (label, text) printed after
    the totals; `signatory` closes the page with who signs for whom; `footer`
    is the bottom line's parts, when the company as it stands is not what
    the document was issued by; it prints as passed, nothing added (O566).

    Every page's head carries the company's logo above its letterhead (apps/core/company_logo.py): the one head
    every PDF of the system is printed with, so the logo uploaded once is on all of them. `logo` names another (a
    kept CompanyLogo's id) or None for none; a letterhead built by printed_letterhead() from a kept issuer() carries
    the logo it was issued with, and a page printed from it reprints that one.
    """
    company = Company.get()
    currency = currency or getattr(document, "currency", None)
    style = _styles()
    buffer = BytesIO()

    template = SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
        title=f"{heading} {number or getattr(document, 'number', '')}".strip(),
        author=company.name,
    )

    shown_number = number or getattr(document, "number", "") or ""
    title = [Paragraph(heading, style["title"])]
    if subheading:
        title.append(Paragraph(bold(subheading), style["right"]))
    if shown_number:
        # The number as Code 128, so the paper scans back into the system
        # (a purchase order at the gate, a challan at dispatch).
        # Drawn by apps/core/barcode.py, the one Code 128 drawer (O436).
        try:
            title.append(barcode.drawing(shown_number, height=9 * mm, module=0.3 * mm))
        except ValueError:
            pass  # A character Code 128 set B cannot carry: the paper goes out without the bars.
    if logo is CURRENT:
        logo = getattr(letterhead_text, "logo", CURRENT)
    if logo is CURRENT:
        logo = company.logo_id
    head = Paragraph(letterhead_text or letterhead(company), style["body"])
    drawn = company_logo.drawing(logo)
    story = [
        Table(
            [[[drawn, Spacer(1, 2 * mm), head] if drawn is not None else head, title]],
            colWidths=[95 * mm, 79 * mm],
            style=TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]),
        ),
        Spacer(1, 2 * mm),
        Table(
            [[Paragraph(party_label, style["h2"]), "", Paragraph("DETAILS", style["h2"])],
             [Paragraph(party_text or lines([bold(party.name), address_block(address)]), style["body"]),
              "",
              Table(
                  [[Paragraph(label, style["muted"]), Paragraph(value, style["body"])]
                   for label, value in meta],
                  colWidths=[24 * mm, 50 * mm],
                  style=TableStyle([
                      ("VALIGN", (0, 0), (-1, -1), "TOP"),
                      ("LEFTPADDING", (0, 0), (-1, -1), 0),
                      ("TOPPADDING", (0, 0), (-1, -1), 1),
                      ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                  ]),
              )]],
            colWidths=[80 * mm, 20 * mm, 74 * mm],
            style=TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ]),
        ),
        Spacer(1, 8 * mm),
    ]

    if table is not None:
        header, body, col_widths = table
        rows = [[Paragraph(bold(cell), style["muted"]) for cell in header]]
        for row in body:
            rows.append([
                Paragraph(cell, style["body" if index == 0 else "right"])
                for index, cell in enumerate(row)
            ])
    else:
        header = ["Description", "Qty", "Unit price", "Disc", "Tax", "Amount"]
        col_widths = [68 * mm, 18 * mm, 26 * mm, 14 * mm, 20 * mm, 28 * mm]
        rows = [[Paragraph(bold(cell), style["muted"]) for cell in header]]
        for line in document.lines.all():
            tax_names = ", ".join(tax.code for tax, _ in line.tax_amounts()) or "—"
            rows.append([
                Paragraph(line.label(), style["body"]),
                Paragraph(counted(line.quantity), style["right"]),
                Paragraph(money(line.unit_price, currency), style["right"]),
                Paragraph(
                    f"{line.discount_percent:,.0f}%" if line.discount_percent else "—",
                    style["right"],
                ),
                Paragraph(tax_names, style["right"]),
                Paragraph(money(line.net_amount(), currency), style["right"]),
            ])

    story.append(
        Table(
            rows,
            colWidths=col_widths,
            repeatRows=1,
            style=TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), BAND),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, RULE),
                ("LINEBELOW", (0, 1), (-1, -1), 0.3, RULE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ]),
        )
    )
    story.append(Spacer(1, 4 * mm))

    total_rows = [
        [Paragraph(label, style["right"]),
         Paragraph(value if isinstance(value, str) else money(value, currency), style["right"])]
        for label, value in totals
    ]
    story.append(
        Table(
            total_rows,
            colWidths=[104 * mm, 70 * mm],
            hAlign="RIGHT",
            style=TableStyle([
                ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
                ("LINEABOVE", (0, len(totals) - 1), (-1, len(totals) - 1), 0.6, INK),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]),
        )
    )

    if note:
        story.append(Spacer(1, 6 * mm))
        story.append(Paragraph(note, style["muted"]))

    for label, text in blocks:
        story.append(Spacer(1, 4 * mm))
        if label:
            story.append(Paragraph(label, style["h2"]))
        story.append(Paragraph(text, style["body"]))

    if qr:
        story.append(Spacer(1, 6 * mm))
        story.append(qr_drawing(qr))

    if signatory:
        story.append(Spacer(1, 8 * mm))
        story.append(Paragraph(format_html("For <b>{}</b>", signatory), style["right"]))
        story.append(Spacer(1, 12 * mm))
        story.append(Paragraph("Authorised signatory", style["right"]))

    if footer is None:
        footer = printed_footer(issuer(company))
    # A footer passed is what the document kept, and it prints only that: today's email, phone and website were
    # added to every page, so a tax invoice reprinted after the phone changed carried the new one (O566).
    footer = list(footer)
    story.append(Spacer(1, 10 * mm))
    story.append(Paragraph(" · ".join(footer), style["muted"]))

    template.build(story)
    return buffer.getvalue()


def qr_drawing(text, size=38 * mm):
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing

    widget = QrCodeWidget(text)
    left, bottom, right, top = widget.getBounds()
    drawing = Drawing(size, size, transform=[size / (right - left), 0, 0,
                                             size / (top - bottom), 0, 0])
    drawing.add(widget)
    return drawing


def letterhead(company):
    """The company as the head of every page: name, then where it is and its GSTIN, where it has them."""
    return printed_letterhead(issuer(company))


# The GSTIN the company is registered under now, asked of whoever keeps the registration: accounting registers
# its active GST registration from its ready(). Core keeps the question and imports none of them.
_REGISTERED_GSTIN = []


def register_company_gstin(ask):
    """ask(company) -> the GSTIN the company is registered under now, or ""."""
    if ask not in _REGISTERED_GSTIN:
        _REGISTERED_GSTIN.append(ask)


def registered_tax_number(company):
    """
    (number, label): the GST registration's GSTIN, labelled "GSTIN", where there is one; else the company's own tax
    number, labelled "Tax ID", for a plant not registered (O606: it printed as a GSTIN on every letterhead).
    """
    for ask in _REGISTERED_GSTIN:
        gstin = ask(company)
        if gstin:
            return gstin, "GSTIN"
    return company.tax_id or "", "Tax ID"


def registered_gstin(company):
    """The GST registration's GSTIN where there is one; else the company's own tax ID, for a plant not registered."""
    return registered_tax_number(company)[0]


def issuer(company):
    """
    The company as a page's head and foot print it, as plain values: what a document that prints what it was
    issued as keeps at the event (O552), so a company renamed, moved or re-registered later does not reprint it.
    printed_letterhead() and printed_footer() print it as letterhead() and render_document print the company.

    Its GSTIN is the GST registration's, the one the tax invoice, the returns and the e-invoice name (O603): read
    from the company's own tax ID, every other document printed none where only the registration had it (the
    demo plant's purchase orders and challans), and a different one where the two disagreed.

    What the number is goes with it (O606): a plant not registered keeps its own tax number as a "Tax ID", printed
    as one rather than as a GSTIN. A letterhead kept before that has no label, and every number it kept was printed
    as a GSTIN, so it reprints as one.
    """
    number, label = registered_tax_number(company)
    return {"name": company.name, "legal_name": company.legal_name or "",
            "address": company.address.formatted().splitlines() if company.address_id else [],
            "tax_id": number, "tax_label": label, "contacts": contacts(company),
            # Kept only where there is one: a head issued without a logo reprints without one.
            **({"logo": company.logo_id} if company.logo_id else {})}


def contacts(company):
    """The email, phone and website a page's foot closes with, those the company has (O566)."""
    return [value for value in (company.email, company.phone, company.website) if value]


class KeptHead(SafeString):
    """A letterhead's markup with the logo it was issued with (`logo`: a CompanyLogo's id, or None for none)."""

    def __new__(cls, text, logo):
        made = super().__new__(cls, text)
        made.logo = logo
        return made


def printed_letterhead(kept):
    """
    A letterhead from issuer()'s values, kept or as they stand, carrying the logo they name: render_document prints
    that logo with it. A head kept before logos were printed names none, and reprints without one, as it was issued.
    """
    parts = [bold(kept.get("name", "")), *kept.get("address", [])]
    if kept.get("tax_id"):
        parts.append(f"{kept.get('tax_label', 'GSTIN')} {kept['tax_id']}")
    return KeptHead(lines(parts), kept.get("logo"))


def printed_footer(kept):
    """render_document's `footer` from issuer()'s values: who issued it, as the page's bottom line names them."""
    return [kept.get("legal_name") or kept.get("name", "")] + ([f"Tax ID {kept['tax_id']}"] if kept.get("tax_id") else []) \
        + list(kept.get("contacts", []))


ONES = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _below_thousand(number):
    hundreds, rest = divmod(number, 100)
    words = [f"{ONES[hundreds]} hundred"] if hundreds else []
    if rest:
        words.append(ONES[rest] if rest < 20 else f"{TENS[rest // 10]}{'-' + ONES[rest % 10] if rest % 10 else ''}")
    return " ".join(words)


def in_words(number):
    """A whole number in the Indian way: crore, lakh, thousand."""
    if number == 0:
        return "zero"
    crore, rest = divmod(number, 10_000_000)
    lakh, rest = divmod(rest, 100_000)
    thousand, rest = divmod(rest, 1_000)
    parts = []
    if crore:
        parts.append(f"{in_words(crore)} crore")
    if lakh:
        parts.append(f"{_below_thousand(lakh)} lakh")
    if thousand:
        parts.append(f"{_below_thousand(thousand)} thousand")
    if rest:
        parts.append(_below_thousand(rest))
    return " ".join(parts)


def rupees_in_words(amount):
    """What a tax invoice writes under its total: 'Rupees twelve lakh thirty thousand and fifty paise only'."""
    paise_total = int((Decimal(amount).copy_abs() * 100).to_integral_value(rounding="ROUND_HALF_UP"))
    rupees, paise = divmod(paise_total, 100)
    text = f"Rupees {in_words(rupees)}" + (f" and {in_words(paise)} paise" if paise else "") + " only"
    return f"Minus {text}" if Decimal(amount) < 0 else text


class printed_text:
    """
    In a test: what every Paragraph read once reportlab had parsed it, as plain text (O319).

        with printed_text() as seen:
            invoice.render_pdf()
        self.assertIn("Sharma <Raipur> & Sons", seen)
    """

    def __enter__(self):
        global _ReportlabParagraph
        self.seen, self._kept = [], _ReportlabParagraph
        kept, seen = self._kept, self.seen

        def recording(text, style):
            paragraph = kept(text, style)
            seen.append(paragraph.getPlainText())
            return paragraph

        _ReportlabParagraph = recording
        return self.seen

    def __exit__(self, *exc):
        global _ReportlabParagraph
        _ReportlabParagraph = self._kept
