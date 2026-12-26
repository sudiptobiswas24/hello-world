from rest_framework.routers import DefaultRouter

from .lut_api import BooksOpeningViewSet, GstReturnFiledViewSet, GstSettingsViewSet, LetterOfUndertakingViewSet, SeededDefaultViewSet
from .tds_api import BankRateViewSet, TcsCertificateViewSet, TcsDeclarationViewSet, TcsRateViewSet, TcsSectionViewSet, TdsRateViewSet, TdsSectionViewSet

from .banking_api import BankCutOffItemViewSet, BankStatementLineViewSet, BankStatementViewSet
from .charges_api import ChargeTypeViewSet
from .restatement_api import RestatementViewSet
from .prepaid_api import PrepaidScheduleViewSet
from .bank_rules_api import BankRuleViewSet
from .bank_file_api import VendorTransferFileViewSet, VendorTransferViewSet
from .confirmations_api import ConfirmationViewSet, ReplyItemViewSet, RunViewSet

from .views import (
    AccountingPeriodViewSet,
    BudgetLineViewSet,
    BudgetViewSet,
    CostCentreViewSet,
    RecurringJournalLineViewSet,
    RecurringJournalViewSet,
    FinancialStatementViewSet,
    AccountViewSet,
    FiscalPositionTaxMappingViewSet,
    FiscalPositionViewSet,
    JournalEntryViewSet,
    JournalLineViewSet,
    PartyTaxProfileViewSet,
    PaymentViewSet,
    TaxGroupViewSet,
    TaxViewSet,
)

router = DefaultRouter()
router.register("accounts", AccountViewSet)
router.register("gst-settings", GstSettingsViewSet)
router.register("books-opening", BooksOpeningViewSet)
router.register("letters-of-undertaking", LetterOfUndertakingViewSet)
router.register("gst-returns-filed", GstReturnFiledViewSet)
router.register("seeded-defaults", SeededDefaultViewSet)
router.register("cost-centres", CostCentreViewSet)
router.register("periods", AccountingPeriodViewSet)
router.register("budgets", BudgetViewSet)
router.register("budget-lines", BudgetLineViewSet)
router.register("recurring-journals", RecurringJournalViewSet)
router.register("recurring-journal-lines", RecurringJournalLineViewSet)
router.register("journal-entries", JournalEntryViewSet)
router.register("journal-lines", JournalLineViewSet)
router.register("taxes", TaxViewSet)
router.register("tax-groups", TaxGroupViewSet)
router.register("fiscal-positions", FiscalPositionViewSet)
router.register("fiscal-position-tax-mappings", FiscalPositionTaxMappingViewSet)
router.register("party-tax-profiles", PartyTaxProfileViewSet)
router.register("payments", PaymentViewSet)
router.register(
    "financial-statements", FinancialStatementViewSet, basename="financial-statement"
)

router.register("charge-types", ChargeTypeViewSet)
router.register("restatements", RestatementViewSet)
router.register("prepaid-schedules", PrepaidScheduleViewSet)
router.register("bank-rules", BankRuleViewSet)
router.register("tds-sections", TdsSectionViewSet)
router.register("tds-rates", TdsRateViewSet)
router.register("tcs-sections", TcsSectionViewSet)
router.register("tcs-rates", TcsRateViewSet)
router.register("tcs-declarations", TcsDeclarationViewSet)
router.register("tcs-certificates", TcsCertificateViewSet)
router.register("bank-rates", BankRateViewSet)
router.register("bank-statements", BankStatementViewSet)
router.register("bank-statement-lines", BankStatementLineViewSet)
router.register("bank-cut-off-items", BankCutOffItemViewSet)
router.register("vendor-transfer-files", VendorTransferFileViewSet)
router.register("vendor-transfers", VendorTransferViewSet)
router.register("balance-confirmation-runs", RunViewSet)
router.register("balance-confirmations", ConfirmationViewSet)
router.register("reply-items", ReplyItemViewSet)

urlpatterns = router.urls
