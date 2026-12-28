"""Apply F2 (s.201(1A) on brokers' 194H) to purchasing/tds.py and gst/statutory_api.py. Run from the worktree."""
p = "apps/purchasing/tds.py"
s = open(p).read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:80], s.count(old))
    s = s.replace(old, new)


# --- the charge names a broker's bill in place of a deduction ---
sub('''    deduction = models.ForeignKey(TdsDeduction, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="charges", editable=False,
                                  help_text="The deduction interest is worked on; empty on a fee.")
''', '''    deduction = models.ForeignKey(TdsDeduction, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="charges", editable=False,
                                  help_text="The deduction interest is worked on; empty on a fee.")
    broker_bill = models.ForeignKey("sales.BrokerBill", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="tds_charges", editable=False,
                                    help_text="The broker's bill whose 194H interest is worked on, in place of a "
                                              "deduction (review of w3-gst); empty on a fee.")
''')
sub('''            models.CheckConstraint(
                check=(Q(kind="late_filing", deduction__isnull=True, quarter_start__isnull=False) & ~Q(form=""))
                | (Q(kind__in=("late_deduction", "late_deposit"), deduction__isnull=False, quarter_start__isnull=True,
                     form="")),
                name="tds_charge_names_what_it_is_on"),''', '''            models.CheckConstraint(
                check=(Q(kind="late_filing", deduction__isnull=True, broker_bill__isnull=True,
                         quarter_start__isnull=False) & ~Q(form=""))
                | (Q(kind__in=("late_deduction", "late_deposit"), quarter_start__isnull=True, form="")
                   & (Q(deduction__isnull=False, broker_bill__isnull=True)
                      | Q(deduction__isnull=True, broker_bill__isnull=False))),
                name="tds_charge_names_what_it_is_on"),''')
sub('''        on = f"Form {self.form} {self.quarter_start:%b %Y}" if self.kind == ChargeKind.LATE_FILING else str(
            self.deduction)''', '''        on = f"Form {self.form} {self.quarter_start:%b %Y}" if self.kind == ChargeKind.LATE_FILING else str(
            self.deduction if self.deduction_id else self.broker_bill)''')

# --- interest worked the same way on a deduction and on a broker's bill ---
old_start = s.index("def interest_owed(deduction, as_of=None):")
old_end = s.index("def fee_owed(form, quarter_start, as_of=None):")
s = s[:old_start] + '''def _interest_rows(on, tax, credited, deducted, paid, as_of, charges):
    """
    The s.201(1A) rows on tax deducted on `deducted` for a sum credited on `credited` and paid over on `paid` (None:
    not yet): (i) deducted late, from the credit to the deduction; (ii) deposited late, from the deduction to the
    day paid, past its deposit day. Unpaid past its deposit day, the interest still runs: shown to `as_of`, not
    booked until it is paid. `on`: what each row names (the deduction or the broker's bill); `charges`: what is
    booked on it. The one working for a purchase bill's deduction and a broker's bill (review of w3-gst).
    """
    spans = []
    if deducted > credited:
        spans.append((ChargeKind.LATE_DEDUCTION, credited, deducted, credited, True, ""))
    due = deposit_due(deducted)
    if paid is not None and paid > due:
        spans.append((ChargeKind.LATE_DEPOSIT, deducted, paid, due, True, ""))
    elif paid is None and as_of > due:
        spans.append((ChargeKind.LATE_DEPOSIT, deducted, as_of, due, False,
                      f"Not deposited: interest runs from {deducted:%d %b %Y} until it is paid, and is booked "
                      "once the challan is."))
    rows = []
    for kind, start, end, due_day, bookable, why in spans:
        figure = tds_figure_on(FIGURE_OF[kind], start)
        months = months_or_part(start, end)
        worked = interest_on(tax, figure.value, months)
        booked = _booked(charges.filter(kind=kind))
        traces = calendar_months(start, end)
        rows.append({
            "kind": kind, "kind_label": ChargeKind(kind).label, **on, "tax": tax, "worked_from": start,
            "worked_to": end, "due_on": due_day, "months": months, "calendar_months": traces, "rate": figure.value,
            "base": interest_base(tax), "worked": worked, "booked": booked,
            "to_book": worked - booked if bookable else Decimal("0"), "bookable": bookable, "why": why,
            "figure": figure.pk,
            # TRACES counts calendar months (the w3-gst report): said where it would ask more, so nobody is surprised.
            "traces": interest_on(tax, figure.value, traces) if traces != months else None,
        })
    return rows


def interest_owed(deduction, as_of=None):
    """
    What s.201(1A) charges on `deduction`, a row each for (i) deducted late and (ii) deposited late where either
    ran: {kind, worked_from, worked_to, months, calendar_months, rate, base, worked, booked, to_book, bookable, why,
    due_on, figure}. Deducted late: credited on the bill's day (the bill posts to the vendor's account) and deducted
    on a later day, at its payment. Deposited late: paid past its deposit day, from the day deducted to the day a
    live challan paid it. A deduction reversed or at nothing owes none.
    """
    from django.utils import timezone

    as_of = to_date(as_of) or timezone.localdate()
    if deduction.reversed_on or deduction.amount <= 0:
        return []
    on = {"deduction": deduction.pk, "broker_bill": None, "section": deduction.section_id,
          "section_code": deduction.section.code, "vendor": deduction.bill.vendor.name, "bill": deduction.bill.number}
    return _interest_rows(on, deduction.amount, to_date(deduction.bill.bill_date), to_date(deduction.date),
                          _paid_on(deduction), as_of, deduction.charges)


def broker_interest_owed(bill, as_of=None):
    """
    What s.201(1A) charges on the 194H deducted on a broker's bill (sales.brokers.BrokerBill), as interest_owed on a
    deduction (review of w3-gst: interest on a broker's TDS paid over late was never listed, booked or paid). The
    tax is deducted as the bill credits the broker, so it is never deducted late; it is deposited late when the
    month's 194H challan paid it past its deposit day. A bill voided, or deducting nothing, owes none.
    """
    from django.utils import timezone

    as_of = to_date(as_of) or timezone.localdate()
    if bill.voided_on or bill.tds_amount <= 0:
        return []
    challan = broker_bill_paid_by(bill)
    on = {"deduction": None, "broker_bill": bill.pk, "section": bill.section_id, "section_code": bill.section.code,
          "vendor": bill.broker.name, "bill": bill.number}
    return _interest_rows(on, bill.tds_amount, bill.bill_date, bill.bill_date,
                          challan.date if challan is not None else None, as_of, bill.tds_charges)


''' + s[old_end:]

# --- booking on either ---
sub('''def book_interest(deduction, kind, expense_account, on_date=None):
    """Book what s.201(1A) charges on `deduction` under `kind` and is not booked yet; refused where nothing is."""
    with transaction.atomic():
        lock_rows(deduction)
        found = [row for row in interest_owed(deduction, on_date) if row["kind"] == kind]
        if not found:
            raise ValidationError(f"Nothing is owed on {deduction} as {ChargeKind(kind).label.lower()}: "
                                  + ("it was deposited by its due date." if kind == ChargeKind.LATE_DEPOSIT else
                                     "it was deducted on the day it was credited."))
        if not found[0]["bookable"]:
            raise ValidationError(found[0]["why"])
        return _book_tds_charge(kind, deduction.section, found[0], expense_account, on_date,
                     f"{ChargeKind(kind).label} on {deduction.bill.number}, {deduction.section.code}",
                     deduction=deduction)
''', '''def book_interest(on, kind, expense_account, on_date=None):
    """
    Book what s.201(1A) charges under `kind` and is not booked yet on `on`: a deduction from a purchase bill, or a
    broker's bill (its 194H). Refused where nothing is.
    """
    from apps.sales.brokers import BrokerBill

    broker = isinstance(on, BrokerBill)
    with transaction.atomic():
        lock_rows(on)
        owed = broker_interest_owed(on, on_date) if broker else interest_owed(on, on_date)
        found = [row for row in owed if row["kind"] == kind]
        if not found:
            raise ValidationError(f"Nothing is owed on {on} as {ChargeKind(kind).label.lower()}: "
                                  + ("it was deposited by its due date." if kind == ChargeKind.LATE_DEPOSIT else
                                     "it was deducted on the day it was credited."))
        if not found[0]["bookable"]:
            raise ValidationError(found[0]["why"])
        return _book_tds_charge(kind, on.section, found[0], expense_account, on_date,
                                f"{ChargeKind(kind).label} on {found[0]['bill']}, {found[0]['section_code']}",
                                **({"broker_bill": on} if broker else {"deduction": on}))
''')

# --- listed with the deductions' ---
sub('''    for deduction in _live(TdsDeduction.objects.filter(amount__gt=0)).select_related(
            "bill__vendor", "section", "challan").order_by("date", "pk"):
        interest.extend(interest_owed(deduction, as_of))
    fees = []
    from apps.sales.brokers import BrokerBill
''', '''    for deduction in _live(TdsDeduction.objects.filter(amount__gt=0)).select_related(
            "bill__vendor", "section", "challan").order_by("date", "pk"):
        interest.extend(interest_owed(deduction, as_of))
    from apps.sales.brokers import BrokerBill

    # And the 194H deducted on brokers' bills (review of w3-gst), standing ones.
    for bill in BrokerBill.objects.filter(tds_amount__gt=0, voided_on__isnull=True).select_related(
            "broker", "section").order_by("bill_date", "pk"):
        interest.extend(broker_interest_owed(bill, as_of))
    fees = []
''')
sub('''    Every interest and fee the TDS kept here owes to `as_of`: each standing deduction that ran late (paid or not),
    and each quarter's 26Q from the first deduction kept, filed or past its due date. What the screen lists.''',
    '''    Every interest and fee the TDS kept here owes to `as_of`: each standing deduction and broker's bill whose tax
    ran late (paid or not), and each quarter's 26Q from the first deduction kept, filed or past its due date. What
    the screen lists.''')

# --- a bill is not voided while interest booked on it stands, as a deduction is not reversed ---
sub('''    challan = broker_bill_paid_by(instance)
    if challan is not None:
        raise ValidationError(f"Challan {challan} has paid {instance}'s TDS of {instance.tds_amount} over; void the "
                              "challan first.")
''', '''    challan = broker_bill_paid_by(instance)
    if challan is not None:
        raise ValidationError(f"Challan {challan} has paid {instance}'s TDS of {instance.tds_amount} over; void the "
                              "challan first.")
    # Interest booked on it was worked from its tax: taken back first, as a deduction's is (review of w3-gst).
    if instance.tds_charges.filter(reversed_on__isnull=True).exists():
        raise ValidationError(f"Interest is booked on {instance}'s TDS; reverse it first.")
''')
open(p, "w").write(s)

p = "apps/gst/statutory_api.py"
s = open(p).read()
sub('''        return f"{row.deduction.bill.number}, {row.deduction.bill.vendor.name}"''',
    '''        if row.broker_bill_id:
            return f"{row.broker_bill.number}, {row.broker_bill.broker.name}"
        return f"{row.deduction.bill.number}, {row.deduction.bill.vendor.name}"''')
sub('''        fields = ["id", "kind", "kind_label", "section", "section_code", "deduction", "form", "quarter_start", "on",''',
    '''        fields = ["id", "kind", "kind_label", "section", "section_code", "deduction", "broker_bill", "form",
                  "quarter_start", "on",''')
sub('''    queryset = TdsCharge.objects.select_related("section", "deduction__bill__vendor", "challan")
    serializer_class = TdsChargeSerializer
    filter_fields = ["kind", "section", "deduction", "form", "challan", "reversed_on__isnull"]
    search_fields = ["form", "deduction__bill__number", "deduction__bill__vendor__name"]''',
    '''    queryset = TdsCharge.objects.select_related("section", "deduction__bill__vendor", "broker_bill__broker", "challan")
    serializer_class = TdsChargeSerializer
    filter_fields = ["kind", "section", "deduction", "broker_bill", "form", "challan", "reversed_on__isnull"]
    search_fields = ["form", "deduction__bill__number", "deduction__bill__vendor__name", "broker_bill__number",
                     "broker_bill__broker__name"]''')
sub('''        {kind, expense_account, date} and, for interest, {deduction}; for the s.234E fee, {form, quarter_start,
        section}: what is owed to the day and not booked yet, booked.
        """
        takes_only(request.data, "kind", "expense_account", "date", "deduction", "form", "quarter_start", "section")''',
    '''        {kind, expense_account, date} and, for interest, {deduction} or {broker_bill} (its 194H); for the s.234E
        fee, {form, quarter_start, section}: what is owed to the day and not booked yet, booked.
        """
        takes_only(request.data, "kind", "expense_account", "date", "deduction", "broker_bill", "form",
                   "quarter_start", "section")''')
sub('''        else:
            required(data, "deduction")
            deduction = record_or_404(TdsDeduction, data.get("deduction"), "deduction")
            charge = book_interest(deduction, kind, account, on_date=day)''',
    '''        else:
            if bool(data.get("deduction")) == bool(data.get("broker_bill")):
                raise DRFValidationError({"deduction": ["Interest is worked on one deduction or one broker's bill: "
                                                        "name one of them."]})
            if data.get("broker_bill"):
                from apps.sales.brokers import BrokerBill

                on = record_or_404(BrokerBill, data.get("broker_bill"), "broker_bill")
            else:
                on = record_or_404(TdsDeduction, data.get("deduction"), "deduction")
            charge = book_interest(on, kind, account, on_date=day)''')
open(p, "w").write(s)
print("applied")
