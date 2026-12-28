from django.urls import path
from rest_framework.routers import DefaultRouter

from .attachments_api import AttachmentViewSet
from .chatter_api import FollowUpViewSet, NoteViewSet
from .customfields import CustomFieldViewSet
from .downtime_api import DowntimeBookViewSet
from .endpoints import EndpointsView
from .errors_api import ServerErrorViewSet
from .history_api import EditLogViewSet, HistoryView
from .licences_api import LicenceViewSet
from .numbering_api import DocumentSequenceViewSet
from .roles_api import RoleProposalViewSet
from .saved_filters import SavedFilterViewSet
from .notifications import NotificationViewSet
from .sign_ins import MySignInViewSet, SignInLogViewSet
from .api_keys_api import ApiKeyViewSet, IntegrationViewSet
from .users_api import UserViewSet
from .rules_api import ApprovalStageViewSet, RuleRunViewSet, RuleViewSet
from .whatsapp_api import WhatsAppMessageViewSet, WhatsAppOptInViewSet, WhatsAppTemplateViewSet, webhook
from .views import (
    AddressViewSet,
    CompanyViewSet,
    ContactViewSet,
    CountryViewSet,
    CurrencyViewSet,
    ExchangeRateViewSet,
    MeView,
    PartyBankAccountViewSet,
    PartyRoleAssignmentViewSet,
    PartyTagViewSet,
    PartyViewSet,
    PaymentTermsViewSet,
    RoleViewSet,
    UnitOfMeasureViewSet,
)

router = DefaultRouter()
router.register("parties", PartyViewSet)
router.register("party-roles", PartyRoleAssignmentViewSet)
router.register("party-tags", PartyTagViewSet)
router.register("addresses", AddressViewSet)
router.register("contacts", ContactViewSet)
router.register("bank-accounts", PartyBankAccountViewSet)
router.register("countries", CountryViewSet)
router.register("currencies", CurrencyViewSet)
router.register("exchange-rates", ExchangeRateViewSet)
router.register("units-of-measure", UnitOfMeasureViewSet)
router.register("payment-terms", PaymentTermsViewSet)
router.register("company", CompanyViewSet)
router.register("roles", RoleViewSet)
router.register("users", UserViewSet)
router.register("integrations", IntegrationViewSet)
router.register("api-keys", ApiKeyViewSet)
router.register("role-proposals", RoleProposalViewSet)
router.register("document-sequences", DocumentSequenceViewSet)
router.register("downtime-books", DowntimeBookViewSet)
router.register("licences", LicenceViewSet)
router.register("errors", ServerErrorViewSet)
router.register("edit-log", EditLogViewSet)
router.register("custom-fields", CustomFieldViewSet)
router.register("attachments", AttachmentViewSet, basename="attachment")
router.register("notes", NoteViewSet, basename="note")
router.register("follow-ups", FollowUpViewSet, basename="follow-up")
router.register("saved-filters", SavedFilterViewSet, basename="saved-filter")
router.register("notifications", NotificationViewSet, basename="notification")
router.register("sign-ins", MySignInViewSet, basename="sign-in")
router.register("sign-in-log", SignInLogViewSet, basename="sign-in-log")
router.register("rules", RuleViewSet)
router.register("rule-runs", RuleRunViewSet)
router.register("approval-stages", ApprovalStageViewSet)
router.register("whatsapp-templates", WhatsAppTemplateViewSet)
router.register("whatsapp-opt-ins", WhatsAppOptInViewSet)
router.register("whatsapp-messages", WhatsAppMessageViewSet)

urlpatterns = [path("me/", MeView.as_view(), name="me"), path("history/", HistoryView.as_view({"get": "list"}), name="history"),
               path("endpoints/", EndpointsView.as_view(), name="endpoints"),
               path("whatsapp/webhook/", webhook, name="whatsapp-webhook"),
               *router.urls]
