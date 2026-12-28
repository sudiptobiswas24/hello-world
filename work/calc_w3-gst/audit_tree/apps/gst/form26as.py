"""
Form 26AS kept and matched to the tax customers deducted (w3-gst part 3; calc_w3-gst/part3_26as.py and
part3_26as_v2.py, where every figure the tests expect is worked by hand).

A customer who deducted tax from paying an invoice (sales.tds.CustomerTds) is believed only once the deduction shows
in the company's Form 26AS, Part I, credited: until then it is the customer's word. The file is TRACES' text download
('^' between fields) or the same layout saved as CSV, kept whole, as a bank statement is, with its Part I entries.

- Matched entry to deduction by the deductor's TAN (a customer's, in the TAN register below), the section and the tax
  deducted, nearest day first, one entry to one deduction and never one claimed twice (the database's floor: one live
  match per entry and per deduction). A match confirms the deduction it pairs, unless it was confirmed already, and
  records whether it did (`confirmed_here`), so its undoing gives back exactly that.
- Undone, never deleted: with a reason, the day and who. A deduction matched is not unconfirmed by hand (sales.tds asks
  this module: the match says where 26AS shows it, so undo the match), nor reversed (refused while confirmed already).
  A hand match learns an unknown TAN for the deduction's customer; one another customer's is refused.
- Only a credited entry is matched: booked F (final) or P (provisional, a government deductor's). U and O give no
  credit (TRACES, "Legends used in Form 26AS") and are listed with why.
- The year's current statement is the latest made (the file's creation date, then the later kept): derived, not
  stored. A later one carries each live match of the current one to the same entry of its own (TAN, section, day,
  amount); a match with none is undone in words ("Not in the Form 26AS made on 15 Feb 2027") and its deduction
  unconfirmed where the match confirmed it. Then the new statement is matched. A superseded statement is matched
  against no more, and a statement is deleted only while nothing was matched on it and its keeping undid nothing.
- The TAN register (DeductorTan): a deductor's TAN and the customer it is. Party-side data on the dependent side, as
  the kernel's rule asks: sales knows nothing of 26AS. Not moved to another customer, nor deleted, while a live
  match pairs an entry under the TAN with a deduction of the customer it names.
"""

import csv
import datetime
import hashlib
import io
import re
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import TAN, AuditModel, PartyRole, check_tan, lock_rows, numbering_first, require_role

ZERO = Decimal("0")
PAISA = Decimal("0.01")
PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")

# The booking statuses Form 26AS prints, as TRACES' "Legends used in Form 26AS" words them: (name, credited, why).
STATUSES = {
    "F": ("Final", True, "the deductor's statement matches the tax it deposited"),
    "P": ("Provisional", True, "a government deductor's, credited until its Pay and Accounts Officer verifies it"),
    "U": ("Unmatched", False, "the deductor's challan does not match its statement: no credit until it does"),
    "O": ("Overbooked", False, "the deductor claimed more in its statement than it deposited: no credit until it "
                               "corrects it"),
}


def financial_year_of(day):
    """'2026-27' for any day from 1 April 2026 to 31 March 2027."""
    first = day.year if day.month >= 4 else day.year - 1
    return f"{first}-{str(first + 1)[2:]}"


def year_span(label):
    """(1 April, 31 March) of the financial year '2026-27'; refused in words for anything else."""
    match = re.fullmatch(r"(\d{4})-(\d{2})", str(label or "").strip())
    if not match or (int(match.group(1)) + 1) % 100 != int(match.group(2)) or not 2000 <= int(match.group(1)) <= 9998:
        raise ValidationError({"financial_year": [f"{label!r} is not a financial year; give it as 2026-27."]})
    first = int(match.group(1))
    return datetime.date(first, 4, 1), datetime.date(first + 1, 3, 31)


class Form26AS(AuditModel):
    """One Form 26AS as TRACES gave it, kept whole: what the government credits the company with, by deductor."""

    financial_year = models.CharField(max_length=7, editable=False, help_text="As the file says: 2026-27.")
    pan = models.CharField(max_length=10, editable=False, help_text="The PAN the file is for: the company's.")
    assessee = models.CharField(max_length=255, blank=True, editable=False, help_text="The name the file gives.")
    made_on = models.DateField(editable=False, help_text="The file's creation date, as TRACES printed it.")
    file_name = models.CharField(max_length=255, blank=True, editable=False)
    digest = models.CharField(max_length=64, unique=True, editable=False,
                              help_text="SHA-256 of the text: the same file is not kept twice.")
    text = models.TextField(editable=False, help_text="The file as it came.")

    class Meta:
        ordering = ["-financial_year", "-made_on", "-id"]
        verbose_name = "Form 26AS"
        verbose_name_plural = "Forms 26AS"

    def __str__(self):
        return f"Form 26AS {self.financial_year} made on {self.made_on:%d %b %Y}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("A Form 26AS is kept as TRACES gave it: keep a later one instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if Form26ASMatch.objects.filter(Q(entry__statement=self) | Q(undone_by_statement=self)).exists():
            raise ValidationError(f"{self} has matches, made or undone on it: it is kept. Keep a later one instead.")
        return super().delete(*args, **kwargs)

    @classmethod
    def current(cls, financial_year):
        """The year's statement standing: the latest made, the later kept where two were made on one day."""
        return cls.objects.filter(financial_year=financial_year).order_by("-made_on", "-id").first()

    def superseded_by(self):
        """The year's current statement, where it is not this one."""
        current = Form26AS.current(self.financial_year)
        return current if current is not None and current.pk != self.pk else None


class Form26ASEntry(models.Model):
    """One transaction of Part I as the file prints it: a deductor's TAN, the section, the day, the tax."""

    statement = models.ForeignKey(Form26AS, on_delete=models.CASCADE, related_name="entries", editable=False)
    line = models.PositiveIntegerField(editable=False, help_text="Its line in the file.")
    deductor = models.CharField(max_length=255, editable=False)
    tan = models.CharField(max_length=10, editable=False, verbose_name="TAN")
    section = models.CharField(max_length=32, editable=False)
    transaction_date = models.DateField(editable=False)
    status = models.CharField(max_length=1, editable=False, help_text="Status of booking: F, P, U or O.")
    booked_on = models.DateField(null=True, blank=True, editable=False)
    remarks = models.CharField(max_length=64, blank=True, editable=False)
    paid = models.DecimalField(max_digits=18, decimal_places=2, editable=False, help_text="Amount paid or credited.")
    deducted = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    deposited = models.DecimalField(max_digits=18, decimal_places=2, editable=False)

    class Meta:
        ordering = ["statement", "line"]
        verbose_name = "Form 26AS entry"
        verbose_name_plural = "Form 26AS entries"
        constraints = [models.UniqueConstraint(fields=["statement", "line"], name="one_26as_entry_per_line")]

    def __str__(self):
        return f"line {self.line} of the {self.statement}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("An entry of Form 26AS is what TRACES printed: it is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("An entry of Form 26AS goes only with its statement.")

    def credited(self):
        return STATUSES.get(self.status, ("", False, ""))[1]

    def status_words(self):
        name, _credited, why = STATUSES.get(self.status, (self.status, False, "a status TRACES does not explain"))
        return f"{name}: {why}"


class DeductorTan(AuditModel):
    """A deductor's TAN, and the customer it is: how an entry of Form 26AS finds the customer that deducted it."""

    tan = models.CharField(max_length=10, unique=True, verbose_name="TAN",
                           help_text="Four letters, five digits and a letter, as Form 26AS prints it.")
    customer = models.ForeignKey("core.Party", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=255, blank=True, help_text="The deductor's name as Form 26AS prints it.")

    class Meta:
        ordering = ["tan"]
        verbose_name = "deductor TAN"

    def __str__(self):
        return f"{self.tan} ({self.customer})"

    def save(self, *args, **kwargs):
        self.tan = check_tan(self.tan)
        if not self.tan:
            raise ValidationError({"tan": ["Give the deductor's TAN."]})
        if not self.customer_id:
            raise ValidationError({"customer": ["Name the customer whose TAN it is."]})
        require_role(self.customer, PartyRole.CUSTOMER)
        with transaction.atomic():
            if not self._state.adding:
                stored = DeductorTan.objects.select_for_update(no_key=True).get(pk=self.pk)
                if (stored.tan, stored.customer_id) != (self.tan, self.customer_id):
                    _refuse_matched_through(stored, "moved")
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            _refuse_matched_through(DeductorTan.objects.select_for_update().get(pk=self.pk), "deleted")
            return super().delete(*args, **kwargs)


def _refuse_matched_through(register, doing):
    live = Form26ASMatch.objects.filter(undone_on__isnull=True, entry__tan=register.tan,
                                        deduction__invoice__customer=register.customer_id).count()
    if live:
        raise ValidationError(f"{live} live match(es) of Form 26AS pair TAN {register.tan} with "
                              f"{register.customer.name}'s deductions: undo them first, and it can be {doing}.")


class Form26ASMatch(AuditModel):
    """An entry of Form 26AS paired with the deduction it credits. Undone with a reason, never deleted."""

    entry = models.ForeignKey(Form26ASEntry, on_delete=models.PROTECT, related_name="matches", editable=False)
    deduction = models.ForeignKey("sales.CustomerTds", on_delete=models.PROTECT, related_name="form26as_matches",
                                  editable=False)
    matched_on = models.DateField(editable=False)
    by_hand = models.BooleanField(default=False, editable=False)
    confirmed_here = models.BooleanField(
        default=False, editable=False,
        help_text="The match confirmed the deduction (it was not confirmed before): undone, it unconfirms it.")
    undone_on = models.DateField(null=True, blank=True, editable=False)
    undo_reason = models.TextField(blank=True, editable=False)
    undone_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="+", editable=False)
    undone_by_statement = models.ForeignKey(
        Form26AS, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="The later Form 26AS whose keeping carried or undid it.")

    # Shared rule D: kept as made; only its undoing is written after, once.
    WRITTEN_AFTER = ("undone_on", "undo_reason", "undone_by", "undone_by_statement")
    CORRECTED_BY = "undone, with a reason, and matched again"

    class Meta:
        ordering = ["-matched_on", "-id"]
        verbose_name = "Form 26AS match"
        verbose_name_plural = "Form 26AS matches"
        constraints = [
            models.UniqueConstraint(fields=["entry"], condition=Q(undone_on__isnull=True),
                                    name="one_live_match_per_26as_entry"),
            models.UniqueConstraint(fields=["deduction"], condition=Q(undone_on__isnull=True),
                                    name="one_live_match_per_customer_tds"),
            models.CheckConstraint(check=Q(undone_on__isnull=True) | ~Q(undo_reason=""),
                                   name="a_26as_match_undone_says_why"),
        ]

    def __str__(self):
        return f"{self.entry} matched to {self.deduction}"

    def undo(self, reason, user=None):
        """The entry is not this deduction after all: undone in words, the deduction unconfirmed if this confirmed it."""
        reason = (reason or "").strip()
        if not reason:
            raise ValidationError({"reason": ["Say why the match is undone."]})
        with transaction.atomic():
            lock_rows(self.entry.statement)
            lock_rows(self)
            if self.undone_on:
                raise ValidationError(f"This match was undone on {self.undone_on:%d %b %Y}: {self.undo_reason}")
            _undo(self, reason, user)
        return self


def _undo(match, reason, user, by_statement=None):
    """Write the undoing, then unconfirm the deduction where the match confirmed it. The caller holds the rows."""
    lock_rows(match.deduction)
    match.undone_on = timezone.localdate()
    match.undo_reason = reason[:2000]
    match.undone_by = user
    match.undone_by_statement = by_statement
    match.updated_by = user
    match.save(update_fields=["undone_on", "undo_reason", "undone_by", "undone_by_statement", "updated_by",
                              "updated_at"])
    if match.confirmed_here:
        # After the undoing is written: sales.tds asks this module whether a live match keeps the confirmation.
        match.deduction.unconfirm()


def keeps_the_confirmation(deduction):
    """For sales.tds.CustomerTds.unconfirm: words where a live match of Form 26AS confirms the deduction, or ""."""
    match = (Form26ASMatch.objects.filter(deduction=deduction, undone_on__isnull=True)
             .select_related("entry__statement").first())
    if match is None:
        return ""
    return (f"{deduction} is matched to line {match.entry.line} of the {match.entry.statement}: undo the match "
            "instead, saying why.")


# -- reading the file ----------------------------------------------------------------------------------------------


def _squash(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


DEDUCTOR_COLUMNS = {"name": lambda n: n == "nameofdeductor", "tan": lambda n: n == "tanofdeductor",
                    "paid": lambda n: n.startswith("totalamountpaid"),
                    "deducted": lambda n: n.startswith("totaltaxdeducted"),
                    "deposited": lambda n: n.startswith("totaltdsdeposited")}
ENTRY_COLUMNS = {"section": lambda n: n == "section", "date": lambda n: n == "transactiondate",
                 "status": lambda n: n == "statusofbooking", "booked": lambda n: n == "dateofbooking",
                 "remarks": lambda n: n == "remarks", "paid": lambda n: n.startswith("amountpaid"),
                 "deducted": lambda n: n.startswith("taxdeducted"), "deposited": lambda n: n.startswith("tdsdeposited")}


def _columns(header, wanted, line):
    names = [_squash(field) for field in header]
    found = {}
    for key, fits in wanted.items():
        at = [index for index, name in enumerate(names) if fits(name)]
        if not at:
            raise ValidationError({"text": [f"line {line}: the heading names no {key} column; this is not Form 26AS "
                                            "as TRACES gives it."]})
        found[key] = at[0]
    return found


def _day(text, line, what):
    for shape in ("%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text.strip(), shape).date()
        except ValueError:
            continue
    raise ValidationError({"text": [f"line {line}: {text!r} is not a date ({what})."]})


def _amount(text, line):
    try:
        value = Decimal((text or "").replace(",", "").strip() or "0")
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite() or value < 0 or value != value.quantize(PAISA):
        raise ValidationError({"text": [f"line {line}: {text!r} is not an amount."]})
    return value.quantize(PAISA)


def read(text):
    """
    The file's head ({pan, financial_year, made_on, assessee}) and its Part I entries, each with its line; refused in
    words, naming the line, where it is not Form 26AS as TRACES gives it.
    """
    delimiter = "^" if "^" in text else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    head, part, deductor, deductor_columns, entry_columns, entries, deductors = None, None, None, None, None, [], []
    for line, fields in enumerate(rows, start=1):
        fields = [field.strip() for field in fields]
        if not any(fields):
            continue
        first = fields[0]
        part_heading = re.match(r"^PART[- ]?([IVX]+)\b", first, re.IGNORECASE)
        if part_heading:
            part = part_heading.group(1).upper()
            continue
        if "Permanent Account Number (PAN)" in fields and head is None:
            values = next(([value.strip() for value in later] for later in rows[line:] if any(v.strip() for v in later)),
                          [])
            named = dict(zip(fields, values))
            head = {"pan": named.get("Permanent Account Number (PAN)", "").upper(),
                    "financial_year": named.get("Financial Year", ""),
                    "made_on": named.get("File Creation Date", ""), "assessee": named.get("Name of Assessee", ""),
                    "line": line + 1}
            continue
        if part != "I":
            continue
        squashed = [_squash(field) for field in fields]
        if "tanofdeductor" in squashed:
            deductor_columns = _columns(fields, DEDUCTOR_COLUMNS, line)
            continue
        if first == "" and len(fields) > 1 and squashed[1] == "srno":
            entry_columns = _columns(fields, ENTRY_COLUMNS, line)
            continue
        if first.isdigit() and deductor_columns is not None:
            at = deductor_columns
            tan = fields[at["tan"]].upper() if len(fields) > at["tan"] else ""
            if not TAN.match(tan):
                raise ValidationError({"text": [f"line {line}: {tan!r} is not a TAN."]})
            deductor = {"line": line, "name": fields[at["name"]], "tan": tan,
                        "deducted": _amount(fields[at["deducted"]] if len(fields) > at["deducted"] else "", line),
                        "entries": []}
            deductors.append(deductor)
            continue
        if first == "" and len(fields) > 1 and fields[1].isdigit():
            if deductor is None or entry_columns is None:
                raise ValidationError({"text": [f"line {line}: a transaction under no deductor; this is not Form 26AS "
                                                "as TRACES gives it."]})
            at = entry_columns
            if len(fields) <= max(at.values()):
                raise ValidationError({"text": [f"line {line}: the line is cut short."]})
            status = fields[at["status"]].upper()
            entry = {"line": line, "deductor": deductor["name"], "tan": deductor["tan"],
                     "section": fields[at["section"]].upper(),
                     "transaction_date": _day(fields[at["date"]], line, "the transaction's date"), "status": status,
                     "booked_on": _day(fields[at["booked"]], line, "the date of booking")
                     if fields[at["booked"]] not in ("", "-") else None,
                     "remarks": "" if fields[at["remarks"]] == "-" else fields[at["remarks"]][:64],
                     "paid": _amount(fields[at["paid"]], line), "deducted": _amount(fields[at["deducted"]], line),
                     "deposited": _amount(fields[at["deposited"]], line)}
            if status not in STATUSES:
                raise ValidationError({"text": [f"line {line}: {status!r} is no status of booking Form 26AS prints "
                                                f"({', '.join(STATUSES)})."]})
            if not entry["section"]:
                raise ValidationError({"text": [f"line {line}: the transaction names no section."]})
            deductor["entries"].append(entry)
            entries.append(entry)
    if head is None or part is None:
        raise ValidationError({"text": ["This is not Form 26AS as TRACES gives it: no PAN heading, or no PART-I."]})
    for deductor in deductors:
        lines = sum((entry["deducted"] for entry in deductor["entries"]), ZERO)
        if lines != deductor["deducted"]:
            raise ValidationError({"text": [f"line {deductor['line']}: {deductor['name']}'s total deducted is "
                                            f"{deductor['deducted']}; its lines come to {lines}. The file is cut "
                                            "short or changed."]})
    if not entries:
        raise ValidationError({"text": ["The file shows no tax deducted in Part I: nothing to match."]})
    if not PAN.match(head["pan"]):
        raise ValidationError({"text": [f"line {head['line']}: {head['pan']!r} is not a PAN."]})
    head["made_on"] = _day(head["made_on"], head["line"], "the file's creation date")
    return head, entries


def company_pan():
    """The company's PAN, read off its GSTIN (characters 3 to 12): the PAN its Form 26AS is for."""
    from apps.accounting.gst import GstSettings

    registration = GstSettings.active()
    if registration is None or len(registration.gstin or "") < 12:
        raise ValidationError("The company's PAN is read from its GSTIN: set up its GST registration first.")
    return registration.gstin[2:12].upper()


def keep(financial_year, text, file_name="", user=None):
    """
    Keep a Form 26AS of `financial_year` ('2026-27', as the person asked) and match it: its PAN the company's, its year
    the one asked, every transaction in the year, not kept before, and made no earlier than the year's current one.
    A later one carries the current one's matches (the module's words). Returns (statement, matches made).
    """
    start, end = year_span(financial_year)
    text = (text or "").replace("\r\n", "\n")
    if not text.strip():
        raise ValidationError({"text": ["Give the file's text."]})
    head, entries = read(text)
    if head["financial_year"] != financial_year:
        raise ValidationError({"text": [f"The file is for {head['financial_year'] or 'no year'}, not {financial_year}."]})
    pan = company_pan()
    if head["pan"] != pan:
        raise ValidationError({"text": [f"The file is for PAN {head['pan']}; the company's is {pan}."]})
    for entry in entries:
        if not start <= entry["transaction_date"] <= end:
            raise ValidationError({"text": [f"line {entry['line']}: {entry['transaction_date']:%d-%b-%Y} is not in "
                                            f"{financial_year}."]})
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    with transaction.atomic():
        numbering_first()  # one keeping at a time, before the year's statements are read
        kept = Form26AS.objects.filter(digest=digest).first()
        if kept is not None:
            raise ValidationError({"text": [f"This file was kept on {timezone.localtime(kept.created_at):%d %b %Y} "
                                            f"({kept})."]})
        current = Form26AS.current(financial_year)
        if current is not None:
            lock_rows(current)
            if current.made_on > head["made_on"]:
                raise ValidationError({"text": [f"The {current} is kept already: one made on "
                                                f"{head['made_on']:%d %b %Y} would supersede nothing."]})
        statement = Form26AS.objects.create(
            financial_year=financial_year, pan=head["pan"], assessee=head["assessee"][:255], made_on=head["made_on"],
            file_name=(file_name or "")[:255], digest=digest, text=text, created_by=user, updated_by=user)
        Form26ASEntry.objects.bulk_create([Form26ASEntry(statement=statement, **entry) for entry in entries])
        if current is not None:
            _hold_what_keeping_reaches(current, statement)
            _carry(current, statement, user)
        return statement, _match(statement, user)


def _hold_what_keeping_reaches(old, new):
    """
    Every deduction the keeping may confirm or unconfirm, held at once in key order before any is changed: those the
    old statement's live matches pair, and the year's free ones of the customers the new statement's TANs name.
    """
    from apps.sales.tds import CustomerTds

    register = dict(DeductorTan.objects.values_list("tan", "customer_id"))
    customers = {register[tan] for tan in new.entries.values_list("tan", flat=True) if tan in register}
    start, end = year_span(new.financial_year)
    paired = Form26ASMatch.objects.filter(entry__statement=old, undone_on__isnull=True).values("deduction")
    lock_rows(*CustomerTds.objects.filter(
        Q(reversed_entry__isnull=True, invoice__customer_id__in=customers, date__gte=start, date__lte=end)
        | Q(pk__in=paired)).order_by("pk"))


def _carry(old, new, user):
    """Each live match of `old` moved to the same entry of `new`, or undone in words where `new` has none."""
    live = list(Form26ASMatch.objects.filter(entry__statement=old, undone_on__isnull=True)
                .select_related("entry", "deduction").order_by("pk"))
    if not live:
        return
    lock_rows(*live, *[match.deduction for match in live])
    taken = set()
    for match in live:
        old_entry = match.entry
        same = (Form26ASEntry.objects.filter(statement=new, tan=old_entry.tan, section=old_entry.section,
                                             transaction_date=old_entry.transaction_date,
                                             deducted=old_entry.deducted, status__in=_credited_statuses())
                .exclude(pk__in=taken).order_by("line").first())
        if same is None:
            _undo(match, f"Not in the {new} (line {old_entry.line} of the {old} was).", user, by_statement=new)
            continue
        taken.add(same.pk)
        _undo_for_carrying(match, new, same, user)
        Form26ASMatch.objects.create(entry=same, deduction=match.deduction, matched_on=timezone.localdate(),
                                     by_hand=match.by_hand, confirmed_here=match.confirmed_here, created_by=user,
                                     updated_by=user)


def _undo_for_carrying(match, new, entry, user):
    """The old match undone as carried: the deduction stays confirmed, the new match taking the old one's place."""
    match.undone_on = timezone.localdate()
    match.undo_reason = f"Carried to line {entry.line} of the {new}."
    match.undone_by = user
    match.undone_by_statement = new
    match.updated_by = user
    match.save(update_fields=["undone_on", "undo_reason", "undone_by", "undone_by_statement", "updated_by",
                              "updated_at"])


def _credited_statuses():
    return [code for code, (_name, credited, _why) in STATUSES.items() if credited]


def _refuse_superseded(statement):
    later = statement.superseded_by()
    if later is not None:
        raise ValidationError(f"The {statement} is superseded by the one made on {later.made_on:%d %b %Y}: match "
                              "against that one.")


def section_names(deduction):
    """Every name the deduction's section goes by: the plant's code, the 1961 Act's, the 2025 Act's, its day's."""
    section = deduction.section
    return {name.upper() for name in (section.code, section.section_1961, section.section_2025,
                                      section.code_on(deduction.date)) if name}


def _candidates(statement, customers):
    """Deductions of the year by `customers`, not reversed and matched nowhere, held and read again."""
    from apps.sales.tds import CustomerTds

    start, end = year_span(statement.financial_year)
    rows = list(CustomerTds.objects.filter(reversed_entry__isnull=True, invoice__customer_id__in=customers,
                                           date__gte=start, date__lte=end).order_by("pk"))
    lock_rows(*rows)
    live = set(Form26ASMatch.objects.filter(undone_on__isnull=True, deduction__in=rows)
               .values_list("deduction_id", flat=True))
    return [row for row in CustomerTds.objects.filter(pk__in=[row.pk for row in rows], reversed_entry__isnull=True)
            .exclude(pk__in=live).select_related("section", "invoice").order_by("pk")]


def match(statement, user=None):
    """Match the statement's credited entries not yet matched (after a deduction is recorded, or a TAN named)."""
    with transaction.atomic():
        lock_rows(statement)
        _refuse_superseded(statement)
        return _match(statement, user)


def _match(statement, user):
    register = dict(DeductorTan.objects.values_list("tan", "customer_id"))
    taken = set(Form26ASMatch.objects.filter(entry__statement=statement, undone_on__isnull=True)
                .values_list("entry_id", flat=True))
    free = [entry for entry in statement.entries.order_by("transaction_date", "line")
            if entry.pk not in taken and entry.credited() and entry.tan in register]
    if not free:
        return []
    candidates = _candidates(statement, {register[entry.tan] for entry in free})
    made, used = [], set()
    for entry in free:
        fits = [row for row in candidates if row.pk not in used and row.invoice.customer_id == register[entry.tan]
                and row.amount == entry.deducted and entry.section in section_names(row)]
        if not fits:
            continue
        best = min(fits, key=lambda row: (abs((row.date - entry.transaction_date).days), row.pk))
        used.add(best.pk)
        made.append(_pair(entry, best, user, by_hand=False))
    return made


def _pair(entry, deduction, user, by_hand):
    confirmed_here = deduction.confirmed_on is None
    if confirmed_here:
        deduction.confirm(on_date=timezone.localdate())
    return Form26ASMatch.objects.create(entry=entry, deduction=deduction, matched_on=timezone.localdate(),
                                        by_hand=by_hand, confirmed_here=confirmed_here, created_by=user,
                                        updated_by=user)


def match_by_hand(entry, deduction, user=None):
    """
    Pair one entry with one deduction a person names: credited, neither matched already, the same section and tax,
    the TAN the deduction's customer's (an unknown TAN is learned for it). Refused in words, saying which differs.
    """
    with transaction.atomic():
        lock_rows(entry.statement)
        entry = Form26ASEntry.objects.select_related("statement").get(pk=entry.pk)
        _refuse_superseded(entry.statement)
        lock_rows(deduction)
        customer = deduction.invoice.customer
        if deduction.reversed_entry_id:
            raise ValidationError({"deduction": [f"{deduction} is reversed: nothing is left to match."]})
        if not entry.credited():
            raise ValidationError({"entry": [f"Line {entry.line} is booked {entry.status} ({entry.status_words()}): "
                                             "not credited, so not matched."]})
        for row, what in ((Form26ASMatch.objects.filter(entry=entry, undone_on__isnull=True).first(), "entry"),
                          (Form26ASMatch.objects.filter(deduction=deduction, undone_on__isnull=True)
                           .select_related("entry__statement").first(), "deduction")):
            if row is not None:
                raise ValidationError({what: [f"The {what} is matched to {row.deduction if what == 'entry' else row.entry}"
                                              ": undo that match first."]})
        differs = []
        if entry.section not in section_names(deduction):
            differs.append(f"the entry is under {entry.section}; the deduction under {deduction.section.code}")
        if entry.deducted != deduction.amount:
            differs.append(f"the entry deducted {entry.deducted}; the deduction {deduction.amount}")
        owner = DeductorTan.objects.filter(tan=entry.tan).select_related("customer").first()
        if owner is not None and owner.customer_id != customer.pk:
            differs.append(f"TAN {entry.tan} is {owner.customer.name}'s, not {customer.name}'s")
        if differs:
            raise ValidationError(f"Line {entry.line} is not {deduction}: {'; '.join(differs)}.")
        if owner is None:
            DeductorTan.objects.create(tan=entry.tan, customer=customer, name=entry.deductor[:255], created_by=user,
                                       updated_by=user)
        return _pair(entry, deduction, user, by_hand=True)


# -- the reconciliation ---------------------------------------------------------------------------------------------


def _entry(entry):
    name, credited, _why = STATUSES.get(entry.status, (entry.status, False, ""))
    return {"id": entry.pk, "statement": entry.statement_id, "line": entry.line, "deductor": entry.deductor,
            "tan": entry.tan, "section": entry.section, "transaction_date": entry.transaction_date,
            "status": entry.status, "status_label": name, "credited": credited, "booked_on": entry.booked_on,
            "paid": entry.paid, "deducted": entry.deducted, "deposited": entry.deposited}


def _deduction(row):
    return {"id": row.pk, "invoice": row.invoice_id, "invoice_number": row.invoice.number,
            "customer": row.invoice.customer_id, "customer_name": row.invoice.customer.name,
            "section": row.section.code, "amount": row.amount, "date": row.date, "certificate": row.certificate,
            "confirmed_on": row.confirmed_on}


def reconcile(financial_year):
    """
    The year's current Form 26AS against the deductions booked: matched pairs; its entries matched to nothing, with
    why; the year's deductions in no live match; the matches undone on it or by its keeping, with why; the totals.
    """
    from apps.sales.tds import CustomerTds

    start, end = year_span(financial_year)
    statement = Form26AS.current(financial_year)
    register = {row.tan: row for row in DeductorTan.objects.select_related("customer")}
    live = Form26ASMatch.objects.filter(undone_on__isnull=True).select_related(
        "entry__statement", "deduction__invoice__customer", "deduction__section")
    matched, unmatched_entries, undone = [], [], []
    totals = {key: ZERO for key in ("credited", "matched", "not_credited", "not_in_books", "not_in_26as")}
    if statement is not None:
        on_it = {match.entry_id: match for match in live.filter(entry__statement=statement)}
        for entry in statement.entries.order_by("line"):
            if entry.credited():
                totals["credited"] += entry.deducted
            match = on_it.get(entry.pk)
            if match is not None:
                totals["matched"] += entry.deducted
                matched.append({"match": match.pk, "matched_on": match.matched_on, "by_hand": match.by_hand,
                                "entry": _entry(entry), "deduction": _deduction(match.deduction)})
                continue
            if not entry.credited():
                why = f"Booked {entry.status} ({entry.status_words()}): not credited, so not matched."
                totals["not_credited"] += entry.deducted
            elif entry.tan not in register:
                why = f"TAN {entry.tan} is no customer's yet: match it by hand, or name its customer."
                totals["not_in_books"] += entry.deducted
            else:
                why = (f"No deduction by {register[entry.tan].customer.name} under {entry.section} of "
                       f"{entry.deducted} is booked and free in {financial_year}.")
                totals["not_in_books"] += entry.deducted
            unmatched_entries.append({"entry": _entry(entry), "why": why,
                                      "customer": register[entry.tan].customer_id if entry.tan in register else None})
        for match in (Form26ASMatch.objects.filter(undone_on__isnull=False)
                      .filter(Q(entry__statement=statement) | Q(undone_by_statement=statement))
                      .select_related("entry", "deduction__invoice__customer", "deduction__section")
                      .order_by("-undone_on", "-pk")):
            undone.append({"match": match.pk, "undone_on": match.undone_on, "reason": match.undo_reason,
                           "entry": _entry(match.entry), "deduction": _deduction(match.deduction)})
    matched_anywhere = set(live.values_list("deduction_id", flat=True))
    unmatched_books = []
    for row in (CustomerTds.objects.filter(reversed_entry__isnull=True, date__gte=start, date__lte=end)
                .exclude(pk__in=matched_anywhere).select_related("invoice__customer", "section").order_by("date", "pk")):
        totals["not_in_26as"] += row.amount
        if statement is None:
            why = f"No Form 26AS of {financial_year} is kept."
        else:
            why = f"Not in the {statement}."
        if row.confirmed_on:
            why += f" Confirmed by hand on {row.confirmed_on:%d %b %Y}."
        unmatched_books.append({"deduction": _deduction(row), "why": why})
    statements = [{"id": row.pk, "made_on": row.made_on, "file_name": row.file_name, "kept_on": row.created_at,
                   "current": statement is not None and row.pk == statement.pk, "entries": row.entries.count()}
                  for row in Form26AS.objects.filter(financial_year=financial_year).order_by("-made_on", "-id")]
    return {"financial_year": financial_year,
            "statement": None if statement is None else {
                "id": statement.pk, "made_on": statement.made_on, "pan": statement.pan, "assessee": statement.assessee,
                "file_name": statement.file_name, "kept_on": statement.created_at,
                "kept_by": statement.created_by.get_username() if statement.created_by_id else ""},
            "statements": statements, "matched": matched, "entries_unmatched": unmatched_entries,
            "books_unmatched": unmatched_books, "undone": undone, "totals": totals}
