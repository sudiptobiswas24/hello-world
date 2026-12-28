
    def test_a_debit_notes_igst_stays_on_the_buyer_and_no_claim_is_offered(self):
        """
        Review B: a debit note of EUR 100.00 on the export, IGST 18.00: no shipping bill covers a note, so its IGST
        stays on the buyer (owed 118.00, 18.00 of it IGST) and the receivables desk, who may claim IGST back, is
        offered no claim the server would refuse.
        """
        note = Invoice.objects.get(pk=self.export.debit(Decimal("100"), "Price rise agreed after shipment").pk)
        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/exports/{note.pk}")
        expect(accounts.get_by_label("IGST still on the buyer", exact=True)).to_have_text("18.00")
        expect(accounts.get_by_label("Still owed", exact=True)).to_have_text("118.00")
        expect(accounts.get_by_role("button", name="Claim IGST back", exact=True)).to_have_count(0)
        self.assertEqual(self.ledger(self.refund), Decimal("295.92"))
        self.assertEqual(self.problems, [])
