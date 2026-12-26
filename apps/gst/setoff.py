"""
The monthly set-off: the output tax of a GSTR-3B paid from the electronic credit ledger in the order the law
sets, and the rest in cash by challan, with interest and late fee if it is late.

The order (s.49(5), s.49A, Rule 88A):
- IGST credit pays IGST first. What is left must be used in full before any CGST or SGST credit is: it pays
  the CGST and SGST its own credit cannot (CGST first), then any CGST and SGST still owed.
- CGST credit pays CGST, then IGST; never SGST.
- SGST credit pays SGST, then IGST, and IGST only once CGST credit is used up (proviso to s.49(5)(d)).
- Cess credit pays only cess.
What is still owed is paid in cash: the challan (PMT-06) deposits it into the electronic cash ledger, by
major head, with interest (s.50(1): 18% a year, from the day after the due date to the day paid, on the tax
paid in cash) and late fee (s.47: 25 rupees a day under each of CGST and SGST, to the ceiling of notification
19/2021-CT for the year's turnover; 10 a day to 250 where the tax payable in the return is nil, notifications
76/2018-CT and 19/2021-CT, whatever credit the return claims).

The credit ledger opens at the balance the portal held before the first set-off made here (GstLedgers) and
each set-off carries its closing balance to the next. The credit a month adds is the GSTR-3B's 4(C), as filed
if it is filed. A 4(C) below nil under a head (more taken back in 4(B) than 4(A) claims) adds nothing to the
ledger: what it is below nil is tax payable, added to the output tax of table 6.1 other than reverse charge
and paid as that is, from credit in the law's order and the rest in cash. Rules 37(1), 42(1)(m), 42(2)(a) and
43(1)(h) say a reversal "shall be added to the output tax liability"; the portal does it for a negative 4(C).
Where the month's credit notes are more than its tax under a head, the set-off clears nil under it and carries
the excess against that head's output tax of the months after (s.34(2) lets a credit note reduce the liability;
the portal keeps the excess in its negative liability statement). Each set-off keeps what it carried, and the
next one opens from it as it opens from the credit ledger's closing (carry(), which GSTR-3B's 6.1 reads too).
Whether table 3.1 itself is filed below nil or at nil is not settled here (returns._below_nil says so).
A set-off is a fact of its day: every figure it used is kept on it (mistake 4), its entry is
made from them, and a void reverses that entry. Only the latest standing set-off is voided: the next one
opened from its closing balance.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction

from apps.core.documents import grouped
from apps.core.models import AuditModel, serialised

ZERO = Decimal("0")
HEADS = ("igst", "cgst", "sgst", "cess")
# GSTR-3B is due by the 20th of the month after (s.39(1), rule 61(5)): a dated due-date row now (accounting.dated_rates,
# w3-gst part 2), read for the month, as the calendar reads it.
# The interest rate, the late fee a day and its ceilings are dated rows the law sets (gst.figures, L14), read for
# the days they stood: they were constants here, and the next notification would have been a release.


def _zero():
    return {head: ZERO for head in HEADS}


def utilise(liability, credit):
    """
    The order of the law, as a plain working: {"used": {credit head: {tax head: amount}}, "cash": {head},
    "closing": {head}}. `liability` and `credit` are {head: amount}, never negative.
    """
    owed = dict(liability)
    left = dict(credit)
    used = {head: _zero() for head in HEADS}

    def pay(source, target, cap=None):
        amount = min(left[source], owed[target] if cap is None else min(cap, owed[target]))
        amount = max(amount, ZERO)
        left[source] -= amount
        owed[target] -= amount
        used[source][target] += amount

    pay("igst", "igst")
    # What CGST and SGST credit cannot pay is paid with IGST first (CGST first)...
    pay("igst", "cgst", cap=max(owed["cgst"] - left["cgst"], ZERO))
    pay("igst", "sgst", cap=max(owed["sgst"] - left["sgst"], ZERO))
    # ...and IGST credit is used up before any other (Rule 88A).
    pay("igst", "cgst")
    pay("igst", "sgst")
    pay("cgst", "cgst")
    pay("sgst", "sgst")
    pay("cgst", "igst")
    pay("sgst", "igst")  # only what CGST credit could not pay (proviso to s.49(5)(d))
    pay("cess", "cess")
    return {"used": used, "cash": owed, "closing": left}


def due_date(period):
    from apps.accounting.dated_rates import statutory_due

    return statutory_due("gstr3b", datetime.date(int(period[:4]), int(period[5:]), 1))


def interest(cash, period, day):
    """
    {head: amount}: s.50(1) on the tax paid in cash, for each day after the due date to `day`, at the rate standing
    on each of those days (gst.figures): a rate dated after a day never applies to it. Worked whole and rounded once.
    """
    from apps.accounting.models import round_money

    from .figures import FigureKind, spans

    due = due_date(period)
    days = max((day - due).days, 0)
    if not days or not any(cash[head] for head in HEADS):
        return {head: ZERO for head in HEADS}, days
    worked = spans(FigureKind.INTEREST, due + datetime.timedelta(days=1), day)
    return {head: round_money(sum((cash[head] * rate * span for rate, span in worked), ZERO) / Decimal("36500"))
            for head in HEADS}, days


def late_fee(period, day, nil, band):
    """
    {"cgst": amount, "sgst": amount}: s.47, the fee a day standing on each day after the due date to `day`, to the
    ceiling for the turnover band standing on the day the return fell due (gst.figures).
    """
    from apps.accounting.models import round_money

    from .figures import CEILING_OF_BAND, FigureKind, figure_on, spans

    due = due_date(period)
    days = max((day - due).days, 0)
    if not days:
        return {"cgst": ZERO, "sgst": ZERO}
    per_day = FigureKind.NIL_LATE_FEE if nil else FigureKind.LATE_FEE
    ceiling = figure_on(FigureKind.NIL_CEILING if nil else CEILING_OF_BAND[band], due)
    worked = sum((fee * span for fee, span in spans(per_day, due + datetime.timedelta(days=1), day)), ZERO)
    fee = round_money(min(worked, ceiling))
    return {"cgst": fee, "sgst": fee}


def _month_before(period):
    year, month = int(period[:4]), int(period[5:])
    return f"{year - (month == 1)}-{12 if month == 1 else month - 1:02d}"


def previous(period):
    """The latest standing set-off before `period`, or None."""
    return GstSetOff.objects.filter(period__lt=period, voided_on__isnull=True).order_by("-period").first()


def carry(period, liability):
    """
    The output tax a set-off of `period` pays under each head, from the month's 3.1(a) and (b) `liability`: what the
    last set-off carried below nil reduces it under its own head, and what is still below nil is carried on (module
    docstring). {brought, output, carried}. One rule for working() and GSTR-3B's 6.1 working, which once took 3.1 as
    compiled and showed a month below nil as tax payable below nil while its set-off cleared nil.

    Brought only from the set-off of the month before: with a month between not set off, its carry is not known yet
    (working() refuses such a month), and nothing is brought.
    """
    last = previous(period)
    brought = (last.carried() if last is not None and last.period == _month_before(period)
               else {head: ZERO for head in HEADS})
    total = {head: liability[head] + brought[head] for head in HEADS}
    return {"brought": brought, "output": {head: max(total[head], ZERO) for head in HEADS},
            "carried": {head: min(total[head], ZERO) for head in HEADS}}


def working(period, day):
    """
    What a set-off of `period` on `day` would do, worked from the GSTR-3B as it stands (as filed, if filed)
    and the credit ledger the last set-off left. Nothing is written.
    """
    from .models import GstLedgers
    from .returns import reported

    if GstSetOff.objects.filter(period=period, voided_on__isnull=True).exists():
        raise ValidationError({"period": f"{period} is set off already: void that one first."})
    later = GstSetOff.objects.filter(period__gt=period, voided_on__isnull=True).order_by("period").first()
    if later is not None:
        raise ValidationError({"period": f"{later.period} is set off already, from the credit {period} would "
                                         "leave: a month is set off in its order."})
    last = previous(period)
    if last is not None and last.period != _month_before(period):
        # Skipped, a month's 4(C) and its output tax would fall out of the ledger carried forward, and the month
        # could never be set off after (a later one stands). The first set-off made here may be any month.
        raise ValidationError({"period": f"{_month_before(period)} is not set off, and {last.period} is: a month "
                                         "is set off in its order, each from the credit the one before left."})
    ledgers = GstLedgers.get()
    figures = reported("gstr3b", period)
    opening = last.closing() if last is not None else ledgers.opening()
    added, liability = _worked_from(figures)
    # Output tax below nil under a head is carried, not refused (module docstring): it once stopped the month's
    # set-off for good, and with it the filing of that month and of every month after (review of gst4). What the
    # last set-off carried reduces this month's output tax under its own head; what is still below nil goes on.
    carried = carry(period, liability)
    brought, output, carried = carried["brought"], carried["output"], carried["carried"]
    # A 4(C) below nil is tax payable, not a ledger below nil (module docstring): the head's credit brought is
    # not netted against it, so IGST credit pays it first as it pays any CGST or SGST owed (Rule 88A).
    taken_back = {head: max(-added[head], ZERO) for head in HEADS}
    credit = {head: opening[head] + max(added[head], ZERO) for head in HEADS}
    payable = {head: output[head] + taken_back[head] for head in HEADS}
    worked = utilise(payable, credit)
    owed_interest, days = interest(worked["cash"], period, day)
    # Nil: no tax payable in the return (3.1(a), (b), the reverse charge of (d), and a 4(C) below nil, which
    # 6.1 adds to the tax payable), under any head. The notifications ask only that; claiming credit does not
    # take a return out of the nil fee.
    nil = not any(payable[head] + figures["3.1d"][head] for head in HEADS)
    fee = late_fee(period, day, nil, ledgers.turnover_band)
    return {"period": period, "date": day, "due_date": due_date(period), "days_late": days,
            "filed": bool(figures.get("filed")), "opening": opening, "added": added, "liability": liability,
            "brought": brought, "output": output, "carried": carried, "taken_back": taken_back, "payable": payable, "reverse_charge": {head: figures["3.1d"][head] for head in HEADS},
            "credit": credit, "used": worked["used"], "cash": worked["cash"], "closing": worked["closing"],
            "interest": owed_interest, "late_fee": fee,
            "challan": {head: {"tax": worked["cash"][head], "interest": owed_interest[head],
                               "fee": fee.get(head, ZERO)} for head in HEADS}}


def _worked_from(figures):
    """What a set-off reads from a GSTR-3B's figures: the credit its 4(C) adds and the output tax of 3.1(a), (b)."""
    return ({head: figures["4C"][head] for head in HEADS},
            {head: figures["3.1a"][head] + figures["3.1b"][head] for head in HEADS})


def moved_from_the_set_off(period, figures):
    """
    A sentence if `period` stands set off from other figures than `figures` (its GSTR-3B), else "". A month may be
    set off before its return is filed, as the portal has it paid before it is filed; what is posted into it after
    moves the return away from what the set-off paid (posted as calculated, mistake 4).
    """
    made = GstSetOff.objects.filter(period=period, voided_on__isnull=True).first()
    if made is None:
        return ""
    added, liability = _worked_from(figures)
    pairs = [("credit added", made._kept("added"), added), ("output tax", made._kept("liability"), liability)]
    # The reverse charge decides whether the return is nil, and so its late fee (O742). A set-off made before
    # it was kept compares only what it kept.
    if "reverse_charge" in made.figures:
        pairs.append(("reverse charge", made._kept("reverse_charge"), {head: figures["3.1d"][head] for head in HEADS}))
    moved = [f"{what} {head.upper()} {grouped(was[head])} then, {grouped(now[head])} now" for what, was, now in pairs
             for head in HEADS if was[head] != now[head]]
    if not moved:
        return ""
    return (f"{period} is set off from other figures than its GSTR-3B's ({'; '.join(moved)}): void the set-off "
            "and set it off again from the return.")


def refuse_filing_off_the_set_off(filing):
    """
    Registered with accounting after keep_filed_figures (GstConfig.ready): a GSTR-3B is recorded filed only with
    the figures its standing set-off paid. Otherwise the books cleared less (or more) output tax than the return
    reports, and the next month opens from a closing balance the filed return contradicts.
    """
    from .returns import reported

    if filing.return_name != "gstr3b":
        return
    if not GstSetOff.objects.filter(period=filing.period, voided_on__isnull=True).exists():
        # Once set-offs are made here, a month's is made before its filing is recorded: the portal files a GSTR-3B
        # only once its tax is paid from the ledgers (CGST Act s.39(7)), and the books then cleared nothing for a
        # month frozen as filed (drive gst4). The first month set off here may follow its filing.
        earlier = GstSetOff.objects.filter(period__lt=filing.period, voided_on__isnull=True).order_by("-period").first()
        if earlier is not None:
            raise ValidationError(f"No set-off stands for {filing.period}, and {earlier.period}'s does: the portal files "
                                  "a GSTR-3B only once its tax is paid (CGST Act s.39(7)). Set off "
                                  f"{filing.period} first (GST set-offs), then record the filing.")
        return  # nothing set off to compare: the return is not compiled for it (nor refused, where GST is not set up)
    moved = moved_from_the_set_off(filing.period, reported("gstr3b", filing.period))
    if moved:
        raise ValidationError(moved)


class GstSetOff(AuditModel):
    """
    One month's set-off as made: the figures it was worked from and what it paid, and its entry:
    Dr output tax by head / Cr input tax by credit head used; the cash through the cash ledger from the bank;
    interest and late fee to their expense accounts. Voided, never edited.
    """

    period = models.CharField(max_length=7, help_text="YYYY-MM: the GSTR-3B it pays.")
    date = models.DateField(help_text="The day it was set off and the challan paid.")
    cpin = models.CharField(max_length=14, blank=True, help_text="The challan's CPIN, when cash was paid.")
    bank_account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+")
    figures = models.JSONField(default=dict, editable=False, help_text="The working, as it was set off.")
    accounts = models.JSONField(default=dict, editable=False, help_text="The accounts its entry used.")
    journal_entry = models.ForeignKey("accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+", editable=False,
                                      help_text="None for a month that owed nothing and used nothing: it only "
                                                "carries the credit ledger forward.")
    voided_on = models.DateField(null=True, blank=True, editable=False)
    voided_entry = models.ForeignKey("accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)

    class Meta:
        ordering = ["-period", "-id"]
        verbose_name = "GST set-off"
        constraints = [models.UniqueConstraint(fields=["period"], condition=models.Q(voided_on__isnull=True),
                                               name="gst_one_standing_setoff_a_month")]

    def __str__(self):
        return f"GST set-off {self.period}"

    def _kept(self, name):
        from .returns import revived

        return revived(self.figures)[name]

    def closing(self):
        return self._kept("closing")

    def carried(self):
        """Output tax below nil it carried to the next month, by head. One made before it was kept carried none:
        it refused any month whose output tax was below nil."""
        if "carried" not in self.figures:
            return {head: ZERO for head in HEADS}
        return self._kept("carried")

    def cash_total(self):
        challan = self._kept("challan")
        return sum((sum(parts.values(), ZERO) for parts in challan.values()), ZERO)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("A set-off is kept as it was made; void it and set off again.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A set-off is kept as it was made; void it and set off again.")

    @classmethod
    def make(cls, period, day, bank_account=None, cpin=""):
        """Work the set-off out again on `day` (posted as calculated) and book it."""
        import re

        from apps.accounting.models import AccountType, JournalEntry, JournalLine
        from apps.core.models import day_that_has_come, lock_rows

        from .models import GstLedgers
        from .returns import kept, month

        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period or ""):
            raise ValidationError({"period": "A month, as YYYY-MM."})
        day = day_that_has_come(day, "A set-off is not made on")
        with transaction.atomic():
            ledgers = GstLedgers.get()
            lock_rows(ledgers)  # one set-off at a time: each opens from the last one's closing
            if day <= month(period)[1]:
                raise ValidationError({"date": f"{period} is set off once the month is over."})
            found = working(period, day)
            cash = sum((sum(parts.values(), ZERO) for parts in found["challan"].values()), ZERO)
            cpin = str(cpin or "").strip()
            if cash:
                if bank_account is None:
                    raise ValidationError({"bank_account": f"{cash} is paid in cash: name the bank it is paid from."})
                if not re.fullmatch(r"\d{14}", cpin):
                    raise ValidationError({"cpin": "A CPIN is the challan's 14 digits."})
                if not bank_account.holds_money or bank_account.account_type != AccountType.ASSET:
                    raise ValidationError({"bank_account": "A bank or cash account."})
            memo = f"GST set-off for {period}" + (f", CPIN {cpin}" if cpin else "")
            entry = JournalEntry.objects.create(date=day, reference=cpin or f"GST {period}", memo=memo)
            accounts = {"output": {}, "input": {}, "cash_ledger": ledgers.cash_ledger_id,
                        "interest": ledgers.interest_id, "late_fee": ledgers.late_fee_id,
                        "bank": bank_account.pk if bank_account is not None and cash else None}

            def line(account_id, debit=ZERO, credit=ZERO, description=memo):
                if debit or credit:
                    JournalLine.objects.create(entry=entry, account_id=account_id, debit=debit, credit=credit,
                                               description=description)

            for head in HEADS:
                # The output tax cleared: the month's less what the last set-off carried, never below nil. What
                # is carried stays in the output account, a debit the next month's output tax clears.
                if found["output"][head]:
                    output = getattr(ledgers, f"output_{head}_id")
                    if output is None:
                        raise ValidationError(f"No {head.upper()} output tax account is set in the GST ledger accounts.")
                    accounts["output"][head] = output
                    line(output, debit=found["output"][head], description=f"{head.upper()} output tax: {memo}")
                used = sum(found["used"][head].values(), ZERO)
                taken_back = found["taken_back"][head]
                if used or taken_back:
                    source = getattr(ledgers, f"input_{head}_id")
                    if source is None:
                        raise ValidationError(f"No {head.upper()} input tax account is set in the GST ledger accounts.")
                    accounts["input"][head] = source
                    # The reversal beyond the credit left the input account below nil; paying it brings it back.
                    line(source, debit=taken_back,
                         description=f"{head.upper()} credit taken back beyond the month's, 4(C) below nil, paid: {memo}")
                    line(source, credit=used, description=f"{head.upper()} credit used: {memo}")
            if cash:
                line(ledgers.cash_ledger_id, debit=cash, description=f"Deposited, CPIN {cpin}")
                line(bank_account.pk, credit=cash)
                line(ledgers.cash_ledger_id, credit=cash, description=f"Set off from the cash ledger, CPIN {cpin}")
            line(ledgers.interest_id, debit=sum(found["interest"].values(), ZERO),
                 description=f"Interest, s.50: {found['days_late']} day(s) late")
            line(ledgers.late_fee_id, debit=sum(found["late_fee"].values(), ZERO),
                 description=f"Late fee, s.47: {found['days_late']} day(s) late")
            if entry.lines.exists():
                entry.post()
            else:
                entry.delete()  # never posted: a month that moved nothing carries the ledger forward alone
                entry = None
            return cls.objects.create(period=period, date=day, cpin=cpin,
                                      bank_account=bank_account if cash else None, figures=kept(found),
                                      accounts=accounts, journal_entry=entry)

    @serialised("voided_on")
    def void(self, on_date=None):
        """The set-off was booked in error: its entry is reversed on the day, and the month may be set off again."""
        from apps.core.models import correction_date

        if self.voided_on:
            raise ValidationError(f"{self} is voided already.")
        later = GstSetOff.objects.filter(period__gt=self.period, voided_on__isnull=True).order_by("period").first()
        if later is not None:
            raise ValidationError(f"{later} opened from the credit this one left: void it first.")
        day = correction_date(on_date, self.date, f"{self} is not voided on", "it was set off")
        entry = None
        if self.journal_entry_id:
            entry = self.journal_entry.create_reversal(entry_date=day, memo=f"Voided: {self.journal_entry.memo}")
        self.voided_on, self.voided_entry = day, entry
        GstSetOff.objects.filter(pk=self.pk).update(voided_on=day, voided_entry=entry)
        return entry


def paid_by(period):
    """
    What the standing set-off of `period` paid, by tax head, or None: {id, date, cpin, paid_through_itc,
    paid_in_cash, interest, late_fee}. Read from what it kept, never worked again (mistake 4).
    """
    made = GstSetOff.objects.filter(period=period, voided_on__isnull=True).first()
    if made is None:
        return None
    used, challan = made._kept("used"), made._kept("challan")
    return {"id": made.pk, "date": made.date, "cpin": made.cpin,
            "paid_through_itc": {head: sum((used[source][head] for source in HEADS), ZERO) for head in HEADS},
            "paid_in_cash": {head: challan[head]["tax"] for head in HEADS},
            "interest": {head: challan[head]["interest"] for head in HEADS},
            "late_fee": {head: challan[head]["fee"] for head in HEADS}}


def challans_into(account_id=None):
    """
    [(set-off, {head: deposited})]: the set-offs whose challan paid cash into the electronic cash ledger account
    `account_id` (any, when None), each head's tax, interest and fee deposited and set off at once (make()). A
    voided one is listed too: its void took both back.
    """
    found = []
    for made in GstSetOff.objects.exclude(bank_account=None).exclude(journal_entry=None).order_by("period", "id"):
        if account_id is not None and made.accounts.get("cash_ledger") != account_id:
            continue
        challan = made._kept("challan")
        found.append((made, {head: sum(challan[head].values(), ZERO) for head in HEADS}))
    return found


def set_offs_paid():
    """
    The entries set-offs paid their cash by, and the voids that took them back (accounting.register_bank_movements).
    A set-off's challan leaves the bank by the set-off's own entry, not a Payment: unregistered, its statement line
    could only be posted, and the bank then read twice the cash paid. A set-off with no cash moves no money, and
    bank_movements reads only entries through the bank asked.
    """
    from apps.accounting.models import JournalEntry

    paid = GstSetOff.objects.exclude(journal_entry=None).values("journal_entry")
    voided = GstSetOff.objects.exclude(voided_entry=None).values("voided_entry")
    return JournalEntry.objects.filter(models.Q(pk__in=paid) | models.Q(pk__in=voided))

