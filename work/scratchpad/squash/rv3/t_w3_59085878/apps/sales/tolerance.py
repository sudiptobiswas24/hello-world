"""
A line met within its tolerance: one rule for both trading sides (O834).

A customer accepts delivery a few per cent short of the order, and a vendor's delivery is accepted a few per cent
short of it. Either way, once that much has come the line is met: nothing more is awaited, and nothing more is
billed than what came. Sales held the first half (quantity_open treated a line met within its tolerance as done)
and not the second (invoice_limit billed the whole order), the gap purchasing had closed for itself in 49977bed:
two copies of one rule, one of them wrong (mistake 5). Both lines take it from here now.

A line using it has `quantity`, `least_accepted()` (shipped or received this far, it is met) and
`is_closed_short()`; `done` is what it shipped or received, net of returns, in the line's unit.

It lives in sales because purchasing may import sales and not the other way about; its natural home is
apps/accounting/mixins.py, beside the rest of both sides' line arithmetic.
"""

from decimal import Decimal


class MetWithinItsTolerance:
    def is_met(self, done):
        """
        `done` meets this line: its quantity less the tolerance short of it came. What is still awaited (owed_after)
        and what may be billed (comes_to) both ask this, so a line cannot stop being awaited and go on being billed
        for the rest.
        """
        return done >= self.least_accepted()

    def is_met_short(self, done):
        """Met within its tolerance, short of its quantity: the rest is not coming, as if closed short."""
        return self.is_met(done) and done < self.quantity

    def owed_after(self, done):
        """What is still awaited once `done` has come: nothing once met or closed short, else the rest."""
        if self.is_closed_short() or self.is_met(done):
            return Decimal("0")
        return max(self.quantity - done, Decimal("0"))

    def comes_to(self, done):
        """
        What the line comes to, the most it bills: what came, once closed short or met short of its quantity, and
        otherwise the quantity or the overrun that came within the tolerance, whichever is more. 10,000 kg at 2%
        under with 9,850 shipped comes to 9,850: the 150 kg will never ship, and billed as ordered they were
        billed for nothing.
        """
        if self.is_closed_short() or self.is_met_short(done):
            return done
        return max(self.quantity, done)
