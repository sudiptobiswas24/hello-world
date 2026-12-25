from django.apps import AppConfig
from django.db.models import Q


class HrConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.hr"
    label = "hr"

    def ready(self):
        from apps.accounting.models import register_dated_draft

        from .expenses import ClaimStatus, ExpenseClaim

        # A period closes with no expense claim dated in it still undecided (O361).
        register_dated_draft(ExpenseClaim, "claim_date", lambda claim: f"{claim.get_status_display().lower()} expense claim",
                             Q(status__in=[ClaimStatus.DRAFT, ClaimStatus.SUBMITTED]))

        from apps.core.models import register_working_day

        from .calendars import plant_works_on

        # The plant's holidays, for whoever counts working days without importing hr (O203).
        register_working_day(plant_works_on)
        from apps.core.models import register_login_end

        from .models import leaver_login, leavers_logins

        # A leaver's login stops from the day after their leaving date (O300); the Logins list
        # files it under Ended by the same rule (O469).
        register_login_end(leaver_login, leavers_logins)
        from apps.accounting.models import register_bank_movements
        from apps.core.scoping import register_user_party
        from apps.core.views import register_me_extra

        from .expenses import claims_paid
        from .scoping import party_of_login
        from .views import me_as_employee

        register_me_extra(me_as_employee)
        register_user_party(party_of_login)
        register_bank_movements(claims_paid)

        from apps.accounting.models import register_void_follow_up

        from .advances import refuse_void_of_a_recovered_advance

        register_void_follow_up(refuse_void_of_a_recovered_advance)

        from apps.accounting.models import register_payment_check

        from .shortfalls import hold_the_payer

        # Money from an employee holds them as it posts, as a write-off of what they owe does (O270).
        register_payment_check(hold_the_payer)

        from .bank_file import refuse_void_under_a_returned_transfer

        register_void_follow_up(refuse_void_under_a_returned_transfer)

        from apps.accounting.models import register_close_check

        from .payroll import pay_runs_owed

        # A period closes with its pay runs posted (O310).
        register_close_check(pay_runs_owed)
        from apps.accounting.settlement import register_taking_field

        from .advances import SalaryAdvance
        from .bank_file import SalaryTransfer, SalaryTransferFile
        from .gratuity import GratuityPayout
        from .payroll import Payslip, StatutoryRemittance
        from .settlement import FullAndFinalSettlement
        from .shortfalls import ShortfallSettlement

        # The pay side's documents take their payment whole: applied, not money on account (O383). The one a
        # refused application left standing then reads as unapplied, where the Controller voids it.
        for model, field in ((Payslip, "payment"), (SalaryTransferFile, "payment"), (SalaryTransfer, "returned_by"),
                             (SalaryAdvance, "payment"), (StatutoryRemittance, "payment"),
                             (GratuityPayout, "payment"), (ShortfallSettlement, "payment"),
                             # A leaver's settlement too: the payment that paid it read as money applied to nothing,
                             # so a settlement's Pay, asking unapplied, offered it again to the next.
                             (FullAndFinalSettlement, "payment")):
            register_taking_field(model, field)
