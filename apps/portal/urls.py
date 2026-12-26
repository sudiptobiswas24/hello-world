"""
The customer portal: its API under /api/portal/ and its one page under /portal/ (config/urls.py includes this at the
root). /api/portal/accounts/ is the office's, where customers' people are given their accounts; everything else is
a customer's person's own (apps/portal/api.py).
"""

from django.urls import include, path, re_path
from rest_framework.routers import DefaultRouter

from . import api, office

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("accounts", office.PortalAccountViewSet, basename="portal-account")
router.register("summary", api.SummaryViewSet, basename="portal-summary")
router.register("orders", api.OrderViewSet, basename="portal-order")
router.register("samples", api.SampleViewSet, basename="portal-sample")
router.register("deliveries", api.DeliveryViewSet, basename="portal-delivery")
router.register("invoices", api.InvoiceViewSet, basename="portal-invoice")
router.register("statement", api.StatementViewSet, basename="portal-statement")
router.register("complaints", api.ComplaintViewSet, basename="portal-complaint")
router.register("artwork", api.ArtworkViewSet, basename="portal-artwork")
router.register("tenders", api.TenderViewSet, basename="portal-tender")

urlpatterns = [
    path("api/portal/", include(router.urls)),
    path("portal/", api.page, name="portal-page"),
    re_path(r"^portal/(?P<path>.*)$", api.page),
]
