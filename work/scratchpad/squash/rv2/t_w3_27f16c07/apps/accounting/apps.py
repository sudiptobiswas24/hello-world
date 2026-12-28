from django.apps import AppConfig


class AccountingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounting"
    label = "accounting"

    def ready(self):
        from .models import JournalEntry, Payment, PaymentDirection, register_dated_draft

        # A period closes with no draft dated in it that would post into it (O361).
        register_dated_draft(JournalEntry, "date", lambda entry: "journal entry")
        register_dated_draft(Payment, "payment_date", lambda payment: (
            "receipt" if payment.direction == PaymentDirection.RECEIPT else "payment"))

        from .accruals import reversals_owed
        from .models import register_close_check

        # A period closes with every accrual that reverses in it taken back.
        register_close_check(reversals_owed)
        from .prepaid import releases_owed

        # And with every prepaid or deferred release dated in it posted.
        register_close_check(releases_owed)
        from .closing import bank_reconciled, restatement_made

        # And with each reconciled bank reconciled through it, and the year end's foreign balances restated.
        register_close_check(bank_reconciled)
        register_close_check(restatement_made)
        from .cheques import charges_booked
        from .models import register_bank_movements

        # A returned cheque's charges leave the bank without a payment of their own: a statement line is matched to them.
        register_bank_movements(charges_booked)
        from .bank_file import refuse_posting_off_its_file
        from .models import register_payment_check

        # A draft on a vendor bank file not yet sent posts only as the file is marked sent (bank_file.py).
        register_payment_check(refuse_posting_off_its_file)

        from apps.core.models import register_booked_in_base, register_company_check

        from .money import refuse_as_money_account, refuse_money_kept_as, settings_fields

        def posted_entries():
            return "A posted journal entry" if JournalEntry.objects.filter(posted=True).exists() else ""

        def money_settings(company):
            # Every payment that names no bank goes through the default one, so
            # it is asked what a payment's own bank is asked, as it is set; and
            # none of the other settings is where the money is.
            stored = type(company).objects.filter(pk=company.pk).values_list(
                "default_bank_account_id", flat=True).first() if company.pk else None
            if company.default_bank_account_id != stored:
                refuse_as_money_account(company.default_bank_account, "default_bank_account")
            refuse_money_kept_as(company, *settings_fields(type(company)))

        register_booked_in_base(posted_entries)
        register_company_check(money_settings)

        from apps.core.documents import register_company_gstin

        from .gst import GstSettings

        def registered(company):
            # The registration the tax invoice and the returns name: every other document's letterhead too (O603).
            registration = GstSettings.active()
            return registration.gstin if registration else ""

        register_company_gstin(registered)
