from django.urls import path
from rest_framework.routers import DefaultRouter

from .export import ExportView
from .api import BankStockStatementView, HealthView, InboxView, ManagementView, MarginView, SearchView, SummaryView

router = DefaultRouter()
router.register("bank-stock-statement", BankStockStatementView, basename="bank-stock-statement")
router.register("search", SearchView, basename="search")
router.register("inbox", InboxView, basename="inbox")
router.register("summary", SummaryView, basename="summary")
router.register("health", HealthView, basename="health")
router.register("management", ManagementView, basename="management")
router.register("margins", MarginView, basename="margins")

urlpatterns = [path("export/", ExportView.as_view(), name="export"), *router.urls]
