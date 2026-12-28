    def _match_round(self, tolerance_days, refused):
        """One pass of auto_match over the lines still unexplained: the lines matched; refusals into `refused`."""
        matched = []
        near = lambda day, line: abs((to_date(day) - to_date(line.date)).days) <= tolerance_days  # noqa: E731
        for line in self.lines.order_by("date", "pk"):
            line.refresh_from_db()  # a bounced pair matched earlier in the round may have taken it
            if line.is_resolved():
                continue
            candidates = self._candidates(line, near)
            bounced = [pair for pair in self._bounced_pairs(near) if line in pair[1:]]
            if len(candidates) + len(bounced) > 1:
                refused.append((line, f"{len(candidates) + len(bounced)} payments or entries of {line.amount} are "
                                      "near it; match it by hand"))
                continue
            if bounced:
                payment, deposit, back = bounced[0]
                other = back if line == deposit else deposit
                if len(self._candidates(other, near)) + sum(other in pair[1:] for pair in self._bounced_pairs(near)) > 1:
                    refused.append((line, f"{payment.number} was voided, and this statement shows it deposited and "
                                          "taken back, but something else fits one of those lines too; match them "
                                          "by hand"))
                    continue
                try:
                    with transaction.atomic():
                        back.match(payment)  # its return first, as match() asks; both lines or neither
                        deposit.match(payment)
                except ValidationError as refusal:
                    refused.append((line, " ".join(refusal.messages)))
                    continue
                matched += [deposit, back]
            elif candidates:
                match, what = candidates[0]
                try:
                    with transaction.atomic():
                        match(what)
                except ValidationError as refusal:
                    refused.append((line, " ".join(refusal.messages)))
                    continue
                matched.append(line)
        return matched

    def _candidates(self, line, near):
        """What auto_match may explain `line` with on its own: (how, what)."""
        unpresented, unreturned = self._unseen()
        return [
            (line.match, payment) for payment in unpresented
            if payment.signed_base_amount() == line.amount and near(payment.payment_date, line)
        ] + [
            # The bank taking back a payment it showed, voided since: its own amount the other way, near the void.
            (line.match, payment) for payment in unreturned
            if -payment.signed_base_amount() == line.amount and near(payment.voided_entry.date, line)
        ] + [
            (line.match_entry, entry) for entry, amount in self.unpresented_entries()
            if amount == line.amount and near(entry.date, line)
        ] + [
            # A cheque from before the books is presented whenever its payee banks it: no date to be near.
            (line.match_cut_off_item, item) for item in self.outstanding_at_cut_off() if item.amount == line.amount
        ]

    def _bounced_pairs(self, near):
        """
        (payment, deposit line, return line) for a payment voided by the statement's end that no line shows
        either way, where two lines still open here show both its movements: its amount near its date, then its
        amount the other way near the void. Neither line alone says the bank ever had it (review of acct6): a
        receipt keyed twice and voided is such a payment too, and a debit of its amount near the void is then
        something else the books do not have. So the return is on or after the deposit, and the void too, since a
        payment voided because the bank sent it back was voided after the bank had it.
        """
        self._unseen()
        open_lines = [line for line in self.lines.order_by("date", "pk") if not line.is_resolved()]
        pairs = []
        for payment in self._never_shown:
            amount, voided_on = payment.signed_base_amount(), to_date(payment.voided_entry.date)
            for deposit in open_lines:
                banked = to_date(deposit.date)
                if deposit.amount != amount or not near(payment.payment_date, deposit) or voided_on < banked:
                    continue
                pairs += [
                    (payment, deposit, back) for back in open_lines
                    if back.amount == -amount and near(voided_on, back)
                    and to_date(back.date) >= max(banked, to_date(payment.payment_date))
                ]
        return pairs
