from django.apps import AppConfig


class GstConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.gst"
    verbose_name = "GST returns"

    def ready(self):
        from apps.manufacturing.jobwork import register_challan_void_guard
        from apps.sales.models import register_invoice_stamp

        from .einvoice import invoice_stamp
        from .ewaybill import refuse_challan_void
        from .gstr2b import refuse_supplier_note_change
        from apps.purchasing.models import register_supplier_note_guard

        register_invoice_stamp(invoice_stamp)
        register_challan_void_guard(refuse_challan_void)
        register_supplier_note_guard(refuse_supplier_note_change)

        from apps.accounting.models import register_bank_movements, register_void_follow_up
        from apps.purchasing.models import register_debit_note_follow_up

        from .reverse_charge import cancel_vouchers_of, cancel_with_a_whole_debit_note, challans_paid

        # Reverse charge: a whole debit note cancels its self-invoice, a void its payment voucher, and the
        # GST challans' money through the bank is matched as a TDS challan's is.
        register_debit_note_follow_up(cancel_with_a_whole_debit_note)
        # A bill posting with reverse-charge tax from a supplier not registered raises its self-invoice (g38).
        from apps.purchasing.models import AFTER_BILL_POSTED

        from .reverse_charge import raise_self_invoice

        if raise_self_invoice not in AFTER_BILL_POSTED:
            AFTER_BILL_POSTED.append(raise_self_invoice)
        register_void_follow_up(cancel_vouchers_of)
        # A voucher is cancelled too when the allocation it was issued for is deleted, re-sized or re-pointed (O678).
        from apps.accounting.settlement import register_allocation_follow_up

        from .reverse_charge import cancel_voucher_of_allocation

        register_allocation_follow_up(cancel_voucher_of_allocation)
        register_bank_movements(challans_paid)
        # A set-off's challan is paid from the bank by its own entry, matched on the statement the same way.
        from .setoff import set_offs_paid

        register_bank_movements(set_offs_paid)

        from apps.accounting.gst import register_filing_follow_up

        from .returns import keep_filed_figures, refuse_filing_out_of_order

        # A month's return after the month before's, as the portal takes them (s.37(4), s.39(10)): asked first.
        register_filing_follow_up(refuse_filing_out_of_order)
        # A filed return keeps its figures (O386).
        register_filing_follow_up(keep_filed_figures)
        # And refused if a set-off made before it paid other figures than it reports (setoff.py): from them.
        from .setoff import refuse_filing_off_the_set_off

        register_filing_follow_up(refuse_filing_off_the_set_off)
        # And the credit it claimed, from those figures, in the ledger (itc.py): after them, from them.
        from .itc import record_claims, refuse_taking_back_a_claim

        register_filing_follow_up(record_claims)
        # And the 17(5) tax it took back beside those claims, booked from the same figures (reversals.py).
        from .reversals import record_blocked

        register_filing_follow_up(record_blocked)
        # A bill of entry whose IGST a filed return claimed, in whatever month, is not voided (O726).
        from apps.accounting.gst import register_claim_check

        register_claim_check(refuse_taking_back_a_claim)

        # A truck goes out with a sale's goods only with its delivery, invoice and e-way bill (gate-out rule, g97).
        from apps.inventory.gate import register_departure_check

        from .ewaybill import papers_missing_at_the_gate

        register_departure_check(papers_missing_at_the_gate)

        # The s.234E fee is capped at what the statement deducted or collected: purchasing reads 26Q's, the statutory
        # calendar 24Q's (payroll) and 27EQ's (sales), since accounting may read neither module.
        from apps.accounting.tds import register_statement_tax

        from .duedates import statement_24q, statement_27eq

        register_statement_tax("24Q", statement_24q)
        register_statement_tax("27EQ", statement_27eq)

        # A deduction matched to Form 26AS is unconfirmed by undoing the match, never by hand: sales asks this module,
        # which keeps the matches (gst.form26as).
        from apps.sales.tds import keeps_confirmations

        from .form26as import keeps_the_confirmation

        keeps_confirmations(keeps_the_confirmation)
