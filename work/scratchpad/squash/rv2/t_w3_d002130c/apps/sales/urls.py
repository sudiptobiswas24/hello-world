from rest_framework.routers import DefaultRouter

from .tcs_api import TcsChallanViewSet, TcsCollectionViewSet
from .tds_api import CustomerTdsViewSet
from .exports_api import (
    ExportIgstViewSet, ExportInvoiceViewSet, ExportProceedsViewSet, ExportRealisationViewSet, IgstRefundClaimLineViewSet,
    IgstRefundClaimViewSet, IgstRefundReceiptViewSet, RealisationPeriodViewSet, ShippingBillViewSet,
)

from .incentives_api import (
    ExportIncentiveViewSet, IncentiveClearingViewSet, IncentiveRateViewSet, IncentiveScripViewSet, ScripLineViewSet,
    ScripUseViewSet,
)
from .writeoffs_api import InvoiceWriteOffViewSet

from .call_off_views import CallOffViewSet
from .price_variation_views import (
    PriceClauseViewSet,
    PriceIndexViewSet,
    PriceVariationBillViewSet,
)
from .crm_api import ActivityViewSet, CampaignViewSet, LeadViewSet, OpportunityViewSet
from .pending_orders import PendingOrdersViewSet
from .returns_api import ReturnInspectionViewSet
from .terms_api import ItemSalesTermsViewSet
from .settings_api import SalesSettingsViewSet
from .brokers_api import BrokerBillViewSet, BrokerCommissionViewSet, BrokerSchemeViewSet
from .tenders_api import EmdMovementViewSet, TenderBidViewSet, TenderLineViewSet, TenderViewSet
from .artwork_api import ArtworkVersionViewSet, ArtworkViewSet
from .crm_plans_api import (ActivityPlanStepViewSet, ActivityPlanViewSet, LeadMergeViewSet,
                            QuotationTemplateLineViewSet, QuotationTemplateViewSet, QuotationTextViewSet)
from .views import (
    SalesTargetViewSet,
    SalesTeamViewSet,
    ThirdPartyReleaseViewSet,
    SuppliedItemViewSet,
    SalesReportViewSet,
    CommissionPlanViewSet,
    CustomerProfileViewSet,
    NewCustomerViewSet,
    DeliveryLineViewSet,
    DunningLevelViewSet,
    DunningNoticeViewSet,
    DeliveryViewSet,
    InvoiceLineViewSet,
    InvoicePaymentViewSet,
    InvoiceViewSet,
    PriceListItemViewSet,
    PriceListViewSet,
    QuotationLineViewSet,
    QuotationViewSet,
    RecurringInvoiceLineViewSet,
    RecurringInvoiceViewSet,
    SalesRepViewSet,
    SalesOrderLineViewSet,
    SalesOrderViewSet,
)

router = DefaultRouter()
router.register("sales-orders", SalesOrderViewSet)
router.register("sales-order-lines", SalesOrderLineViewSet)
router.register("supplied-items", SuppliedItemViewSet)
router.register("third-party-releases", ThirdPartyReleaseViewSet)
router.register("invoices", InvoiceViewSet)
router.register("invoice-lines", InvoiceLineViewSet)
router.register("invoice-payments", InvoicePaymentViewSet)
router.register("invoice-write-offs", InvoiceWriteOffViewSet)
router.register("customer-tds", CustomerTdsViewSet)
router.register("tcs-collections", TcsCollectionViewSet)
router.register("tcs-challans", TcsChallanViewSet)
router.register("deliveries", DeliveryViewSet)
router.register("delivery-lines", DeliveryLineViewSet)
router.register("price-lists", PriceListViewSet)
router.register("price-list-items", PriceListItemViewSet)
router.register("customer-profiles", CustomerProfileViewSet)
router.register("customers", NewCustomerViewSet, basename="new-customer")
router.register("quotations", QuotationViewSet)
router.register("quotation-lines", QuotationLineViewSet)
router.register("dunning-levels", DunningLevelViewSet)
router.register("dunning-notices", DunningNoticeViewSet)
router.register("commission-plans", CommissionPlanViewSet)
router.register("sales-reps", SalesRepViewSet)
router.register("sales-teams", SalesTeamViewSet)
router.register("sales-targets", SalesTargetViewSet)
router.register("sales-reports", SalesReportViewSet, basename="sales-report")
router.register("recurring-invoices", RecurringInvoiceViewSet)
router.register("recurring-invoice-lines", RecurringInvoiceLineViewSet)
router.register("call-offs", CallOffViewSet)
router.register("price-indices", PriceIndexViewSet)
router.register("price-clauses", PriceClauseViewSet)
router.register("price-variation-bills", PriceVariationBillViewSet, basename="price-variation-bill")
router.register("leads", LeadViewSet)
router.register("opportunities", OpportunityViewSet)
router.register("activities", ActivityViewSet)
router.register("sales-settings", SalesSettingsViewSet)
router.register("broker-schemes", BrokerSchemeViewSet)
router.register("broker-commissions", BrokerCommissionViewSet)
router.register("broker-bills", BrokerBillViewSet)
router.register("tenders", TenderViewSet)
router.register("tender-lines", TenderLineViewSet)
router.register("tender-bids", TenderBidViewSet)
router.register("emd-movements", EmdMovementViewSet)
router.register("artworks", ArtworkViewSet)
router.register("artwork-versions", ArtworkVersionViewSet)
router.register("lead-merges", LeadMergeViewSet)
router.register("activity-plans", ActivityPlanViewSet)
router.register("activity-plan-steps", ActivityPlanStepViewSet)
router.register("quotation-templates", QuotationTemplateViewSet)
router.register("quotation-template-lines", QuotationTemplateLineViewSet)
router.register("quotation-texts", QuotationTextViewSet)
router.register("campaigns", CampaignViewSet)
router.register("pending-orders", PendingOrdersViewSet, basename="pending-orders")
router.register("return-inspections", ReturnInspectionViewSet)
router.register("item-sales-terms", ItemSalesTermsViewSet)
# Export papers (L20, exports.py).
router.register("export-invoices", ExportInvoiceViewSet, basename="export-invoice")
router.register("export-proceeds", ExportProceedsViewSet, basename="export-proceeds")
router.register("export-igst", ExportIgstViewSet)
router.register("shipping-bills", ShippingBillViewSet)
router.register("export-realisations", ExportRealisationViewSet)
router.register("realisation-periods", RealisationPeriodViewSet)
router.register("igst-refund-claims", IgstRefundClaimViewSet)
router.register("igst-refund-claim-lines", IgstRefundClaimLineViewSet)
router.register("igst-refund-receipts", IgstRefundReceiptViewSet)
# Export incentives (L37, incentives.py).
router.register("incentive-rates", IncentiveRateViewSet)
router.register("export-incentives", ExportIncentiveViewSet)
router.register("incentive-clearings", IncentiveClearingViewSet)
router.register("rodtep-scrips", IncentiveScripViewSet)
router.register("scrip-lines", ScripLineViewSet)
router.register("scrip-uses", ScripUseViewSet)

urlpatterns = router.urls
