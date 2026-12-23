"""
India's goods and services tax: who is registered where, and which of
its taxes a supply attracts.

The tax engine already does the arithmetic — rates, compounding,
rounding, posting to collected and paid accounts — and fiscal positions
already swap one tax for another. What GST adds is a rule for WHICH
taxes: a supply inside one state bears central and state tax, half the
rate each; a supply across a state line bears integrated tax at the
whole rate. The same sack, the same price, two different sets of taxes,
decided by where the goods go. Getting it wrong is not a rounding error:
tax collected under the wrong head has to be paid again under the right
one and the first payment refunded, which takes months.

So nothing here computes a rate. It decides, from the company's state
and the party's, whether the inter-state mapping applies, and the
existing engine does the rest. Rates are configured as ordinary taxes —
CGST 9% and SGST 9% on an intra-state line, mapped to IGST 18% by the
inter-state fiscal position — because GST rates change by notification
and a rate written into code is a rate somebody forgets to change.

**Where the goods go is the party's registered state** in this version:
place of supply for goods is the delivery destination, which for a
buyer that ships to its own registered address is the same thing. A
buyer whose goods go to another state needs the place of supply on the
document, which is not built yet and is said here rather than assumed.
"""

import re

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import AuditModel

# State and union territory codes as the GST network numbers them —
# the first two characters of every GSTIN. Checked against the GSTN
# list when this was written; a new territory is a new row here.
STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab",
    "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana", "07": "Delhi",
    "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam",
    "19": "West Bengal", "20": "Jharkhand", "21": "Odisha",
    "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala",
    "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana",
    "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory",
}
STATE_CHOICES = sorted(STATES.items())

# Place of supply for a supply out of India. Not a state a party can be
# in, so not in STATES: it follows from an overseas registration.
OVERSEAS_PLACE = "96"

_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_SHAPE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_HSN = re.compile(r"^([0-9]{4}|[0-9]{6}|[0-9]{8})$")
_PIN = re.compile(r"^[1-9][0-9]{5}$")


def gstin_check_character(gstin):
    """
    The fifteenth character of a GSTIN, from the first fourteen.

    A base-36 Luhn: alternate characters doubled, each product folded
    back into base 36, the total taken to the next multiple of 36.
    Checked against published GSTINs, the e-invoice sandbox's among
    them, before it was trusted.
    """
    total = 0
    for index, character in enumerate(gstin[:14]):
        value = _CHARS.index(character) * (2 if index % 2 else 1)
        total += value // 36 + value % 36
    return _CHARS[(36 - total % 36) % 36]


def validate_gstin(gstin):
    """
    Refuse a GSTIN that cannot be real, and say why.

    Its shape, its state and its check character. A typing slip in a
    GSTIN is not caught by the buyer or the tax office until the buyer's
    input credit fails to match — months later, on somebody else's
    return — so it is caught here instead.
    """
    gstin = (gstin or "").strip().upper()
    if not _SHAPE.match(gstin):
        raise ValidationError(
            f"{gstin or 'A blank'} is not the shape of a GSTIN: two digits of "
            "state, a ten-character PAN, an entity number, Z, and a check "
            "character."
        )
    if gstin[:2] not in STATES:
        raise ValidationError(f"{gstin} starts with {gstin[:2]}, which is no state.")
    if gstin_check_character(gstin) != gstin[14]:
        raise ValidationError(
            f"{gstin} fails its check character — a character is mistyped "
            "somewhere in it."
        )
    return gstin


def validate_hsn(code):
    """HSN for goods and SAC for services: four, six or eight digits."""
    code = (code or "").strip()
    if code and not _HSN.match(code):
        raise ValidationError(
            f"{code} is not an HSN or SAC code: four, six or eight digits."
        )
    return code


def validate_pincode(code, what="The address"):
    """An Indian postal code: six digits, the first not zero."""
    code = (code or "").replace(" ", "")
    if not _PIN.match(code):
        raise ValidationError(
            f"{what} has {code or 'no'} postal code; an e-way bill or e-invoice needs "
            "a six-digit PIN."
        )
    return code


def state_code(address):
    """
    The GST state code of an address, or None.

    An address holds its state as typed text, so this reads either a
    two-digit code or the state's name as the GST network spells it.
    Anything else is None rather than a guess: "Bombay" is not a state,
    and a wrong state on an e-way bill moves the tax to the wrong one.
    """
    text = (getattr(address, "state", "") or "").strip()
    if text in STATES:
        return text
    for code, name in STATES.items():
        if name.lower() == text.lower():
            return code
    return None


class GstRegistration(models.TextChoices):
    REGULAR = "regular", "Registered, regular"
    COMPOSITION = "composition", "Registered, composition"
    SEZ = "sez", "Special economic zone"
    UNREGISTERED = "unregistered", "Unregistered"
    OVERSEAS = "overseas", "Overseas"


class GstSettings(AuditModel):
    """
    The company's own registration, and the mapping a supply across a
    state line takes.

    Here rather than on the company, because the company is the kernel's
    and knows nothing of any country's tax. Absent, nothing changes:
    a plant outside India, or one not yet set up, taxes exactly as it
    did.
    """

    gstin = models.CharField(max_length=15)
    state = models.CharField(
        max_length=2, choices=STATE_CHOICES, editable=False,
        help_text="Taken from the GSTIN, never typed: the two cannot "
                  "disagree if one is read off the other.",
    )
    interstate_position = models.ForeignKey(
        "accounting.FiscalPosition", on_delete=models.PROTECT, related_name="+",
        help_text="What a supply across a state line maps its taxes through "
                  "— central and state tax to integrated tax at the whole "
                  "rate.",
    )
    is_active = models.BooleanField(default=True)
    b2cl_limit = models.DecimalField(
        max_digits=18, decimal_places=2, default=100000,
        help_text="An inter-state invoice to an unregistered buyer above this "
                  "is reported invoice by invoice (B2CL) rather than in the "
                  "summary. 1,00,000 since August 2024; a setting because it "
                  "is set by notification.",
    )
    einvoicing_from = models.DateField(
        null=True, blank=True,
        help_text="The first invoice date that must carry an IRN: from when "
                  "aggregate turnover passed 5 crore. A fact the company "
                  "declares, since turnover across every registration on its "
                  "PAN is not in this system. A date, not a switch, so an "
                  "invoice from before it is not asked for one.",
    )
    job_work_sac = models.CharField(
        max_length=8, blank=True,
        help_text="The SAC a job-work order's conversion is billed under: "
                  "manufacturing services on goods the customer owns. A "
                  "setting, because the code for plastic products is chosen "
                  "with the company's adviser, not by this system.",
    )
    eway_bill_limit = models.DecimalField(
        max_digits=18, decimal_places=2, default=50000,
        help_text="A consignment worth more than this moves on an e-way bill. "
                  "50,000 by the central rule; some states set a higher one "
                  "for movement inside the state, which this does not model.",
    )

    class Meta:
        verbose_name = "GST settings"
        verbose_name_plural = "GST settings"

    def __str__(self):
        return f"GST {self.gstin}"

    def _check_interstate_position(self):
        """Asked when the position is chosen or changed; a mapping edited later asks again (models.py)."""
        before = GstSettings.objects.filter(pk=self.pk).values_list("interstate_position_id", flat=True).first() \
            if self.pk else None
        if self.interstate_position_id and before != self.interstate_position_id:
            refuse_wrong_interstate_position(self.interstate_position)

    def save(self, *args, **kwargs):
        self.gstin = validate_gstin(self.gstin)
        self.state = self.gstin[:2]
        self.job_work_sac = validate_hsn(self.job_work_sac)
        if self.job_work_sac and not self.job_work_sac.startswith("99"):
            raise ValidationError(
                f"{self.job_work_sac} is a goods code. Conversion is a service: its "
                "code starts 99."
            )
        if not self.pk and GstSettings.objects.exists():
            raise ValidationError(
                "The company has one GST registration here. A plant registered "
                "in a second state is a second company to this system."
            )
        self._check_interstate_position()
        if self.pk and not self.is_active and GstSettings.objects.filter(pk=self.pk, is_active=True).exists() \
                and _anything_recorded():
            # Out of force, every reader takes the plant for one outside GST: a taxable invoice posts untaxed and
            # no month's return compiles, last month's included. Before its screen only code could do this.
            raise ValidationError({"is_active": [
                f"Documents have recorded tax under {self.gstin}: it stays in force, and every return reads it."]})
        if self.pk:
            before = GstSettings.objects.filter(pk=self.pk).values_list("gstin", flat=True).first()
            if before is not None and before != self.gstin and _anything_recorded():
                # Returns compare each document's frozen place of supply
                # with this state. Changing it re-reads every past sale.
                raise ValidationError(
                    f"Documents have recorded tax under {before}. A different "
                    "GSTIN is a different registration, and last month's "
                    "returns must not change with it."
                )
        super().save(*args, **kwargs)

    @classmethod
    def active(cls):
        return cls.objects.filter(is_active=True).first()



def interstate_position_faults(position):
    """
    What a supply across a state line maps its taxes through must turn each central tax into integrated tax at
    twice its rate and drop each state tax. The screen offers every position: chosen by mistake, EXPORT-LUT
    zero-rated every inter-state sale and INTRA charged it CGST and SGST (found by probing, 2 November). Answered
    of the plant's own GST taxes, one line per tax mapped wrong.
    """
    from .models import Tax

    wrong = []
    for tax in Tax.objects.filter(gst_head__in=("cgst", "sgst"), reverse_charge=False).order_by("code"):
        mapped = position.map_tax(tax)
        if tax.gst_head == "cgst" and not (mapped is not None and mapped.gst_head == "igst"
                                           and mapped.rate == tax.rate * 2):
            wrong.append(f"{tax.code} to {mapped.code if mapped else 'nothing'}")
        if tax.gst_head == "sgst" and mapped is not None:
            wrong.append(f"{tax.code} to {mapped.code}")
    return wrong


def _refusal(position, wrong):
    return (f"{position} is not what a supply across a state line is taxed through: it maps "
            f"{', '.join(wrong[:4])}. It turns central tax into integrated tax at the whole rate and drops "
            "state tax (INTER, as setup_indian_books seeds it).")


def refuse_wrong_interstate_position(position):
    wrong = interstate_position_faults(position)
    if wrong:
        raise ValidationError({"interstate_position": [_refusal(position, wrong)]})


def plants_position_if_among(*positions):
    """The plant's inter-state position when it is one of `positions`, else None."""
    plant = GstSettings.active()
    if plant is not None and plant.interstate_position_id in {p.pk for p in positions if p is not None}:
        return plant.interstate_position
    return None


def refuse_breaking_the_plants_position(position, faults_before):
    """
    A mapping changed or removed on the plant's inter-state position may not leave a tax mapped wrong that was
    mapped right. Worse only: a new rate's CGST and SGST are mapped one at a time, and the first leaves the second
    still wrong.
    """
    worse = [fault for fault in interstate_position_faults(position) if fault not in faults_before]
    if worse:
        raise ValidationError(f"{position} is what the plant taxes a supply across a state line through. "
                              + _refusal(position, worse))


def charges_gst(party):
    """Whether `party`'s invoices carry GST: a regular registrant's do; an unregistered, composition or overseas one's do not."""
    profile = getattr(party, "tax_profile", None) if party is not None else None
    return profile is not None and profile.gst_registration == "regular" and not profile.tax_exempt


def refuse_untaxed_lines(lines, party, what, purchase=False):
    """
    Under GST, refuse a line whose item declares its taxes but which names none (O395).

    A line typed on screen named no tax and nothing asked: a rep's order of
    2,24,000.00 was confirmed, shipped and invoiced with no GST. Items now
    declare what a line of them takes (Item.sales_taxes, purchase_taxes) and
    a line that names none takes it; one that then names none all the same,
    on an item that says it bears tax, is the defect, and is refused.

    A line that varies an order line's price names no item and is asked of the
    item it varies (taxed_as, O617): a price variation or a rate difference
    whose taxes were cleared in the draft posted untaxed.

    A charge line (freight, packing) is asked of its charge, as an item line of
    its item (O494, decided by the owner on 22 November 2026): a charge that
    keeps taxes for the line's side, or for both, bears tax, and its line naming
    none is refused. Freight that truly bears none is a charge that keeps none.

    A line with no tax is lawful elsewhere and is left alone: an item that
    declares none (diesel, a non-GST supply the return puts in table 5); a
    party marked exempt; and on the purchase side, a vendor who is not a
    regular registrant (unregistered, composition, overseas), whose bill
    carries no GST. Shared by the order's confirmation, the invoice's and
    the bill's posting on both sides, so no path is written without it
    (mistake 5); and by the prices a customer reads before any of them, the
    quotation sent (O668) and the order's proforma (O671).
    """
    if GstSettings.active() is None:
        return
    profile = getattr(party, "tax_profile", None) if party is not None else None
    if profile is not None and profile.tax_exempt:
        return
    if purchase and not charges_gst(party):
        return
    bare, kinds = [], set()
    for line in lines:
        item = line.taxed_as() if hasattr(line, "taxed_as") else getattr(line, "item", None)
        charge = getattr(line, "charge", None) if getattr(line, "charge_id", None) else None
        if item is not None:
            declared, kind = (item.purchase_taxes if purchase else item.sales_taxes).exists(), "item"
        elif charge is not None:
            # As default_taxes reads a charge: the taxes it keeps for this side or for both (O488, O494).
            declared = charge.taxes.filter(scope__in=("purchase" if purchase else "sales", "both")).exists()
            kind = "charge"
        else:
            declared = False
        if declared and not line.taxes.exists():
            bare.append(line.label())
            kinds.add(kind)
    if bare:
        noun = kinds.pop() if len(kinds) == 1 else "item or charge"
        nouns = {"item": "items", "charge": "charges"}.get(noun, "items and charges")
        raise ValidationError(
            f"{what}: {', '.join(bare)} {'names' if len(bare) == 1 else 'name'} no tax, though "
            f"{f'its {noun} bears' if len(bare) == 1 else f'their {nouns} bear'} tax. Give the line its taxes, as "
            f"the {noun}'s are; a supply that truly bears none is {'an' if noun[0] in 'aeiou' else 'a'} {noun} "
            "that declares none.")


class LetterOfUndertaking(AuditModel):
    """
    The registration's Letter of Undertaking (Rule 96A, Form GST RFD-11): exports and supplies to an
    SEZ made without paying IGST, for one financial year. Dated data, kept on each invoice made under
    it as it stood (sales.documents.issued_particulars); an export under LUT dated on a day no LUT
    covers is refused at posting.
    """

    registration = models.ForeignKey(GstSettings, on_delete=models.PROTECT, related_name="undertakings")
    arn = models.CharField(max_length=20, help_text="The acknowledgement (ARN) the portal gave the LUT.")
    financial_year = models.CharField(max_length=7, help_text="2026-27")
    filed_on = models.DateField(help_text="The day the LUT was furnished, as acknowledged.")
    valid_from = models.DateField()
    valid_to = models.DateField()

    class Meta:
        ordering = ["-valid_from"]
        verbose_name = "letter of undertaking"
        constraints = [
            models.CheckConstraint(check=models.Q(valid_to__gte=models.F("valid_from")),
                                   name="lut_ends_after_it_starts"),
            models.UniqueConstraint(fields=["registration", "arn"], name="one_lut_per_arn"),
        ]

    def __str__(self):
        return f"LUT {self.arn} for {self.financial_year}"

    def save(self, *args, **kwargs):
        from .tds import financial_year

        start, end = financial_year(self.valid_from)
        if self.valid_to > end:
            raise ValidationError({"valid_to": f"An LUT is for one financial year; {self.valid_from:%d %b %Y} is in "
                                               f"the one ending {end:%d %b %Y}."})
        year = f"{start.year}-{str(end.year)[2:]}"
        if self.financial_year != year:
            raise ValidationError({"financial_year": f"{self.valid_from:%d %b %Y} is in {year}, not "
                                                     f"{self.financial_year}."})
        if not self._state.adding:
            before = LetterOfUndertaking.objects.get(pk=self.pk)
            changed = any(getattr(before, name) != getattr(self, name)
                          for name in ("arn", "financial_year", "filed_on", "valid_from", "valid_to"))
            if changed and before.used_by_posted():
                raise ValidationError("Posted invoices carry this LUT as it stood; record a new one.")
        super().save(*args, **kwargs)

    def used_by_posted(self):
        from django.apps import apps

        return apps.get_model("sales", "Invoice").objects.filter(
            posted=True, issued_as__lut__arn=self.arn).exists()

    def delete(self, *args, **kwargs):
        if self.used_by_posted():
            raise ValidationError("Posted invoices carry this LUT; it stays.")
        return super().delete(*args, **kwargs)

    @classmethod
    def in_force(cls, day):
        registration = GstSettings.active()
        if registration is None:
            return None
        # From the later of its start and its filing: an LUT is furnished before the export it covers
        # (Rule 96A), so one filed on 5 April does not cover an invoice of the 2nd (review F14).
        return cls.objects.filter(registration=registration, valid_from__lte=day, filed_on__lte=day,
                                  valid_to__gte=day).first()

    def as_kept(self):
        return {"arn": self.arn, "financial_year": self.financial_year, "filed_on": self.filed_on.isoformat(),
                "valid_from": self.valid_from.isoformat(), "valid_to": self.valid_to.isoformat()}


def _anything_recorded():
    """Whether any posted document froze its taxes. Asked of the models
    that record them, without this module importing sales or purchasing."""
    from django.apps import apps

    from .mixins import PostedTaxDocumentMixin

    return any(
        model.objects.filter(taxes_recorded=True).exists()
        for model in apps.get_models()
        if issubclass(model, PostedTaxDocumentMixin)
    )


def document_number(number):
    """
    A document number as one is told from another, the one rule for the
    plant's vendor invoices and supplier credit notes, and the ground
    GSTR-2B's hint folds further (document_number_key). Unicode compatibility
    forms folded (NFKC: full-width letters, digits and solidus), format
    characters dropped (zero-width space, BOM, soft hyphen), every dash and
    minus one "-", whitespace trimmed and each run one space, upper case.
    Separators stay as written: "X/1/12" and "X/11/2" are two (O178), and
    "INV-77", "INV/77" and "INV77" three; "INV-77", "inv-77" and "INV‐77"
    (a Unicode hyphen) are one (g22 decision, review F5).
    """
    import unicodedata

    text = unicodedata.normalize("NFKC", number or "")
    text = "".join("-" if unicodedata.category(ch) == "Pd" or ch == "\u2212" else ch
                   for ch in text if unicodedata.category(ch) != "Cf")
    return " ".join(text.split()).upper()


def document_number_key(number):
    """
    INV/2026-27/0012 and INV-2026-27-12 are one number to a clerk: the
    letters and the digit runs, without their separators or leading zeros.
    GSTR-2B pairs by it, as a hint; it is no uniqueness rule, since "X/1/12"
    and "X/11/2" come out the same (purchasing.supplier_note_key is the rule).
    """
    parts = re.findall(r"[A-Z]+|\d+", document_number(number))
    return "".join(part.lstrip("0") or "0" if part.isdigit() else part for part in parts)


def place_in_india(address, what):
    """
    An address as a place in India the portal's documents can name: {"label", "line1", "line2",
    "city", "pin", "state"}, or refused in words. For the port, ICD or CFS an export's goods leave
    the plant for (O545): asked while the document can still be put right and kept by the invoice
    as it posts, so every limit the e-way bill's schema sets on an address is asked here, not
    found at the gate (first line 1 to 100 characters, town 3 to 50, second line 3 to 100).
    """
    if address is None:
        raise ValidationError(f"{what} is not named.")
    country = getattr(address, "country", None)
    if country is not None and country.code != "IN":
        raise ValidationError(f"{what} ({address.one_line()}) is in {country.name}. Name the place in India the "
                              "goods leave the plant for: the port, ICD or CFS.")
    pin = validate_pincode(address.postal_code, f"{what} ({address.one_line()})")
    state = state_code(address)
    if state is None or state == OVERSEAS_PLACE:
        raise ValidationError(f"{what} ({address.one_line()}) says its state is {address.state or 'nothing'}, which "
                              "is no GST state. Give the state's name or its two-digit code.")
    line1, line2, city = (" ".join((part or "").split()) for part in (address.line1, address.line2, address.city))
    for value, low, high, part in ((line1, 1, 100, "first line"), (city, 3, 50, "town")) + (
            ((line2, 3, 100, "second line"),) if line2 else ()):
        if not low <= len(value) <= high:
            raise ValidationError(f"{what}'s {part} is {len(value)} characters ({value or 'blank'}); the portal "
                                  f"takes {low} to {high}.")
    return {"label": " ".join((address.label or "").split()), "line1": line1, "line2": line2, "city": city,
            "pin": pin, "state": state}


def state_delivered_in(ship_to, bill_to, principal):
    """
    The GST state of the address goods are delivered at, or None where nothing says it (O533).

    The one answer the place of supply, the e-way bill and the posting check all read. The address's
    own state where it gives one. An address that gives none and is the one billed to is the
    party's own, and the party's principal state (`principal`: its registration's, or the state on
    its record) stands for it, as the place of supply has always read it. Any other address with no
    state is nobody's to guess: a registration says where its holder is registered, not where a
    lorry is unloaded, so a ship-to that differs from the bill-to never takes the GSTIN's state.
    """
    found = state_code(ship_to)
    if found or ship_to is None:
        return found
    if bill_to is not None and ship_to.pk == bill_to.pk:
        return principal or None
    return None


def place_of_supply(profile, delivery=None):
    """
    Where a supply to the party of `profile` is, as the IGST Act places it.

    `delivery`, for a document that moves goods: () -> (ship-to, bill-to,
    the buyer's id), asked only when the answer turns on it; None, or a
    delivery that answers None, for one that moves none (a service, an
    advance): the recipient's state on record (s.12), as it always was.

    Goods delivered to the buyer itself, at any address of its own,
    registered or not: where the movement ends, the ship-to's state
    (s.10(1)(a)). An unregistered Maharashtra buyer taking delivery at its
    own site in Karnataka bears integrated tax at 29, as the e-way bill
    already said; so does a registered Maharashtra buyer whose one address,
    billed and shipped to, is in Karnataka (O161). An address that is the
    bill-to as well is the buyer's own, whoever it names. Goods delivered
    to someone else on the buyer's direction, bill to one and ship to
    another: the buyer's principal place of business, the state of its
    registration or, unregistered, of the bill-to (s.10(1)(b)). An address
    says whose it is by its party.

    Reading never refuses (O162): a draft whose address cannot be placed
    still lists and opens, at the buyer's principal place, so it can be put
    right. `place_refusal` says what is wrong, and the document asks it as
    it is saved and as it posts.
    """
    return _placed(profile, delivery)[0]


def place_refusal(profile, delivery=None):
    """Why a supply with this delivery cannot be placed, or None (see place_of_supply)."""
    return _placed(profile, delivery)[1]


def _placed(profile, delivery):
    """(place, refusal): the place of supply, and the sentence a document cannot be saved or posted with."""
    if profile.gst_registration == "overseas":
        return OVERSEAS_PLACE, None
    on_record = profile.place_of_supply()
    moving = delivery() if delivery is not None else None
    if not moving:
        return on_record, None
    ship_to, bill_to, buyer_id = moving
    principal = profile.gst_state if profile.gstin else (state_code(bill_to) or on_record)
    if ship_to is None:
        return principal, None
    billed_there = bill_to is not None and ship_to.pk == bill_to.pk
    # The buyer's billing address with no state of its own reads the buyer's state on record, as it
    # always has; the e-way bill reads the same function, so it names the same state (O533).
    found = state_delivered_in(ship_to, bill_to, principal)
    if billed_there and found is None:
        return principal, None
    if found is None:
        # Whoever's address it is. A third party's site with no state used to pass here, since the
        # place of supply does not turn on it; but the e-way bill and the e-invoice both name the
        # state the goods are delivered in, an address a posted invoice prints cannot be edited,
        # and so the invoice posted into a dead end (O533). This is the first point the answer can
        # be known, and the last it can be given.
        own = ship_to.party_id == buyer_id
        return principal, (
            f"The goods go to {ship_to.one_line()}, whose state, {ship_to.state or 'nothing'}, is "
            "no GST state; " + ("where they go is the place of supply."
                                if own else "the e-way bill and the e-invoice name the state they are delivered in.")
            + " Give the state's name or its two-digit code.")
    if billed_there or ship_to.party_id == buyer_id:
        return found, None
    if ship_to.party_id is None and (found or principal) != principal:
        return principal, (
            f"The goods go to {ship_to.one_line()}, an address of no party. Delivered to the buyer's own "
            f"site the supply is in {STATES.get(found, found)}; delivered to someone else on the buyer's "
            f"direction it is in {STATES.get(principal, principal)}. Say whose address it is.")
    return principal, None


def gst_taxes(profile, taxes, place=None):
    """
    The taxes a supply to or from this party bears, under GST.

    Inter-state when the place of supply (`place`, or the party's state) is
    not the company's; intra-state otherwise. Called only for a party with
    no fiscal position of its own, which outranks the state line.

    A supply to an SEZ unit or developer is inter-state whatever the states
    (IGST Act section 7(5)(b)): it bears IGST, or goes without it under the
    LUT through a fiscal position, never CGST and SGST (review F7).
    """
    settings = GstSettings.active()
    if settings is None:
        return list(taxes)
    state = place or profile.place_of_supply()
    if not state:
        raise ValidationError(
            f"{profile.party} has no state on its tax profile, so there is no "
            "knowing whether this supply is inside the state or across a "
            "state line — and the two bear different taxes. Give it a GSTIN "
            "or, if unregistered, a state."
        )
    if state != settings.state or profile.gst_registration == GstRegistration.SEZ:
        mapped = settings.interstate_position.map_taxes(taxes)
        # The position is checked when chosen and when its mappings change, not when a rate is added after: an
        # unmapped new rate would otherwise charge a buyer in another state CGST and SGST.
        local = [tax.code for tax in mapped if tax.gst_head in ("cgst", "sgst") and not tax.reverse_charge]
        if local:
            raise ValidationError(
                f"{settings.interstate_position} does not map {', '.join(local)}: across a state line it would be "
                "charged as central and state tax. Map each CGST to the IGST at the whole rate and each SGST to "
                "no tax (Settings > Fiscal positions).")
        return mapped
    return list(taxes)


# What recording a filing does besides: the GST module keeps the return's figures as they stood (O386),
# without accounting importing it.
FILING_FOLLOW_UPS = []


def register_filing_follow_up(follow_up):
    if follow_up not in FILING_FOLLOW_UPS:
        FILING_FOLLOW_UPS.append(follow_up)


class GstReturnFiled(AuditModel):
    """
    A GST return as filed on the portal: which, for which month, the day, and the acknowledgement.
    Recorded by the person who filed it, since nothing here files (apps/gst/returns.py). What a filed
    return reported is then not taken back from under it: a bill of entry whose IGST credit a filed
    GSTR-3B claimed is not voided (L21), and the return's figures are kept as they stood when the filing
    was recorded (O386), so a later void does not change what was filed. It is never un-filed (delete).
    """

    RETURNS = [("gstr1", "GSTR-1"), ("gstr3b", "GSTR-3B")]

    return_name = models.CharField(max_length=8, choices=RETURNS)
    period = models.CharField(max_length=7, help_text="YYYY-MM")
    filed_on = models.DateField()
    arn = models.CharField(max_length=32, blank=True, help_text="The portal's acknowledgement reference number.")

    class Meta:
        ordering = ["-period", "return_name"]
        constraints = [
            models.UniqueConstraint(fields=["return_name", "period"], name="one_filing_per_return_and_month"),
        ]

    def __str__(self):
        return f"{self.get_return_name_display()} {self.period}"

    def save(self, *args, **kwargs):
        import re

        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", self.period or ""):
            raise ValidationError({"period": "A month, as YYYY-MM."})
        if not self._state.adding:
            raise ValidationError("A filing is recorded as it was made; it is not edited.")
        if self.filed_on and self.filed_on > timezone.localdate():
            raise ValidationError({"filed_on": "That day has not come."})
        with transaction.atomic():
            super().save(*args, **kwargs)
            for follow_up in FILING_FOLLOW_UPS:
                follow_up(self)

    def delete(self, *args, **kwargs):
        raise ValidationError("A filed return stays filed: amend it in a later return.")


# Whether a purchase document's input credit stands claimed in a filed GSTR-3B: the GST module keeps the
# ledger of claims (apps/gst/itc.py) and registers its check here, without accounting importing it.
CLAIM_CHECKS = []


def register_claim_check(check):
    if check not in CLAIM_CHECKS:
        CLAIM_CHECKS.append(check)


def refuse_taking_back_claimed_credit(bill, doing):
    """Refuse `doing` to a bill whose credit a filed GSTR-3B claimed, in whichever month it claimed it."""
    for check in CLAIM_CHECKS:
        check(bill, doing)


def refuse_in_a_filed_return(day, doing, name="gstr3b"):
    """Refuse `doing` to what `day`'s month reported in a return already filed."""
    period = f"{day:%Y-%m}"
    filed = GstReturnFiled.objects.filter(return_name=name, period=period).first()
    if filed is not None:
        raise ValidationError(f"{doing}: its credit is in {filed}, filed on {filed.filed_on}. "
                              "Correct it in a later return instead.")
