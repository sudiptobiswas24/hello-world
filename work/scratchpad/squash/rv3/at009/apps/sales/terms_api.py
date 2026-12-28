"""
The selling terms of an item over the API (L22): how it bills and ships when an order line names nothing.
Kept by the sales manager, read by the reps and the stores; an order line takes them as it is written.
"""

from rest_framework import serializers, viewsets

from apps.core.api import ModelSerializer
from apps.core.audit import AuditableViewSetMixin

from .models import ItemSalesTerms


class ItemSalesTermsSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    invoice_policy_label = serializers.CharField(source="get_invoice_policy_display", read_only=True)
    shipping_policy_label = serializers.CharField(source="get_shipping_policy_display", read_only=True)

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = ItemSalesTerms
        fields = ["id", "item", "item_label", "invoice_policy", "invoice_policy_label", "shipping_policy",
                  "shipping_policy_label"]


class ItemSalesTermsViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ItemSalesTerms.objects.select_related("item")
    serializer_class = ItemSalesTermsSerializer
    filter_fields = ["item", "invoice_policy", "shipping_policy"]
    search_fields = ["item__sku", "item__name"]
