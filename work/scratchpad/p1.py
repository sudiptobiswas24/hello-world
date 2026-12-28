import re
p='apps/hr/arrears.py'
s=open(p).read()
old=s[s.index("        old = standing.amount\n"):s.index("    def paid_months(self):")]
new='''        for slip in slips:
            lines = base_lines(slip, component)
            if not lines:
                continue
            # What the month stands at before this revision: what the slip paid on the rate, and what revisions
            # still standing already owe it (a second revision entered before the first one's arrears are paid
            # builds on the first, which no posted slip was paid at). Total first, divide last: each line's paid
            # figure scaled to the new rate, never a per-day rate multiplied up.
            owed = sum((month.arrears for month in ArrearsMonth.objects.filter(
                source=slip, revision__component=component, revision__withdrawn_at__isnull=True)),
                start=self.amount * 0)
            paid = sum((line.amount for line in lines), start=self.amount * 0) + owed
            due = component.round(sum((self.amount * line.amount / line.rate for line in lines),
                                      start=self.amount * 0))
            if due <= paid:
                continue
            ArrearsMonth.objects.create(
                revision=self, source=slip, period_start=slip.run.period_start, period_end=slip.run.period_end,
                paid=paid, due=due, arrears=due - paid, tax_year=tax_year_of(slip.run.period_end),
                created_by=self.created_by, updated_by=self.updated_by)

'''
s=s.replace(old,new)
# withdraw: later revision guard
s=s.replace('''        paid = self.paid_months().select_related("paid_on__run").first()''','''        later = PayRevision.objects.filter(replaced_id=self.new_rate_id, withdrawn_at__isnull=True).first() \\
            if self.new_rate_id else None
        if later is not None:
            raise ValidationError(
                f"{later} was entered on top of this revision's rate and its months count this one's arrears; "
                "withdraw it first.")
        paid = self.paid_months().select_related("paid_on__run").first()''')
s=s.replace('''def arrears_owed(slip, component):''','''def base_lines(slip, component):
    """
    The slip's own lines of `component` for its period: its earning lines less those paying an earlier
    revision's arrears for other months (each matched to the month it paid, by amount and rate).
    """
    from .payroll import ComponentKind

    lines = [line for line in slip.lines.all()
             if line.component_id == component.pk and line.kind == ComponentKind.EARNING]
    for month in ArrearsMonth.objects.filter(paid_on=slip, revision__component=component).select_related("revision"):
        match = next((line for line in lines if line.quantity is None and line.amount == month.arrears
                      and line.rate == month.revision.amount), None)
        if match is not None:
            lines.remove(match)
    return lines


def arrears_owed(slip, component):''')
open(p,'w').write(s)
