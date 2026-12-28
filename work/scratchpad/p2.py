p='apps/hr/payroll.py'
s=open(p).read()
s=s.replace('''    def paid_to(self):
        """
        The last day a posted pay run paid on this rate, or None.

        Asked of the row as stored: what somebody has since typed into
        this object is not what was paid on.
        """''','''    def paid_to(self, besides=()):
        """
        The last day a posted pay run paid on this rate, or None.

        Asked of the row as stored: what somebody has since typed into
        this object is not what was paid on. `besides`: slips known to
        have paid another rate over these dates (the months a back-dated
        revision keeps, paid at the rate it replaced, O720).
        """''')
s=s.replace('''        if stored.effective_to is not None:
            runs = runs.filter(period_start__lte=stored.effective_to)
        last = runs''','''        if stored.effective_to is not None:
            runs = runs.filter(period_start__lte=stored.effective_to)
        if besides:
            runs = runs.exclude(pk__in=Payslip.objects.filter(pk__in=besides).values("run_id"))
        last = runs''')
s=s.replace('''    @transaction.atomic
    def delete(self, *args, **kwargs):
        hold_the_employee(*self.locked_before_it())
        paid = self.paid_to()
        if paid is not None and paid[0] is not None and not getattr(self, "_revision", None):
            raise''','''    @transaction.atomic
    def delete(self, *args, **kwargs):
        hold_the_employee(*self.locked_before_it())
        # A revision's new rate, withdrawn: the months it keeps were paid at the rate it replaced, not on this
        # one; any other posted run over its dates paid on it, and it stays (review of O720).
        revision = getattr(self, "_revision", None)
        paid = self.paid_to(besides=list(revision.months.values_list("source_id", flat=True)) if revision else ())
        if paid is not None and paid[0] is not None:
            raise''')
open(p,'w').write(s)
